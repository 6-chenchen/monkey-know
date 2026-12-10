"""Lightweight, read-only transcript term anomaly hints.

The checker never edits a transcript.  It only returns candidates with
review_status="pending"; a term in the table is never a definitive correction.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core.math_asr_terms import CONTEXT_WINDOW_SEGMENTS, ERROR_VARIANTS


@dataclass(frozen=True)
class TranscriptAnomaly:
    video_id: str
    segment_id: int
    start: float
    end: float
    original_text: str
    suspicious_term: str
    suggested_term: str
    reason: str
    review_status: str = "pending"
    context_excerpt: str = ""
    context_confirmed: bool = False
    related_frame_ids: list[str] = field(default_factory=list)
    related_slide_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "segment_id": self.segment_id,
            "start": self.start,
            "end": self.end,
            "original_text": self.original_text,
            "suspicious_term": self.suspicious_term,
            "suggested_term": self.suggested_term,
            "reason": self.reason,
            "review_status": self.review_status,
            "context_excerpt": self.context_excerpt,
            "context_confirmed": self.context_confirmed,
            "related_frame_ids": list(self.related_frame_ids),
            "related_slide_ids": list(self.related_slide_ids),
        }


def _segment_value(segment: Any, key: str, default: Any = None) -> Any:
    if isinstance(segment, Mapping):
        return segment.get(key, default)
    return getattr(segment, key, default)


def _context_text(segments: list[Any], index: int) -> str:
    left = max(0, index - CONTEXT_WINDOW_SEGMENTS)
    right = min(len(segments), index + CONTEXT_WINDOW_SEGMENTS + 1)
    return " ".join(
        str(_segment_value(segment, "text", "") or "")
        for segment in segments[left:right]
    )


def _excerpt(text: str, variant: str) -> str:
    position = text.find(variant)
    if position < 0:
        return text[:120]
    start = max(0, position - 40)
    end = min(len(text), position + len(variant) + 40)
    return text[start:end]


def find_transcript_anomalies(
    transcript: Any,
    *,
    variants: tuple[Any, ...] = ERROR_VARIANTS,
) -> list[TranscriptAnomaly]:
    """Return suspicious term candidates; never mutate ``transcript``.

    A candidate is emitted only when the exact configured variant occurs.  The
    surrounding segment(s) are checked for at least one context term; if absent,
    the candidate is still returned but marked ``context_confirmed=False`` and
    clearly described as insufficient context, never as a definite correction.
    """
    video_id = str(_segment_value(transcript, "video_id", ""))
    segments = list(_segment_value(transcript, "segments", []) or [])
    if not video_id or not segments:
        return []

    anomalies: list[TranscriptAnomaly] = []
    for index, segment in enumerate(segments):
        text = str(_segment_value(segment, "text", "") or "")
        if not text:
            continue
        try:
            segment_id = int(_segment_value(segment, "id"))
            start = float(_segment_value(segment, "start"))
            end = float(_segment_value(segment, "end"))
        except (TypeError, ValueError):
            continue
        context = _context_text(segments, index)
        for variant in variants:
            if variant.suspicious not in text:
                continue
            # Keep the variant itself from satisfying its own context check.
            context_without_variant = context.replace(variant.suspicious, " ")
            confirmed = any(
                term and term in context_without_variant
                for term in variant.context_terms
            )
            reason = variant.reason
            if not confirmed:
                reason = (
                    f"{variant.reason}；当前 segment 及相邻 segment 上下文不足，"
                    "仅提示候选，不判定为确定错误"
                )
            anomalies.append(
                TranscriptAnomaly(
                    video_id=video_id,
                    segment_id=segment_id,
                    start=start,
                    end=end,
                    original_text=text,
                    suspicious_term=variant.suspicious,
                    suggested_term=variant.suggested,
                    reason=reason,
                    review_status="pending",
                    context_excerpt=_excerpt(text, variant.suspicious),
                    context_confirmed=confirmed,
                )
            )
    return anomalies


def anomalies_as_dicts(anomalies: list[TranscriptAnomaly]) -> list[dict[str, Any]]:
    return [item.to_dict() for item in anomalies]
