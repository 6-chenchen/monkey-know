"""Read-only transcript keyword search with safe, explainable matching."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.core.frame_index import add_image_urls, load_frames, match_frames_for_interval
from app.core.math_asr_terms import ERROR_VARIANTS
from app.core.schemas import Transcript
from app.core.slide_schemas import SlideDeck
from app.core.slide_storage import (
    SlideDeckIOError,
    SlideDeckNotFoundError,
    SlideDeckSchemaError,
    SlideStorage,
)
from app.core.transcript import normalize_for_match
from app.core.transcript_anomaly import find_transcript_anomalies

# A frame may be a little before/after a short segment, but a frame from a
# different part of the lesson must not be presented as the matching frame.
MAX_NEARBY_FRAME_GAP_SECONDS = 3.0


@dataclass(frozen=True)
class TermCorrection:
    original: str
    corrected: str
    status: str
    reason: str


@dataclass(frozen=True)
class TranscriptSearchHit:
    segment_id: int
    start: float
    end: float
    text: str
    corrected_text: str
    corrections: list[TermCorrection]
    match_strategy: str
    matched_terms: list[str]
    frames: list[dict[str, Any]]
    slide_ids: list[str]


@dataclass(frozen=True)
class TranscriptSearchResult:
    video_id: str
    query: str
    total: int
    limit: int
    offset: int
    items: list[TranscriptSearchHit]
    first_match: TranscriptSearchHit | None


def _alias_terms(query_norm: str) -> list[tuple[str, str]]:
    """Return (normalized candidate, original human-readable term)."""
    aliases: list[tuple[str, str]] = []
    for variant in ERROR_VARIANTS:
        canonical_norm = normalize_for_match(variant.suggested)
        suspicious_norm = normalize_for_match(variant.suspicious)
        if not canonical_norm or not suspicious_norm:
            continue
        if query_norm == canonical_norm:
            aliases.append((suspicious_norm, variant.suspicious))
        # A literal variant query is treated as a direct/normalized query only;
        # canonical expansion is intentionally one-way to avoid surprising hits.
    return aliases


def _load_slides(settings: Settings, video_id: str) -> list[Any]:
    try:
        deck: SlideDeck = SlideStorage(settings=settings).load(video_id)
        return list(deck.pages)
    except (SlideDeckNotFoundError, SlideDeckSchemaError, SlideDeckIOError, OSError):
        # Slide data is optional; transcript search must still work without it.
        return []


def _slide_ids_for_interval(pages: list[Any], start: float, end: float) -> list[str]:
    return [
        page.page_id
        for page in sorted(pages, key=lambda item: (item.page_index, item.page_id))
        if float(page.end_sec) > start and float(page.start_sec) < end
    ]


def search_transcript(
    transcript: Transcript,
    query: str,
    *,
    settings: Settings,
    limit: int = 20,
    offset: int = 0,
) -> TranscriptSearchResult:
    """Search original transcript text, never rewriting it.

    Strategy precedence:
      exact              raw query substring in original text
      normalized         NFKC/punctuation/space-normalized query only
      normalized_alias   known ASR error variant / canonical alias matched
    """
    raw_query = query.strip()
    query_norm = normalize_for_match(raw_query)
    if not query_norm:
        raise ValueError("query normalizes to empty")
    if limit < 1 or offset < 0:
        raise ValueError("invalid pagination")

    frames = load_frames(settings, transcript.video_id)
    slides = _load_slides(settings, transcript.video_id)
    aliases = _alias_terms(query_norm)
    corrections_by_segment: dict[int, list[TermCorrection]] = {}
    for anomaly in find_transcript_anomalies(transcript):
        corrections_by_segment.setdefault(anomaly.segment_id, []).append(
            TermCorrection(
                original=anomaly.suspicious_term,
                corrected=anomaly.suggested_term,
                status="confirmed" if anomaly.context_confirmed else "pending",
                reason=anomaly.reason,
            )
        )
    hits: list[TranscriptSearchHit] = []
    for segment in sorted(transcript.segments, key=lambda item: (item.start, item.id)):
        text = segment.text
        text_norm = normalize_for_match(text)
        corrections = corrections_by_segment.get(segment.id, [])
        # Only confirmed corrections contribute to the display/alias copy.
        # The original transcript text is never mutated.
        corrected_text = text
        for correction in corrections:
            if correction.status == "confirmed":
                corrected_text = corrected_text.replace(
                    correction.original, correction.corrected
                )
        strategy: str | None = None
        matched_terms: list[str] = []
        if raw_query and raw_query in text:
            strategy = "exact"
            matched_terms.append(raw_query)
        elif query_norm in text_norm:
            strategy = "normalized"
            matched_terms.append(query_norm)
        else:
            for alias_norm, alias_label in aliases:
                if alias_norm and alias_norm in text_norm:
                    confirmed = any(
                        correction.original == alias_label
                        and correction.status == "confirmed"
                        for correction in corrections
                    )
                    strategy = (
                        "confirmed_correction"
                        if confirmed
                        else "normalized_alias"
                    )
                    matched_terms.append(alias_label)
                    break
        if strategy is None:
            continue
        matched_frames, frame_strategy = match_frames_for_interval(
            frames,
            segment.start,
            segment.end,
        )
        if frame_strategy == "nearest" and matched_frames:
            frame_timestamp = float(matched_frames[0]["timestamp"])
            gap = max(
                0.0,
                float(segment.start) - frame_timestamp,
                frame_timestamp - float(segment.end),
            )
            if gap > MAX_NEARBY_FRAME_GAP_SECONDS:
                # Do not attach an unrelated frame just because it is the
                # nearest one in a sparse manifest.
                matched_frames = []
        hits.append(
            TranscriptSearchHit(
                segment_id=segment.id,
                start=segment.start,
                end=segment.end,
                text=text,
                corrected_text=corrected_text,
                corrections=corrections,
                match_strategy=strategy,
                matched_terms=matched_terms,
                frames=add_image_urls(matched_frames, transcript.video_id),
                slide_ids=_slide_ids_for_interval(slides, segment.start, segment.end),
            )
        )

    total = len(hits)
    return TranscriptSearchResult(
        video_id=transcript.video_id,
        query=raw_query,
        total=total,
        limit=limit,
        offset=offset,
        items=hits[offset : offset + limit],
        first_match=hits[0] if hits else None,
    )
