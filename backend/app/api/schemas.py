"""FastAPI 层专用 Pydantic 请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class UploadVideoResponse(BaseModel):
    video_id: str
    filename: str
    size_bytes: int
    status: Literal["uploaded"] = "uploaded"


class AnalyzeRequest(BaseModel):
    overwrite: bool = False


class AnalyzeAcceptedResponse(BaseModel):
    video_id: str
    status: Literal["pending"] = "pending"


class TaskStatusResponse(BaseModel):
    video_id: str
    status: Literal["pending", "processing", "completed", "failed"]
    error: ErrorDetail | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AnalysisResultResponse(BaseModel):
    video_id: str
    status: Literal["completed", "failed"]
    document: dict[str, Any]
    is_last_successful_result: bool = False
    error: ErrorDetail | None = None


class KnowledgePointSearchItem(BaseModel):
    id: str
    name: str
    definition: str
    explanation: str
    start_sec: float
    end_sec: float
    tags: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)


class KnowledgePointSearchResponse(BaseModel):
    video_id: str
    query: str
    total: int
    items: list[KnowledgePointSearchItem]
