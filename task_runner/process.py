import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Thread

from .models import TaskType

if os.name == "nt":
    import win32api
    import win32con
    import win32job


LOG_LIMIT = 64 * 1024
SCRIPT = Path(__file__).with_name("commands.py").resolve()


class DataLock:
    """An OS-released lock for a single runner using a data directory."""

    def __init__(self, path: Path):
        self.file = path.open("a+b")
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.file.close()
            raise RuntimeError("Data directory is already in use or cannot be locked") from error

    def close(self):
        self.file.close()


class TaskProcess:
    def __init__(self, task_type: TaskType, workspace: Path, logs_dir: Path):
        self.job = None
        self.assigned = False
        self.process = None
        self.readers = []
        self.log_errors = []
        temporary = workspace / ".tmp"
        temporary.mkdir()
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
        env.update(TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
        try:
            if os.name == "nt":
                self.job = win32job.CreateJobObject(None, "")
                info = win32job.QueryInformationJobObject(
                    self.job, win32job.JobObjectExtendedLimitInformation
                )
                info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                win32job.SetInformationJobObject(
                    self.job, win32job.JobObjectExtendedLimitInformation, info
                )
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", "-u", "-X", "utf8", str(SCRIPT), task_type.value],
                cwd=workspace,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=os.name == "posix",
            )
            if self.job is not None:
                access = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
                handle = win32api.OpenProcess(access, False, self.process.pid)
                try:
                    win32job.AssignProcessToJobObject(self.job, handle)
                    self.assigned = True
                finally:
                    handle.Close()
            for name in ("stdout", "stderr"):
                reader = Thread(
                    target=self.capture,
                    args=(getattr(self.process, name), logs_dir / name),
                    name=f"capture-{name}",
                )
                reader.start()
                self.readers.append(reader)
            self.process.stdin.write(b"1")
        except BaseException:
            self.close()
            raise

    def capture(self, pipe, path: Path):
        try:
            with path.open("wb", buffering=0) as output:
                remaining = LOG_LIMIT
                truncated = False
                while block := pipe.read(8192):
                    if remaining:
                        output.write(block[:remaining])
                    if not truncated and len(block) > remaining:
                        path.with_suffix(".truncated").touch()
                        truncated = True
                    remaining = max(0, remaining - len(block))
        except OSError as error:
            self.log_errors.append(error)
        finally:
            pipe.close()

    def exited(self) -> bool:
        if os.name == "nt":
            return self.process.poll() is not None
        # Retain the leader PID until cleanup so its process group ID cannot be reused.
        return os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None

    def close(self):
        if self.job is not None:
            # Closing the last job handle terminates all assigned processes.
            self.job.Close()
        if self.process is None:
            return None
        if os.name == "nt" and not self.assigned:
            # Also handle failure to assign the gated bootstrap process to the job.
            self.process.kill()
        elif os.name == "posix":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.process.stdin.close()
        exit_code = self.process.wait()
        for reader in self.readers:
            reader.join()
        self.process.stdout.close()
        self.process.stderr.close()
        return exit_code
