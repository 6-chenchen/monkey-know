# -*- coding: utf-8 -*-
"""
关键帧提取：按画面变化（场景切换）抽取关键帧，并记录时间戳。

策略（三段合并，全部只依赖 ffmpeg + numpy，不引入 OpenCV/Pillow）：
1. 场景检测：ffmpeg 的 select='gt(scene,阈值)' 找出画面发生明显变化的时刻；
2. 兜底间隔：即使画面长时间不动，也保证每隔 max_gap 秒至少有一帧；
3. 哈希去重：对候选帧算 dHash，与已保留帧过于相似就丢弃，避免同一页重复输出。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

try:  # 作为包导入
    from .video_processor import find_ffmpeg, PROJECT_ROOT
except ImportError:  # 直接运行脚本
    from video_processor import find_ffmpeg, PROJECT_ROOT

from app.core.schemas import VIDEO_ID_PATTERN

_PTS_PATTERN = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
MANIFEST_NAME = "manifest.json"


def make_frame_id(timestamp: float) -> str:
    """稳定、可用于 URL 的帧 ID；毫秒精度避免整数秒碰撞。"""
    return f"f{int(round(float(timestamp) * 1000)):09d}"


def write_frame_manifest(out_dir: Path, video_id: str, frames: list[dict]) -> Path:
    """原子写入 ``manifest.json``，只保存项目相对路径。"""
    manifest_frames = []
    for frame in frames:
        timestamp = round(float(frame["timestamp"]), 3)
        manifest_frames.append(
            {
                "frame_id": str(frame.get("frame_id") or make_frame_id(timestamp)),
                "timestamp": timestamp,
                "relative_path": str(frame["relative_path"]),
                "video_id": video_id,
            }
        )
    payload = {"video_id": video_id, "frames": manifest_frames}
    path = Path(out_dir) / MANIFEST_NAME
    temp_path: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{MANIFEST_NAME}.",
            suffix=".tmp",
            dir=str(path.parent),
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, path)
        temp_path = None
        return path
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def read_frame_manifest(frame_root: Path, video_id: str) -> list[dict] | None:
    """读取 manifest；不存在或损坏时返回 None，由调用方安全降级。"""
    path = Path(frame_root) / video_id / MANIFEST_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("video_id") != video_id:
        return None
    raw_frames = data.get("frames")
    if not isinstance(raw_frames, list):
        return None
    result = []
    for item in raw_frames:
        if not isinstance(item, dict):
            return None
        try:
            frame_id = str(item["frame_id"])
            timestamp = float(item["timestamp"])
            relative_path = str(item["relative_path"])
        except (KeyError, TypeError, ValueError):
            return None
        if not frame_id or timestamp < 0 or not relative_path:
            return None
        result.append(
            {
                "frame_id": frame_id,
                "timestamp": round(timestamp, 3),
                "relative_path": relative_path,
                "video_id": video_id,
            }
        )
    return result


class FrameExtractor:
    """按画面变化抽关键帧，带兜底间隔与去重"""

    def __init__(
        self,
        frame_root: str | Path | None = None,
        interval: float = 30.0,
        scene_threshold: float = 0.25,
        hash_threshold: int = 8,
        width: int = 1280,
        quality: int = 2,
        max_frames: int = 200,
        detect_scene: bool = True,
        hash_height_ratio: float = 0.75,
        path_root: str | Path | None = None,
    ):
        """
        path_root       返回相对路径的根目录；默认 PROJECT_ROOT，保持旧行为
        interval        兜底间隔（秒）：画面长期不动时，至少每隔这么久抽一帧
        scene_threshold 场景切换灵敏度，0.2~0.4 之间较合适，越小越敏感
        hash_threshold  相似度阈值，汉明距离小于该值视为同一画面，丢弃
        width           输出图片宽度
        max_frames      单视频最多保留帧数，防止长视频产出过多图片
        detect_scene    是否启用场景检测（关闭后退化为纯定时抽帧）
        hash_height_ratio 参与去重哈希的画面高度比例（默认取上部 75%，避开字幕区）
        """
        self.ffmpeg = find_ffmpeg()
        self.path_root = Path(path_root or PROJECT_ROOT).expanduser().resolve()
        self.frame_root = (
            Path(frame_root or PROJECT_ROOT / "data" / "frames")
            .expanduser()
            .resolve()
        )
        self._validate_root_relationship()
        self.interval = float(interval)
        self.scene_threshold = float(scene_threshold)
        self.hash_threshold = int(hash_threshold)
        self.width = int(width)
        self.quality = int(quality)
        self.max_frames = int(max_frames)
        self.detect_scene = bool(detect_scene)
        self.hash_height_ratio = float(hash_height_ratio)

    def _validate_root_relationship(self) -> None:
        """在创建任何输出目录前验证 frame_root 位于 path_root 内。"""
        try:
            self.frame_root.relative_to(self.path_root)
        except ValueError:
            raise ValueError("frame_root 必须位于 path_root 内") from None

    def _relative_to_path_root(self, path: Path) -> str:
        """返回相对 path_root 的 POSIX 路径；不做字符串前缀判断。"""
        try:
            return path.resolve().relative_to(self.path_root).as_posix()
        except ValueError:
            raise ValueError("关键帧路径越界") from None

    def _relative_to_project(self, path: Path) -> str:
        """manifest 路径优先相对项目根；不在项目内时退回 path_root 相对路径。"""
        try:
            return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
        except ValueError:
            return self._relative_to_path_root(path)

    # ---------- 对外接口 ----------
    def extract(
        self, video_path: str | Path, video_id: str, duration: float
    ) -> list[dict]:
        """
        返回 [{"timestamp": 20.0, "path": "data/frames/video_001/20.jpg"}, ...]

        指定 path_root 时，路径相对 path_root，例如 ``frames/video_001/20.jpg``。
        """
        if not isinstance(video_id, str) or re.fullmatch(
            VIDEO_ID_PATTERN, video_id
        ) is None:
            raise ValueError("video_id 不合法")

        video = Path(video_path)
        if not video.is_file():
            raise FileNotFoundError(f"视频文件不存在：{video}")
        if duration <= 0:
            raise ValueError(f"视频时长无效：{duration}")

        raw_out_dir = self.frame_root / video_id
        try:
            out_dir = raw_out_dir.resolve()
            out_dir.relative_to(self.frame_root)
            out_dir.relative_to(self.path_root)
        except ValueError:
            raise ValueError("关键帧输出目录越界") from None

        candidates = self._collect_timestamps(video, duration)

        # 先计算并校验所有计划写入的路径，再创建目录/清理旧帧。
        planned: list[tuple[float, Path, str, Path]] = []
        for index, ts in enumerate(candidates):
            final = out_dir / f"{int(ts)}.jpg"
            relative_path = self._relative_to_path_root(final)
            tmp = out_dir / f"_tmp_{index:04d}.jpg"
            self._relative_to_path_root(tmp)
            planned.append((ts, final, relative_path, tmp))

        # 所有路径校验通过后才允许创建目录；不删除已有有效帧。
        out_dir.mkdir(parents=True, exist_ok=True)

        frames: list[dict] = []
        seen_frame_ids: set[str] = set()
        kept_hashes: list[int] = []
        for old in sorted(out_dir.glob("*.jpg")):
            if len(frames) >= self.max_frames:
                break
            if not old.is_file() or old.stat().st_size <= 0:
                continue
            try:
                old_timestamp = round(float(old.stem), 3)
            except ValueError:
                continue
            frame_id = make_frame_id(old_timestamp)
            if frame_id in seen_frame_ids:
                continue
            seen_frame_ids.add(frame_id)
            frames.append(
                {
                    "frame_id": frame_id,
                    "timestamp": old_timestamp,
                    "path": self._relative_to_path_root(old),
                    "relative_path": self._relative_to_project(old),
                }
            )

        for ts, final, relative_path, tmp in planned:
            if len(frames) >= self.max_frames:
                break
            # 已存在且非空的同秒帧是有效帧，保留而不是覆盖。
            if final.exists() and final.is_file() and final.stat().st_size > 0:
                continue
            if not self._grab(video, ts, tmp):
                continue

            digest = self._dhash(tmp)
            if digest is not None and kept_hashes:
                if min(_hamming(digest, h) for h in kept_hashes) < self.hash_threshold:
                    tmp.unlink(missing_ok=True)  # 与已保留画面过于相似，丢弃
                    continue

            tmp.replace(final)
            if digest is not None:
                kept_hashes.append(digest)
            frame_id = make_frame_id(ts)
            if frame_id in seen_frame_ids:
                continue
            seen_frame_ids.add(frame_id)
            frames.append(
                {
                    "frame_id": frame_id,
                    "timestamp": round(float(ts), 3),
                    "path": relative_path,
                    "relative_path": self._relative_to_project(final),
                }
            )
        write_frame_manifest(out_dir, video_id, frames)
        return frames

    # ---------- 候选时间点 ----------
    def _collect_timestamps(self, video: Path, duration: float) -> list[float]:
        points: list[float] = [0.0]
        if self.detect_scene:
            points.extend(self._detect_scene_cuts(video))
        points.extend(self._fallback_grid(duration))

        points = [min(max(p, 0.0), max(duration - 0.1, 0.0)) for p in points]
        points.sort()

        merged: list[float] = []
        for p in points:  # 相邻过近的时间点合并
            if not merged or p - merged[-1] >= 1.0:
                merged.append(p)
        return merged

    def _detect_scene_cuts(self, video: Path) -> list[float]:
        """解析 ffmpeg 场景检测输出的 pts_time"""
        cmd = [
            self.ffmpeg,
            "-hide_banner",
            "-an",
            "-i",
            str(video),
            "-vf",
            f"select='gt(scene,{self.scene_threshold})',showinfo",
            "-f",
            "null",
            "-",
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore"
        )
        if result.returncode != 0:
            print(f"⚠ 场景检测失败，退化为定时抽帧：{result.stderr[-300:]}")
            return []
        return [float(m) for m in _PTS_PATTERN.findall(result.stderr or "")]

    def _fallback_grid(self, duration: float) -> list[float]:
        points = []
        t = 0.0
        while t < duration:
            points.append(t)
            t += self.interval
        return points

    # ---------- 抽帧与哈希 ----------
    def _grab(self, video: Path, ts: float, out_file: Path) -> bool:
        cmd = [
            self.ffmpeg,
            "-y",
            "-ss",
            f"{ts:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            f"scale={self.width}:-2",
            "-q:v",
            str(self.quality),
            str(out_file),
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore"
        )
        return result.returncode == 0 and out_file.is_file() and out_file.stat().st_size > 0

    def _dhash(self, image: Path) -> int | None:
        """
        9x8 灰度差分哈希，64 位整数，用于判断画面是否重复。

        只对画面上部 hash_crop 比例的区域做哈希：教学视频底部通常是字幕和讲师
        小窗，它们频繁变化但不代表课件翻页，参与哈希会导致同一页反复被保留。
        """
        crop = f"crop=iw:ih*{self.hash_height_ratio}:0:0,"
        cmd = [
            self.ffmpeg,
            "-v",
            "error",
            "-i",
            str(image),
            "-vf",
            f"{crop}scale=9:8,format=gray",
            "-f",
            "rawvideo",
            "-",
        ]
        out = subprocess.run(cmd, capture_output=True).stdout
        if not out or len(out) < 72:
            return None
        bits = 0
        for row in range(8):
            base = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if out[base + col] > out[base + col + 1] else 0)
        return bits

    @staticmethod
    def _clean(out_dir: Path) -> None:
        for old in out_dir.glob("*.jpg"):
            old.unlink(missing_ok=True)


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")