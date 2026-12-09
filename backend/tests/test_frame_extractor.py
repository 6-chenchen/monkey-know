import shutil
import uuid
from pathlib import Path

import pytest

import app.core.frame_extractor as frame_module
from app.core.frame_extractor import FrameExtractor
from app.core.video_processor import PROJECT_ROOT


@pytest.fixture
def work_root():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "frame-extractor-tests"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def fake_ffmpeg(monkeypatch):
    monkeypatch.setattr(frame_module, "find_ffmpeg", lambda: "ffmpeg")


def _patch_extract(monkeypatch, extractor: FrameExtractor) -> None:
    monkeypatch.setattr(
        extractor,
        "_collect_timestamps",
        lambda video, duration: [0.0],
    )
    monkeypatch.setattr(
        extractor,
        "_grab",
        lambda video, ts, out_file: (out_file.write_bytes(b"frame"), True)[1],
    )
    monkeypatch.setattr(extractor, "_dhash", lambda image: None)
    monkeypatch.setattr(extractor, "_clean", lambda out_dir: None)


def _video(work_root: Path) -> Path:
    path = work_root / "clip.mp4"
    path.write_bytes(b"video")
    return path


class TestFrameExtractorPaths:
    def test_legacy_positional_constructor_still_works(
        self, work_root, fake_ffmpeg
    ) -> None:
        extractor = FrameExtractor(work_root / "frames", 45.0, 0.3)

        assert extractor.interval == 45.0
        assert extractor.scene_threshold == 0.3
        assert extractor.path_root == PROJECT_ROOT

    def test_default_path_root_preserves_old_relative_path(
        self, work_root, fake_ffmpeg, monkeypatch
    ) -> None:
        frame_root = work_root / "frames"
        extractor = FrameExtractor(frame_root=frame_root)
        _patch_extract(monkeypatch, extractor)

        frames = extractor.extract(_video(work_root), "video_001", 1.0)

        assert len(frames) == 1
        expected = (
            frame_root / "video_001" / "0.jpg"
        ).resolve().relative_to(PROJECT_ROOT).as_posix()
        assert frames[0]["path"] == expected

    def test_explicit_path_root_returns_relative_posix(
        self, work_root, fake_ffmpeg, monkeypatch
    ) -> None:
        frame_root = work_root / "frames"
        extractor = FrameExtractor(
            frame_root=frame_root,
            path_root=work_root,
        )
        _patch_extract(monkeypatch, extractor)

        frames = extractor.extract(_video(work_root), "video_001", 1.0)

        assert frames[0]["path"] == "frames/video_001/0.jpg"
        assert "\\" not in frames[0]["path"]
        assert (work_root / frames[0]["path"]).is_file()

    def test_path_root_can_not_exist_yet(
        self, work_root, fake_ffmpeg, monkeypatch
    ) -> None:
        path_root = work_root / "not-yet-created"
        frame_root = path_root / "frames"
        extractor = FrameExtractor(frame_root=frame_root, path_root=path_root)
        _patch_extract(monkeypatch, extractor)

        frames = extractor.extract(_video(work_root), "video_001", 1.0)

        assert frames[0]["path"] == "frames/video_001/0.jpg"
        assert (path_root / frames[0]["path"]).is_file()

    def test_frame_root_outside_path_root_rejected(
        self, work_root, fake_ffmpeg
    ) -> None:
        inside = work_root / "inside"
        outside = work_root / "outside"
        inside.mkdir()
        outside.mkdir()

        with pytest.raises(ValueError, match="frame_root"):
            FrameExtractor(frame_root=outside, path_root=inside)

    def test_parent_traversal_rejected_before_write(
        self, work_root, fake_ffmpeg
    ) -> None:
        inside = work_root / "inside"
        inside.mkdir()
        escaped = inside / ".." / "outside"

        with pytest.raises(ValueError, match="frame_root"):
            FrameExtractor(frame_root=escaped, path_root=inside)

    def test_symlink_escape_rejected(self, work_root, fake_ffmpeg) -> None:
        inside = work_root / "inside"
        outside = work_root / "outside"
        inside.mkdir()
        outside.mkdir()
        link = inside / "frames-link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"当前环境不支持创建符号链接: {exc}")

        with pytest.raises(ValueError, match="frame_root"):
            FrameExtractor(frame_root=link, path_root=inside)

    def test_invalid_video_id_rejected_before_directory_creation(
        self, work_root, fake_ffmpeg, monkeypatch
    ) -> None:
        frame_root = work_root / "frames"
        extractor = FrameExtractor(frame_root=frame_root, path_root=work_root)
        _patch_extract(monkeypatch, extractor)

        with pytest.raises(ValueError, match="video_id"):
            extractor.extract(_video(work_root), "../evil", 1.0)

        assert not (frame_root / "video_001").exists()
