"""Multi-video catalog, API and deletion isolation tests. All data is temporary."""

from __future__ import annotations

import json
import shutil
import types
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.videos import cleanup_exports
from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.schemas import AnalysisDocument
from app.core.slide_content_service import SlideContentError, SlideContentService
from app.core.storage import AnalysisStorage
from app.core.video_catalog import VideoCatalog, VideoNotFoundError
from app.main import create_app


PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def work_root():
    root = PROJECT / ".test-output" / "multi-video-tests" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _settings(root: Path) -> Settings:
    return Settings(project_root=PROJECT, data_dir=root / "data")


def _app(settings: Settings):
    return create_app(
        settings=settings,
        storage=AnalysisStorage(settings=settings),
        export_service=ExportService(settings=settings),
        analysis_service=object(),
    )


def _upload(client: TestClient, name: str, content: bytes):
    return client.post(
        "/api/v1/videos",
        files={"file": (name, content, "video/mp4")},
    )


def _write_video(settings: Settings, video_id: str, content: bytes = b"video") -> Path:
    path = Path(settings.videos_dir) / f"{video_id}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _write_transcript(settings: Settings, video_id: str) -> Path:
    path = Path(settings.transcripts_dir) / f"{video_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "video_id": video_id,
                "language": "zh",
                "duration_sec": 10.0,
                "segments": [
                    {"id": 0, "start": 0.0, "end": 2.0, "text": video_id}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _write_derived(settings: Settings, video_id: str) -> None:
    _write_transcript(settings, video_id)
    (Path(settings.transcripts_dir) / "audio").mkdir(parents=True, exist_ok=True)
    (Path(settings.transcripts_dir) / "audio" / f"{video_id}.wav").write_bytes(b"wav")
    frame_dir = Path(settings.frames_dir) / video_id
    frame_dir.mkdir(parents=True, exist_ok=True)
    (frame_dir / "manifest.json").write_text(
        json.dumps({"video_id": video_id, "frames": []}), encoding="utf-8"
    )
    analysis = Path(settings.analyses_dir) / f"{video_id}.json"
    analysis.parent.mkdir(parents=True, exist_ok=True)
    analysis.write_text("{}", encoding="utf-8")
    exports = Path(settings.exports_dir)
    exports.mkdir(parents=True, exist_ok=True)
    (exports / f"{video_id}.docx").write_bytes(b"docx")
    (exports / f"{video_id}-lesson.pptx").write_bytes(b"pptx")
    (Path(settings.slides_dir) / video_id).mkdir(parents=True, exist_ok=True)
    (Path(settings.slides_v2_dir) / video_id).mkdir(parents=True, exist_ok=True)


def _write_analysis_with_title(
    settings: Settings, video_id: str, title: str, payload: dict
) -> None:
    document = AnalysisDocument.model_validate(payload)
    document = document.model_copy(
        update={
            "video_id": video_id,
            "content": document.content.model_copy(update={"title": title}),
        }
    )
    AnalysisStorage(settings=settings).save(document)


class TestVideoCatalogAndApi:
    def test_same_name_uploads_get_distinct_ids_and_metadata(self, work_root):
        settings = _settings(work_root)
        with TestClient(_app(settings)) as client:
            first = _upload(client, "same.mp4", b"first")
            second = _upload(client, "same.mp4", b"second")
            listing = client.get("/api/v1/videos")

        assert first.status_code == 201
        assert second.status_code == 201
        a = first.json()["video_id"]
        b = second.json()["video_id"]
        assert a != b
        assert (Path(settings.videos_dir) / f"{a}.mp4").read_bytes() == b"first"
        assert (Path(settings.videos_dir) / f"{b}.mp4").read_bytes() == b"second"
        body = listing.json()
        by_id = {item["video_id"]: item for item in body["items"]}
        assert set(by_id) == {a, b}
        assert all(item["filename"] == "same.mp4" for item in by_id.values())
        assert all(item["status"] == "available" for item in by_id.values())
        assert (Path(settings.videos_dir) / "index.json").is_file()

    def test_list_and_detail_survive_app_restart(self, work_root):
        settings = _settings(work_root)
        with TestClient(_app(settings)) as client:
            a = _upload(client, "a.mp4", b"a").json()["video_id"]
            b = _upload(client, "b.mp4", b"b").json()["video_id"]
        with TestClient(_app(settings)) as client:
            listing = client.get("/api/v1/videos")
            detail_a = client.get(f"/api/v1/videos/{a}")
            detail_b = client.get(f"/api/v1/videos/{b}")
            missing = client.get("/api/v1/videos/v_missing")
        assert listing.status_code == 200
        assert {item["video_id"] for item in listing.json()["items"]} == {a, b}
        assert detail_a.status_code == 200
        assert detail_b.status_code == 200
        assert missing.status_code == 404

    def test_three_videos_are_not_confused_and_derived_flags_are_actual(
        self, work_root
    ):
        settings = _settings(work_root)
        for video_id in ("video_001", "video_002", "video_003"):
            _write_video(settings, video_id, video_id.encode())
        _write_derived(settings, "video_001")
        with TestClient(_app(settings)) as client:
            listing = client.get("/api/v1/videos")
            detail_001 = client.get("/api/v1/videos/video_001")
            detail_002 = client.get("/api/v1/videos/video_002")
        items = {item["video_id"]: item for item in listing.json()["items"]}
        assert set(items) == {"video_001", "video_002", "video_003"}
        assert items["video_001"]["has_transcript"] is True
        assert items["video_001"]["has_frames"] is True
        assert items["video_001"]["has_analysis"] is True
        assert items["video_001"]["has_exports"] is True
        assert items["video_002"]["has_transcript"] is False
        assert items["video_002"]["has_frames"] is False
        assert detail_001.json()["video_id"] == "video_001"
        assert detail_002.json()["video_id"] == "video_002"

    def test_delete_only_target_video_and_keeps_shared_data(self, work_root):
        settings = _settings(work_root)
        for video_id in ("video_001", "video_002"):
            _write_video(settings, video_id)
            _write_derived(settings, video_id)
        shared = Path(settings.models_dir) / "shared.bin"
        shared.parent.mkdir(parents=True, exist_ok=True)
        shared.write_bytes(b"model")
        with TestClient(_app(settings)) as client:
            response = client.delete("/api/v1/videos/video_001")
            listing = client.get("/api/v1/videos")
            missing = client.delete("/api/v1/videos/video_001")
        assert response.status_code == 200
        assert response.json()["status"] == "deleted"
        assert not (Path(settings.videos_dir) / "video_001.mp4").exists()
        assert not (Path(settings.transcripts_dir) / "video_001.json").exists()
        assert not (Path(settings.frames_dir) / "video_001").exists()
        assert not (Path(settings.analyses_dir) / "video_001.json").exists()
        assert not (Path(settings.exports_dir) / "video_001.docx").exists()
        assert not (Path(settings.slides_dir) / "video_001").exists()
        assert not (Path(settings.slides_v2_dir) / "video_001").exists()
        assert (Path(settings.videos_dir) / "video_002.mp4").exists()
        assert (Path(settings.transcripts_dir) / "video_002.json").exists()
        assert (Path(settings.frames_dir) / "video_002").exists()
        assert (Path(settings.analyses_dir) / "video_002.json").exists()
        assert (Path(settings.exports_dir) / "video_002.docx").exists()
        assert shared.read_bytes() == b"model"
        assert {item["video_id"] for item in listing.json()["items"]} == {"video_002"}
        assert missing.status_code == 404

    def test_corrupt_catalog_does_not_break_listing(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        index = Path(settings.videos_dir) / "index.json"
        index.write_text("{not-json", encoding="utf-8")
        with TestClient(_app(settings)) as client:
            response = client.get("/api/v1/videos")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1
        assert body["items"][0]["video_id"] == "video_001"
        assert body["warnings"]


    def test_export_prefix_does_not_delete_other_video(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "a")
        _write_video(settings, "a-b")
        exports = Path(settings.exports_dir)
        exports.mkdir(parents=True, exist_ok=True)
        (exports / "a.docx").write_bytes(b"a-doc")
        (exports / "a-lesson.pptx").write_bytes(b"a-ppt")
        (exports / "a-b.docx").write_bytes(b"ab-doc")
        (exports / "a-b-lesson.pptx").write_bytes(b"ab-ppt")

        result = VideoCatalog(settings=settings).delete_video("a")

        assert result.status == "deleted"
        assert not (exports / "a.docx").exists()
        # No analysis can prove that a-lesson.pptx belongs to a.
        assert (exports / "a-lesson.pptx").exists()
        assert (exports / "a-b.docx").exists()
        assert (exports / "a-b-lesson.pptx").exists()
        assert any("a-lesson.pptx" in item for item in result.preserved)
        assert any("a-b-lesson.pptx" in item for item in result.preserved)

    def test_cleanup_exports_uses_unique_ownership(
        self, work_root, valid_document_payload
    ):
        settings = _settings(work_root)
        _write_video(settings, "a")
        _write_video(settings, "a-b")
        _write_analysis_with_title(settings, "a", "b-lesson", valid_document_payload)
        old_document = AnalysisStorage(settings=settings).load("a")
        exports = Path(settings.exports_dir)
        exports.mkdir(parents=True, exist_ok=True)
        (exports / "a-b-lesson.pptx").write_bytes(b"other")

        reasons = cleanup_exports(
            exports,
            "a",
            document=old_document,
            analyses_dir=Path(settings.analyses_dir),
            videos_dir=Path(settings.videos_dir),
        )

        assert (exports / "a-b-lesson.pptx").exists()
        assert any("a-b-lesson.pptx" in reason for reason in reasons)

    def test_cleanup_exports_deletes_truly_unique_title_export(
        self, work_root, valid_document_payload
    ):
        settings = _settings(work_root)
        _write_video(settings, "a")
        _write_video(settings, "a-b")
        _write_analysis_with_title(settings, "a", "lesson", valid_document_payload)
        old_document = AnalysisStorage(settings=settings).load("a")
        exports = Path(settings.exports_dir)
        exports.mkdir(parents=True, exist_ok=True)
        target = exports / "a-lesson.pptx"
        target.write_bytes(b"owned")

        cleanup_exports(
            exports,
            "a",
            document=old_document,
            analyses_dir=Path(settings.analyses_dir),
            videos_dir=Path(settings.videos_dir),
        )

        assert not target.exists()

    def test_partial_delete_is_persisted_and_retryable(self, work_root, monkeypatch):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        exports = Path(settings.exports_dir)
        export = exports / "video_001-lesson.pptx"
        export.write_bytes(b"export")

        catalog = VideoCatalog(settings=settings)
        original = catalog._ensure_owned

        def fail_export(self, path):
            if "exports" in str(path):
                raise RuntimeError("simulated export lock")
            return original(path)

        monkeypatch.setattr(catalog, "_ensure_owned", types.MethodType(fail_export, catalog))
        first = catalog.delete_video("video_001")
        assert first.status == "partial"
        assert (Path(settings.videos_dir) / "video_001.mp4").exists()
        assert (catalog.deletions_dir / "video_001.json").is_file()

        # A new catalog (simulating service restart) reads the tombstone.
        restarted = VideoCatalog(settings=settings)
        listing = restarted.list_videos()
        item = next(x for x in listing.items if x.video_id == "video_001")
        assert item.status == "deleting"
        second = restarted.delete_video("video_001")
        assert second.status == "deleted"
        assert not (Path(settings.videos_dir) / "video_001.mp4").exists()
        assert not (restarted.deletions_dir / "video_001.json").exists()
        with pytest.raises(VideoNotFoundError):
            restarted.delete_video("video_001")

    def test_partial_delete_after_original_video_failure_is_retryable(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        catalog = VideoCatalog(settings=settings)
        original = catalog._ensure_owned

        def fail_video(self, path):
            if str(path).endswith(".mp4"):
                raise RuntimeError("simulated video lock")
            return original(path)

        catalog._ensure_owned = types.MethodType(fail_video, catalog)
        first = catalog.delete_video("video_001")
        assert first.status == "partial"
        assert (Path(settings.videos_dir) / "video_001.mp4").exists()
        restarted = VideoCatalog(settings=settings)
        second = restarted.delete_video("video_001")
        assert second.status == "deleted"
        assert not (Path(settings.videos_dir) / "video_001.mp4").exists()

    def test_partial_delete_does_not_hide_other_videos(self, work_root):
        settings = _settings(work_root)
        for video_id in ("video_001", "video_002"):
            _write_video(settings, video_id)
            _write_derived(settings, video_id)
        catalog = VideoCatalog(settings=settings)
        original = catalog._ensure_owned

        def fail_export(self, path):
            if "exports" in str(path):
                raise RuntimeError("simulated export lock")
            return original(path)

        catalog._ensure_owned = types.MethodType(fail_export, catalog)
        result = catalog.delete_video("video_001")
        assert result.status == "partial"
        items = {item.video_id: item for item in catalog.list_videos().items}
        assert items["video_001"].status == "deleting"
        assert items["video_002"].status == "available"
        assert (Path(settings.videos_dir) / "video_002.mp4").exists()

    def test_missing_tombstone_recovers_exact_derived_data(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        catalog = VideoCatalog(settings=settings)
        catalog.list_videos()  # create index.json
        (Path(settings.videos_dir) / "video_001.mp4").unlink()

        recovered = VideoCatalog(settings=settings).delete_video("video_001")

        assert recovered.status == "deleted"
        assert not (Path(settings.transcripts_dir) / "video_001.json").exists()
        assert not (Path(settings.frames_dir) / "video_001").exists()
        assert not (catalog.deletions_dir / "video_001.json").exists()

    def test_corrupt_tombstone_recovers_exact_derived_data(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        catalog = VideoCatalog(settings=settings)
        catalog.list_videos()
        (Path(settings.videos_dir) / "video_001.mp4").unlink()
        catalog.deletions_dir.mkdir(parents=True, exist_ok=True)
        (catalog.deletions_dir / "video_001.json").write_text(
            "{broken", encoding="utf-8"
        )

        recovered = VideoCatalog(settings=settings).delete_video("video_001")

        assert recovered.status == "deleted"
        assert not (Path(settings.transcripts_dir) / "video_001.json").exists()

    def test_missing_tombstone_does_not_auto_delete_ambiguous_export(self, work_root):
        settings = _settings(work_root)
        exports = Path(settings.exports_dir)
        exports.mkdir(parents=True, exist_ok=True)
        (exports / "a-b-lesson.pptx").write_bytes(b"ambiguous")
        with pytest.raises(VideoNotFoundError):
            VideoCatalog(settings=settings).delete_video("a")
        assert (exports / "a-b-lesson.pptx").exists()

    def test_retry_cleans_exact_export_created_during_delete(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        catalog = VideoCatalog(settings=settings)
        original = catalog._ensure_owned

        def fail_export(self, path):
            if "exports" in str(path):
                raise RuntimeError("simulated export lock")
            return original(path)

        catalog._ensure_owned = types.MethodType(fail_export, catalog)
        assert catalog.delete_video("video_001").status == "partial"
        new_export = Path(settings.exports_dir) / "video_001-original-slides.pptx"
        new_export.write_bytes(b"created during delete")

        result = VideoCatalog(settings=settings).delete_video("video_001")

        assert result.status == "deleted"
        assert not new_export.exists()

    def test_corrupt_index_is_not_overwritten_by_delete(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        _write_video(settings, "video_002")
        catalog = VideoCatalog(settings=settings)
        catalog.list_videos()
        original = catalog._ensure_owned

        def fail_export(self, path):
            if "exports" in str(path):
                raise RuntimeError("simulated export lock")
            return original(path)

        catalog._ensure_owned = types.MethodType(fail_export, catalog)
        assert catalog.delete_video("video_001").status == "partial"
        index_path = Path(settings.videos_dir) / "index.json"
        valid_index = index_path.read_bytes()
        index_path.write_text("{broken", encoding="utf-8")

        result = VideoCatalog(settings=settings).delete_video("video_001")

        assert result.status == "partial"
        assert index_path.read_text(encoding="utf-8") == "{broken"
        assert (catalog.deletions_dir / "video_001.json").is_file()
        index_path.write_bytes(valid_index)
        repaired = VideoCatalog(settings=settings).delete_video("video_001")
        assert repaired.status == "deleted"

    def test_deleting_video_rejects_new_analysis(self, work_root):
        settings = _settings(work_root)
        _write_video(settings, "video_001")
        _write_derived(settings, "video_001")
        catalog = VideoCatalog(settings=settings)
        original = catalog._ensure_owned

        def fail_export(self, path):
            if "exports" in str(path):
                raise RuntimeError("simulated export lock")
            return original(path)

        catalog._ensure_owned = types.MethodType(fail_export, catalog)
        assert catalog.delete_video("video_001").status == "partial"

        with TestClient(_app(settings)) as client:
            response = client.post("/api/v1/videos/video_001/analyze", json={})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "VIDEO_DELETING"


class TestContentServiceIsolation:
    def test_video_002_never_falls_back_to_video_001(self, work_root):
        settings = _settings(work_root)
        transcripts = Path(settings.transcripts_dir)
        transcripts.mkdir(parents=True, exist_ok=True)
        (transcripts / "video_001_manual_transcript.json").write_text(
            json.dumps(
                {
                    "video_id": "video_001",
                    "language": "zh",
                    "duration": 10.0,
                    "segments": [
                        {"id": 0, "start": 0.0, "end": 2.0, "text": "video one only"}
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        service = SlideContentService(settings=settings)
        with pytest.raises(SlideContentError):
            service._load_transcript("video_002", None)
        transcript, path = service._load_transcript("video_001", None)
        assert transcript.video_id == "video_001"
        assert path.endswith("video_001_manual_transcript.json")
