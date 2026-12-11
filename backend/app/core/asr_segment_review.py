"""Whisper-segment-driven short-window review helpers.

This module is pure/offline: it does not read audio, call models, or modify
Whisper transcripts.  It builds review windows from Whisper segment
timestamps, flags suspicious windows with explainable reasons, and merges
window-level Paraformer candidates without assigning one window text to each
Whisper segment.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

DEFAULT_FOCUS_TERMS = (
    "外接圆",
    "外心",
    "圆心",
    "圆周角",
    "圆心角",
    "同弧所对",
    "三角形",
    "四边形",
    "垂直平分线",
    "内错角",
    "对顶角",
    "一元一次方程",
    "积分",
    "胜场",
    "负场",
)
DEFAULT_SUSPICIOUS_TERMS = (
    "外星",
    "三角行",
    "三脚形",
    "三角琴",
    "外接源",
    "外接园",
    "原心",
    "同湖所队",
    "原周角",
    "500年",
    "剩常",
    "副场",
    "否队",
)


@dataclass(frozen=True)
class ReviewConfig:
    target_seconds: float = 10.0
    min_seconds: float = 5.0
    max_seconds: float = 12.0
    overlap_seconds: float = 1.5
    min_text_chars: int = 4
    avg_logprob_threshold: float = -1.0
    no_speech_prob_threshold: float = 0.6
    compression_ratio_threshold: float = 2.4
    focus_terms: tuple[str, ...] = DEFAULT_FOCUS_TERMS
    suspicious_terms: tuple[str, ...] = DEFAULT_SUSPICIOUS_TERMS

    def validate(self) -> None:
        if not (0 < self.min_seconds <= self.target_seconds <= self.max_seconds):
            raise ValueError("require 0 < min_seconds <= target_seconds <= max_seconds")
        if self.overlap_seconds < 0 or self.overlap_seconds >= self.min_seconds:
            raise ValueError("overlap_seconds must be >= 0 and < min_seconds")
        if self.min_text_chars < 1:
            raise ValueError("min_text_chars must be positive")


def _conf(segment: dict[str, Any], key: str) -> float | None:
    value = segment.get(key)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _window_segments(segments: list[dict[str, Any]], start: float, end: float) -> list[dict[str, Any]]:
    result = []
    for segment in segments:
        s = float(segment["start"])
        e = float(segment["end"])
        if e > start and s < end:
            result.append(
                {
                    "id": segment.get("id"),
                    "start": s,
                    "end": e,
                    "text": str(segment.get("text") or "").strip(),
                }
            )
    return result


def _structured_confidence(segments: list[dict[str, Any]], config: ReviewConfig) -> list[str]:
    reasons: list[str] = []
    logprobs = [_conf(s, "avg_logprob") for s in segments]
    nospeech = [_conf(s, "no_speech_prob") for s in segments]
    compression = [_conf(s, "compression_ratio") for s in segments]
    if any(v is not None for v in logprobs):
        values = [v for v in logprobs if v is not None]
        if values and min(values) < config.avg_logprob_threshold:
            reasons.append(f"avg_logprob_below:{min(values):.3f}")
    if any(v is not None for v in nospeech):
        values = [v for v in nospeech if v is not None]
        if values and max(values) > config.no_speech_prob_threshold:
            reasons.append(f"no_speech_prob_above:{max(values):.3f}")
    if any(v is not None for v in compression):
        values = [v for v in compression if v is not None]
        if values and max(values) > config.compression_ratio_threshold:
            reasons.append(f"compression_ratio_above:{max(values):.3f}")
    return reasons


def _text_reasons(text: str, segments: list[dict[str, Any]], config: ReviewConfig) -> list[str]:
    reasons: list[str] = []
    stripped = text.strip()
    if not stripped:
        return ["empty_text"]
    if len(stripped) < config.min_text_chars:
        reasons.append(f"too_short:{len(stripped)}")
    if re.search(r"([\u4e00-\u9fff])\1{2,}", stripped):
        reasons.append("repeated_chars")
    if re.search(r"(.{2,6})\1", stripped):
        reasons.append("repeated_phrase")
    if re.search(r"\d{7,}", stripped):
        reasons.append("long_numeric_expression")
    if "�" in stripped or "??" in stripped:
        reasons.append("replacement_or_unknown_chars")
    for term in config.suspicious_terms:
        if term and term in stripped:
            reasons.append(f"suspicious_term:{term}")
    # Term presence is recorded as context only. Absence is NOT a reason.
    return reasons


def build_windows(whisper: dict[str, Any], config: ReviewConfig | None = None) -> list[dict[str, Any]]:
    config = config or ReviewConfig()
    config.validate()
    video_id = str(whisper.get("video_id") or "")
    if not video_id:
        raise ValueError("Whisper transcript has no video_id")
    raw_segments = whisper.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        raise ValueError("Whisper transcript has no segments")
    segments: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_segments):
        if not isinstance(raw, dict):
            raise ValueError(f"segment {index} is not an object")
        try:
            start = float(raw["start"])
            end = float(raw["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"segment {index} has no numeric start/end") from exc
        if start < 0 or end < start:
            raise ValueError(f"segment {index} has invalid interval")
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        segment = {
            "id": raw.get("id", index),
            "start": start,
            "end": end,
            "text": text,
        }
        for key in ("avg_logprob", "no_speech_prob", "compression_ratio"):
            if key in raw:
                segment[key] = raw[key]
        segments.append(segment)
    if not segments:
        raise ValueError("Whisper transcript has no usable text segments")
    segments.sort(key=lambda item: (item["start"], item["end"]))

    duration = whisper.get("duration_sec")
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        duration = max(segment["end"] for segment in segments)
    if duration <= 0:
        raise ValueError("audio duration must be positive")
    for segment in segments:
        segment["start"] = max(0.0, min(segment["start"], duration))
        segment["end"] = max(segment["start"], min(segment["end"], duration))

    windows: list[dict[str, Any]] = []
    i = 0
    while i < len(segments):
        start = segments[i]["start"]
        j = i
        while j < len(segments):
            end = segments[j]["end"]
            if j > i and end - start > config.max_seconds:
                break
            j += 1
            if j > i and segments[j - 1]["end"] - start >= config.target_seconds:
                break
        # Merge a very short tail into the current window when possible.
        while (
            j < len(segments)
            and segments[j - 1]["end"] - start < config.min_seconds
            and segments[j]["end"] - start <= config.max_seconds
        ):
            j += 1
        end = min(float(segments[j - 1]["end"]), duration)
        start = max(0.0, min(start, end))
        selected = _window_segments(segments, start, end)
        if selected and end > start:
            text = " ".join(segment["text"] for segment in selected).strip()
            windows.append(
                {
                    "window_id": f"w{len(windows) + 1:04d}",
                    "video_id": video_id,
                    "window_start": round(start, 3),
                    "window_end": round(end, 3),
                    "duration_sec": round(end - start, 3),
                    "whisper_segment_ids": [segment["id"] for segment in selected],
                    "whisper_segments": selected,
                    "whisper_text": text,
                    "focus_terms_present": [
                        term for term in config.focus_terms if term in text
                    ],
                }
            )
        if j >= len(segments):
            break
        next_i = j
        for k in range(i + 1, j):
            if segments[k]["start"] >= end - config.overlap_seconds:
                next_i = k
                break
        i = max(i + 1, next_i)

    if not windows:
        raise ValueError("no review windows were generated")
    return windows


def annotate_windows(
    windows: list[dict[str, Any]], config: ReviewConfig | None = None
) -> list[dict[str, Any]]:
    config = config or ReviewConfig()
    config.validate()
    result: list[dict[str, Any]] = []
    for window in windows:
        segments = window.get("whisper_segments") or []
        reasons = _structured_confidence(segments, config) + _text_reasons(
            str(window.get("whisper_text") or ""), segments, config
        )
        # de-duplicate while preserving order
        reasons = list(dict.fromkeys(reasons))
        result.append(
            {
                **window,
                "confidence_fields_available": any(
                    key in segment
                    for segment in segments
                    for key in ("avg_logprob", "no_speech_prob", "compression_ratio")
                ),
                "review_reasons": reasons,
                "suspicious": bool(reasons),
            }
        )
    return result


def select_windows(
    windows: list[dict[str, Any]], mode: str = "suspicious"
) -> list[dict[str, Any]]:
    if mode not in {"all", "suspicious"}:
        raise ValueError("mode must be all or suspicious")
    if mode == "all":
        return list(windows)
    return [window for window in windows if window.get("suspicious")]


def add_manual_windows(
    whisper: dict[str, Any],
    windows: list[dict[str, Any]],
    specs: list[str],
) -> list[dict[str, Any]]:
    """Add caller-supplied start:end windows without pretending they came from Whisper."""
    result = list(windows)
    video_id = str(whisper.get("video_id") or "")
    try:
        duration = float(whisper.get("duration_sec"))
    except (TypeError, ValueError):
        duration = max(float(s["end"]) for s in whisper.get("segments", []))
    raw_segments = [
        s for s in whisper.get("segments", []) if isinstance(s, dict) and str(s.get("text", "")).strip()
    ]
    for index, spec in enumerate(specs, start=1):
        try:
            left, right = spec.split(":", 1)
            start = max(0.0, float(left))
            end = min(duration, float(right))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"invalid manual window: {spec!r}") from exc
        if end <= start:
            raise ValueError(f"manual window must have end > start: {spec}")
        selected = [
            {
                "id": segment.get("id"),
                "start": float(segment["start"]),
                "end": float(segment["end"]),
                "text": str(segment.get("text") or "").strip(),
            }
            for segment in raw_segments
            if float(segment["end"]) > start and float(segment["start"]) < end
        ]
        text = " ".join(segment["text"] for segment in selected).strip()
        result.append(
            {
                "window_id": f"manual_{index:04d}",
                "video_id": video_id,
                "window_start": round(start, 3),
                "window_end": round(end, 3),
                "duration_sec": round(end - start, 3),
                "whisper_segment_ids": [segment["id"] for segment in selected],
                "whisper_segments": selected,
                "whisper_text": text,
                "focus_terms_present": [
                    term for term in DEFAULT_FOCUS_TERMS if term in text
                ],
                "review_reasons": ["manual_window"],
                "suspicious": True,
                "manual_window": True,
            }
        )
    return result


def merge_review(
    video_id: str,
    windows: list[dict[str, Any]],
    candidates: dict[str, Any],
) -> dict[str, Any]:
    candidates_by_id = {
        str(item.get("window_id")): item
        for item in candidates.get("windows", [])
        if isinstance(item, dict)
    }
    rows: list[dict[str, Any]] = []
    for window in windows:
        window_id = str(window["window_id"])
        candidate = candidates_by_id.get(window_id)
        para_text = str((candidate or {}).get("text") or "")
        para_segments = list((candidate or {}).get("segments") or [])
        error = (candidate or {}).get("error")
        status = (candidate or {}).get("status") or "error"
        rows.append(
            {
                "window_id": window_id,
                "video_id": video_id,
                "window_start": window["window_start"],
                "window_end": window["window_end"],
                "whisper_segment_ids": list(window["whisper_segment_ids"]),
                "whisper_segments": list(window["whisper_segments"]),
                "whisper_text": window["whisper_text"],
                "paraformer_text": para_text,
                "paraformer_segments": para_segments,
                "paraformer_status": status,
                "paraformer_timestamp_source": (candidate or {}).get(
                    "timestamp_source"
                ),
                "paraformer_timestamp_precision": (candidate or {}).get(
                    "timestamp_precision"
                ),
                "review_status": "pending",
                "review_reasons": list(window.get("review_reasons") or []),
                "window_text_not_assigned_per_whisper_segment": True,
                "error": error,
                "note": (
                    "Paraformer 文本属于整个复核窗口，不逐句分配给每个 "
                    "Whisper segment；逐句对齐尚未进行。"
                ),
            }
        )
    return {
        "schema_version": "1.0",
        "video_id": video_id,
        "mode": candidates.get("mode"),
        "window_count": len(rows),
        "review_status": "pending",
        "rows": rows,
        "disclaimer": (
            "窗口级 Paraformer 文本不是逐句对齐结果；review_status=pending，"
            "未自动选择或覆盖 Whisper。"
        ),
    }


def render_review_markdown(review: dict[str, Any]) -> str:
    lines = [
        f"# Whisper timestamp-driven Paraformer review — {review['video_id']}",
        "",
        f"- mode: `{review.get('mode')}`",
        f"- windows: `{review.get('window_count')}`",
        "- review_status: `pending`",
        "",
        "| 窗口 | 原始时间 | Whisper segment IDs | Whisper | Paraformer | 来源 | 原因 |",
        "|---|---:|---|---|---|---|---|",
    ]
    for row in review["rows"]:
        lines.append(
            f"| {row['window_id']} | {row['window_start']:.2f}–{row['window_end']:.2f}s | "
            f"{','.join(str(x) for x in row['whisper_segment_ids'])} | "
            f"{row['whisper_text'][:120]} | {row['paraformer_text'][:120]} | "
            f"{row.get('paraformer_timestamp_source') or '-'} / "
            f"{row.get('paraformer_timestamp_precision') or '-'} | "
            f"{'; '.join(row.get('review_reasons') or []) or '-'} |"
        )
    lines += [
        "",
        "## 说明",
        "",
        "- Paraformer 文本属于整个窗口，未分配给每个 Whisper segment。",
        "- 所有窗口初始为 pending；未自动选择或融合。",
        "- Paraformer 时间仍为 VAD 句级边界或外部窗口，不是字级时间戳。",
    ]
    return "\n".join(lines) + "\n"
