"""Offline tests for Whisper-timestamp review windows and suspicious filtering."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest

from app.core.asr_segment_review import (
    ReviewConfig,
    add_manual_windows,
    annotate_windows,
    build_windows,
    merge_review,
    select_windows,
)


@pytest.fixture
def work_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "asr-segment-review"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _whisper(duration=40.0):
    segments = []
    for index in range(10):
        start = index * 3.0
        segments.append(
            {
                "id": index,
                "start": start,
                "end": start + 3.0,
                "text": f"片段{index}",
            }
        )
    return {"video_id": "v", "duration_sec": duration, "segments": segments}


def test_windows_merge_segments_and_keep_bounds():
    windows = build_windows(
        _whisper(), ReviewConfig(target_seconds=10, min_seconds=5, max_seconds=12, overlap_seconds=1.5)
    )
    assert windows
    assert all(5 <= w["duration_sec"] <= 12 for w in windows)
    assert all(w["window_start"] >= 0 for w in windows)
    assert all(w["window_end"] <= 40.0 for w in windows)
    assert all(w["whisper_segment_ids"] for w in windows)
    # starts/ends must be derived from real segment boundaries
    assert all(w["window_start"] in {s["start"] for s in w["whisper_segments"]} for w in windows)
    # overlap is allowed, but not the exact same window
    assert len({(w["window_start"], w["window_end"]) for w in windows}) == len(windows)


def test_windows_clamp_to_audio_duration():
    whisper = _whisper(duration=25.0)
    windows = build_windows(whisper, ReviewConfig(target_seconds=8, min_seconds=4, max_seconds=12, overlap_seconds=1.0))
    assert windows
    assert max(w["window_end"] for w in windows) <= 25.0
    assert all(w["window_end"] > w["window_start"] for w in windows)


def test_suspicious_and_all_modes():
    config = ReviewConfig(suspicious_terms=("外星",), min_text_chars=2)
    windows = [
        {
            "window_id": "w1",
            "video_id": "v",
            "window_start": 0.0,
            "window_end": 5.0,
            "whisper_segment_ids": [0],
            "whisper_segments": [{"id": 0, "start": 0, "end": 5, "text": "外星"}],
            "whisper_text": "外星",
        },
        {
            "window_id": "w2",
            "video_id": "v",
            "window_start": 5.0,
            "window_end": 10.0,
            "whisper_segment_ids": [1],
            "whisper_segments": [{"id": 1, "start": 5, "end": 10, "text": "正常外心"}],
            "whisper_text": "正常外心",
        },
    ]
    annotated = annotate_windows(windows, config)
    assert annotated[0]["suspicious"] is True
    assert any("suspicious_term:外星" in r for r in annotated[0]["review_reasons"])
    assert annotated[1]["suspicious"] is False
    assert select_windows(annotated, "all") == annotated
    assert [w["window_id"] for w in select_windows(annotated, "suspicious")] == ["w1"]


def test_confidence_fields_are_used_only_when_present():
    window = {
        "window_id": "w1",
        "video_id": "v",
        "window_start": 0.0,
        "window_end": 5.0,
        "whisper_segment_ids": [0],
        "whisper_segments": [
            {
                "id": 0,
                "start": 0,
                "end": 5,
                "text": "正常文本",
                "avg_logprob": -2.0,
                "no_speech_prob": 0.9,
                "compression_ratio": 3.0,
            }
        ],
        "whisper_text": "正常文本",
    }
    annotated = annotate_windows([window], ReviewConfig())
    reasons = annotated[0]["review_reasons"]
    assert any(r.startswith("avg_logprob_below") for r in reasons)
    assert any(r.startswith("no_speech_prob_above") for r in reasons)
    assert any(r.startswith("compression_ratio_above") for r in reasons)
    assert annotated[0]["confidence_fields_available"] is True


def test_missing_confidence_fields_do_not_become_false_reason():
    window = {
        "window_id": "w1",
        "video_id": "v",
        "window_start": 0.0,
        "window_end": 5.0,
        "whisper_segment_ids": [0],
        "whisper_segments": [{"id": 0, "start": 0, "end": 5, "text": "正常外接圆"}],
        "whisper_text": "正常外接圆",
    }
    annotated = annotate_windows([window], ReviewConfig())
    assert annotated[0]["confidence_fields_available"] is False
    assert not any("avg_logprob" in r for r in annotated[0]["review_reasons"])


def test_merge_review_keeps_window_text_out_of_each_whisper_segment():
    windows = [
        {
            "window_id": "w1",
            "video_id": "v",
            "window_start": 0.0,
            "window_end": 6.0,
            "whisper_segment_ids": [0, 1],
            "whisper_segments": [
                {"id": 0, "start": 0.0, "end": 2.0, "text": "第一句"},
                {"id": 1, "start": 2.0, "end": 6.0, "text": "第二句"},
            ],
            "whisper_text": "第一句 第二句",
            "review_reasons": ["suspicious_term:外星"],
        }
    ]
    candidates = {
        "mode": "suspicious",
        "windows": [
            {
                "window_id": "w1",
                "status": "ok",
                "text": "整个窗口的P文本",
                "segments": [
                    {
                        "start": 0.0,
                        "end": 6.0,
                        "text": "整个窗口的P文本",
                        "timestamp_source": "vad_segment",
                        "timestamp_precision": "sentence_boundary",
                    }
                ],
                "timestamp_source": "vad_segment",
                "timestamp_precision": "sentence_boundary",
                "error": None,
            }
        ],
    }
    review = merge_review("v", windows, candidates)
    row = review["rows"][0]
    assert row["review_status"] == "pending"
    assert row["whisper_segments"][0]["text"] == "第一句"
    assert row["whisper_segments"][1]["text"] == "第二句"
    assert row["paraformer_text"] == "整个窗口的P文本"
    assert row["window_text_not_assigned_per_whisper_segment"] is True
    assert row["paraformer_timestamp_source"] == "vad_segment"


def test_failure_is_isolated_at_window_level():
    windows = [
        {
            "window_id": "w1",
            "video_id": "v",
            "window_start": 0.0,
            "window_end": 5.0,
            "whisper_segment_ids": [0],
            "whisper_segments": [{"id": 0, "start": 0, "end": 5, "text": "原话"}],
            "whisper_text": "原话",
            "review_reasons": [],
        }
    ]
    candidates = {
        "mode": "all",
        "windows": [
            {
                "window_id": "w1",
                "status": "error",
                "text": "",
                "segments": [],
                "timestamp_source": "unknown",
                "timestamp_precision": "unknown",
                "error": "RuntimeError: simulated",
            }
        ],
    }
    review = merge_review("v", windows, candidates)
    row = review["rows"][0]
    assert row["paraformer_status"] == "error"
    assert row["paraformer_text"] == ""
    assert row["error"] == "RuntimeError: simulated"
    assert row["review_status"] == "pending"


def test_manual_window_is_explicit_and_included_in_suspicious_mode():
    whisper = _whisper()
    generated = annotate_windows(build_windows(whisper, ReviewConfig()), ReviewConfig())
    annotated = add_manual_windows(whisper, generated, ["2:8"])
    manual = annotated[-1]
    assert manual["manual_window"] is True
    assert manual["window_start"] == 2.0
    assert manual["window_end"] == 8.0
    assert manual["review_reasons"] == ["manual_window"]
    assert manual["whisper_segment_ids"] == [0, 1, 2]
    selected = select_windows(annotated, "suspicious")
    assert manual in selected
