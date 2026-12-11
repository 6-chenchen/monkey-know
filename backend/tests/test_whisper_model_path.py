"""Offline tests for local Whisper model path and task traceback logging."""

from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.core.transcriber import Transcriber
from app.api.tasks import TaskRegistry

PROJECT = Path(__file__).resolve().parents[2]


@pytest.fixture
def work_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "whisper-model-path"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _model_dir(root: Path) -> Path:
    model = root / "manual-small"
    model.mkdir()
    for name in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"):
        (model / name).write_bytes(b"fake")
    return model


def test_settings_default_whisper_model_dir(work_dir):
    settings = Settings(
        project_root=PROJECT,
        data_dir=work_dir / "data",
        models_dir=work_dir / "data" / "models",
    )
    assert settings.whisper_model_dir == settings.models_dir / "manual-small"


def test_settings_resolves_explicit_relative_whisper_model_dir(work_dir):
    settings = Settings(
        project_root=PROJECT,
        data_dir=work_dir / "data",
        whisper_model_dir=Path("models/manual-small"),
    )
    assert settings.whisper_model_dir == (PROJECT / "models/manual-small").resolve()


def test_transcriber_uses_local_model_path_and_never_downloads(work_dir, monkeypatch):
    import faster_whisper

    calls: list[tuple[tuple, dict]] = []

    class FakeWhisperModel:
        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisperModel)
    model = _model_dir(work_dir)
    transcriber = Transcriber(
        model_root=work_dir / "cache",
        model_path=model,
        initial_prompt="术语",
    )
    loaded = transcriber._load()

    assert isinstance(loaded, FakeWhisperModel)
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == (str(model.resolve()),)
    assert kwargs["download_root"] == str(work_dir / "cache")
    assert kwargs["local_files_only"] is True
    assert kwargs["device"] == "cpu"
    assert kwargs["compute_type"] == "int8"
    # Existing output parameters are unchanged.
    assert transcriber.device == "cpu"
    assert transcriber.compute_type == "int8"
    assert transcriber.language == "zh"


def test_transcriber_rejects_incomplete_local_model_without_calling_whisper(
    work_dir, monkeypatch
):
    import faster_whisper

    calls = []

    def fake_model(*args, **kwargs):
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(faster_whisper, "WhisperModel", fake_model)
    model = work_dir / "incomplete"
    model.mkdir()
    (model / "config.json").write_bytes(b"fake")

    transcriber = Transcriber(model_root=work_dir / "cache", model_path=model)
    with pytest.raises(FileNotFoundError) as excinfo:
        transcriber._load()

    assert "model.bin" in str(excinfo.value)
    assert calls == []


def test_service_applies_configured_model_path_without_new_constructor_kwarg():
    from app.core import video_analysis_service as service_module

    class FakeTranscriber:
        def __init__(self, model_root=None):
            self.model_root = model_root
            self.initial_prompt = None

    class FakeSettings:
        models_dir = Path("models")
        whisper_model_dir = Path("models/manual-small")
        data_dir = Path("data")
        transcripts_dir = Path("data/transcripts")
        frames_dir = Path("data/frames")

    service = service_module.VideoAnalysisService(
        settings=FakeSettings(),
        ai_service=object(),
        storage=object(),
        transcript_storage=object(),
        video_processor=object(),
        frame_extractor=object(),
    )
    assert service._transcriber.model_path == Path("models/manual-small")


def test_task_registry_logs_full_traceback(caplog):
    class ImmediateExecutor:
        def submit(self, fn, *args, **kwargs):
            fn(*args, **kwargs)
            return SimpleNamespace()

    def fail(*args, **kwargs):
        raise OSError("simulated cache write failure")

    registry = TaskRegistry(
        ImmediateExecutor(),
        analyze=fail,
        storage_exists=lambda _video_id: False,
    )
    with caplog.at_level(logging.ERROR):
        registry.submit("video_002", "video.mp4")

    snapshot = registry.get("video_002")
    assert snapshot is not None and snapshot.status == "failed"
    # User-facing error remains sanitized.
    assert snapshot.error == {
        "code": "EXPORT_FAILED",
        "message": "文件操作失败",
    }
    records = [r for r in caplog.records if "后台分析任务失败" in r.getMessage()]
    assert records
    assert records[-1].exc_info is not None
    assert "simulated cache write failure" in caplog.text
