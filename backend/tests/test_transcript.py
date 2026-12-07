"""transcript 模块离线测试：归一化、哈希、片段跨度、quote 单向包含。"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

import pytest

from app.core.errors import (
    SegmentNotFoundError,
    TranscriptEmptyError,
    TranscriptFormatError,
)
from app.core.transcript import (
    compute_transcript_hash,
    normalize_for_match,
    normalize_transcript,
    segment_span,
    verify_quote,
)


class TestNormalizeTranscript:
    def test_assigns_sequential_ids_when_missing(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        transcript = normalize_transcript(whisper_payload)
        assert [segment.id for segment in transcript.segments] == list(range(6))
        assert transcript.duration_sec == 30.0
        assert transcript.language == "zh"

    def test_keeps_ids_when_all_present(self, whisper_payload: dict[str, Any]) -> None:
        payload = copy.deepcopy(whisper_payload)
        for offset, segment in enumerate(payload["segments"]):
            segment["id"] = 100 + offset

        transcript = normalize_transcript(payload)
        assert [segment.id for segment in transcript.segments] == list(
            range(100, 106)
        )

    def test_regenerates_all_ids_when_partially_missing(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(whisper_payload)
        payload["segments"][0]["id"] = 7

        transcript = normalize_transcript(payload)
        assert [segment.id for segment in transcript.segments] == list(range(6))

    def test_drops_blank_segments(self, whisper_payload: dict[str, Any]) -> None:
        payload = copy.deepcopy(whisper_payload)
        payload["segments"].append({"start": 30.0, "end": 31.0, "text": "   \n"})

        transcript = normalize_transcript(payload)
        assert len(transcript.segments) == 6
        assert transcript.duration_sec == 30.0

    def test_empty_segments_raises(self) -> None:
        with pytest.raises(TranscriptEmptyError):
            normalize_transcript({"video_id": "video_001", "segments": []})

    def test_all_blank_segments_raises(self) -> None:
        with pytest.raises(TranscriptEmptyError):
            normalize_transcript(
                {
                    "video_id": "video_001",
                    "segments": [{"start": 0.0, "end": 1.0, "text": "  "}],
                }
            )

    def test_missing_field_raises(self) -> None:
        with pytest.raises(TranscriptFormatError):
            normalize_transcript(
                {
                    "video_id": "video_001",
                    "segments": [{"start": 0.0, "end": 1.0}],
                }
            )

    def test_end_before_start_raises(self) -> None:
        with pytest.raises(TranscriptFormatError):
            normalize_transcript(
                {
                    "video_id": "video_001",
                    "segments": [{"start": 2.0, "end": 1.0, "text": "倒置"}],
                }
            )

    def test_duration_defaults_to_last_end(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        transcript = normalize_transcript(whisper_payload)
        assert transcript.duration_sec == 30.0

    def test_duration_smaller_than_content_raises(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(whisper_payload)
        payload["duration_sec"] = 10.0

        with pytest.raises(TranscriptFormatError):
            normalize_transcript(payload)

    def test_invalid_video_id_raises(self) -> None:
        with pytest.raises(TranscriptFormatError):
            normalize_transcript(
                {
                    "video_id": "视频 001",
                    "segments": [{"start": 0.0, "end": 1.0, "text": "内容"}],
                }
            )

    def test_accepts_extra_fields(self, whisper_payload: dict[str, Any]) -> None:
        payload = copy.deepcopy(whisper_payload)
        payload["model"] = "large-v3"
        payload["segments"][0]["words"] = [{"word": "今天", "start": 0.0}]

        transcript = normalize_transcript(payload)
        assert not hasattr(transcript, "model")
        assert "words" not in transcript.segments[0].model_dump()

    def test_non_mapping_payload_raises(self) -> None:
        with pytest.raises(TranscriptFormatError):
            normalize_transcript(["not", "a", "mapping"])  # type: ignore[arg-type]


class TestTranscriptHash:
    def test_hash_format(self, sample_transcript) -> None:
        digest = compute_transcript_hash(sample_transcript)
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)

    def test_hash_ignores_extra_whitespace(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        base = compute_transcript_hash(normalize_transcript(whisper_payload))

        payload = copy.deepcopy(whisper_payload)
        payload["segments"][1]["text"] = "  进程是程序的一次执行过程。  "
        changed = compute_transcript_hash(normalize_transcript(payload))

        assert base == changed

    def test_hash_changes_with_text(self, whisper_payload: dict[str, Any]) -> None:
        base = compute_transcript_hash(normalize_transcript(whisper_payload))

        payload = copy.deepcopy(whisper_payload)
        payload["segments"][1]["text"] = "进程是程序的一次运行过程。"
        changed = compute_transcript_hash(normalize_transcript(payload))

        assert base != changed

    def test_hash_does_not_depend_on_video_id(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        first = normalize_transcript(whisper_payload)

        payload = copy.deepcopy(whisper_payload)
        payload["video_id"] = "video_002"
        second = normalize_transcript(payload)

        assert compute_transcript_hash(first) == compute_transcript_hash(second)

    def test_hash_is_stable_for_identical_input(self, sample_transcript) -> None:
        assert compute_transcript_hash(sample_transcript) == compute_transcript_hash(
            sample_transcript
        )

    def test_hash_changes_on_minimal_timestamp_difference(
        self, whisper_payload: dict[str, Any]
    ) -> None:
        tiny = math.nextafter(3.2, math.inf)
        payload = copy.deepcopy(whisper_payload)
        payload["segments"][1]["start"] = tiny

        # 旧的 .3f 表示会把这两个不同的 float 格式化成同一个字符串
        assert f"{3.2:.3f}" == f"{tiny:.3f}"

        base = compute_transcript_hash(normalize_transcript(whisper_payload))
        changed = compute_transcript_hash(normalize_transcript(payload))
        assert base != changed


class TestSegmentSpan:
    def test_returns_min_max_and_joined_text(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 2])

        assert span.start_sec == 3.2
        assert span.end_sec == 12.4
        assert span.segment_ids == (1, 2)
        assert span.text == "进程是程序的一次执行过程。它拥有独立的地址空间。"

    def test_out_of_order_ids_are_sorted_by_start(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [2, 1])

        assert span.segment_ids == (1, 2)
        assert span.text.startswith("进程是程序的一次执行过程")

    def test_dedupes_ids(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 1, 2])
        assert span.segment_ids == (1, 2)

    def test_unknown_id_raises(self, sample_transcript) -> None:
        with pytest.raises(SegmentNotFoundError) as excinfo:
            segment_span(sample_transcript, [99])
        assert excinfo.value.segment_id == 99

    def test_empty_ids_raises(self, sample_transcript) -> None:
        with pytest.raises(TranscriptFormatError):
            segment_span(sample_transcript, [])

    def test_negative_id_raises(self, sample_transcript) -> None:
        with pytest.raises(TranscriptFormatError):
            segment_span(sample_transcript, [-1])

    def test_accepts_builtin_non_negative_int(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [0])
        assert span.segment_ids == (0,)

    @pytest.mark.parametrize(
        "bad_id",
        [True, False, 1.9, 3.0, "1", -1, None],
        ids=[
            "bool-true",
            "bool-false",
            "float",
            "integral-float",
            "string",
            "negative",
            "none",
        ],
    )
    def test_rejects_non_builtin_int_ids(self, sample_transcript, bad_id) -> None:
        with pytest.raises(TranscriptFormatError):
            segment_span(sample_transcript, [bad_id])


class TestVerifyQuote:
    def test_exact_quote_matches(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 2])
        assert verify_quote("进程是程序的一次执行过程", span.text)

    def test_punctuation_and_whitespace_tolerated(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 2])
        assert verify_quote("进程，是程序的 一次执行过程。", span.text)

    def test_quote_across_two_segments_matches(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 2])
        assert verify_quote("进程是程序的一次执行过程它拥有独立的地址空间", span.text)

    def test_english_case_insensitive(self) -> None:
        assert verify_quote("Process", "a process is an execution instance")
        assert verify_quote("Ｐｒｏｃｅｓｓ", "a process is an execution instance")

    def test_quote_containing_span_is_rejected(self, sample_transcript) -> None:
        """单向包含：quote 比原文长、只是包含原文时也必须拒绝。"""
        span = segment_span(sample_transcript, [1])
        assert not verify_quote("前言" + span.text + "后记", span.text)

    def test_mismatched_quote_is_rejected(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 2])
        assert not verify_quote("线程是进程内的执行单元", span.text)

    def test_empty_quote_is_rejected(self, sample_transcript) -> None:
        span = segment_span(sample_transcript, [1, 2])
        assert not verify_quote("   ", span.text)
        assert not verify_quote("。", span.text)

    def test_normalize_for_match_removes_punctuation(self) -> None:
        assert normalize_for_match("A，B。C") == "abc"
