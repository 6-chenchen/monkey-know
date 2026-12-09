"""转录归一化与基于原文的时间/引用计算。

本模块是「时间戳只能由程序算」这条约束的唯一入口：

- ``normalize_transcript`` 兼容 faster-whisper 的 ``start/end/text``，
  没有 ``id`` 时按顺序补 0..n-1，并丢弃空白片段；
- ``compute_transcript_hash`` 生成稳定的内容指纹，供缓存判定；
- ``segment_span`` 通过 ``segment_ids`` 回查原始转录，计算知识点的
  ``start_sec`` / ``end_sec``，模型返回的任何时间字段都不参与计算；
- ``verify_quote`` 采用**单向包含**：归一化后的 quote 必须被引用片段
  拼接文本包含，用于拦截模型编造的原文。
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.core.errors import (
    SegmentNotFoundError,
    TranscriptEmptyError,
    TranscriptFormatError,
)
from app.core.schemas import Transcript

__all__ = [
    "SegmentSpan",
    "compute_transcript_hash",
    "normalize_for_match",
    "normalize_transcript",
    "load_transcript_payload",
    "segment_span",
    "verify_quote",
]

_WHITESPACE_RE = re.compile(r"\s+")
_NON_WORD_RE = re.compile(r"[\W_]+", flags=re.UNICODE)


@dataclass(frozen=True, slots=True)
class SegmentSpan:
    """由一组转录片段计算出的时间跨度与拼接文本。"""

    start_sec: float
    end_sec: float
    text: str
    segment_ids: tuple[int, ...]


def normalize_transcript(payload: Mapping[str, Any]) -> Transcript:
    """把队友侧的转录 JSON 归一化为 :class:`Transcript`。

    - 兼容 faster-whisper 原生 ``start/end/text``；
    - 只要有一个片段缺少 ``id``，就全部按顺序重新编号，避免混合编号冲突；
    - 空白文本片段会被丢弃；丢弃后为空则抛 ``TranscriptEmptyError``。
    """
    if not isinstance(payload, Mapping):
        raise TranscriptFormatError("转录必须是 JSON 对象")

    video_id = payload.get("video_id")
    if not isinstance(video_id, str) or not video_id.strip():
        raise TranscriptFormatError("缺少 video_id")

    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        raise TranscriptFormatError("segments 必须是数组")

    segments: list[dict[str, Any]] = []
    for index, item in enumerate(raw_segments):
        if not isinstance(item, Mapping):
            raise TranscriptFormatError(f"第 {index} 个片段不是对象")
        try:
            start = float(item["start"])
            end = float(item["end"])
            text = item["text"]
        except (KeyError, TypeError, ValueError) as exc:
            raise TranscriptFormatError(
                f"第 {index} 个片段缺少 start/end/text 或类型错误"
            ) from exc

        if not math.isfinite(start) or not math.isfinite(end):
            raise TranscriptFormatError(f"第 {index} 个片段的时间不是有限数值")
        if not isinstance(text, str):
            raise TranscriptFormatError(f"第 {index} 个片段的 text 不是字符串")
        if not text.strip():
            continue

        segments.append(
            {"id": item.get("id"), "start": start, "end": end, "text": text}
        )

    if not segments:
        raise TranscriptEmptyError("转录为空：没有可分析的语音片段")

    if not all(segment["id"] is not None for segment in segments):
        for new_id, segment in enumerate(segments):
            segment["id"] = new_id

    try:
        return Transcript(
            video_id=video_id,
            language=payload.get("language"),
            duration_sec=payload.get("duration_sec"),
            segments=segments,
        )
    except ValidationError as exc:
        raise TranscriptFormatError(_summarize_validation(exc)) from exc


def compute_transcript_hash(transcript: Transcript) -> str:
    """对标准化后的片段内容计算 SHA-256，用于缓存失效判定。

    只纳入 ``id / start / end / 规范化文本``，不纳入 ``video_id`` 与
    ``duration_sec``：同一段内容换一个视频 ID 时，指纹保持一致。

    时间戳使用 ``float.hex()`` 而不是定点格式化，保留 float 的完整
    可往返精度；否则毫秒级以下的差异会被四舍五入抹平，导致过期缓存
    被误判为命中。
    """
    digest = hashlib.sha256()
    for segment in sorted(transcript.segments, key=lambda item: item.id):
        canonical = (
            f"{segment.id}\x1f{segment.start.hex()}\x1f{segment.end.hex()}"
            f"\x1f{_canonical_text(segment.text)}\n"
        )
        digest.update(canonical.encode("utf-8"))
    return f"sha256:{digest.hexdigest()}"


def load_transcript_payload(
    payload: Mapping[str, Any],
    *,
    source_duration_sec: float | None = None,
) -> Transcript:
    """读取手工/历史转录：显式映射 ``duration`` 并安全裁剪超长片段。

    只在调用方明确传入该入口时生效；``normalize_transcript`` 的既有严格
    行为保持不变。原始输入不会被修改。
    """
    data = dict(payload)
    legacy_duration = data.get("duration")
    if data.get("duration_sec") is None and legacy_duration is not None:
        data["duration_sec"] = legacy_duration

    effective_duration = source_duration_sec
    if effective_duration is None:
        value = data.get("duration_sec")
        if value is not None:
            effective_duration = float(value)

    if effective_duration is not None:
        if not math.isfinite(effective_duration) or effective_duration <= 0:
            raise TranscriptFormatError("duration_sec 必须是有限正数")
        raw_segments = data.get("segments")
        if not isinstance(raw_segments, list):
            raise TranscriptFormatError("segments 必须是数组")
        clipped = []
        for item in raw_segments:
            if not isinstance(item, Mapping):
                raise TranscriptFormatError("转录片段必须是对象")
            segment = dict(item)
            try:
                start = float(segment["start"])
                end = float(segment["end"])
            except (KeyError, TypeError, ValueError) as exc:
                raise TranscriptFormatError(
                    "转录片段缺少 start/end 或类型错误"
                ) from exc
            if start > effective_duration:
                # 超出视频时长的片段无法安全回查，直接丢弃。
                continue
            if end > effective_duration:
                segment["end"] = effective_duration
            clipped.append(segment)
        data["segments"] = clipped
        data["duration_sec"] = effective_duration

    return normalize_transcript(data)


def normalize_for_match(text: str) -> str:
    """quote 匹配用的归一化：NFKC、小写、去空白与标点。"""
    normalized = unicodedata.normalize("NFKC", text).lower()
    return _NON_WORD_RE.sub("", normalized)


def segment_span(transcript: Transcript, segment_ids: Sequence[int]) -> SegmentSpan:
    """通过片段 ID 回查原文，返回时间跨度与拼接文本。

    - 只接受内置 ``int`` 且非负：``bool``、``float``、``str`` 及其他类型
      一律抛 :class:`TranscriptFormatError`，不做隐式转换；
    - 重复 ID 会被去重；
    - 引用不存在的片段抛 :class:`SegmentNotFoundError`；
    - 文本按片段的 ``start`` 升序拼接，避免调用方传入乱序 ID 影响 quote 校验。
    """
    if not segment_ids:
        raise TranscriptFormatError("segment_ids 不能为空")

    unique_ids: list[int] = []
    for raw_id in segment_ids:
        if type(raw_id) is not int or raw_id < 0:
            raise TranscriptFormatError(
                "segment_id 必须是非负的内置整数，"
                f"收到 {type(raw_id).__name__}: {raw_id!r}"
            )
        if raw_id not in unique_ids:
            unique_ids.append(raw_id)

    by_id = {segment.id: segment for segment in transcript.segments}
    missing = [segment_id for segment_id in unique_ids if segment_id not in by_id]
    if missing:
        raise SegmentNotFoundError(missing[0])

    chosen = sorted(
        (by_id[segment_id] for segment_id in unique_ids),
        key=lambda item: (item.start, item.id),
    )
    return SegmentSpan(
        start_sec=round(min(item.start for item in chosen), 3),
        end_sec=round(max(item.end for item in chosen), 3),
        text="".join(item.text for item in chosen),
        segment_ids=tuple(item.id for item in chosen),
    )


def verify_quote(quote: str, span_text: str) -> bool:
    """单向包含校验：归一化后的 quote 必须被引用片段文本包含。"""
    normalized_quote = normalize_for_match(quote)
    if not normalized_quote:
        return False
    return normalized_quote in normalize_for_match(span_text)


def _canonical_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def _summarize_validation(exc: ValidationError, limit: int = 3) -> str:
    parts: list[str] = []
    for error in exc.errors()[:limit]:
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        parts.append(f"{location}: {error.get('msg', 'invalid')}")
    return "转录格式错误: " + "; ".join(parts)
