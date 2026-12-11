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


class VideoMetadataResponse(BaseModel):
    video_id: str
    filename: str
    size_bytes: int
    uploaded_at: datetime
    duration_seconds: float | None = None
    format: str = ""
    status: Literal["available", "missing", "deleting"]
    has_transcript: bool
    has_frames: bool
    has_analysis: bool
    has_exports: bool


class VideoListResponse(BaseModel):
    items: list[VideoMetadataResponse]
    total: int
    warnings: list[str] = Field(default_factory=list)


class VideoDeleteResponse(BaseModel):
    video_id: str
    status: Literal["deleted", "partial"]
    deleted: list[str]
    not_deleted: list[str]
    errors: list[str]
    preserved: list[str] = Field(default_factory=list)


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


class FrameSummary(BaseModel):
    frame_id: str
    timestamp: float
    image_url: str


class KnowledgePointSearchItem(BaseModel):
    id: str
    video_id: str | None = None
    knowledge_point_id: str | None = None
    name: str
    definition: str
    explanation: str
    start_sec: float
    end_sec: float
    tags: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    evidence_quote: str = ""
    segment_ids: list[int] = Field(default_factory=list)
    frames: list[FrameSummary] = Field(default_factory=list)
    match_strategy: str = ""


class KnowledgePointSearchResponse(BaseModel):
    video_id: str | None = None
    query: str
    total: int
    items: list[KnowledgePointSearchItem]
    skipped: int = 0


class TranscriptSegmentItem(BaseModel):
    id: int
    start: float
    end: float
    text: str


class TranscriptSegmentsResponse(BaseModel):
    video_id: str
    items: list[TranscriptSegmentItem]


class TranscriptCorrection(BaseModel):
    original: str
    corrected: str
    status: Literal["confirmed", "pending"]
    reason: str


class TranscriptSearchItem(BaseModel):
    segment_id: int
    start: float
    end: float
    text: str
    corrected_text: str
    corrections: list[TranscriptCorrection] = Field(default_factory=list)
    match_strategy: Literal[
        "exact", "normalized", "normalized_alias", "confirmed_correction"
    ]
    matched_terms: list[str] = Field(default_factory=list)
    frames: list[FrameSummary] = Field(default_factory=list)
    slide_ids: list[str] = Field(default_factory=list)


class TranscriptSearchResponse(BaseModel):
    video_id: str
    query: str
    found: bool
    total: int
    limit: int
    offset: int
    first_match: TranscriptSearchItem | None = None
    items: list[TranscriptSearchItem]


class GlobalTranscriptSearchItem(BaseModel):
    video_id: str
    video_name: str
    match_count: int
    correction_status: Literal["confirmed", "pending", "none"]
    first_match: TranscriptSearchItem


class GlobalTranscriptSearchSkipped(BaseModel):
    video_id: str
    video_name: str
    reason: str


class GlobalTranscriptSearchResponse(BaseModel):
    query: str
    found: bool
    total: int
    total_matches: int
    limit: int
    offset: int
    items: list[GlobalTranscriptSearchItem]
    skipped: list[GlobalTranscriptSearchSkipped] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TranscriptAnomalyItem(BaseModel):
    video_id: str
    segment_id: int
    start: float
    end: float
    original_text: str
    suspicious_term: str
    suggested_term: str
    reason: str
    review_status: str
    context_excerpt: str = ""
    context_confirmed: bool = False
    related_frame_ids: list[str] = Field(default_factory=list)
    related_slide_ids: list[str] = Field(default_factory=list)


class TranscriptAnomalyResponse(BaseModel):
    video_id: str
    total: int
    items: list[TranscriptAnomalyItem]


class FrameListResponse(BaseModel):
    video_id: str
    items: list[FrameSummary]


class SlidePageResponse(BaseModel):
    page_id: str
    page_index: int
    start_sec: float
    end_sec: float
    timestamp: float
    image_url: str
    kind: str
    source: str
    confidence: float
    review_required: bool


class SlideDeckResponse(BaseModel):
    video_id: str
    detection_mode: str
    pages: list[SlidePageResponse]
    warnings: list[str] = Field(default_factory=list)
