"""Offline tests for slide detection, manifest, image PPT and API."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation

from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.slide_detector import SampleFrame, SlidePageDetector
from app.core.slide_ppt_builder import build_original_ppt, original_output_name
from app.core.slide_schemas import SlideDeck, SlidePage
from app.core.slide_storage import SlideStorage
from app.core.storage import AnalysisStorage
from app.main import create_app
from app.api import videos as videos_module


PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def work_root():
    root = PROJECT / ".test-output" / "slide-tests" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _settings(root: Path) -> Settings:
    return Settings(project_root=PROJECT, data_dir=root / "data")


def _solid(value: int) -> np.ndarray:
    return np.full((90, 160), value, dtype=np.uint8)


def _samples(values: list[int]) -> list[SampleFrame]:
    return [SampleFrame(float(index), _solid(value)) for index, value in enumerate(values)]


def _make_detector(settings: Settings) -> SlidePageDetector:
    return SlidePageDetector(
        settings=settings,
        sample_fps=1.0,
        change_threshold=0.10,
        changed_fraction_threshold=0.20,
        stable_threshold=0.03,
        stable_seconds=1.0,
        min_page_seconds=1.0,
        dedupe_threshold=0.02,
    )


class TestPageDetection:
    def test_detects_order_and_merges_short_occlusion(self, work_root) -> None:
        detector = _make_detector(_settings(work_root))
        intervals, warnings = detector._detect_intervals(
            _samples([10, 10, 10, 200, 10, 10])
        )
        assert [(item.start_index, item.end_index) for item in intervals] == [(0, 5)]
        assert isinstance(warnings, list)

    def test_detects_stable_page_switch(self, work_root) -> None:
        detector = _make_detector(_settings(work_root))
        intervals, _ = detector._detect_intervals(
            _samples([10, 10, 10, 200, 200, 200, 50, 50, 50])
        )
        assert [item.start_index for item in intervals] == [0, 3, 6]
        assert [item.end_index for item in intervals] == [2, 5, 8]

    def test_identical_pages_are_one_page(self, work_root) -> None:
        detector = _make_detector(_settings(work_root))
        intervals, _ = detector._detect_intervals(_samples([10] * 8))
        assert len(intervals) == 1

    def test_dedupe_similar_consecutive_representatives(self, work_root) -> None:
        detector = _make_detector(_settings(work_root))
        # The second candidate is intentionally close enough to be merged.
        intervals, warnings = detector._detect_intervals(
            _samples([10, 10, 10, 12, 12, 12])
        )
        assert len(intervals) == 1
        assert warnings == []  # no synthetic hard page break

    def test_brief_change_is_ignored(self, work_root) -> None:
        detector = _make_detector(_settings(work_root))
        intervals, _ = detector._detect_intervals(
            _samples([10, 10, 10, 230, 10, 10, 10])
        )
        assert len(intervals) == 1


class TestSlideStorage:
    def test_manifest_roundtrip_and_path_safety(self, work_root) -> None:
        settings = _settings(work_root)
        storage = SlideStorage(settings=settings)
        image_dir = settings.slides_dir / "video_001"
        image_dir.mkdir(parents=True)
        image = image_dir / "page_0001.jpg"
        Image.new("RGB", (100, 50), "white").save(image)
        page = SlidePage(
            page_id="p0001",
            page_index=1,
            start_sec=0.0,
            end_sec=1.0,
            timestamp=0.5,
            image_path=storage.relative_image_path(image),
            confidence=0.7,
            review_required=True,
        )
        deck = SlideDeck(video_id="video_001", pages=[page], warnings=["review"])
        manifest = storage.save(deck)
        assert manifest.is_file()
        loaded = storage.load("video_001")
        assert loaded.pages[0].page_id == "p0001"
        assert loaded.warnings == ["review"]
        assert storage.resolve_image("video_001", "p0001") == image

        with pytest.raises(Exception):
            storage.resolve_image("video_001", "../page")
        with pytest.raises(Exception):
            SlidePage(
                page_id="p1",
                page_index=1,
                start_sec=0,
                end_sec=1,
                timestamp=0.5,
                image_path="../outside.jpg",
            )

    def test_detector_writes_deck_and_highres_image(self, work_root, monkeypatch) -> None:
        settings = _settings(work_root)
        detector = _make_detector(settings)
        monkeypatch.setattr(
            detector,
            "_sample_low_res",
            lambda video, duration: _samples([10, 10, 10, 200, 200, 200]),
        )
        monkeypatch.setattr(
            detector,
            "_extract_page_image",
            lambda video, timestamp, output: output.write_bytes(b"jpeg"),
        )
        video = work_root / "video.mp4"
        video.write_bytes(b"video")
        deck = detector.detect(video, "video_001", 6.0)
        assert len(deck.pages) == 2
        assert deck.pages[0].page_index == 1
        assert deck.pages[0].page_id == "p0001"
        assert deck.pages[0].timestamp < deck.pages[1].timestamp
        assert deck.pages[0].review_required is True
        assert (settings.slides_dir / "video_001" / "page_0001.jpg").is_file()
        assert SlideStorage(settings=settings).load("video_001").pages[0].page_id == "p0001"


class TestOriginalPpt:
    def test_original_ppt_contains_images_not_edit_text(self, work_root) -> None:
        settings = _settings(work_root)
        storage = SlideStorage(settings=settings)
        image_dir = settings.slides_dir / "video_001"
        image_dir.mkdir(parents=True)
        for index, color in enumerate(("white", "lightblue"), start=1):
            Image.new("RGB", (320, 180), color).save(
                image_dir / f"page_{index:04d}.jpg"
            )
        pages = [
            SlidePage(
                page_id=f"p{index:04d}",
                page_index=index,
                start_sec=float(index - 1),
                end_sec=float(index),
                timestamp=float(index) - 0.5,
                image_path=storage.relative_image_path(
                    image_dir / f"page_{index:04d}.jpg"
                ),
                confidence=0.8,
                review_required=True,
            )
            for index in (1, 2)
        ]
        deck = SlideDeck(video_id="video_001", pages=pages)
        output = build_original_ppt(
            deck,
            project_root=PROJECT,
            slides_dir=settings.slides_dir,
            output_dir=settings.exports_dir,
            overwrite=True,
        )
        assert output.name == original_output_name("video_001")
        prs = Presentation(str(output))
        assert len(prs.slides) == 2
        all_text = "\n".join(
            shape.text
            for slide in prs.slides
            for shape in slide.shapes
            if hasattr(shape, "text")
        )
        assert "\u539f\u8bfe\u4ef6\u622a\u56fe" in all_text
        assert "00:00" in all_text
        assert len([shape for slide in prs.slides for shape in slide.shapes if shape.shape_type == 13]) == 2


class TestSlideApi:
    def _app(self, settings):
        return create_app(
            settings=settings,
            storage=AnalysisStorage(settings=settings),
            export_service=ExportService(settings=settings),
            analysis_service=object(),
        )

    def test_detect_route_uses_local_detector(self, work_root, monkeypatch) -> None:
        settings = _settings(work_root)
        video = settings.videos_dir / "video_001.mp4"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"video")
        image = settings.slides_dir / "video_001" / "page_0001.jpg"
        image.parent.mkdir(parents=True)
        Image.new("RGB", (100, 50), "white").save(image)

        class FakeInfo:
            duration = 3.0

        class FakeVideoProcessor:
            def __init__(self, **kwargs):
                pass

            def get_video_info(self, path):
                return FakeInfo()

        class FakeDetector:
            def __init__(self, **kwargs):
                pass

            def detect(self, video_path, video_id, duration, *, overwrite=False):
                return SlideDeck(
                    video_id=video_id,
                    pages=[
                        SlidePage(
                            page_id="p0001",
                            page_index=1,
                            start_sec=0,
                            end_sec=2,
                            timestamp=1,
                            image_path="data/slides/video_001/page_0001.jpg",
                        )
                    ],
                )

        monkeypatch.setattr(videos_module, "VideoProcessor", FakeVideoProcessor)
        monkeypatch.setattr(videos_module, "SlidePageDetector", FakeDetector)
        with TestClient(self._app(settings)) as client:
            response = client.post("/api/v1/videos/video_001/slides/detect")
        assert response.status_code == 200
        assert response.json()["pages"][0]["page_id"] == "p0001"
        assert response.json()["pages"][0]["image_url"].endswith("/p0001/image")

    def test_get_slides_and_image(self, work_root) -> None:
        settings = _settings(work_root)
        storage = SlideStorage(settings=settings)
        image_dir = settings.slides_dir / "video_001"
        image_dir.mkdir(parents=True)
        image = image_dir / "page_0001.jpg"
        Image.new("RGB", (100, 50), "white").save(image)
        storage.save(
            SlideDeck(
                video_id="video_001",
                pages=[
                    SlidePage(
                        page_id="p0001",
                        page_index=1,
                        start_sec=0,
                        end_sec=2,
                        timestamp=1,
                        image_path=storage.relative_image_path(image),
                    )
                ],
            )
        )
        with TestClient(self._app(settings)) as client:
            response = client.get("/api/v1/videos/video_001/slides")
            image_response = client.get(
                "/api/v1/videos/video_001/slides/p0001/image"
            )
            missing = client.get("/api/v1/videos/video_001/slides/p9999/image")
            bad = client.get("/api/v1/videos/video_001/slides/..%2Fsecret/image")
        assert response.status_code == 200
        assert response.json()["pages"][0]["image_url"].endswith("/p0001/image")
        assert image_response.status_code == 200
        assert image_response.headers["content-type"].startswith("image/jpeg")
        assert missing.status_code == 404
        assert bad.status_code in {404, 422}

    def test_original_ppt_route_does_not_require_ai_document(self, work_root) -> None:
        settings = _settings(work_root)
        storage = SlideStorage(settings=settings)
        image_dir = settings.slides_dir / "video_001"
        image_dir.mkdir(parents=True)
        image = image_dir / "page_0001.jpg"
        Image.new("RGB", (100, 50), "white").save(image)
        storage.save(
            SlideDeck(
                video_id="video_001",
                pages=[
                    SlidePage(
                        page_id="p0001",
                        page_index=1,
                        start_sec=0,
                        end_sec=2,
                        timestamp=1,
                        image_path=storage.relative_image_path(image),
                    )
                ],
            )
        )
        with TestClient(self._app(settings)) as client:
            response = client.get(
                "/api/v1/videos/video_001/exports/ppt", params={"mode": "original"}
            )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.presentationml"
        )
        assert "original-slides" in response.headers.get("content-disposition", "")
