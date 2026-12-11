"""Offline tests for all-video transcript search."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.transcript import normalize_transcript
from app.core.transcript_storage import TranscriptStorage
from app.main import create_app


@pytest.fixture
def work_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "global-transcript-search"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _settings(root: Path) -> Settings:
    data = root / "data"
    return Settings(
        project_root=Path(__file__).resolve().parents[2],
        data_dir=data,
        videos_dir=root / "videos",
        transcripts_dir=data / "transcripts",
        frames_dir=data / "frames",
        slides_dir=data / "slides",
        analyses_dir=data / "analyses",
        exports_dir=data / "exports",
        models_dir=data / "models",
    )


def _add_video(root: Path, video_id: str, filename: str, text: str, duration: float):
    video = root / "videos" / filename
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"fake-video")
    return normalize_transcript(
        {
            "video_id": video_id,
            "language": "zh",
            "duration_sec": duration,
            "segments": [
                {"id": 0, "start": 5.0, "end": 7.0, "text": text},
                {"id": 1, "start": 20.0, "end": 22.0, "text": "另一处外心内容"},
            ],
        }
    )


def test_all_video_search_returns_first_match_per_video_and_skips_missing(work_dir):
    settings = _settings(work_dir)
    a = _add_video(work_dir, "v_a", "v_a.mp4", "三角形的外星", 30)
    b = _add_video(work_dir, "v_b", "v_b.mp4", "外心在外部", 30)
    TranscriptStorage(settings=settings).save(a)
    TranscriptStorage(settings=settings).save(b)
    (work_dir / "videos" / "v_c.mp4").write_bytes(b"fake-video")

    with TestClient(create_app(settings=settings)) as client:
        response = client.get(
            "/api/v1/transcript-search", params={"q": "外心", "limit": 10}
        )
    assert response.status_code == 200
    body = response.json()
    assert body["found"] is True
    assert body["total"] == 2
    assert body["total_matches"] == 4
    assert [item["video_id"] for item in body["items"]] == ["v_a", "v_b"]
    assert body["items"][0]["video_name"] == "v_a.mp4"
    assert body["items"][0]["match_count"] == 2
    assert body["items"][0]["first_match"]["segment_id"] == 0
    assert body["items"][0]["first_match"]["start"] == 5.0
    assert body["items"][0]["first_match"]["text"] == "三角形的外星"
    assert body["items"][0]["first_match"]["corrected_text"] == "三角形的外心"
    assert body["items"][0]["first_match"]["match_strategy"] == "confirmed_correction"
    assert body["items"][0]["first_match"]["corrections"][0]["status"] == "confirmed"
    assert body["items"][0]["first_match"]["frames"] == []
    skipped = next(item for item in body["skipped"] if item["video_id"] == "v_c")
    assert skipped["reason"] == "TRANSCRIPT_NOT_FOUND"


def test_all_video_search_pagination_keeps_each_video_first_match(work_dir):
    settings = _settings(work_dir)
    a = _add_video(work_dir, "v_a", "v_a.mp4", "外心", 30)
    b = _add_video(work_dir, "v_b", "v_b.mp4", "外心", 30)
    TranscriptStorage(settings=settings).save(a)
    TranscriptStorage(settings=settings).save(b)

    with TestClient(create_app(settings=settings)) as client:
        first = client.get(
            "/api/v1/transcript-search", params={"q": "外心", "limit": 1, "offset": 0}
        )
        second = client.get(
            "/api/v1/transcript-search", params={"q": "外心", "limit": 1, "offset": 1}
        )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["total"] == 2
    assert first.json()["items"][0]["video_id"] == "v_a"
    assert first.json()["items"][0]["first_match"]["start"] == 5.0
    assert second.json()["total"] == 2
    assert second.json()["items"][0]["video_id"] == "v_b"
    assert second.json()["items"][0]["first_match"]["start"] == 5.0


def test_all_video_search_no_match_returns_empty(work_dir):
    settings = _settings(work_dir)
    a = _add_video(work_dir, "v_a", "v_a.mp4", "外心", 30)
    TranscriptStorage(settings=settings).save(a)
    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/api/v1/transcript-search", params={"q": "不存在的词"})
    assert response.status_code == 200
    body = response.json()
    assert body["found"] is False
    assert body["total"] == 0
    assert body["items"] == []
