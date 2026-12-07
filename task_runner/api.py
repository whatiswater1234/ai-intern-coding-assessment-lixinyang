from contextlib import asynccontextmanager
import os
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from .models import ArtifactView, LogsView, TaskRequest, TaskView
from .service import QueueFull, TaskService, UnknownSource, UnknownTask


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DEFAULT_SOURCES = {name: EXAMPLES / name for name in ("demo", "demo-fail", "demo-slow")}


def create_app(
    data_dir: Path | None = None,
    sources: dict[str, Path] | None = None,
    workers: int = 2,
    queue_limit: int = 16,
) -> FastAPI:
    if workers < 1 or queue_limit < 1:
        raise ValueError("Worker count and queue capacity must be positive")
    data_dir = Path(os.environ.get("TASK_RUNNER_DATA_DIR", "tmp/task-runner")) if data_dir is None else data_dir
    sources = DEFAULT_SOURCES if sources is None else sources

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runner = TaskService(data_dir, sources, workers, queue_limit)
        try:
            yield
        finally:
            app.state.runner.close()

    app = FastAPI(title="Code Task Runner", lifespan=lifespan)

    @app.exception_handler(UnknownTask)
    async def handle_unknown_task(request: Request, error: UnknownTask):
        return JSONResponse(status_code=404, content={"detail": "Task not found"})

    @app.post("/tasks", status_code=202, response_model=TaskView)
    def create_task(payload: TaskRequest, request: Request):
        try:
            return request.app.state.runner.submit(payload)
        except UnknownSource as error:
            raise HTTPException(422, "Unknown source_id") from error
        except QueueFull as error:
            raise HTTPException(503, "Task queue is full or shutting down") from error

    @app.get("/tasks/{task_id}", response_model=TaskView)
    def get_task(task_id: UUID, request: Request):
        return request.app.state.runner.get(task_id)

    @app.get("/tasks/{task_id}/logs", response_model=LogsView)
    def get_logs(task_id: UUID, request: Request):
        return request.app.state.runner.logs(task_id)

    @app.post("/tasks/{task_id}/cancel", response_model=TaskView)
    def cancel_task(task_id: UUID, request: Request):
        return request.app.state.runner.cancel(task_id)

    @app.get("/tasks/{task_id}/artifacts", response_model=list[ArtifactView])
    def list_artifacts(task_id: UUID, request: Request):
        return request.app.state.runner.artifacts(task_id)

    @app.get("/tasks/{task_id}/artifacts/{name}", response_class=FileResponse)
    def download_artifact(task_id: UUID, name: str, request: Request):
        runner = request.app.state.runner
        path = runner.artifact_file(runner.get(task_id))
        if path is None or name != path.name:
            raise HTTPException(404, "Artifact not found")
        return FileResponse(path, filename=path.name)

    return app


app = create_app()
