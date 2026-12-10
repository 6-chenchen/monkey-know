"""Offline tests for math ASR hints and read-only anomaly checks."""

from __future__ import annotations

import copy
import shutil
import uuid
from pathlib import Path

import pytest

from app.core.math_asr_terms import MATH_TERMS, WHISPER_INITIAL_PROMPT
from app.core.transcript_anomaly import find_transcript_anomalies, anomalies_as_dicts


def test_math_terms_and_prompt_are_readable():
    assert "外心" in MATH_TERMS
    assert "外接圆" in MATH_TERMS
    assert "内接四边形" in MATH_TERMS
    assert "中垂线" in MATH_TERMS
    assert "圆周角" in MATH_TERMS
    assert "一元一次方程" in MATH_TERMS
    assert "三角形" in WHISPER_INITIAL_PROMPT
    assert "外接圆" in WHISPER_INITIAL_PROMPT
    assert len(WHISPER_INITIAL_PROMPT) < 500


def _payload(text: str, *, segment_id: int = 0, start: float = 1.0, end: float = 3.0):
    return {
        "video_id": "video_x",
        "segments": [
            {
                "id": segment_id,
                "start": start,
                "end": end,
                "text": text,
            }
        ],
    }


def test_known_term_anomaly_is_found_with_context_and_coordinates():
    transcript = _payload("我们看一下三角形的外星和垂直平分线")
    before = copy.deepcopy(transcript)
    anomalies = find_transcript_anomalies(transcript)
    assert len(anomalies) == 1
    item = anomalies[0]
    assert item.video_id == "video_x"
    assert item.segment_id == 0
    assert item.start == 1.0
    assert item.end == 3.0
    assert item.original_text == transcript["segments"][0]["text"]
    assert item.suspicious_term == "外星"
    assert item.suggested_term == "外心"
    assert item.review_status == "pending"
    assert item.context_confirmed is True
    assert transcript == before


def test_known_variants_are_detected():
    text = (
        "外接源、内队四边形、中锤线、原周角、原心、三角行、三脚形，"
        "都与三角形外接圆和圆心有关"
    )
    anomalies = find_transcript_anomalies(_payload(text))
    found = {(item.suspicious_term, item.suggested_term) for item in anomalies}
    assert ("外接源", "外接圆") in found
    assert ("内队四边形", "内接四边形") in found
    assert ("中锤线", "中垂线") in found
    assert ("原周角", "圆周角") in found
    assert ("原心", "圆心") in found
    assert ("三角行", "三角形") in found
    assert ("三脚形", "三角形") in found


def test_context_insufficient_does_not_become_certain_correction():
    anomalies = find_transcript_anomalies(_payload("我在看外星电影"))
    assert len(anomalies) == 1
    item = anomalies[0]
    assert item.suspicious_term == "外星"
    assert item.suggested_term == "外心"
    assert item.context_confirmed is False
    assert "上下文不足" in item.reason
    assert item.review_status == "pending"


def test_no_anomalies_returns_empty_and_no_mutation():
    transcript = _payload("这是一节普通的数学课")
    before = copy.deepcopy(transcript)
    assert find_transcript_anomalies(transcript) == []
    assert transcript == before


def test_anomaly_dict_contract():
    items = anomalies_as_dicts(find_transcript_anomalies(_payload("三角形外星")))
    assert len(items) == 1
    for key in (
        "video_id",
        "segment_id",
        "start",
        "end",
        "original_text",
        "suspicious_term",
        "suggested_term",
        "reason",
        "review_status",
    ):
        assert key in items[0]
    assert items[0]["review_status"] == "pending"


def test_service_sets_prompt_and_keeps_anomalies_non_fatal(monkeypatch):
    from types import SimpleNamespace

    from app.core import video_analysis_service as service_module

    class FakeTranscriber:
        def __init__(self, model_root=None):
            self.model_root = model_root
            self.initial_prompt = None

    class FakeSettings:
        models_dir = Path("models")
        transcripts_dir = Path("transcripts")
        frames_dir = Path("frames")
        data_dir = Path("data")

    monkeypatch.setattr(service_module, "Transcriber", FakeTranscriber)
    service = service_module.VideoAnalysisService(
        settings=FakeSettings(),
        ai_service=object(),
        storage=object(),
        transcript_storage=object(),
        video_processor=object(),
        frame_extractor=object(),
    )
    assert service._transcriber.initial_prompt == WHISPER_INITIAL_PROMPT

    import app.core.transcript_anomaly as anomaly_module

    def fail(_transcript):
        raise RuntimeError("simulated anomaly failure")

    monkeypatch.setattr(service_module, "find_transcript_anomalies", fail)
    service._refresh_anomalies(SimpleNamespace(video_id="v", segments=[]))
    assert service.last_anomalies == []
