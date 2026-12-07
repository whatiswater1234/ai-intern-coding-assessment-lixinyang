from io import BytesIO
from pathlib import Path
import sqlite3
from textwrap import dedent
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from task_runner.api import create_app
from task_runner.process import LOG_LIMIT


TERMINAL = {"succeeded", "failed", "timeout", "cancelled"}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "state")) as client:
        yield client


def wait_for(check):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        result = check()
        if result:
            return result
        sleep(0.025)
    pytest.fail("Condition did not become true")


def submit(client, source="demo", kind="test", timeout=15):
    response = client.post("/tasks", json={
        "source_id": source, "task_type": kind, "timeout_seconds": timeout,
    })
    assert response.status_code == 202, response.text
    task = response.json()
    assert task["status"] == "queued"
    assert task["created_at"]
    return f"/tasks/{task['id']}"


def terminal(client, url):
    def current():
        response = client.get(url)
        assert response.status_code == 200
        task = response.json()
        return task if task["status"] in TERMINAL else None

    result = wait_for(current)
    assert result["finished_at"]
    return result


def make_source(root: Path, code: str):
    tests = root / "tests"
    tests.mkdir(parents=True)
    (tests / "test_fixture.py").write_text(dedent(code), encoding="utf-8")
    return root


@pytest.mark.parametrize(("source", "status", "code", "is_successful"), [
    ("demo", "succeeded", 0, True),
    ("demo-fail", "failed", 1, False),
])
def test_test_report(client, source, status, code, is_successful):
    url = submit(client, source)
    result = terminal(client, url)
    assert (result["status"], result["exit_code"]) == (status, code)
    assert result["started_at"]
    assert result["error"] == (None if code == 0 else "nonzero_exit")
    assert "Running test" in client.get(f"{url}/logs").json()["stdout"]
    assert "Ran 1 test" in client.get(f"{url}/logs").json()["stderr"]
    artifacts = client.get(f"{url}/artifacts").json()
    assert [item["name"] for item in artifacts] == ["test-report.json"]
    report = client.get(artifacts[0]["download_url"])
    assert report.status_code == 200
    assert len(report.content) == artifacts[0]["size_bytes"]
    assert report.json()["successful"] is is_successful
    assert not (client.app.state.runner.workspaces / result["id"]).exists()
    assert client.get(f"{url}/artifacts/tasks.sqlite3").status_code == 404
    assert client.post(f"{url}/cancel").json() == result


def test_lint_and_build(client):
    lint = submit(client, kind="lint")
    build = submit(client, kind="build")
    assert terminal(client, lint)["status"] == "succeeded"
    assert client.get(f"{lint}/artifacts").json() == []
    assert terminal(client, build)["status"] == "succeeded"
    artifact, = client.get(f"{build}/artifacts").json()
    archive = client.get(artifact["download_url"])
    with ZipFile(BytesIO(archive.content)) as package:
        assert package.namelist() == ["src/calculator.py"]
        assert b"def add" in package.read("src/calculator.py")


def test_input_validation_and_missing_ids(client):
    valid = {"task_type": "test", "source_id": "demo"}
    for changes in (
        {"task_type": "shell"},
        {"source_id": "not-preset"},
        {"source_id": "../../src"},
        {"timeout_seconds": 0},
        {"timeout_seconds": 121},
        {"timeout_seconds": True},
        {"timeout_seconds": "5"},
        {"command": "echo hello"},
    ):
        assert client.post("/tasks", json=valid | changes).status_code == 422
    url = f"/tasks/{uuid4()}"
    for suffix in ("", "/logs", "/artifacts", "/artifacts/test-report.json"):
        assert client.get(f"{url}{suffix}").status_code == 404
    assert client.post(f"{url}/cancel").status_code == 404


def test_live_logs_concurrency_and_running_cancel(client):
    first = submit(client, "demo-slow")
    second = submit(client, "demo-slow")
    for url in (first, second):
        def live_logs():
            logs = client.get(f"{url}/logs").json()
            return "Slow test is running" in logs["stdout"] and "Waiting in the slow test" in logs["stderr"]

        wait_for(live_logs)
        assert client.get(url).json()["status"] == "running"
        assert client.get(f"{url}/artifacts").json() == []
    for url in (first, second):
        assert client.post(f"{url}/cancel").json()["cancel_requested"]
        result = terminal(client, url)
        assert result["status"] == "cancelled"
        assert result["exit_code"] is None
        assert result == client.post(f"{url}/cancel").json()
        assert not (client.app.state.runner.workspaces / result["id"]).exists()


