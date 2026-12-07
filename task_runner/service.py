from datetime import UTC, datetime
import logging
from pathlib import Path
import shutil
import sqlite3
from threading import Condition, Thread
from time import monotonic
from uuid import UUID, uuid4

from .models import ArtifactView, LogsView, Status, TaskRequest, TaskType, TaskView
from .process import DataLock, LOG_LIMIT, TaskProcess


ARTIFACTS = {TaskType.TEST: "test-report.json", TaskType.BUILD: "build.zip"}
ARTIFACT_LIMIT = 8 * 1024 * 1024
logger = logging.getLogger(__name__)


class UnknownTask(Exception):
    pass


class UnknownSource(Exception):
    pass


class QueueFull(Exception):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat()


class TaskService:
    def __init__(self, data_dir: Path, sources: dict[str, Path], workers: int, queue_limit: int):
        self.sources = sources
        self.queue_limit = queue_limit
        self.changed = Condition()
        self.closing = False
        data_dir = data_dir.resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        self.workspaces = data_dir / "workspaces"
        self.records = data_dir / "records"
        self.data_lock = DataLock(data_dir / "runner.lock")
        try:
            self.workspaces.mkdir(exist_ok=True)
            self.records.mkdir(exist_ok=True)
            self.db = sqlite3.connect(data_dir / "tasks.sqlite3", check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            self.recover()
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self.data_lock.close()
            raise
        self.workers = [Thread(target=self.work, name=f"worker-{i}") for i in range(workers)]
        for worker in self.workers:
            worker.start()

    def recover(self):
        with self.db:
            self.db.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    timeout_seconds INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    exit_code INTEGER,
                    error TEXT,
                    cancel_requested INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS task_queue ON tasks(status, created_at)"
            )
            self.fail_pending("service_restarted")
        for workspace in self.workspaces.iterdir():
            if self.db.execute("SELECT 1 FROM tasks WHERE id = ?", (workspace.name,)).fetchone():
                shutil.rmtree(workspace)

    def fail_pending(self, reason: str):
        self.db.execute(
            """
            UPDATE tasks SET status = 'failed', error = ?, finished_at = ?
            WHERE status IN ('queued', 'running')
            """,
            (reason, now()),
        )

    def close(self):
        with self.changed:
            self.closing = True
            self.changed.notify_all()
        for worker in self.workers:
            worker.join()
        try:
            with self.db:
                self.fail_pending("service_shutdown")
        finally:
            self.db.close()
            self.data_lock.close()

    def get_row(self, task_id: UUID | str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM tasks WHERE id = ?", (str(task_id),)).fetchone()
        if row is None:
            raise UnknownTask
        return row

    def submit(self, request: TaskRequest) -> TaskView:
        if request.source_id not in self.sources:
            raise UnknownSource
        task_id = str(uuid4())
        with self.changed:
            pending = self.db.execute("SELECT COUNT(*) FROM tasks WHERE status = 'queued'").fetchone()[0]
            if self.closing or pending >= self.queue_limit:
                raise QueueFull
            with self.db:
                self.db.execute(
                    """
                    INSERT INTO tasks (id, source_id, task_type, timeout_seconds, status, created_at)
                    VALUES (?, ?, ?, ?, 'queued', ?)
                    """,
                    (task_id, request.source_id, request.task_type, request.timeout_seconds, now()),
                )
            self.changed.notify_all()
            return TaskView(**self.get_row(task_id))

    def get(self, task_id: UUID) -> TaskView:
        with self.changed:
            return TaskView(**self.get_row(task_id))

    def cancel(self, task_id: UUID) -> TaskView:
        with self.changed:
            row = self.get_row(task_id)
            if row["status"] == Status.QUEUED:
                with self.db:
                    self.db.execute(
                        """
                        UPDATE tasks SET status = 'cancelled', error = 'cancelled',
                            cancel_requested = 1, finished_at = ? WHERE id = ?
                        """,
                        (now(), str(task_id)),
                    )
            elif row["status"] == Status.RUNNING and not row["cancel_requested"]:
                with self.db:
                    self.db.execute("UPDATE tasks SET cancel_requested = 1 WHERE id = ?", (str(task_id),))
            self.changed.notify_all()
            return TaskView(**self.get_row(task_id))

    def logs(self, task_id: UUID) -> LogsView:
        self.get(task_id)
        directory = self.records / str(task_id)
        values = {}
        for stream in ("stdout", "stderr"):
            try:
                with (directory / stream).open("rb") as file:
                    values[stream] = file.read(LOG_LIMIT).decode("utf-8", errors="replace")
            except FileNotFoundError:
                values[stream] = ""
            values[f"{stream}_truncated"] = (directory / f"{stream}.truncated").exists()
        return LogsView(**values, max_bytes_per_stream=LOG_LIMIT)

    def artifact_file(self, task: TaskView) -> Path | None:
        name = ARTIFACTS.get(task.task_type)
        if name and task.status in {Status.SUCCEEDED, Status.FAILED} and task.exit_code is not None:
            path = self.records / str(task.id) / name
            if path.is_file():
                return path
        return None

    def artifacts(self, task_id: UUID) -> list[ArtifactView]:
        path = self.artifact_file(self.get(task_id))
        if path is None:
            return []
        return [ArtifactView(
            name=path.name,
            size_bytes=path.stat().st_size,
            download_url=f"/tasks/{task_id}/artifacts/{path.name}",
        )]

    def claim(self) -> TaskView | None:
        with self.changed:
            while not self.closing:
                row = self.db.execute(
                    "SELECT id FROM tasks WHERE status = 'queued' ORDER BY created_at, rowid LIMIT 1"
                ).fetchone()
                if row is not None:
                    task_id = row["id"]
                    with self.db:
                        self.db.execute(
                            "UPDATE tasks SET status = 'running', started_at = ? WHERE id = ?",
                            (now(), task_id),
                        )
                    return TaskView(**self.get_row(task_id))
                self.changed.wait()
        return None

    def work(self):
        while task := self.claim():
            workspace = self.workspaces / str(task.id)
            logs_dir = self.records / str(task.id)
            try:
                status, exit_code, error = self.execute(task, workspace, logs_dir)
            except Exception:
                logger.exception("Task %s encountered a runner error", task.id)
                status, exit_code, error = Status.FAILED, None, "runner_error"
            try:
                shutil.rmtree(workspace)
            except FileNotFoundError:
                pass
            except OSError:
                logger.exception("Could not remove workspace for task %s", task.id)
                status, exit_code, error = Status.FAILED, None, "workspace_cleanup_failed"
            with self.changed, self.db:
                row = self.get_row(task.id)
                if row["cancel_requested"] and error != "workspace_cleanup_failed":
                    status, exit_code, error = Status.CANCELLED, None, "cancelled"
                self.db.execute(
                    "UPDATE tasks SET status = ?, exit_code = ?, error = ?, finished_at = ? WHERE id = ?",
                    (status, exit_code, error, now(), str(task.id)),
                )

    def stop_reason(self, task: TaskView, deadline: float):
        if self.get_row(task.id)["cancel_requested"]:
            return Status.CANCELLED, None, "cancelled"
        if self.closing:
            return Status.FAILED, None, "service_shutdown"
        if monotonic() >= deadline:
            return Status.TIMEOUT, None, "deadline_exceeded"
        return None

    def execute(self, task: TaskView, workspace: Path, logs_dir: Path):
        deadline = monotonic() + task.timeout_seconds
        logs_dir.mkdir()
        shutil.copytree(
            self.sources[task.source_id],
            workspace,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "output", ".tmp"),
        )
        with self.changed:
            if reason := self.stop_reason(task, deadline):
                return reason

        process = TaskProcess(task.task_type, workspace, logs_dir)
        reason = None
        try:
            with self.changed:
                while True:
                    reason = self.stop_reason(task, deadline)
                    if reason or process.exited():
                        break
                    self.changed.wait(timeout=min(0.05, max(0, deadline - monotonic())))
        finally:
            exit_code = process.close()

        if reason:
            return reason
        if process.log_errors:
            raise process.log_errors[0]
        self.save_artifact(task, workspace, logs_dir, exit_code)
        if exit_code == 0:
            return Status.SUCCEEDED, exit_code, None
        return Status.FAILED, exit_code, "nonzero_exit"

    def save_artifact(self, task: TaskView, workspace: Path, logs_dir: Path, exit_code: int):
        name = ARTIFACTS.get(task.task_type)
        if name is None or (task.task_type == TaskType.BUILD and exit_code != 0):
            return
        output = workspace / "output"
        source = output / name
        if source.is_symlink() or not source.is_file() or source.resolve().parent != output:
            return
        if source.stat().st_size > ARTIFACT_LIMIT:
            raise ValueError("Artifact exceeds the configured size limit")
        temporary = logs_dir / f"{name}.part"
        shutil.copyfile(source, temporary)
        temporary.replace(logs_dir / name)
