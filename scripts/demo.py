"""Run the full demonstration over HTTP with disposable state."""

import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.request import Request, urlopen

import uvicorn

from task_runner.api import create_app


TERMINAL = {"succeeded", "failed", "timeout", "cancelled"}


def wait_for(check):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if result := check():
            return result
        sleep(0.05)
    raise RuntimeError("The server or task did not become ready in time")


def demonstrate(base_url):
    def request(path, payload=None, method="GET"):
        body = json.dumps(payload).encode() if payload is not None else None
        call = Request(base_url + path, data=body, method=method, headers={
            "Content-Type": "application/json",
        })
        with urlopen(call, timeout=5) as response:
            return json.load(response)

    def submit(source, timeout=15):
        task = request("/tasks", {
            "source_id": source, "task_type": "test", "timeout_seconds": timeout,
        }, method="POST")
        return f"/tasks/{task['id']}"

    def await_terminal(path, expected):
        def current():
            task = request(path)
            return task if task["status"] in TERMINAL else None

        result = wait_for(current)
        if result["status"] != expected:
            raise RuntimeError(f"Expected {expected}, got {result}")
        print(f"{expected}: exit_code={result['exit_code']}, error={result['error']}")

    for source, expected in (("demo", "succeeded"), ("demo-fail", "failed")):
        path = submit(source)
        await_terminal(path, expected)
        log = request(f"{path}/logs")
        print(f"  stdout: {log['stdout'].strip()}")
        print(f"  stderr: {log['stderr'].strip().splitlines()[-1]}")
        artifact, = request(f"{path}/artifacts")
        report = request(artifact["download_url"])
        print(f"  downloaded {artifact['name']}: {report}")

    path = submit("demo-slow")
    wait_for(lambda: "Slow test is running" in request(f"{path}/logs")["stdout"])
    print("running: read stdout before cancellation")
    request(f"{path}/cancel", method="POST")
    await_terminal(path, "cancelled")
    await_terminal(submit("demo-slow", timeout=1), "timeout")


def main():
    with TemporaryDirectory(prefix="task-runner-demo-") as data_dir, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        host, port = listener.getsockname()
        base_url = f"http://{host}:{port}"
        config = uvicorn.Config(create_app(Path(data_dir)), log_level="warning")
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            wait_for(lambda: server.started)
            print(f"Service ready at {base_url}")
            demonstrate(base_url)
        finally:
            server.should_exit = True
            thread.join()


if __name__ == "__main__":
    main()
