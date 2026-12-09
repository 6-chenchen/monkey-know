import copy
import json
import shutil
import uuid
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.schemas import AnalysisDocument
from app.core.storage import (
    AnalysisStorage,
    StorageConflictError,
    StorageCorruptError,
    StorageIOError,
    StorageNotFoundError,
    StorageSchemaError,
    StorageValidationError,
    StorageVideoIdMismatchError,
)


def _settings(analyses_dir: Path) -> Settings:
    return Settings(
        project_root=Path(__file__).resolve().parents[1],
        analyses_dir=analyses_dir,
    )


def _document(payload: dict) -> AnalysisDocument:
    return AnalysisDocument.model_validate(payload)


@pytest.fixture
def analyses_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "storage-tests"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def storage(analyses_dir) -> AnalysisStorage:
    return AnalysisStorage(settings=_settings(analyses_dir))


@pytest.fixture
def sample_document(valid_document_payload) -> AnalysisDocument:
    return _document(copy.deepcopy(valid_document_payload))


class TestAnalysisStorage:
    def test_save_writes_utf8_json(
        self, storage: AnalysisStorage, sample_document, analyses_dir
    ) -> None:
        path = storage.save(sample_document)

        assert path == analyses_dir / "video_001.json"
        assert path.is_file()
        text = path.read_text(encoding="utf-8")
        assert "进程与线程" in text
        assert "\\u8fdb" not in text
        assert json.loads(text)["video_id"] == "video_001"

    def test_load_round_trip(
        self, storage: AnalysisStorage, sample_document
    ) -> None:
        storage.save(sample_document)
        loaded = storage.load(sample_document.video_id)

        assert isinstance(loaded, AnalysisDocument)
        assert loaded.model_dump() == sample_document.model_dump()

    def test_chinese_content_survives_round_trip(
        self, storage: AnalysisStorage, sample_document
    ) -> None:
        storage.save(sample_document)
        loaded = storage.load(sample_document.video_id)

        assert loaded.content.title == "进程与线程"
        assert "进程是程序的一次执行过程。" in [
            point.definition for point in loaded.content.knowledge_points
        ]

    def test_default_refuses_overwrite(
        self, storage: AnalysisStorage, sample_document
    ) -> None:
        path = storage.save(sample_document)
        before = path.read_bytes()

        with pytest.raises(StorageConflictError):
            storage.save(sample_document)

        assert path.read_bytes() == before

    def test_explicit_overwrite_replaces_file(
        self, storage: AnalysisStorage, sample_document
    ) -> None:
        storage.save(sample_document)
        data = sample_document.model_dump()
        data["content"]["title"] = "覆盖后的标题"
        replacement = AnalysisDocument.model_validate(data)

        storage.save(replacement, overwrite=True)
        loaded = storage.load(sample_document.video_id)

        assert loaded.content.title == "覆盖后的标题"
        assert loaded.content.title != "进程与线程"

    def test_exists(self, storage: AnalysisStorage, sample_document) -> None:
        assert storage.exists(sample_document.video_id) is False
        storage.save(sample_document)
        assert storage.exists(sample_document.video_id) is True

    @pytest.mark.parametrize(
        "video_id",
        [
            "",
            "-bad",
            "../evil",
            "a/b",
            "a\\b",
            "video 1",
            "a" * 65,
        ],
    )
    def test_invalid_video_id_rejected(
        self, storage: AnalysisStorage, video_id: str
    ) -> None:
        with pytest.raises(StorageValidationError):
            storage.load(video_id)
        with pytest.raises(StorageValidationError):
            storage.exists(video_id)

    def test_missing_file_raises(self, storage: AnalysisStorage) -> None:
        with pytest.raises(StorageNotFoundError):
            storage.load("missing")

    def test_corrupt_json_raises(
        self, storage: AnalysisStorage, analyses_dir
    ) -> None:
        (analyses_dir / "video_001.json").write_text("{broken", encoding="utf-8")

        with pytest.raises(StorageCorruptError):
            storage.load("video_001")

    def test_incompatible_schema_raises(
        self, storage: AnalysisStorage, analyses_dir
    ) -> None:
        (analyses_dir / "video_001.json").write_text(
            json.dumps({"video_id": "video_001"}),
            encoding="utf-8",
        )

        with pytest.raises(StorageSchemaError):
            storage.load("video_001")

    def test_video_id_mismatch_raises(
        self, storage: AnalysisStorage, sample_document, analyses_dir
    ) -> None:
        data = sample_document.model_dump(mode="json")
        data["video_id"] = "video_002"
        (analyses_dir / "video_001.json").write_text(
            json.dumps(data, ensure_ascii=False),
            encoding="utf-8",
        )

        with pytest.raises(StorageVideoIdMismatchError):
            storage.load("video_001")

    def test_invalid_document_rejected(self, storage: AnalysisStorage) -> None:
        with pytest.raises(StorageValidationError):
            storage.save({"video_id": "video_001"})  # type: ignore[arg-type]

    def test_write_failure_cleans_temp_and_keeps_old_file(
        self,
        storage: AnalysisStorage,
        sample_document,
        analyses_dir,
        monkeypatch,
    ) -> None:
        path = storage.save(sample_document)
        old_bytes = path.read_bytes()
        data = sample_document.model_dump()
        data["content"]["title"] = "不应写入"
        replacement = AnalysisDocument.model_validate(data)

        import app.core.storage as storage_module

        def fail_dump(*args, **kwargs):
            raise RuntimeError("simulated write failure")

        monkeypatch.setattr(storage_module.json, "dump", fail_dump)

        with pytest.raises(StorageIOError):
            storage.save(replacement, overwrite=True)

        assert path.read_bytes() == old_bytes
        assert list(analyses_dir.glob("*.tmp")) == []

    def test_replace_failure_cleans_temp_and_keeps_old_file(
        self,
        storage: AnalysisStorage,
        sample_document,
        analyses_dir,
        monkeypatch,
    ) -> None:
        path = storage.save(sample_document)
        old_bytes = path.read_bytes()
        data = sample_document.model_dump()
        data["content"]["title"] = "不应替换"
        replacement = AnalysisDocument.model_validate(data)

        import app.core.storage as storage_module

        def fail_replace(*args, **kwargs):
            raise OSError("simulated replace failure")

        monkeypatch.setattr(storage_module.os, "replace", fail_replace)

        with pytest.raises(StorageIOError):
            storage.save(replacement, overwrite=True)

        assert path.read_bytes() == old_bytes
        assert list(analyses_dir.glob("*.tmp")) == []
