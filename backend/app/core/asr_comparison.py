"""Build a non-destructive Whisper vs Paraformer comparison.

The function deliberately keeps both source texts and never chooses a winner.
It aligns by time overlap, not by array index.  Any unmatched segment stays
unmatched and is marked for review.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

REVIEW_STATUSES = {"pending", "confirmed", "rejected", "unresolved"}


def _text(payload: dict[str, Any], key: str) -> str:
    return str(payload.get(key) or "").strip()


def _segments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    value = payload.get("segments")
    if not isinstance(value, list):
        raise ValueError("transcript segments must be a list")
    result: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"segment {index} is not an object")
        try:
            start = float(item["start"])
            end = float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"segment {index} lacks numeric start/end") from exc
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        if end < start:
            raise ValueError(f"segment {index} end < start")
        result.append(
            {
                "id": item.get("id", index),
                "start": start,
                "end": end,
                "text": text,
                "timestamp_source": str(
                    item.get("timestamp_source")
                    or payload.get("timestamp_source")
                    or "whisper_segment"
                ),
                "timestamp_precision": str(
                    item.get("timestamp_precision")
                    or payload.get("timestamp_precision")
                    or "segment"
                ),
            }
        )
    if not result:
        raise ValueError("transcript has no non-empty segments")
    return result


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def _ratio(a: str, b: str) -> float:
    na = re.sub(r"[\s\W_]+", "", a, flags=re.UNICODE)
    nb = re.sub(r"[\s\W_]+", "", b, flags=re.UNICODE)
    if not na or not nb:
        return 0.0
    return round(difflib.SequenceMatcher(None, na, nb).ratio(), 4)


def _segment_record(
    *,
    video_id: str,
    engine: str,
    model_name: Any,
    segment: dict[str, Any],
    side: str,
) -> dict[str, Any]:
    return {
        "transcript_id": f"{video_id}:{side}:{segment['id']}",
        "engine": engine,
        "model_name": model_name,
        "text": segment["text"],
        "start": segment["start"],
        "end": segment["end"],
        "timestamp_source": segment["timestamp_source"],
        "timestamp_precision": segment["timestamp_precision"],
        "review_status": "pending",
    }


def build_comparison(
    whisper: dict[str, Any],
    paraformer: dict[str, Any],
) -> dict[str, Any]:
    """Align Paraformer VAD/sentence segments with overlapping Whisper segments."""
    video_id = whisper.get("video_id")
    if not video_id or paraformer.get("video_id") != video_id:
        raise ValueError("Whisper and Paraformer video_id mismatch")

    whisper_segments = _segments(whisper)
    para_segments = _segments(paraformer)
    rows: list[dict[str, Any]] = []

    # Assign every Whisper segment to exactly one Paraformer segment (maximum
    # time overlap).  A Whisper segment crossing a VAD boundary must not be
    # duplicated in multiple comparison rows.
    assignments: dict[int, list[dict[str, Any]]] = {
        index: [] for index in range(len(para_segments))
    }
    unmatched_whisper: list[dict[str, Any]] = []
    for whisper_segment in whisper_segments:
        best_index: int | None = None
        best_overlap = 0.0
        for index, para_segment in enumerate(para_segments):
            overlap = _overlap(
                float(whisper_segment["start"]),
                float(whisper_segment["end"]),
                float(para_segment["start"]),
                float(para_segment["end"]),
            )
            if overlap > best_overlap:
                best_overlap = overlap
                best_index = index
        if best_index is None:
            unmatched_whisper.append(whisper_segment)
        else:
            assignments[best_index].append(whisper_segment)

    for index, para in enumerate(para_segments):
        overlaps = assignments[index]
        if not overlaps:
            rows.append(
                {
                    "match_type": "paraformer_unmatched",
                    "start": para["start"],
                    "end": para["end"],
                    "whisper": None,
                    "paraformer": _segment_record(
                        video_id=video_id,
                        engine="paraformer_zh",
                        model_name=paraformer.get("model"),
                        segment=para,
                        side="paraformer",
                    ),
                    "text_similarity": 0.0,
                    "needs_review": True,
                    "review_status": "pending",
                    "notes": ["Paraformer 时间段内没有重叠 Whisper 片段"],
                }
            )
            continue

        overlaps.sort(key=lambda item: (item["start"], str(item["id"])))
        parts = [segment["text"] for segment in overlaps]
        whisper_text = " ".join(parts).strip()
        para_text = para["text"]
        rows.append(
            {
                "match_type": "time_overlap",
                "start": min(
                    float(para["start"]),
                    min(float(segment["start"]) for segment in overlaps),
                ),
                "end": max(
                    float(para["end"]),
                    max(float(segment["end"]) for segment in overlaps),
                ),
                "whisper": {
                    "transcript_id": (
                        f"{video_id}:whisper:"
                        + ",".join(str(seg["id"]) for seg in overlaps)
                    ),
                    "engine": "whisper",
                    "model_name": whisper.get("model_name") or "faster-whisper",
                    "text": whisper_text,
                    "start": min(float(s["start"]) for s in overlaps),
                    "end": max(float(s["end"]) for s in overlaps),
                    "timestamp_source": "whisper_segment",
                    "timestamp_precision": "segment",
                    "review_status": "pending",
                },
                "paraformer": _segment_record(
                    video_id=video_id,
                    engine="paraformer_zh",
                    model_name=paraformer.get("model"),
                    segment=para,
                    side="paraformer",
                ),
                "text_similarity": _ratio(whisper_text, para_text),
                "needs_review": False,
                "review_status": "pending",
                "notes": [],
            }
        )

    for segment in unmatched_whisper:
        rows.append(
            {
                "match_type": "whisper_unmatched",
                "start": segment["start"],
                "end": segment["end"],
                "whisper": _segment_record(
                    video_id=video_id,
                    engine="whisper",
                    model_name=whisper.get("model_name") or "faster-whisper",
                    segment=segment,
                    side="whisper",
                ),
                "paraformer": None,
                "text_similarity": 0.0,
                "needs_review": True,
                "review_status": "pending",
                "notes": ["Whisper 时间段内没有重叠 Paraformer 片段"],
            }
        )

    rows.sort(key=lambda row: (float(row["start"]), float(row["end"])))
    return {
        "schema_version": "1.0",
        "video_id": video_id,
        "whisper_engine": "faster-whisper",
        "paraformer_engine": "paraformer_zh",
        "whisper_timestamp_source": "whisper_segment",
        "paraformer_timestamp_source": paraformer.get("timestamp_source")
        or "vad_segment",
        "paraformer_timestamp_precision": paraformer.get("timestamp_precision")
        or "sentence_boundary",
        "rows": rows,
        "summary": {
            "matched": sum(1 for row in rows if row["match_type"] == "time_overlap"),
            "whisper_unmatched": sum(
                1 for row in rows if row["match_type"] == "whisper_unmatched"
            ),
            "paraformer_unmatched": sum(
                1 for row in rows if row["match_type"] == "paraformer_unmatched"
            ),
            "pending": len(rows),
        },
        "disclaimer": (
            "时间重叠只用于对齐，不代表正确性。text_similarity 只是文本相似度，"
            "不是准确率；两个引擎的原文均保留，未自动选择正确结果。"
        ),
    }


def render_markdown(comparison: dict[str, Any]) -> str:
    rows = comparison["rows"]
    lines = [
        f"# Whisper vs Paraformer — {comparison['video_id']}",
        "",
        f"- Whisper 时间戳来源: `{comparison['whisper_timestamp_source']}`",
        f"- Paraformer 时间戳来源: `{comparison['paraformer_timestamp_source']}`",
        f"- Paraformer 时间精度: `{comparison['paraformer_timestamp_precision']}`",
        "",
        "| 匹配 | 时间 | Whisper | Paraformer | 相似度 | 复核 |",
        "|---|---:|---|---|---:|---|",
    ]
    for row in rows:
        w = row.get("whisper") or {}
        p = row.get("paraformer") or {}
        label = {
            "time_overlap": "时间重叠",
            "whisper_unmatched": "Whisper 未匹配",
            "paraformer_unmatched": "Paraformer 未匹配",
        }.get(row.get("match_type"), row.get("match_type", ""))
        lines.append(
            f"| {label} | {float(row['start']):.2f}–{float(row['end']):.2f}s | "
            f"{(w.get('text') or '')[:120]} | {(p.get('text') or '')[:120]} | "
            f"{float(row.get('text_similarity', 0)):.3f} | "
            f"{'是' if row.get('needs_review') else '待定'} |"
        )
    lines += [
        "",
        "## 说明",
        "",
        "- 对齐仅按时间重叠；不是按数组下标。",
        "- `text_similarity` 不是准确率；`review_status` 全部从 `pending` 开始。",
        "- Paraformer 的时间来自 VAD sentence boundary；不是原生词级/字级时间戳。",
        "- 未自动选择或融合任何一方的文本。",
    ]
    return "\n".join(lines) + "\n"
