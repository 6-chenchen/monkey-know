"""PPT 原课件截图提取的独立 sidecar 数据结构。

不修改 AnalysisDocument 的既有字段语义；SlideDeck 单独落盘在 data/slides。
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.schemas import VIDEO_ID_PATTERN

SlidePageKind = Literal["unknown", "original_ppt", "board"]
SlidePageSource = Literal["video_frame"]


class SlidePage(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    page_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    page_index: int = Field(ge=1)
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    timestamp: float = Field(ge=0)
    image_path: str = Field(min_length=1, max_length=1000)
    kind: SlidePageKind = "unknown"
    source: SlidePageSource = "video_frame"
    confidence: float = Field(default=0.5, ge=0, le=1)
    review_required: bool = True
    image_hash: str | None = Field(default=None, max_length=128)

    @field_validator("image_path")
    @classmethod
    def _relative_image_path(cls, value: str) -> str:
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("image_path 必须是项目内相对路径")
        return value

    @model_validator(mode="after")
    def _check_span(self) -> "SlidePage":
        if self.end_sec < self.start_sec:
            raise ValueError("end_sec 不能小于 start_sec")
        if not (self.start_sec <= self.timestamp <= self.end_sec):
            raise ValueError("timestamp 必须在页面时间范围内")
        return self


class SlideDeck(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    schema_version: Literal["1.0"] = "1.0"
    video_id: str = Field(pattern=VIDEO_ID_PATTERN)
    detection_mode: Literal["local", "local_v2"] = "local"
    pages: list[SlidePage] = Field(min_length=1)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_page_order(self) -> "SlideDeck":
        indices = [page.page_index for page in self.pages]
        if indices != list(range(1, len(indices) + 1)):
            raise ValueError("page_index 必须从 1 开始连续递增")
        return self
