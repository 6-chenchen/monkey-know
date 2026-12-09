"""Offline validation for the traceable slide-content plan."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.slide_content_schemas import SlideContentDocument
from app.core.slide_content_service import SlideContentError, SlideContentService


PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def work_root():
    root = PROJECT / ".test-output" / "slide-content-tests" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _settings(root: Path) -> Settings:
    return Settings(
        project_root=PROJECT.parent,
        data_dir=PROJECT.parent / "data",
    )


class TestSlideContentPlan:
    def test_real_sources_build_valid_document(self, work_root) -> None:
        service = SlideContentService(settings=_settings(work_root))
        document = service.build("video_001")
        assert 12 <= len(document.pages) <= 18
        assert document.video_id == "video_001"
        assert document.source.analysis_path.endswith("video_001.json")
        assert document.source.transcript_path.endswith("video_001_manual_transcript.json")
        assert document.source.slides_manifest_path.endswith(
            "data\\slides_v2\\video_001\\manifest.json"
        )

        known_slides = {slide_id for page in document.pages for slide_id in page.source_slide_ids}
        assert {"p0002", "p0004", "p0006"}.issubset(known_slides)
        assert any(page.page_id if hasattr(page, "page_id") else False for page in document.pages) is False

        transcript = service._load_transcript("video_001", None)[0]
        deck = service._load_deck("video_001", None)
        segment_ids = {segment.id for segment in transcript.segments}
        slide_ids = {page.page_id for page in deck.pages}
        for page in document.pages:
            assert set(page.evidence_segment_ids).issubset(segment_ids)
            assert set(page.source_slide_ids).issubset(slide_ids)
            for formula in page.formulas:
                assert set(formula.segment_ids).issubset(segment_ids)
                assert set(formula.source_slide_ids).issubset(slide_ids)
            for example in page.examples:
                assert set(example.segment_ids).issubset(segment_ids)
                assert set(example.source_slide_ids).issubset(slide_ids)

    def test_three_v2_recovered_pages_are_present(self, work_root) -> None:
        service = SlideContentService(settings=_settings(work_root))
        document = service.build("video_001")
        source_ids = {
            slide_id
            for page in document.pages
            for slide_id in page.source_slide_ids
        }
        assert "p0002" in source_ids  # learning objectives
        assert "p0004" in source_ids  # concept deepening
        assert "p0006" in source_ids  # 典例1

    def test_examples_and_formulas_are_traceable(self, work_root) -> None:
        service = SlideContentService(settings=_settings(work_root))
        document = service.build("video_001")
        formula_count = sum(len(page.formulas) for page in document.pages)
        example_count = sum(len(page.examples) for page in document.pages)
        assert formula_count >= 5
        assert example_count >= 4
        for page in document.pages:
            for formula in page.formulas:
                assert formula.segment_ids
                assert formula.source_slide_ids
            for example in page.examples:
                assert example.segment_ids
                assert example.source_slide_ids

    def test_review_flags_and_invalid_evidence(self, work_root) -> None:
        service = SlideContentService(settings=_settings(work_root))
        document = service.build("video_001")
        reviewed = [page for page in document.pages if page.review_required]
        assert reviewed
        assert any("典例1" in page.title for page in reviewed)

        broken = document.model_copy(deep=True)
        broken.pages[2].formulas[0].segment_ids = [999999]
        transcript = service._load_transcript("video_001", None)[0]
        deck = service._load_deck("video_001", None)
        with pytest.raises(SlideContentError):
            service._validate(broken, transcript, deck)

    def test_json_roundtrip_and_output_report(self, work_root) -> None:
        service = SlideContentService(settings=_settings(work_root))
        document = service.build("video_001")
        json_path, report_path = service.write(document, output_dir=work_root / "out")
        data = json.loads(json_path.read_text(encoding="utf-8"))
        roundtrip = SlideContentDocument.model_validate(data)
        assert len(roundtrip.pages) == len(document.pages)
        assert "内容规划报告" in report_path.read_text(encoding="utf-8")
        assert "典例1" in report_path.read_text(encoding="utf-8")
