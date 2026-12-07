from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TaskType(StrEnum):
    LINT = "lint"
    TEST = "test"
    BUILD = "build"


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    task_type: TaskType
    timeout_seconds: int = Field(default=30, ge=1, le=120, strict=True)


class TaskView(TaskRequest):
    id: UUID
    status: Status
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    exit_code: int | None
    error: str | None
    cancel_requested: bool


class LogsView(BaseModel):
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    max_bytes_per_stream: int


class ArtifactView(BaseModel):
    name: str
    size_bytes: int
    download_url: str
