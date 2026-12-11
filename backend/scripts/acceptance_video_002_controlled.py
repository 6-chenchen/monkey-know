"""Single controlled real DeepSeek acceptance for video_002 formal transcript.

Authorization: exactly one DeepSeek HTTP request.  No second request is ever
sent; a diagnostic wrapper persists the first response before the AI service
parses or validates it.
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "backend"))

from openai import OpenAI

from app.core.ai_response_diagnostics import DiagnosticCompletions
from app.core.ai_service import AIAnalysisService
from app.core.config import get_settings
from app.core.export_service import ExportService
from app.core.storage import AnalysisStorage
from app.core.transcript import normalize_transcript
from app.core.transcript_storage import TranscriptStorage
from app.core.video_analysis_service import VideoAnalysisService

OUT = PROJECT / "data" / "outputs" / "acceptance" / "video_002" / "controlled_formal_20261210"
DIAG = OUT / "first_response.json"
ERROR = OUT / "analysis_error.json"
USAGE = OUT / "api_usage.json"


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


class PersistingDiagnostic(DiagnosticCompletions):
    """Persist the first response immediately, before AI parsing/validation."""

    def __init__(self, real: Any, path: Path) -> None:
        super().__init__(real)
        self.path = path

    def _persist(self) -> None:
        _write(self.path, self.snapshot())

    def _record(self, response: Any) -> None:
        super()._record(response)
        self._persist()


class _Client:
    def __init__(self, real: Any, diagnostic: PersistingDiagnostic) -> None:
        self.chat = type("Chat", (), {"completions": diagnostic})()


def main() -> int:
    if OUT.exists() and any(OUT.iterdir()):
        raise SystemExit(f"refusing to overwrite non-empty acceptance dir: {OUT}")
    OUT.mkdir(parents=True, exist_ok=True)
    base = get_settings()

    # Read the current formal transcript; do not run ASR and do not modify it.
    formal_path = PROJECT / "data" / "transcripts" / "video_002.json"
    formal_raw = json.loads(formal_path.read_text(encoding="utf-8"))
    formal = normalize_transcript(formal_raw)
    if formal.video_id != "video_002":
        raise SystemExit("formal transcript video_id mismatch")

    settings = base.model_copy(
        update={
            "transcripts_dir": OUT / "transcripts",
            "analyses_dir": OUT / "analyses",
            "exports_dir": OUT / "exports",
        }
    )
    real = OpenAI(
        api_key=base.deepseek_api_key.get_secret_value(),
        base_url=base.deepseek_base_url,
        timeout=base.deepseek_timeout_sec,
        max_retries=0,
    )
    diagnostic = PersistingDiagnostic(real.chat.completions, DIAG)
    client = _Client(real, diagnostic)
    ai = AIAnalysisService(settings=settings, client=client)
    service = VideoAnalysisService(
        settings=settings,
        ai_service=ai,
        storage=AnalysisStorage(settings=settings),
        transcript_storage=TranscriptStorage(settings=settings),
    )

    request_meta = {
        "model": base.deepseek_model,
        "base_url": base.deepseek_base_url,
        "prompt_version": "analysis-v1",
        "response_format": {"type": "json_object"},
        "max_tokens": base.deepseek_max_tokens,
        "temperature": base.deepseek_temperature,
        "thinking": base.deepseek_thinking,
        "sdk_max_retries": 0,
        "application_retry_allowed": False,
        "formal_transcript": str(formal_path),
        "formal_transcript_mtime_preserved": True,
        "deepseek_calls_allowed": 1,
    }
    _write(OUT / "request_metadata.json", request_meta)

    started = time.perf_counter()
    try:
        document = service.analyze_transcript(
            formal,
            source_duration_sec=formal.duration_sec,
        )
    except Exception as exc:
        # The first response, if any, was already persisted by the wrapper.
        diagnostic.snapshot()
        _write(
            ERROR,
            {
                "stage": "analysis",
                "error_type": type(exc).__name__,
                "error": str(exc)[:1500],
                "http_calls": diagnostic.calls,
                "second_attempts": diagnostic.second_attempts,
                "first_failure": diagnostic.first_failure,
                "note": "No second HTTP request was sent.",
            },
        )
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "http_calls": diagnostic.calls,
                    "second_attempts": diagnostic.second_attempts,
                    "diagnostic": str(DIAG),
                },
                ensure_ascii=False,
            )
        )
        return 2

    elapsed = time.perf_counter() - started
    _write(OUT / "analysis_document.json", document.model_dump(mode="json"))
    storage_path = OUT / "analyses" / "video_002.json"
    if storage_path.is_file():
        shutil.copy2(storage_path, OUT / "analysis_document_storage_copy.json")

    exporter = ExportService(settings=settings)
    word = exporter.export_word(document, overwrite=False)
    ppt = exporter.export_ppt(document, overwrite=False)
    # Keep both the service's files and the requested friendly names.
    shutil.copy2(word, OUT / "lesson_handout.docx")
    shutil.copy2(ppt, OUT / "teaching_slides.pptx")

    usage = document.generation.usage
    _write(
        USAGE,
        {
            "http_calls": diagnostic.calls,
            "second_attempts": diagnostic.second_attempts,
            "second_request_blocked": diagnostic.second_attempts > 0,
            "model": document.generation.model,
            "prompt_version": document.generation.prompt_version,
            "attempts": document.generation.attempts,
            "finish_reason": document.generation.finish_reason,
            "latency_ms": document.generation.latency_ms,
            "elapsed_sec": round(elapsed, 3),
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
            "sdk_max_retries": 0,
            "cost_note": "Provider response did not include a billed amount; not fabricated.",
        },
    )
    _write(
        OUT / "export_manifest.json",
        {
            "word_service_path": str(word),
            "ppt_service_path": str(ppt),
            "word_delivery_path": str(OUT / "lesson_handout.docx"),
            "ppt_delivery_path": str(OUT / "teaching_slides.pptx"),
            "reused_same_analysis_document": True,
        },
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "http_calls": diagnostic.calls,
                "tokens": usage.total_tokens,
                "model": document.generation.model,
                "word": str(OUT / "lesson_handout.docx"),
                "ppt": str(OUT / "teaching_slides.pptx"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
