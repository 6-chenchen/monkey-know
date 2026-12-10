"""API 层集成测试：全部使用 TestClient、Fake 和临时目录。"""

from __future__ import annotations

import copy
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import videos as videos_module
from app.api.errors import ExportCleanupError
from app.api.schemas import TaskStatusResponse
from app.api.videos import cleanup_exports
from app.core.config import Settings
from app.core.ppt_builder import default_output_name
from app.core.schemas import AnalysisDocument
from app.core.storage import AnalysisStorage
from app.core.video_analysis_service import VideoTranscriptEmptyError
from app.main import create_app
import app.main as main_module


@pytest.fixture
def tmp_path():
    base = Path(__file__).resolve().parents[1] / ".test-output" / "api-tests"
    base.mkdir(parents=True, exist_ok=True)
    path = base / uuid.uuid4().hex
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _document(payload: dict, video_id: str) -> AnalysisDocument:
    data = copy.deepcopy(payload)
    data["video_id"] = video_id
    return AnalysisDocument.model_validate(data)


def _payload_with_title(payload: dict, title: str) -> dict:
    data = copy.deepcopy(payload)
    data["content"]["title"] = title
    return data


class FakeAnalysisService:
    def __init__(
        self,
        storage: AnalysisStorage,
        payload: dict,
        *,
        payloads: list[dict] | None = None,
        block=False,
        error=None,
    ):
        self.storage = storage
        self.payload = payload
        self.payloads = list(payloads) if payloads is not None else None
        self.block = block
        self.error = error
        self.started = __import__("threading").Event()
        self.release = __import__("threading").Event()
        self.calls = []

    def analyze_video(self, video_path, video_id, *, overwrite=False):
        self.calls.append((str(video_path), video_id, overwrite))
        if self.block:
            self.started.set()
            self.release.wait(5)
        if self.error is not None:
            raise self.error
        payload = self.payloads.pop(0) if self.payloads else self.payload
        document = _document(payload, video_id)
        self.storage.save(document, overwrite=overwrite)
        return document


