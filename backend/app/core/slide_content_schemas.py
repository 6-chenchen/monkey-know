"""可追溯的 PPT 内容规划数据结构（不修改 AnalysisDocument）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SlidePageType = Literal[
    "title",
    "objectives",
    "concept",
    "definition",
    "conditions",
    "concept_deepening",
    "example",
    "exercise_question",
    "exercise_solution",
    "exercise_summary",
    "model",
    "example_question",
    "example_solution",
    "example_conclusion",
    "summary",
]


class FormulaEvidence(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=1000)
    segment_ids: list[int] = Field(min_length=1)
    source_slide_ids: list[str] = Field(default_factory=list)
    verified: bool = True
    review_required: bool = False
    missing_reason: str = ""

    @field_validator("segment_ids")
    @classmethod
    def _non_negative(cls, values: list[int]) -> list[int]:
        if any(value < 0 for value in values):
            raise ValueError("segment_ids 不能为负数")
        return list(dict.fromkeys(values))


class ExampleEvidence(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=4000)
    steps: list[str] = Field(default_factory=list)
    answer: str = ""
    segment_ids: list[int] = Field(min_length=1)
    source_slide_ids: list[str] = Field(default_factory=list)
    verified: bool = True
    review_required: bool = False
    missing_reason: str = ""

    @field_validator("segment_ids")
    @classmethod
    def _non_negative(cls, values: list[int]) -> list[int]:
        if any(value < 0 for value in values):
            raise ValueError("segment_ids 不能为负数")
        return list(dict.fromkeys(values))


class ContentOriginMark(BaseModel):
    """逐项来源标记，供第三阶段 PPT 的 speaker notes 使用。"""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=500)
    origin: Literal["A", "B", "C"]
    segment_ids: list[int] = Field(default_factory=list)
    source_slide_ids: list[str] = Field(default_factory=list)
    timestamp: str = ""
    review_required: bool = False


class SlideContentPage(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    slide_id: str = Field(pattern=r"^s[0-9]{3}$")
    page_index: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    page_type: SlidePageType
    key_points: list[str] = Field(default_factory=list)
    body_content: list[str] = Field(default_factory=list)
    formulas: list[FormulaEvidence] = Field(default_factory=list)
    examples: list[ExampleEvidence] = Field(default_factory=list)
    teaching_notes: list[str] = Field(default_factory=list)
    source_slide_ids: list[str] = Field(min_length=1)
    evidence_segment_ids: list[int] = Field(min_length=1)
    source_frame_ids: list[str] = Field(default_factory=list)
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    confidence: float = Field(default=0.8, ge=0, le=1)
    review_required: bool = False
    review_reasons: list[str] = Field(default_factory=list)
    content_origins: list[ContentOriginMark] = Field(default_factory=list)
    layout_type: str = ""

    @field_validator("evidence_segment_ids")
    @classmethod
    def _dedupe_segments(cls, values: list[int]) -> list[int]:
        if any(value < 0 for value in values):
            raise ValueError("evidence_segment_ids 不能为负数")
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def _check_time(self) -> "SlideContentPage":
        if self.end_sec < self.start_sec:
            raise ValueError("end_sec 不能小于 start_sec")
        if self.review_required and not self.review_reasons:
            raise ValueError("review_required=true 时必须填写 review_reasons")
        return self


class SlideContentSource(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    transcript_path: str
    analysis_path: str
    slides_manifest_path: str
    frames_manifest_path: str | None = None
    transcript_hash: str


class SlideContentDocument(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    schema_version: Literal["1.0"] = "1.0"
    video_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    title: str = Field(min_length=1, max_length=200)
    subject: str = Field(default="初中数学", max_length=50)
    grade_level: str = Field(default="九年级", max_length=50)
    source: SlideContentSource
    pages: list[SlideContentPage] = Field(min_length=12, max_length=18)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_pages(self) -> "SlideContentDocument":
        indices = [page.page_index for page in self.pages]
        if indices != list(range(1, len(indices) + 1)):
            raise ValueError("page_index 必须从 1 开始连续递增")
        ids = [page.slide_id for page in self.pages]
        if len(ids) != len(set(ids)):
            raise ValueError("slide_id 不能重复")
        previous_end = 0.0
        for page in self.pages:
            if page.start_sec < previous_end - 0.01:
                raise ValueError(f"页面时间顺序错误: {page.slide_id}")
            previous_end = page.end_sec
        return self
