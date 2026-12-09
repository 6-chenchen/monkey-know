"""关键帧 manifest 读取、按知识点匹配和图片路径安全解析。"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.config import Settings
from app.core.frame_extractor import make_frame_id, read_frame_manifest
from app.core.schemas import VIDEO_ID_PATTERN

FRAME_ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"
_FRAME_ID_RE = re.compile(FRAME_ID_PATTERN)


def _validate_video_id(video_id: str) -> None:
    if not isinstance(video_id, str) or re.fullmatch(VIDEO_ID_PATTERN, video_id) is None:
        raise ValueError("video_id 不合法")


def _validate_frame_id(frame_id: str) -> None:
    if not isinstance(frame_id, str) or _FRAME_ID_RE.fullmatch(frame_id) is None:
        raise ValueError("frame_id 不合法")


def _resolve_relative(settings: Settings, relative_path: str) -> Path | None:
    candidates = [
        Path(settings.data_dir) / relative_path,
        Path(settings.project_root) / relative_path,
    ]
    roots = [
        Path(settings.data_dir).resolve(),
        Path(settings.project_root).resolve(),
    ]
    for base, root in zip(candidates, roots):
        try:
            resolved = base.resolve()
            resolved.relative_to(Path(settings.frames_dir).resolve())
            resolved.relative_to(root)
        except (OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


def _manifest_frames(settings: Settings, video_id: str) -> list[dict] | None:
    raw = read_frame_manifest(Path(settings.frames_dir), video_id)
    if raw is None:
        return None
    frames = []
    for item in raw:
        path = _resolve_relative(settings, item["relative_path"])
        if path is None:
            continue
        frames.append(
            {
                "frame_id": item["frame_id"],
                "timestamp": item["timestamp"],
                "relative_path": item["relative_path"],
                "video_id": video_id,
                "path": path,
            }
        )
    return frames


def _scan_frames(settings: Settings, video_id: str) -> list[dict]:
    folder = (Path(settings.frames_dir) / video_id).resolve()
    try:
        folder.relative_to(Path(settings.frames_dir).resolve())
    except ValueError:
        return []
    if not folder.is_dir():
        return []
    frames = []
    for path in sorted(folder.glob("*.jpg")):
        if not path.is_file():
            continue
        try:
            timestamp = float(path.stem)
        except ValueError:
            continue
        try:
            relative_path = path.resolve().relative_to(Path(settings.data_dir).resolve()).as_posix()
        except ValueError:
            continue
        frames.append(
            {
                "frame_id": make_frame_id(timestamp),
                "timestamp": round(timestamp, 3),
                "relative_path": relative_path,
                "video_id": video_id,
                "path": path.resolve(),
            }
        )
    return frames


def load_frames(settings: Settings, video_id: str) -> list[dict]:
    """读取 manifest；没有 manifest 时兼容扫描 ``{int}.jpg``。"""
    _validate_video_id(video_id)
    frames = _manifest_frames(settings, video_id)
    if frames is None:
        frames = _scan_frames(settings, video_id)
    return sorted(frames, key=lambda item: (item["timestamp"], item["frame_id"]))


def find_frame(settings: Settings, video_id: str, frame_id: str) -> dict | None:
    _validate_video_id(video_id)
    _validate_frame_id(frame_id)
    for frame in load_frames(settings, video_id):
        if frame["frame_id"] == frame_id:
            return frame
    return None


def match_frames_for_interval(
    frames: list[dict],
    start_sec: float,
    end_sec: float,
) -> tuple[list[dict], str]:
    """返回 (frames, strategy)，只在同一视频的已校验 frames 中选择。"""
    if not frames:
        return [], "none"
    in_range = [
        frame
        for frame in frames
        if start_sec <= frame["timestamp"] <= end_sec
    ]
    if in_range:
        return sorted(in_range, key=lambda item: item["timestamp"]), "in_range"
    nearest = min(
        frames,
        key=lambda item: (
            abs(item["timestamp"] - start_sec),
            item["timestamp"],
        ),
    )
    return [nearest], "nearest"


def add_image_urls(frames: list[dict], video_id: str) -> list[dict]:
    return [
        {
            "frame_id": frame["frame_id"],
            "timestamp": frame["timestamp"],
            "image_url": f"/api/v1/videos/{video_id}/frames/{frame['frame_id']}",
        }
        for frame in frames
    ]
