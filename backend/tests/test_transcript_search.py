"""Read-only transcript search tests, including confirmed term corrections."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.analysis_import import (
    AnalysisImportConflictError,
    AnalysisImportError,
    import_analysis_document,
)
from app.core.config import Settings
from app.core.schemas import AnalysisDocument
from app.core.storage import AnalysisStorage
from app.core.transcript import compute_transcript_hash, normalize_transcript
from app.core.transcript_storage import TranscriptStorage
from app.main import create_app


@pytest.fixture
def work_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "transcript-search"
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


def _seed(root: Path, *, with_transcript=True):
    settings = _settings(root)
    video = root / "videos" / "v_test.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"fake-video")
    transcript = normalize_transcript(
        {
            "video_id": "v_test",
            "language": "zh",
            "duration_sec": 30.0,
            "segments": [
                {"id": 0, "start": 1.0, "end": 4.0, "text": "这是普通内容"},
                {"id": 1, "start": 5.0, "end": 8.0, "text": "三角形的外心"},
                {"id": 2, "start": 9.0, "end": 12.0, "text": "三角形的外星"},
                {"id": 3, "start": 13.0, "end": 16.0, "text": "外心与圆心"},
                {"id": 4, "start": 17.0, "end": 20.0, "text": "外心到三顶点距离相等"},
            ],
        }
    )
    if with_transcript:
        TranscriptStorage(settings=settings).save(transcript)
    frames = settings.frames_dir / "v_test"
    frames.mkdir(parents=True, exist_ok=True)
    (frames / "10.jpg").write_bytes(b"fake-jpeg")
    (frames / "manifest.json").write_text(
        json.dumps(
            {
                "video_id": "v_test",
                "frames": [
                    {
                        "frame_id": "f000010000",
                        "timestamp": 10.0,
                        "relative_path": "frames/v_test/10.jpg",
                        "video_id": "v_test",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return settings


def _client(settings: Settings):
    return TestClient(create_app(settings=settings))


def test_transcript_search_exact_with_frame(work_dir):
    settings = _seed(work_dir)
    with _client(settings) as client:
        response = client.get(
            "/api/v1/videos/v_test/transcript-search", params={"q": "外星"}
        )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["found"] is True
    assert body["first_match"]["segment_id"] == 2
    item = body["items"][0]
    assert item["segment_id"] == 2
    assert item["text"] == "三角形的外星"
    assert item["match_strategy"] == "exact"
    assert item["frames"][0]["frame_id"] == "f000010000"
    assert item["frames"][0]["timestamp"] == 10.0
    assert item["slide_ids"] == []


def test_transcript_search_normalized_alias_and_pagination(work_dir):
    settings = _seed(work_dir)
    with _client(settings) as client:
        # 外心 normalizes to the canonical term; segment 2 contains the known
        # ASR variant 外星. With geometry context it is a confirmed correction.
        alias = client.get(
            "/api/v1/videos/v_test/transcript-search", params={"q": "外心"}
        )
        assert alias.status_code == 200
        body = alias.json()
        assert body["total"] == 4
        assert body["found"] is True
        assert body["first_match"]["segment_id"] == 1
        assert [item["segment_id"] for item in body["items"]] == [1, 2, 3, 4]
        variant = next(item for item in body["items"] if item["segment_id"] == 2)
        assert variant["text"] == "三角形的外星"
        assert variant["match_strategy"] == "confirmed_correction"
        assert variant["corrected_text"] == "三角形的外心"
        assert variant["corrections"][0]["original"] == "外星"
        assert variant["corrections"][0]["corrected"] == "外心"
        assert variant["corrections"][0]["status"] == "confirmed"

        page = client.get(
            "/api/v1/videos/v_test/transcript-search",
            params={"q": "外心", "limit": 1, "offset": 1},
        )
        normalized = client.get(
            "/api/v1/videos/v_test/transcript-search",
            params={"q": "外 心", "limit": 50},
        )
    assert normalized.status_code == 200
    normalized_hit = next(
        item for item in normalized.json()["items"] if item["segment_id"] == 1
    )
    assert normalized_hit["match_strategy"] == "normalized"

    assert page.status_code == 200
    page_body = page.json()
    assert page_body["total"] == 4
    assert page_body["limit"] == 1
    assert page_body["offset"] == 1
    assert page_body["items"][0]["segment_id"] == 2
    # first_match is the first match in the full result, not the page slice.
    assert page_body["first_match"]["segment_id"] == 1


def test_transcript_search_pending_alias_and_chinese_term(work_dir):
    settings = _settings(work_dir)
    video = settings.videos_dir / "v_correction.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"fake-video")
    transcript = normalize_transcript(
        {
            "video_id": "v_correction",
            "language": "zh",
            "duration_sec": 80.0,
            "segments": [
                {"id": 0, "start": 37.6, "end": 39.2, "text": "三角形的外星"},
                {"id": 1, "start": 45.0, "end": 47.0, "text": "这是普通内容"},
                {"id": 2, "start": 50.0, "end": 52.0, "text": "我们去看外星电影"},
                {"id": 3, "start": 55.0, "end": 57.0, "text": "换个普通段落"},
                {"id": 4, "start": 60.0, "end": 62.0, "text": "三角形三边的中锤线"},
            ],
        }
    )
    TranscriptStorage(settings=settings).save(transcript)
    before = TranscriptStorage(settings=settings).load("v_correction").model_dump(
        mode="json"
    )

    with _client(settings) as client:
        heart = client.get(
            "/api/v1/videos/v_correction/transcript-search", params={"q": "外心"}
        )
        perpendicular = client.get(
            "/api/v1/videos/v_correction/transcript-search",
            params={"q": "中垂线"},
        )

    assert heart.status_code == 200
    heart_body = heart.json()
    assert heart_body["found"] is True
    rows = {item["segment_id"]: item for item in heart_body["items"]}
    assert rows[0]["match_strategy"] == "confirmed_correction"
    assert rows[0]["corrected_text"] == "三角形的外心"
    assert rows[2]["match_strategy"] == "normalized_alias"
    assert rows[2]["corrected_text"] == "我们去看外星电影"
    assert rows[2]["corrections"][0]["status"] == "pending"

    assert perpendicular.status_code == 200
    perpendicular_body = perpendicular.json()
    assert perpendicular_body["found"] is True
    assert perpendicular_body["first_match"]["segment_id"] == 4
    assert perpendicular_body["first_match"]["match_strategy"] == "confirmed_correction"
    assert perpendicular_body["first_match"]["corrected_text"] == "三角形三边的中垂线"

    after = TranscriptStorage(settings=settings).load("v_correction").model_dump(
        mode="json"
    )
    assert after == before


def test_transcript_search_no_result_and_missing_inputs(work_dir):
    settings = _seed(work_dir)
    with _client(settings) as client:
        empty = client.get(
            "/api/v1/videos/v_test/transcript-search", params={"q": "不存在"}
        )
        missing_video = client.get(
            "/api/v1/videos/v_missing/transcript-search", params={"q": "外心"}
        )
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert empty.json()["found"] is False
    assert empty.json()["items"] == []
    assert missing_video.status_code == 404
    assert missing_video.json()["error"]["code"] == "VIDEO_NOT_FOUND"

    no_transcript = _seed(work_dir / "no_transcript", with_transcript=False)
    with _client(no_transcript) as client:
        response = client.get(
            "/api/v1/videos/v_test/transcript-search", params={"q": "外心"}
        )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TRANSCRIPT_NOT_FOUND"


def test_keyframe_only_attaches_when_within_reasonable_range(work_dir):
    settings = _settings(work_dir)
    video = settings.videos_dir / "v_frames.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"fake-video")
    transcript = normalize_transcript(
        {
            "video_id": "v_frames",
            "language": "zh",
            "duration_sec": 100.0,
            "segments": [
                {"id": 0, "start": 37.6, "end": 39.2, "text": "三角形的外心"},
                {"id": 1, "start": 89.0, "end": 92.0, "text": "外心在内部"},
            ],
        }
    )
    TranscriptStorage(settings=settings).save(transcript)
    frame_dir = settings.frames_dir / "v_frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    for name, timestamp in (("11.467.jpg", 11.467), ("90.jpg", 90.0)):
        (frame_dir / name).write_bytes(b"fake-jpeg")
    (frame_dir / "manifest.json").write_text(
        json.dumps(
            {
                "video_id": "v_frames",
                "frames": [
                    {
                        "frame_id": "f000011467",
                        "timestamp": 11.467,
                        "relative_path": "frames/v_frames/11.467.jpg",
                        "video_id": "v_frames",
                    },
                    {
                        "frame_id": "f000090000",
                        "timestamp": 90.0,
                        "relative_path": "frames/v_frames/90.jpg",
                        "video_id": "v_frames",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    with _client(settings) as client:
        response = client.get(
            "/api/v1/videos/v_frames/transcript-search", params={"q": "外心"}
        )
    assert response.status_code == 200
    body = response.json()
    assert body["first_match"]["segment_id"] == 0
    # Nearest frame is 26 seconds away; it must not be presented as related.
    assert body["first_match"]["frames"] == []
    second = next(item for item in body["items"] if item["segment_id"] == 1)
    assert [frame["frame_id"] for frame in second["frames"]] == ["f000090000"]


def test_import_real_document_is_idempotent_and_conflict_safe(
    work_dir, valid_document_payload, whisper_payload
):
    settings = _settings(work_dir)
    transcript = normalize_transcript(whisper_payload)
    TranscriptStorage(settings=settings).save(transcript)
    document = AnalysisDocument.model_validate(valid_document_payload)
    source_payload = document.model_dump(mode="json")
    source_payload["source"]["transcript_hash"] = compute_transcript_hash(transcript)
    source_payload["source"]["duration_sec"] = transcript.duration_sec
    source_payload["source"]["segment_count"] = len(transcript.segments)
    source_payload["source"]["language"] = transcript.language
    source = work_dir / "source.json"
    source.write_text(json.dumps(source_payload, ensure_ascii=False), encoding="utf-8")

    first = import_analysis_document(
        source, settings=settings, video_id=document.video_id
    )
    assert first.status == "imported"
    assert first.path.is_file()
    assert first.document.generation.model == document.generation.model
    second = import_analysis_document(
        source, settings=settings, video_id=document.video_id
    )
    assert second.status == "already_imported"

    changed = dict(source_payload)
    changed["content"] = dict(changed["content"])
    changed["content"]["summary"] = "不同内容"
    changed_source = work_dir / "changed.json"
    changed_source.write_text(
        json.dumps(changed, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(AnalysisImportConflictError):
        import_analysis_document(
            changed_source, settings=settings, video_id=document.video_id
        )
    # Original formal document was not replaced.
    assert AnalysisStorage(settings=settings).load(document.video_id).content.summary != "不同内容"


def test_import_rejects_bad_source(work_dir):
    settings = _settings(work_dir)
    bad = work_dir / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(AnalysisImportError):
        import_analysis_document(bad, settings=settings, video_id="video_002")
