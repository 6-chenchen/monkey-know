"""Offline tests for the optional Paraformer adapter and comparison."""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from app.core.asr_comparison import build_comparison, render_markdown
from app.core.paraformer_engine import (
    ParaformerConfig,
    ParaformerEngine,
    ParaformerUnavailableError,
)

@pytest.fixture
def work_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "paraformer-engine"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _config(work_dir: Path, *, python: Path | None = None, worker: Path | None = None):
    model = work_dir / "model"
    vad = work_dir / "vad"
    for path in (model, vad):
        path.mkdir()
        (path / "model.pt").write_bytes(b"fake")
    py = python or (work_dir / "python.exe")
    py.write_bytes(b"fake")
    wk = worker or (work_dir / "worker.py")
    wk.write_text("# fake worker\n", encoding="utf-8")
    return ParaformerConfig(
        python=py,
        model=model,
        vad_model=vad,
        worker=wk,
        cache_dir=work_dir / "cache",
    )


def test_missing_external_environment_is_clear(work_dir: Path):
    config = ParaformerConfig(
        python=work_dir / "missing-python.exe",
        model=work_dir / "missing-model",
        vad_model=work_dir / "missing-vad",
        worker=work_dir / "missing-worker.py",
    )
    engine = ParaformerEngine(config)
    assert engine.available() is False
    with pytest.raises(ParaformerUnavailableError) as exc:
        engine.require_available()
    text = str(exc.value)
    assert "PARAFORMER_PYTHON" in text
    assert "PARAFORMER_MODEL" in text
    assert "missing-python" in text


def test_engine_uses_subprocess_and_preserves_distinct_output(
    work_dir: Path, monkeypatch
):
    config = _config(work_dir)
    audio = work_dir / "audio.wav"
    audio.write_bytes(b"RIFFfake")
    output = work_dir / "out"
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        output.mkdir(parents=True, exist_ok=True)
        (output / "paraformer_raw.json").write_text(
            json.dumps(
                {
                    "video_id": "video_x",
                    "segments": [],
                    "full_text": "",
                    "timestamp_source": "vad_segment",
                    "timestamp_precision": "sentence_boundary",
                }
            ),
            encoding="utf-8",
        )
        (output / "runtime_benchmark.json").write_text("{}", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    raw = ParaformerEngine(config).transcribe(audio, "video_x", output)

    assert raw["video_id"] == "video_x"
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert "--vad-model" in cmd
    assert "--model" in cmd
    assert kwargs["capture_output"] is True
    assert kwargs["text"] is True


def test_engine_does_not_accept_nonempty_output(work_dir: Path):
    config = _config(work_dir)
    audio = work_dir / "audio.wav"
    audio.write_bytes(b"RIFFfake")
    output = work_dir / "out"
    output.mkdir()
    (output / "preexisting.json").write_text("{}", encoding="utf-8")
    with pytest.raises(Exception):
        ParaformerEngine(config).transcribe(audio, "video_x", output)


def _whisper():
    return {
        "video_id": "video_x",
        "language": "zh",
        "duration_sec": 30.0,
        "segments": [
            {"id": 0, "start": 0.0, "end": 2.0, "text": "外接圆"},
            {"id": 1, "start": 2.0, "end": 4.0, "text": "圆心"},
            {"id": 2, "start": 10.0, "end": 12.0, "text": "未匹配片段"},
        ],
    }


def _para():
    return {
        "video_id": "video_x",
        "engine": "paraformer_zh",
        "model": "fake-model",
        "timestamp_source": "vad_segment",
        "timestamp_precision": "sentence_boundary",
        "segments": [
            {
                "id": 0,
                "start": 0.0,
                "end": 4.0,
                "text": "外接圆圆心",
                "timestamp_source": "vad_segment",
                "timestamp_precision": "sentence_boundary",
            },
            {
                "id": 1,
                "start": 4.0,
                "end": 6.0,
                "text": "Paraformer 独有片段",
                "timestamp_source": "vad_segment",
                "timestamp_precision": "sentence_boundary",
            },
        ],
    }


def test_comparison_aligns_by_time_not_array_index():
    result = build_comparison(_whisper(), _para())
    rows = result["rows"]
    assert result["summary"]["matched"] == 1
    assert result["summary"]["whisper_unmatched"] == 1
    assert result["summary"]["paraformer_unmatched"] == 1
    matched = next(row for row in rows if row["match_type"] == "time_overlap")
    assert matched["paraformer"]["text"] == "外接圆圆心"
    assert set(matched["whisper"]["text"].split()) == {"外接圆", "圆心"}
    assert all(row["review_status"] == "pending" for row in rows)
    assert matched["paraformer"]["timestamp_source"] == "vad_segment"
    assert matched["paraformer"]["timestamp_precision"] == "sentence_boundary"
    assert matched["whisper"]["timestamp_source"] == "whisper_segment"


def test_comparison_markdown_keeps_both_sources_and_disclaimer():
    result = build_comparison(_whisper(), _para())
    markdown = render_markdown(result)
    assert "Whisper" in markdown
    assert "Paraformer" in markdown
    assert "不是准确率" in markdown
    assert "vad_segment" in markdown