def test_queue_limit_and_queued_cancel(tmp_path):
    with TestClient(create_app(tmp_path / "state", workers=1, queue_limit=1)) as client:
        running = submit(client, "demo-slow")
        wait_for(lambda: client.get(running).json()["status"] == "running")
        queued = submit(client, "demo")
        response = client.post("/tasks", json={"task_type": "test", "source_id": "demo"})
        assert response.status_code == 503
        result = client.post(f"{queued}/cancel").json()
        assert result["status"] == "cancelled"
        assert result["started_at"] is None
        assert result == client.post(f"{queued}/cancel").json()
        replacement = submit(client)
        client.post(f"{running}/cancel")
        assert terminal(client, replacement)["status"] == "succeeded"


def test_timeout(tmp_path):
    with TestClient(create_app(tmp_path / "state")) as client:
        url = submit(client, "demo-slow", timeout=1)
        result = terminal(client, url)
        assert result["status"] == "timeout"
        assert result["error"] == "deadline_exceeded"
        assert result["started_at"] and result["exit_code"] is None
        assert client.get(f"{url}/artifacts").json() == []
        assert not (client.app.state.runner.workspaces / result["id"]).exists()


def test_log_caps_do_not_block_the_process(tmp_path):
    source = make_source(tmp_path / "source", """
        import sys
        import unittest

        class NoisyTests(unittest.TestCase):
            def test_output(self):
                print("X" * 300_000)
                print("Y" * 300_000, file=sys.stderr)
    """)
    with TestClient(create_app(tmp_path / "state", {"noisy": source})) as client:
        url = submit(client, "noisy")
        assert terminal(client, url)["status"] == "succeeded"
        logs = client.get(f"{url}/logs").json()
        for stream in ("stdout", "stderr"):
            assert logs[f"{stream}_truncated"] is True
            assert len(logs[stream].encode()) == logs["max_bytes_per_stream"] == LOG_LIMIT


@pytest.mark.parametrize("stop", ["succeeded", "cancelled", "timeout"])
def test_descendant_process_is_terminated(tmp_path, stop):
    marker = tmp_path / "child-ticks"
    program = (
        "from pathlib import Path\nfrom time import sleep\n"
        f"path = Path({str(marker)!r})\n"
        "while True:\n"
        "    with path.open('ab') as file:\n"
        "        file.write(b'x')\n"
        "    sleep(0.025)\n"
    )
    source = make_source(tmp_path / "source", f"""
        from pathlib import Path
        import subprocess
        import sys
        from time import sleep
        import unittest

        class DescendantTests(unittest.TestCase):
            def test_child(self):
                child = subprocess.Popen([sys.executable, "-I", "-S", "-c", {program!r}])
                print(f"child={{child.pid}}")
                while not Path({str(marker)!r}).exists():
                    sleep(0.01)
                if {stop != "succeeded"!r}:
                    sleep(20)
    """)
    with TestClient(create_app(tmp_path / "state", {"descendant": source})) as client:
        url = submit(client, "descendant", timeout=2 if stop == "timeout" else 15)
        wait_for(marker.exists)
        if stop == "cancelled":
            client.post(f"{url}/cancel")
        assert terminal(client, url)["status"] == stop
        size = marker.stat().st_size
        sleep(0.2)
        assert marker.stat().st_size == size


def test_restart_recovers_interrupted_task_and_preserves_finished_task(tmp_path):
    state = tmp_path / "state"
    with TestClient(create_app(state)) as client:
        completed = submit(client)
        task = terminal(client, completed)
        assert task["status"] == "succeeded"
        assert client.get(f"{completed}/artifacts").json()
    interrupted = str(uuid4())
    with sqlite3.connect(state / "tasks.sqlite3") as db:
        db.execute(
            """
            INSERT INTO tasks (id, source_id, task_type, timeout_seconds, status, created_at, started_at)
            VALUES (?, 'demo', 'test', 15, 'running', ?, ?)
            """,
            (interrupted, task["created_at"], task["started_at"]),
        )
    stopped_workspace = state / "workspaces" / interrupted
    stopped_workspace.mkdir()
    (stopped_workspace / "leftover.txt").write_text("leftover", encoding="utf-8")
    with TestClient(create_app(state)) as restarted:
        result = restarted.get(f"/tasks/{interrupted}").json()
        assert result["status"] == "failed"
        assert result["error"] == "service_restarted"
        assert result["finished_at"]
        assert not stopped_workspace.exists()
        assert restarted.get(completed).json() == task
        artifact, = restarted.get(f"{completed}/artifacts").json()
        assert restarted.get(artifact["download_url"]).status_code == 200


def test_second_service_cannot_open_same_data_directory(tmp_path):
    state = tmp_path / "state"
    with TestClient(create_app(state)):
        with pytest.raises(RuntimeError, match="Data directory"):
            with TestClient(create_app(state)):
                pytest.fail("Second service started")