class FakeExportService:
    def __init__(self, exports_dir: Path, *, fail=False, write_title=False):
        self.exports_dir = exports_dir
        self.fail = fail
        self.write_title = write_title
        self.word_calls = 0
        self.ppt_calls = 0

    def _write(self, path: Path, document, default: bytes) -> None:
        path.write_bytes(
            document.content.title.encode("utf-8") if self.write_title else default
        )

    def export_word(self, document, *, overwrite=False):
        self.word_calls += 1
        if self.fail:
            raise RuntimeError("word export failed")
        path = self.exports_dir / f"{document.video_id}.docx"
        if path.exists() and not overwrite:
            raise FileExistsError("exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write(path, document, b"word-bytes")
        return path

    def export_ppt(self, document, *, overwrite=False):
        self.ppt_calls += 1
        if self.fail:
            raise RuntimeError("ppt export failed")
        path = self.exports_dir / default_output_name(document)
        if path.exists() and not overwrite:
            raise FileExistsError("exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write(path, document, b"ppt-bytes")
        return path


def _make_env(
    tmp_path: Path,
    payload: dict,
    *,
    settings: Settings | None = None,
    storage: AnalysisStorage | None = None,
    analysis: FakeAnalysisService | None = None,
    export: FakeExportService | None = None,
):
    settings = settings or Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = storage or AnalysisStorage(settings=settings)
    analysis = analysis or FakeAnalysisService(storage, payload)
    export = export or FakeExportService(Path(settings.exports_dir))
    app = create_app(
        settings=settings,
        analysis_service=analysis,
        storage=storage,
        export_service=export,
    )
    return SimpleNamespace(
        app=app,
        settings=settings,
        storage=storage,
        analysis=analysis,
        export=export,
    )


def _upload(client: TestClient, name="lecture.mp4", content=b"video-bytes"):
    return client.post(
        "/api/v1/videos",
        files={"file": (name, content, "video/mp4")},
    )


def _wait_for_status(client: TestClient, video_id: str, expected: str, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/v1/videos/{video_id}/status")
        if response.status_code == 200 and response.json()["status"] == expected:
            return response.json()
        time.sleep(0.01)
    raise AssertionError(
        f"任务未进入 {expected}: {client.get(f'/api/v1/videos/{video_id}/status').json()}"
    )


def test_upload_success(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        response = _upload(client)

    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "uploaded"
    assert data["video_id"].startswith("v_")
    assert data["filename"] == "lecture.mp4"
    assert data["size_bytes"] == len(b"video-bytes")
    assert (Path(env.settings.videos_dir) / f"{data['video_id']}.mp4").is_file()


def test_upload_empty_and_unsupported(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        empty = _upload(client, content=b"")
        unsupported = _upload(client, name="notes.txt", content=b"abc")

    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "EMPTY_UPLOAD"
    assert unsupported.status_code == 415
    assert unsupported.json()["error"]["code"] == "UNSUPPORTED_VIDEO_TYPE"


def test_upload_too_large_cleans_temp(tmp_path, valid_document_payload, monkeypatch):
    env = _make_env(tmp_path, valid_document_payload)
    monkeypatch.setattr(videos_module, "MAX_UPLOAD_BYTES", 4)
    with TestClient(env.app) as client:
        response = _upload(client, content=b"12345")

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "VIDEO_TOO_LARGE"
    assert list(Path(env.settings.videos_dir).iterdir()) == []


def test_upload_filename_traversal_is_not_used_as_path(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        response = _upload(client, name="../../evil.mp4", content=b"video")

    assert response.status_code == 201
    data = response.json()
    assert data["filename"] == "evil.mp4"
    videos_dir = Path(env.settings.videos_dir)
    assert not (videos_dir / "evil.mp4").exists()
    assert (videos_dir / f"{data['video_id']}.mp4").is_file()


def test_upload_failure_cleans_temp(
    tmp_path, valid_document_payload, monkeypatch
):
    env = _make_env(tmp_path, valid_document_payload)

    def fail_replace(*args, **kwargs):
        raise OSError("replace denied")

    monkeypatch.setattr(videos_module.os, "replace", fail_replace)
    with TestClient(env.app) as client:
        response = _upload(client)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "UPLOAD_FAILED"
    assert list(Path(env.settings.videos_dir).iterdir()) == []


def test_invalid_video_id_and_video_not_found(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        invalid = client.get("/api/v1/videos/bad!/status")
        missing = client.post(
            "/api/v1/videos/v_missing/analyze",
            json={"overwrite": False},
        )

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "INVALID_VIDEO_ID"
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "VIDEO_NOT_FOUND"


def test_analyze_success_status_and_result(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        upload = _upload(client)
        video_id = upload.json()["video_id"]
        response = client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": False},
        )
        assert response.status_code == 202
        assert response.json()["status"] == "pending"

        _wait_for_status(client, video_id, "completed")
        result = client.get(f"/api/v1/videos/{video_id}/result")

    assert result.status_code == 200
    body = result.json()
    assert body["status"] == "completed"
    assert body["document"]["video_id"] == video_id
    assert body["document"]["content"]["knowledge_points"]
    assert body["is_last_successful_result"] is False
    assert body["error"] is None


def test_duplicate_analysis_is_rejected_while_processing(
    tmp_path, valid_document_payload
):
    settings = Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = AnalysisStorage(settings=settings)
    analysis = FakeAnalysisService(storage, valid_document_payload, block=True)
    env = _make_env(
        tmp_path / "blocking",
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=analysis,
    )
    try:
        with TestClient(env.app) as client:
            upload = _upload(client)
            video_id = upload.json()["video_id"]
            first = client.post(f"/api/v1/videos/{video_id}/analyze")
            assert first.status_code == 202
            assert analysis.started.wait(2)

            status = client.get(f"/api/v1/videos/{video_id}/status")
            assert status.status_code == 200
            assert status.json()["status"] == "processing"

            second = client.post(f"/api/v1/videos/{video_id}/analyze")
            assert second.status_code == 409
            assert second.json()["error"]["code"] == "ANALYSIS_IN_PROGRESS"

            not_ready = client.get(f"/api/v1/videos/{video_id}/result")
            assert not_ready.status_code == 409
            assert not_ready.json()["error"]["code"] == "ANALYSIS_NOT_READY"

            analysis.release.set()
            _wait_for_status(client, video_id, "completed")
    finally:
        analysis.release.set()


def test_existing_analysis_and_overwrite(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    video_id = "v_existing"
    document = _document(valid_document_payload, video_id)
    env.storage.save(document)
    with TestClient(env.app) as client:
        upload = _upload(client)
        # 上传生成的 ID 与预置 ID 不同；直接构造该 ID 对应的视频文件。
        uploaded_path = Path(env.settings.videos_dir) / f"{upload.json()['video_id']}.mp4"
        target = Path(env.settings.videos_dir) / f"{video_id}.mp4"
        target.write_bytes(uploaded_path.read_bytes())
        uploaded_path.unlink()

        rejected = client.post(f"/api/v1/videos/{video_id}/analyze")
        accepted = client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "ANALYSIS_EXISTS"
        assert accepted.status_code == 202
        _wait_for_status(client, video_id, "completed")


def test_failed_analysis_status_and_result(tmp_path, valid_document_payload):
    settings = Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = AnalysisStorage(settings=settings)
    analysis = FakeAnalysisService(
        storage,
        valid_document_payload,
        error=VideoTranscriptEmptyError("内部错误细节"),
    )
    env = _make_env(
        tmp_path / "failed",
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=analysis,
    )
    with TestClient(env.app) as client:
        video_id = _upload(client).json()["video_id"]
        client.post(f"/api/v1/videos/{video_id}/analyze")
        status = _wait_for_status(client, video_id, "failed")
        result = client.get(f"/api/v1/videos/{video_id}/result")

    assert status["error"]["code"] == "TRANSCRIPT_EMPTY"
    assert "内部错误细节" not in status["error"]["message"]
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "ANALYSIS_NOT_READY"


def test_completed_status_recovers_from_storage_after_restart(
    tmp_path, valid_document_payload
):
    env = _make_env(tmp_path, valid_document_payload)
    video_id = "v_restart"
    env.storage.save(_document(valid_document_payload, video_id))

    second = _make_env(
        tmp_path / "second",
        valid_document_payload,
        settings=env.settings,
        storage=env.storage,
    )
    with TestClient(second.app) as client:
        response = client.get(f"/api/v1/videos/{video_id}/status")

    assert response.status_code == 200
    assert response.json()["status"] == "completed"


def test_result_not_found_and_not_ready(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        missing = client.get("/api/v1/videos/v_none/result")

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "ANALYSIS_NOT_FOUND"


def test_corrupt_and_schema_invalid_analysis_are_safe(
    tmp_path, valid_document_payload
):
    env = _make_env(tmp_path, valid_document_payload)
    analyses = Path(env.settings.analyses_dir)
    analyses.mkdir(parents=True, exist_ok=True)
    (analyses / "v_corrupt.json").write_text("{not-json", encoding="utf-8")
    (analyses / "v_schema.json").write_text(
        '{"video_id": "v_schema"}',
        encoding="utf-8",
    )

    with TestClient(env.app) as client:
        corrupt = client.get("/api/v1/videos/v_corrupt/result")
        schema = client.get("/api/v1/videos/v_schema/result")

    assert corrupt.status_code == 500
    assert corrupt.json()["error"]["code"] == "ANALYSIS_CORRUPT"
    assert schema.status_code == 500
    assert schema.json()["error"]["code"] == "ANALYSIS_SCHEMA_INVALID"


def test_missing_query_is_validation_error(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    video_id = "v_query"
    env.storage.save(_document(valid_document_payload, video_id))

    with TestClient(env.app) as client:
        response = client.get(f"/api/v1/videos/{video_id}/knowledge-points")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_knowledge_point_search_hit_empty_pagination_and_query(
    tmp_path, valid_document_payload
):
    env = _make_env(tmp_path, valid_document_payload)
    video_id = "v_search"
    env.storage.save(_document(valid_document_payload, video_id))

    with TestClient(env.app) as client:
        hit = client.get(
            f"/api/v1/videos/{video_id}/knowledge-points",
            params={"q": "进程"},
        )
        miss = client.get(
            f"/api/v1/videos/{video_id}/knowledge-points",
            params={"q": "不存在"},
        )
        page = client.get(
            f"/api/v1/videos/{video_id}/knowledge-points",
            params={"q": "进程", "limit": 1, "offset": 1},
        )
        empty_query = client.get(
            f"/api/v1/videos/{video_id}/knowledge-points",
            params={"q": "!!!"},
        )

    assert hit.status_code == 200
    assert hit.json()["total"] == 2
    assert len(hit.json()["items"]) == 2
    assert hit.json()["items"][0]["start_sec"] == 3.2
    assert miss.status_code == 200
    assert miss.json()["total"] == 0
    assert page.status_code == 200
    assert page.json()["total"] == 2
    assert len(page.json()["items"]) == 1
    assert empty_query.status_code == 422
    assert empty_query.json()["error"]["code"] == "INVALID_QUERY"


def test_word_existing_and_first_generation(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    video_id = "v_word"
    env.storage.save(_document(valid_document_payload, video_id))
    exports = Path(env.settings.exports_dir)
    exports.mkdir(parents=True, exist_ok=True)
    existing = exports / f"{video_id}.docx"
    existing.write_bytes(b"existing-word")

    with TestClient(env.app) as client:
        first = client.get(f"/api/v1/videos/{video_id}/exports/word")
        assert first.status_code == 200
        assert first.content == b"existing-word"
        assert env.export.word_calls == 0

    existing.unlink()
    second_env = _make_env(
        tmp_path / "word-second",
        valid_document_payload,
        settings=env.settings,
        storage=env.storage,
        export=FakeExportService(exports),
    )
    with TestClient(second_env.app) as client:
        generated = client.get(f"/api/v1/videos/{video_id}/exports/word")

    assert generated.status_code == 200
    assert generated.content == b"word-bytes"
    assert second_env.export.word_calls == 1


def test_ppt_existing_and_first_generation(tmp_path, valid_document_payload):
    env = _make_env(tmp_path, valid_document_payload)
    video_id = "v_ppt"
    document = _document(valid_document_payload, video_id)
    env.storage.save(document)
    exports = Path(env.settings.exports_dir)
    exports.mkdir(parents=True, exist_ok=True)
    existing = exports / default_output_name(document)
    existing.write_bytes(b"existing-ppt")

    with TestClient(env.app) as client:
        first = client.get(f"/api/v1/videos/{video_id}/exports/ppt")
        assert first.status_code == 200
        assert first.content == b"existing-ppt"
        assert env.export.ppt_calls == 0

    existing.unlink()
    second_env = _make_env(
        tmp_path / "ppt-second",
        valid_document_payload,
        settings=env.settings,
        storage=env.storage,
        export=FakeExportService(exports),
    )
    with TestClient(second_env.app) as client:
        generated = client.get(f"/api/v1/videos/{video_id}/exports/ppt")

    assert generated.status_code == 200
    assert generated.content == b"ppt-bytes"
    assert second_env.export.ppt_calls == 1


def test_export_failure_returns_unified_error(tmp_path, valid_document_payload):
    env = _make_env(
        tmp_path,
        valid_document_payload,
        export=FakeExportService(
            Path(Settings(
                project_root=Path(__file__).resolve().parents[1],
                data_dir=tmp_path / "data",
            ).exports_dir),
            fail=True,
        ),
    )
    video_id = "v_export_fail"
    env.storage.save(_document(valid_document_payload, video_id))

    with TestClient(env.app) as client:
        word = client.get(f"/api/v1/videos/{video_id}/exports/word")
        ppt = client.get(f"/api/v1/videos/{video_id}/exports/ppt")

    assert word.status_code == 500
    assert word.json()["error"]["code"] == "EXPORT_FAILED"
    assert ppt.status_code == 500
    assert ppt.json()["error"]["code"] == "EXPORT_FAILED"


def test_unknown_exception_does_not_leak_internal_message(
    tmp_path, valid_document_payload
):
    env = _make_env(tmp_path, valid_document_payload)

    def boom():
        raise RuntimeError("SECRET-INTERNAL-VALUE")

    env.app.add_api_route("/api/v1/_boom", boom, methods=["GET"])
    with TestClient(env.app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_boom")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "SECRET-INTERNAL-VALUE" not in response.text
    assert "Traceback" not in response.text


# ---------------------------------------------------------------------------
# C.4 导出一致性与覆盖失败回归
# ---------------------------------------------------------------------------
def test_cleanup_exports_is_scoped_to_current_video(tmp_path):
    exports = tmp_path / "exports"
    exports.mkdir()
    for name in (
        "v_001.docx",
        "v_001.pptx",
        "v_001-old-title.pptx",
        "v_001-note.txt",
        "v_0010.docx",
        "v_0010-other.pptx",
    ):
        (exports / name).write_bytes(b"x")

    cleanup_exports(exports, "v_001")

    remaining = {path.name for path in exports.iterdir()}
    assert remaining == {
        "v_001-old-title.pptx",
        "v_001-note.txt",
        "v_0010.docx",
        "v_0010-other.pptx",
    }


def test_overwrite_success_refreshes_word_ppt_and_removes_old_title(
    tmp_path, valid_document_payload
):
    payload_a = _payload_with_title(valid_document_payload, "标题A")
    payload_b = _payload_with_title(valid_document_payload, "标题B")
    settings = Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = AnalysisStorage(settings=settings)
    analysis = FakeAnalysisService(storage, payload_a)
    export = FakeExportService(Path(settings.exports_dir), write_title=True)
    env = _make_env(
        tmp_path,
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=analysis,
        export=export,
    )

    with TestClient(env.app) as client:
        video_id = _upload(client).json()["video_id"]
        client.post(f"/api/v1/videos/{video_id}/analyze")
        _wait_for_status(client, video_id, "completed")

        word_a = client.get(f"/api/v1/videos/{video_id}/exports/word")
        ppt_a = client.get(f"/api/v1/videos/{video_id}/exports/ppt")
        assert word_a.content.decode("utf-8") == "标题A"
        assert ppt_a.content.decode("utf-8") == "标题A"

        ppt_a_path = Path(settings.exports_dir) / default_output_name(
            _document(payload_a, video_id)
        )
        assert ppt_a_path.is_file()

        analysis.payloads = [payload_b]
        accepted = client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        assert accepted.status_code == 202
        _wait_for_status(client, video_id, "completed")

        word_b = client.get(f"/api/v1/videos/{video_id}/exports/word")
        ppt_b = client.get(f"/api/v1/videos/{video_id}/exports/ppt")

    assert word_b.content.decode("utf-8") == "标题B"
    assert ppt_b.content.decode("utf-8") == "标题B"
    assert not ppt_a_path.exists()
    assert (
        Path(settings.exports_dir) / f"{video_id}.docx"
    ).read_text(encoding="utf-8") == "标题B"


def test_overwrite_same_title_regenerates_existing_export(
    tmp_path, valid_document_payload
):
    settings = Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = AnalysisStorage(settings=settings)
    analysis = FakeAnalysisService(storage, valid_document_payload)
    export = FakeExportService(Path(settings.exports_dir), write_title=True)
    env = _make_env(
        tmp_path,
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=analysis,
        export=export,
    )

    with TestClient(env.app) as client:
        video_id = _upload(client).json()["video_id"]
        client.post(f"/api/v1/videos/{video_id}/analyze")
        _wait_for_status(client, video_id, "completed")
        assert client.get(f"/api/v1/videos/{video_id}/exports/word").status_code == 200
        assert client.get(f"/api/v1/videos/{video_id}/exports/ppt").status_code == 200

        analysis.payloads = [valid_document_payload]
        accepted = client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        assert accepted.status_code == 202
        _wait_for_status(client, video_id, "completed")
        assert client.get(f"/api/v1/videos/{video_id}/exports/word").status_code == 200
        assert client.get(f"/api/v1/videos/{video_id}/exports/ppt").status_code == 200

    assert export.word_calls == 2
    assert export.ppt_calls == 2


def test_overwrite_cleanup_failure_stops_analysis(
    tmp_path, valid_document_payload, monkeypatch
):
    env = _make_env(tmp_path, valid_document_payload)
    with TestClient(env.app) as client:
        video_id = _upload(client).json()["video_id"]

        def fail_cleanup(*args, **kwargs):
            raise ExportCleanupError("cleanup failed")

        monkeypatch.setattr(main_module, "cleanup_exports", fail_cleanup)
        response = client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        assert response.status_code == 202
        status = _wait_for_status(client, video_id, "failed")

    assert env.analysis.calls == []
    assert status["error"]["code"] == "EXPORT_CLEANUP_FAILED"
    assert not env.storage.exists(video_id)


def test_overwrite_failure_returns_last_good_result_and_allows_explicit_retry(
    tmp_path, valid_document_payload
):
    payload_a = _payload_with_title(valid_document_payload, "标题A")
    payload_b = _payload_with_title(valid_document_payload, "标题B")
    settings = Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = AnalysisStorage(settings=settings)
    analysis = FakeAnalysisService(storage, payload_a)
    export = FakeExportService(Path(settings.exports_dir), write_title=True)
    env = _make_env(
        tmp_path,
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=analysis,
        export=export,
    )

    with TestClient(env.app) as client:
        video_id = _upload(client).json()["video_id"]
        client.post(f"/api/v1/videos/{video_id}/analyze")
        _wait_for_status(client, video_id, "completed")
        # 生成旧导出，随后覆盖失败时验证可重新生成。
        assert client.get(f"/api/v1/videos/{video_id}/exports/word").status_code == 200
        assert client.get(f"/api/v1/videos/{video_id}/exports/ppt").status_code == 200

        analysis.error = VideoTranscriptEmptyError("内部错误细节")
        analysis.payloads = [payload_b]
        client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        status = _wait_for_status(client, video_id, "failed")

        result = client.get(f"/api/v1/videos/{video_id}/result")
        assert result.status_code == 200
        assert result.json()["status"] == "failed"
        assert result.json()["is_last_successful_result"] is True
        assert result.json()["error"]["code"] == "TRANSCRIPT_EMPTY"
        assert result.json()["document"]["content"]["title"] == "标题A"

        word = client.get(f"/api/v1/videos/{video_id}/exports/word")
        ppt = client.get(f"/api/v1/videos/{video_id}/exports/ppt")
        assert word.status_code == 200
        assert ppt.status_code == 200
        assert word.content.decode("utf-8") == "标题A"
        assert ppt.content.decode("utf-8") == "标题A"

        retry_without_overwrite = client.post(
            f"/api/v1/videos/{video_id}/analyze",
        )
        assert retry_without_overwrite.status_code == 409
        assert retry_without_overwrite.json()["error"]["code"] == "ANALYSIS_EXISTS"
        assert "overwrite=true" in retry_without_overwrite.json()["error"]["message"]

        analysis.error = None
        analysis.payloads = [payload_b]
        retry = client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        assert retry.status_code == 202
        _wait_for_status(client, video_id, "completed")

        final = client.get(f"/api/v1/videos/{video_id}/result")
        assert final.status_code == 200
        assert final.json()["status"] == "completed"
        assert final.json()["is_last_successful_result"] is False
        assert final.json()["document"]["content"]["title"] == "标题B"


def test_failed_overwrite_restart_recovers_last_successful_document(
    tmp_path, valid_document_payload
):
    payload_a = _payload_with_title(valid_document_payload, "标题A")
    settings = Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path / "data",
    )
    storage = AnalysisStorage(settings=settings)
    analysis = FakeAnalysisService(storage, payload_a)
    env = _make_env(
        tmp_path,
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=analysis,
    )

    with TestClient(env.app) as client:
        video_id = _upload(client).json()["video_id"]
        client.post(f"/api/v1/videos/{video_id}/analyze")
        _wait_for_status(client, video_id, "completed")
        analysis.error = VideoTranscriptEmptyError("内部错误")
        client.post(
            f"/api/v1/videos/{video_id}/analyze",
            json={"overwrite": True},
        )
        _wait_for_status(client, video_id, "failed")

    second = _make_env(
        tmp_path / "second",
        valid_document_payload,
        settings=settings,
        storage=storage,
        analysis=FakeAnalysisService(storage, payload_a),
    )
    with TestClient(second.app) as client:
        status = client.get(f"/api/v1/videos/{video_id}/status")
        result = client.get(f"/api/v1/videos/{video_id}/result")

    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert result.status_code == 200
    assert result.json()["status"] == "completed"
    assert result.json()["is_last_successful_result"] is False
    assert result.json()["document"]["content"]["title"] == "标题A"


def test_multiple_video_extensions_return_video_ambiguous(
    tmp_path, valid_document_payload
):
    env = _make_env(tmp_path, valid_document_payload)
    videos_dir = Path(env.settings.videos_dir)
    videos_dir.mkdir(parents=True, exist_ok=True)
    video_id = "v_ambiguous"
    (videos_dir / f"{video_id}.mp4").write_bytes(b"mp4")
    (videos_dir / f"{video_id}.mkv").write_bytes(b"mkv")

    with TestClient(env.app) as client:
        response = client.post(f"/api/v1/videos/{video_id}/analyze")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VIDEO_AMBIGUOUS"
    assert env.analysis.calls == []
