"""教学分析的数据契约（Pydantic v2）。

分层设计：

1. ``Transcript``：输入契约，由队友的视频处理模块产出，经 ``transcript.normalize_transcript`` 归一化。
2. ``AIAnalysisPayload``：**AI 必须返回的结构**。它不含任何绝对时间字段，
   知识点只允许给 ``evidence.segment_ids`` 与 ``evidence.quote``。
3. ``AnalysisContent``：可信结构。``KnowledgePoint.start_sec`` / ``end_sec`` /
   ``quote_verified`` 只能由程序回查原始转录后写入；quote 校验失败的知识点
   不得进入该结构。
4. ``AnalysisDocument``：落盘信封，携带 ``schema_version``、转录指纹与
   ``prompt_version``，供缓存判定与后续迁移。

所有模型均 ``extra="ignore"``：模型输出多余字段不报错，但由解析层在
``model_validate`` 之前统计可疑字段数量（见 analyzer 阶段）。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

__all__ = [
    "AIAnalysisPayload",
    "AnalysisContent",
    "AnalysisDocument",
    "DURATION_TOLERANCE_SEC",
    "ENTITY_ID_PATTERN",
    "Evidence",
    "GenerationInfo",
    "KnowledgePoint",
    "KnowledgePointDraft",
    "LearningObjective",
    "LecturePlan",
    "LectureStage",
    "Misconception",
    "OutlineSectionDraft",
    "PptOutline",
    "PptSlide",
    "QuizItem",
    "QuizOption",
    "SCHEMA_VERSION",
    "SchemaBase",
    "SourceInfo",
    "TokenUsage",
    "Transcript",
    "TranscriptSegment",
    "TRANSCRIPT_HASH_PATTERN",
    "VIDEO_ID_PATTERN",
    "ValidationWarning",
]

SCHEMA_VERSION = "1.0"
VIDEO_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
ENTITY_ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,31}$"
TRANSCRIPT_HASH_PATTERN = r"^sha256:[0-9a-f]{64}$"
#: duration_sec 与最后一段 end 的允许误差（秒）
DURATION_TOLERANCE_SEC = 0.5

EntityId = Annotated[str, Field(pattern=ENTITY_ID_PATTERN)]
QuizType = Literal["single_choice", "multiple_choice", "true_false", "short_answer"]

_TRUE_FALSE_ANSWERS = {
    "正确": "正确",
    "对": "正确",
    "是": "正确",
    "true": "正确",
    "t": "正确",
    "√": "正确",
    "错误": "错误",
    "错": "错误",
    "否": "错误",
    "false": "错误",
    "f": "错误",
    "×": "错误",
}
_ANSWER_SPLIT_RE = re.compile(r"[,，、;；\s]+")


def _ensure_finite(value: float, field_name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{field_name} 必须是有限数值")
    return value


def _dedupe_str(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _split_answer_keys(answer: str, option_keys: list[str]) -> list[str]:
    """把 ``"A,C"`` / ``"AC"`` 拆成选项 key 列表并去重。"""
    parts = [
        part.strip().upper()
        for part in _ANSWER_SPLIT_RE.split(answer)
        if part.strip()
    ]
    if len(parts) == 1 and len(parts[0]) > 1 and all(
        char in option_keys for char in parts[0]
    ):
        parts = list(parts[0])
    return list(dict.fromkeys(parts))


class SchemaBase(BaseModel):
    """所有契约模型的基类：忽略多余字段，自动去除字符串首尾空白。"""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# 输入契约
# ---------------------------------------------------------------------------


class TranscriptSegment(SchemaBase):
    id: StrictInt = Field(ge=0, description="片段序号，从 0 开始；必须是内置 int")
    start: float = Field(ge=0, description="片段开始时间（秒）")
    end: float = Field(ge=0, description="片段结束时间（秒）")
    text: str = Field(min_length=1, description="片段文本")

    @field_validator("start", "end")
    @classmethod
    def _finite_time(cls, value: float) -> float:
        return _ensure_finite(value, "时间")

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text 不能为空白")
        return value

    @model_validator(mode="after")
    def _check_span(self) -> "TranscriptSegment":
        if self.end < self.start:
            raise ValueError(
                f"片段 {self.id} 的 end({self.end}) 小于 start({self.start})"
            )
        return self


class Transcript(SchemaBase):
    video_id: str = Field(
        pattern=VIDEO_ID_PATTERN,
        description="视频唯一标识，同时用作分析结果文件名",
    )
    language: str | None = Field(default=None, max_length=16)
    duration_sec: float | None = Field(default=None, ge=0)
    segments: list[TranscriptSegment] = Field(min_length=1)

    @field_validator("duration_sec")
    @classmethod
    def _finite_duration(cls, value: float | None) -> float | None:
        if value is None:
            return None
        return _ensure_finite(value, "duration_sec")

    @model_validator(mode="after")
    def _check_segments(self) -> "Transcript":
        counts = Counter(segment.id for segment in self.segments)
        duplicated = sorted(item for item, count in counts.items() if count > 1)
        if duplicated:
            raise ValueError(f"转录片段 id 重复: {duplicated}")

        max_end = max(segment.end for segment in self.segments)
        if self.duration_sec is None:
            self.duration_sec = round(max_end, 3)
        elif self.duration_sec + DURATION_TOLERANCE_SEC < max_end:
            raise ValueError(
                f"duration_sec({self.duration_sec}) 小于最后一段结束时间({max_end})"
            )
        return self


# ---------------------------------------------------------------------------
# AI 输出契约（不含任何绝对时间字段）
# ---------------------------------------------------------------------------


class Evidence(SchemaBase):
    quote: str = Field(
        min_length=1,
        max_length=2000,
        description="必须逐字来自所引用片段拼接后的原文，禁止改写",
    )
    segment_ids: list[StrictInt] = Field(
        min_length=1,
        description="引用片段 id 列表（必须是内置 int），程序据此回查原文并计算知识点时间",
    )

    @field_validator("segment_ids")
    @classmethod
    def _valid_ids(cls, value: list[int]) -> list[int]:
        if any(item < 0 for item in value):
            raise ValueError("segment_ids 不能包含负数")
        deduped = list(dict.fromkeys(value))
        if not deduped:
            raise ValueError("segment_ids 不能为空")
        return deduped


class KnowledgePointDraft(SchemaBase):
    id: EntityId
    name: str = Field(min_length=1, max_length=100, description="知识点名称")
    aliases: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=20)
    definition: str = Field(min_length=1, max_length=2000)
    explanation: str = Field(default="", max_length=4000)
    importance: int = Field(default=3, ge=1, le=5)
    difficulty: int = Field(default=3, ge=1, le=5)
    evidence: Evidence

    @field_validator("aliases", "tags")
    @classmethod
    def _clean_terms(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item and item.strip()]
        return _dedupe_str(cleaned)


class KnowledgePoint(KnowledgePointDraft):
    """可信知识点：时间与 quote 校验结果只能由程序写入。"""

    start_sec: float = Field(
        ge=0,
        description="由 evidence.segment_ids 回查原始转录计算，禁止使用模型输出",
    )
    end_sec: float = Field(
        ge=0,
        description="由 evidence.segment_ids 回查原始转录计算，禁止使用模型输出",
    )
    quote_verified: Literal[True] = Field(
        description="quote 与原文一致性校验结果；必须由程序显式传入 True，"
        "未通过校验的知识点不得进入可信结构",
    )

    @field_validator("start_sec", "end_sec")
    @classmethod
    def _finite_time(cls, value: float) -> float:
        return _ensure_finite(value, "知识点时间")

    @model_validator(mode="after")
    def _check_span(self) -> "KnowledgePoint":
        if self.end_sec < self.start_sec:
            raise ValueError(
                f"知识点 {self.id} 的 end_sec({self.end_sec}) 小于 "
                f"start_sec({self.start_sec})"
            )
        return self


class LearningObjective(SchemaBase):
    id: EntityId
    text: str = Field(min_length=1, max_length=500)
    level: str = Field(default="理解", max_length=16)


class OutlineSectionDraft(SchemaBase):
    id: EntityId
    title: str = Field(min_length=1, max_length=100)
    summary: str = Field(default="", max_length=1000)
    knowledge_point_ids: list[EntityId] = Field(min_length=1)

    @field_validator("knowledge_point_ids")
    @classmethod
    def _dedupe_refs(cls, value: list[str]) -> list[str]:
        return _dedupe_str(value)


class QuizOption(SchemaBase):
    key: str = Field(pattern=r"^[A-Za-z0-9]{1,2}$")
    text: str = Field(min_length=1, max_length=500)

    @field_validator("key")
    @classmethod
    def _upper_key(cls, value: str) -> str:
        return value.upper()


class QuizItem(SchemaBase):
    id: EntityId
    knowledge_point_id: EntityId
    type: QuizType
    stem: str = Field(min_length=1, max_length=1000)
    options: list[QuizOption] = Field(default_factory=list, max_length=8)
    answer: str = Field(min_length=1, max_length=500)
    explanation: str = Field(default="", max_length=2000)
    difficulty: int = Field(default=3, ge=1, le=5)

    @field_validator("options")
    @classmethod
    def _unique_option_keys(cls, value: list[QuizOption]) -> list[QuizOption]:
        keys = [option.key for option in value]
        if len(set(keys)) != len(keys):
            raise ValueError("选项 key 重复")
        return value

    @model_validator(mode="after")
    def _check_answer(self) -> "QuizItem":
        keys = [option.key for option in self.options]
        if self.type in ("single_choice", "multiple_choice") and len(keys) < 2:
            raise ValueError("选择题至少需要两个选项")

        if self.type == "single_choice":
            answer = self.answer.strip().upper()
            if answer not in keys:
                raise ValueError(f"单选答案 {answer} 不在选项 {keys} 中")
            self.answer = answer
        elif self.type == "multiple_choice":
            answers = _split_answer_keys(self.answer, keys)
            if len(answers) < 2:
                raise ValueError("多选题至少需要两个答案")
            unknown = [item for item in answers if item not in keys]
            if unknown:
                raise ValueError(f"多选答案 {unknown} 不在选项 {keys} 中")
            self.answer = ",".join(sorted(answers))
        elif self.type == "true_false":
            normalized = _TRUE_FALSE_ANSWERS.get(self.answer.strip().lower())
            if normalized is None:
                raise ValueError(f"判断题答案无法识别: {self.answer}")
            self.answer = normalized
        else:
            if not self.answer.strip():
                raise ValueError("简答题答案不能为空")
        return self


class LectureStage(SchemaBase):
    id: EntityId
    name: str = Field(min_length=1, max_length=50)
    duration_min: int = Field(ge=1, le=180)
    teacher_actions: list[str] = Field(default_factory=list, max_length=20)
    student_actions: list[str] = Field(default_factory=list, max_length=20)
    key_questions: list[str] = Field(default_factory=list, max_length=20)
    knowledge_point_ids: list[EntityId] = Field(default_factory=list)
    focus: str = Field(
        default="",
        max_length=2000,
        description="本阶段讲解重点；旧数据分析默认为空",
    )
    transition: str = Field(
        default="",
        max_length=2000,
        description="与下一阶段的教学衔接；旧数据分析默认为空",
    )

    @field_validator("knowledge_point_ids")
    @classmethod
    def _dedupe_refs(cls, value: list[str]) -> list[str]:
        return _dedupe_str(value)


class LecturePlan(SchemaBase):
    total_minutes: int = Field(ge=1, le=600)
    stages: list[LectureStage] = Field(min_length=1)


class PptSlide(SchemaBase):
    no: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=100)
    bullets: list[str] = Field(default_factory=list, max_length=12)
    speaker_notes: str = Field(default="", max_length=4000)
    knowledge_point_ids: list[EntityId] = Field(default_factory=list)
    visual_hint: str = Field(default="", max_length=200)

    @field_validator("bullets")
    @classmethod
    def _clean_bullets(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item and item.strip()]

    @field_validator("knowledge_point_ids")
    @classmethod
    def _dedupe_refs(cls, value: list[str]) -> list[str]:
        return _dedupe_str(value)


class PptOutline(SchemaBase):
    deck_title: str = Field(min_length=1, max_length=100)
    slides: list[PptSlide] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_slide_numbers(self) -> "PptOutline":
        numbers = [slide.no for slide in self.slides]
        if numbers != list(range(1, len(numbers) + 1)):
            raise ValueError("幻灯片 no 必须从 1 开始连续递增")
        return self


class Misconception(SchemaBase):
    knowledge_point_id: EntityId
    misconception: str = Field(min_length=1, max_length=500)
    correction: str = Field(min_length=1, max_length=500)


class AIAnalysisPayload(SchemaBase):
    """AI 必须返回的完整结构；任何时间字段都不在此契约中。"""

    title: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=50)
    grade_level: str = Field(default="", max_length=50)
    summary: str = Field(min_length=1, max_length=3000)
    learning_objectives: list[LearningObjective] = Field(min_length=1)
    outline: list[OutlineSectionDraft] = Field(min_length=1)
    knowledge_points: list[KnowledgePointDraft] = Field(min_length=1)
    quiz: list[QuizItem] = Field(default_factory=list)
    lecture_plan: LecturePlan
    ppt: PptOutline
    misconceptions: list[Misconception] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_graph(self) -> "AIAnalysisPayload":
        all_ids = [
            *(objective.id for objective in self.learning_objectives),
            *(section.id for section in self.outline),
            *(point.id for point in self.knowledge_points),
            *(item.id for item in self.quiz),
            *(stage.id for stage in self.lecture_plan.stages),
        ]
        duplicated = sorted(
            item for item, count in Counter(all_ids).items() if count > 1
        )
        if duplicated:
            raise ValueError(f"实体 id 重复: {duplicated}")

        known_ids = {point.id for point in self.knowledge_points}
        references: set[str] = set()
        for section in self.outline:
            references.update(section.knowledge_point_ids)
        for item in self.quiz:
            references.add(item.knowledge_point_id)
        for stage in self.lecture_plan.stages:
            references.update(stage.knowledge_point_ids)
        for slide in self.ppt.slides:
            references.update(slide.knowledge_point_ids)
        for misconception in self.misconceptions:
            references.add(misconception.knowledge_point_id)

        unknown = sorted(references - known_ids)
        if unknown:
            raise ValueError(f"引用了不存在的知识点: {unknown}")
        return self


class AnalysisContent(AIAnalysisPayload):
    """可信分析内容：知识点时间已回填、quote 已校验。

    构造该结构前必须先完成：无效知识点剔除、依赖该知识点的引用级联清理。
    父类的引用完整性校验会在这里再次生效。
    """

    knowledge_points: list[KnowledgePoint] = Field(min_length=1)


# ---------------------------------------------------------------------------
# 落盘信封
# ---------------------------------------------------------------------------


class SourceInfo(SchemaBase):
    duration_sec: float = Field(ge=0)
    language: str | None = Field(default=None, max_length=16)
    segment_count: int = Field(ge=1)
    transcript_hash: str = Field(pattern=TRANSCRIPT_HASH_PATTERN)

    @field_validator("duration_sec")
    @classmethod
    def _finite_duration(cls, value: float) -> float:
        return _ensure_finite(value, "duration_sec")


class TokenUsage(SchemaBase):
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class GenerationInfo(SchemaBase):
    model: str = Field(min_length=1, max_length=100)
    prompt_version: str = Field(min_length=1, max_length=50)
    created_at: AwareDatetime
    latency_ms: int = Field(ge=0)
    finish_reason: str | None = Field(default=None, max_length=50)
    thinking_enabled: bool = False
    attempts: int = Field(default=1, ge=1, le=10)
    usage: TokenUsage = Field(default_factory=TokenUsage)


class ValidationWarning(SchemaBase):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")
    message: str = Field(min_length=1, max_length=500)
    ref: str | None = Field(default=None, max_length=100)


class AnalysisDocument(SchemaBase):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    video_id: str = Field(pattern=VIDEO_ID_PATTERN)
    source: SourceInfo
    generation: GenerationInfo
    warnings: list[ValidationWarning] = Field(default_factory=list)
    content: AnalysisContent

    @model_validator(mode="after")
    def _check_content_against_source(self) -> "AnalysisDocument":
        limit = self.source.duration_sec + DURATION_TOLERANCE_SEC
        for point in self.content.knowledge_points:
            if point.end_sec > limit:
                raise ValueError(
                    f"知识点 {point.id} 的 end_sec({point.end_sec}) 超出视频时长"
                    f"({self.source.duration_sec})"
                )
        return self
