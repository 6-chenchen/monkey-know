"""Offline tests for the second-version slide detection."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api import videos as videos_module
from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.slide_detector import SampleFrame
from app.core.slide_detector_v2 import SlidePageDetectorV2
from app.core.slide_schemas import SlideDeck, SlidePage
from app.core.slide_storage import SlideStorage
from app.core.storage import AnalysisStorage
from app.main import create_app


PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def work_root():
    root = PROJECT / ".test-output" / "slide-v2-tests" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _settings(root: Path) -> Settings:
    return Settings(project_root=PROJECT, data_dir=root / "data")


def _frame(value: int, marker: bool = False) -> np.ndarray:
    data = np.full((180, 320), value, dtype=np.uint8)
    if marker:
        data[40:70, 40:180] = 0
    return data


def _samples(values: list[int], markers: list[bool] | None = None) -> list[SampleFrame]:
    markers = markers or [False] * len(values)
    return [
        SampleFrame(float(index) / 3.0, _frame(value, marker))
        for index, (value, marker) in enumerate(zip(values, markers))
    ]


def _detector(settings: Settings) -> SlidePageDetectorV2:
    return SlidePageDetectorV2(
        settings=settings,
        sample_fps=3.0,
        stable_seconds=0.34,
        min_page_seconds=0.5,
        anchor_max_seconds=3.0,
    )


class TestV2Detection:
    def test_short_page_is_retained(self, work_root, monkeypatch) -> None:
        settings = _settings(work_root)
        detector = _detector(settings)
        monkeypatch.setattr(
            detector,
            "_sample_low_res",
            lambda video, duration: _samples([10, 10, 10, 200, 200, 200, 50, 50, 50, 50, 50, 50]),
        )
        monkeypatch.setattr(detector, "_scene_candidates", lambda video, duration: [1.0, 2.0])
        monkeypatch.setattr(
            detector,
            "_extract_page_image",
            lambda video, timestamp, output: output.write_bytes(b"jpeg"),
        )
        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        deck = detector.detect(video, "video_001", 4.0, overwrite=True)
        assert len(deck.pages) >= 3
        assert any(page.end_sec - page.start_sec <= 1.0 for page in deck.pages)
        assert all(page.kind == "unknown" and page.review_required for page in deck.pages)

    def test_transition_reanchors_to_stable_frame(self, work_root) -> None:
        settings = _settings(work_root)
        detector = _detector(settings)
        # 2.0 is a transition frame; 2.67 is the stable new page.
        samples = _samples(
            [10, 10, 10, 10, 10, 10, 230, 230, 40, 40, 40],
            markers=[False] * 6 + [True, False, False, False, False],
        )
        anchor = detector._find_stable_anchor(samples, 2.0, 3.0)
        assert anchor is not None
        assert 2.0 < anchor <= 2.67

    def test_white_text_structural_change_is_detected(self, work_root) -> None:
        detector = _detector(_settings(work_root))
        white = np.full((180, 320), 255, dtype=np.uint8)
        text_a = white.copy()
        text_a[50:75, 40:260] = 0
        text_b = white.copy()
        text_b[90:115, 40:260] = 0
        assert detector._structural_score(text_a, text_b) >= detector.structural_threshold

    def test_long_interval_is_split_by_scene_candidates(self, work_root, monkeypatch) -> None:
        settings = _settings(work_root)
        detector = _detector(settings)
        values = [10] * 6 + [200] * 6 + [50] * 6 + [100] * 6
        monkeypatch.setattr(
            detector,
            "_sample_low_res",
            lambda video, duration: _samples(values),
        )
        monkeypatch.setattr(detector, "_scene_candidates", lambda video, duration: [2.0, 4.0, 6.0])
        monkeypatch.setattr(
            detector,
            "_extract_page_image",
            lambda video, timestamp, output: output.write_bytes(b"jpeg"),
        )
        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        deck = detector.detect(video, "video_001", 8.0, overwrite=True)
        assert len({page.start_sec for page in deck.pages}) >= 3

    def test_output_is_isolated_from_v1(self, work_root, monkeypatch) -> None:
        settings = _settings(work_root)
        detector = _detector(settings)
        monkeypatch.setattr(
            detector,
            "_sample_low_res",
            lambda video, duration: _samples([10] * 6 + [200] * 6),
        )
        monkeypatch.setattr(detector, "_scene_candidates", lambda video, duration: [2.0])
        monkeypatch.setattr(
            detector,
            "_extract_page_image",
            lambda video, timestamp, output: output.write_bytes(b"jpeg"),
        )
        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        detector.detect(video, "video_001", 4.0, overwrite=True)
        assert settings.slides_v2_dir.joinpath("video_001", "manifest.json").is_file()
        assert not settings.slides_dir.joinpath("video_001", "manifest.json").exists()


class TestV2Api:
    def _app(self, settings):
        return create_app(
            settings=settings,
            storage=AnalysisStorage(settings=settings),
            export_service=ExportService(settings=settings),
            analysis_service=object(),
        )

    def test_v2_routes_are_separate_from_v1(self, work_root, monkeypatch) -> None:
        settings = _settings(work_root)
        video = settings.videos_dir / "video_001.mp4"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"video")
        v2_storage = SlideStorage(settings=settings, slides_dir=settings.slides_v2_dir)
        image_dir = settings.slides_v2_dir / "video_001"
        image_dir.mkdir(parents=True)
        image = image_dir / "page_0001.jpg"
        Image.new("RGB", (100, 50), "white").save(image)
        v2_storage.save(
            SlideDeck(
                video_id="video_001",
                detection_mode="local_v2",
                pages=[
                    SlidePage(
                        page_id="p0001",
                        page_index=1,
                        start_sec=0,
                        end_sec=2,
                        timestamp=1,
                        image_path=v2_storage.relative_image_path(image),
                    )
                ],
            )
        )

        class FakeInfo:
            duration = 2.0

        class FakeVideoProcessor:
            def __init__(self, **kwargs):
                pass

            def get_video_info(self, path):
                return FakeInfo()

        class FakeDetector:
            def __init__(self, **kwargs):
                pass

            def detect(self, video_path, video_id, duration, *, overwrite=False):
                return v2_storage.load(video_id)

        monkeypatch.setattr(videos_module, "VideoProcessor", FakeVideoProcessor)
        monkeypatch.setattr(videos_module, "SlidePageDetectorV2", FakeDetector)
        with TestClient(self._app(settings)) as client:
            get_v2 = client.get("/api/v1/videos/video_001/slides/v2")
            detect_v2 = client.post(
                "/api/v1/videos/video_001/slides/v2/detect",
                params={"overwrite": "true"},
            )
            image_v2 = client.get(
                "/api/v1/videos/video_001/slides/v2/p0001/image"
            )
            missing_v1 = client.get("/api/v1/videos/video_001/slides")
        assert get_v2.status_code == 200
        assert get_v2.json()["detection_mode"] == "local_v2"
        assert detect_v2.status_code == 200
        assert image_v2.status_code == 200
        assert image_v2.headers["content-type"].startswith("image/jpeg")
        assert missing_v1.status_code == 404
