"""Safe, idempotent import of an already-validated AnalysisDocument."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import MonkeyKnowError
from app.core.schemas import AnalysisDocument
from app.core.storage import AnalysisStorage, StorageError
from app.core.transcript import compute_transcript_hash
from app.core.transcript_storage import (
    TranscriptStorage,
    TranscriptStorageError,
)


class AnalysisImportError(MonkeyKnowError):
    code = "ANALYSIS_IMPORT_ERROR"


class AnalysisImportConflictError(AnalysisImportError):
    code = "ANALYSIS_IMPORT_CONFLICT"


@dataclass(frozen=True)
class AnalysisImportResult:
    status: str
    path: Path
    video_id: str
    document: AnalysisDocument


def import_analysis_document(
    source_path: str | Path,
    *,
    settings: Settings,
    video_id: str = "video_002",
) -> AnalysisImportResult:
    """Validate and save a real AnalysisDocument without overwriting anything.

    Idempotent only when the existing formal document is byte-equivalent at the
    model level.  A different existing document is a conflict, never overwritten.
    """
    source = Path(source_path)
    if not source.is_file():
        raise AnalysisImportError(f"source document not found: {source}")

    try:
        payload: Any = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AnalysisImportError(f"source JSON unreadable: {exc}") from None
    try:
        document = AnalysisDocument.model_validate(payload)
    except ValidationError:
        raise AnalysisImportError("source is not a valid AnalysisDocument") from None

    if document.video_id != video_id:
        raise AnalysisImportError("source video_id does not match target")

    try:
        transcript = TranscriptStorage(settings=settings).load(video_id)
    except TranscriptStorageError as exc:
        raise AnalysisImportError(f"formal transcript unavailable: {exc}") from None

    expected_duration = transcript.duration_sec
    if expected_duration is None or abs(document.source.duration_sec - expected_duration) > 1e-6:
        raise AnalysisImportError("source duration does not match formal transcript")
    if document.source.segment_count != len(transcript.segments):
        raise AnalysisImportError("source segment_count does not match formal transcript")
    expected_hash = compute_transcript_hash(transcript)
    if document.source.transcript_hash != expected_hash:
        raise AnalysisImportError("source transcript_hash does not match formal transcript")
    if document.source.language != transcript.language:
        raise AnalysisImportError("source language does not match formal transcript")

    storage = AnalysisStorage(settings=settings)
    target = Path(settings.analyses_dir) / f"{video_id}.json"
    if storage.exists(video_id):
        try:
            existing = storage.load(video_id)
        except (StorageError, ValidationError) as exc:
            raise AnalysisImportError(
                f"existing formal analysis is unreadable: {exc}"
            ) from None
        if existing.model_dump(mode="json") == document.model_dump(mode="json"):
            return AnalysisImportResult(
                status="already_imported",
                path=target,
                video_id=video_id,
                document=existing,
            )
        raise AnalysisImportConflictError(
            "formal analysis already exists with different content; refusing to overwrite"
        )

    try:
        path = storage.save(document, overwrite=False)
    except Exception as exc:
        raise AnalysisImportError(f"formal analysis save failed: {exc}") from None
    # Re-read and compare; never report success on an unverified write.
    verified = storage.load(video_id)
    if verified.model_dump(mode="json") != document.model_dump(mode="json"):
        raise AnalysisImportError("formal analysis verification failed after save")
    return AnalysisImportResult(
        status="imported",
        path=path,
        video_id=video_id,
        document=verified,
    )
