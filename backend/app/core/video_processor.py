# -*- coding: utf-8 -*-
"""视频基础处理：读取视频基本信息（时长/分辨率）+ 使用 FFmpeg 提取音频。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path


def resolve_project_root() -> Path:
    """
    解析项目根目录，避免写死目录层级（把 core 挪到别的路径也能正常工作）。

    优先级：
    1. 环境变量 MONKEY_KNOW_ROOT
    2. 从本文件向上找，第一个含 requirements.txt 或 data 目录的祖先目录
    3. 当前工作目录
    """
    env_root = os.environ.get("MONKEY_KNOW_ROOT")
    if env_root and Path(env_root).is_dir():
        return Path(env_root).resolve()

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "requirements.txt").is_file() or (parent / "data").is_dir():
            return parent
    return Path.cwd().resolve()


PROJECT_ROOT = resolve_project_root()

# ffmpeg 未进 PATH 时的兜底路径
_FFMPEG_FALLBACKS = [
    str(PROJECT_ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"),
    r"D:\course-ai-tools\ffmpeg.exe",
]


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for p in _FFMPEG_FALLBACKS:
        if Path(p).is_file():
            return p
    raise RuntimeError("未找到 ffmpeg，请确认已安装并加入 PATH")


def find_ffprobe() -> str | None:
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    for p in _FFMPEG_FALLBACKS:
        cand = Path(p).with_name("ffprobe.exe")
        if cand.is_file():
            return str(cand)
    return None


@dataclass
class VideoInfo:
    """视频基本信息"""

    duration: float  # 时长（秒）
    width: int  # 宽（像素）
    height: int  # 高（像素）
    fps: float  # 帧率
    has_audio: bool  # 是否含音轨
    size_mb: float  # 文件大小（MB）

    def to_dict(self) -> dict:
        return asdict(self)


def _parse_fps(raw: str) -> float:
    """'30000/1001' -> 29.97"""
    try:
        if "/" in raw:
            num, den = raw.split("/", 1)
            return round(float(num) / float(den), 3) if float(den) else 0.0
        return round(float(raw), 3)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _pick_fps(video_stream: dict) -> float:
    """
    取一个可信的帧率。

    部分容器（尤其是分段合成的 mp4）会给出 r_frame_rate=90000/1 这类异常值，
    因此优先用 avg_frame_rate；两者都不可信时再退回 25.0。
    """
    for key in ("avg_frame_rate", "r_frame_rate"):
        fps = _parse_fps(str(video_stream.get(key) or "0"))
        if 1.0 <= fps <= 240.0:
            return fps
    return 25.0


class VideoProcessor:
    """视频读取与音频提取"""

    def __init__(self, audio_out_dir: str | Path | None = None):
        self.ffmpeg = find_ffmpeg()
        self.ffprobe = find_ffprobe()
        self.audio_out_dir = Path(
            audio_out_dir or PROJECT_ROOT / "data" / "transcripts" / "audio"
        )

    # ---------- 基本信息 ----------
    def get_video_info(self, video_path: str | Path) -> VideoInfo:
        path = Path(video_path)
        self._check_file(path)

        if self.ffprobe:
            info = self._probe_by_ffprobe(path)
        else:
            info = self._probe_by_av(path)  # ffprobe 缺失时的等价实现

        info.size_mb = round(path.stat().st_size / 1024 / 1024, 2)
        return info

    def _probe_by_ffprobe(self, path: Path) -> VideoInfo:
        cmd = [
            self.ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
        out = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", check=True
        )
        raw = json.loads(out.stdout or "{}")
        streams = raw.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        if video is None:
            raise ValueError(f"文件中没有视频流：{path}")

        return VideoInfo(
            duration=float((raw.get("format") or {}).get("duration") or 0.0),
            width=int(video.get("width") or 0),
            height=int(video.get("height") or 0),
            # 优先 avg_frame_rate：部分视频的 r_frame_rate 是异常值（如 90000/1）
            fps=_pick_fps(video),
            has_audio=any(s.get("codec_type") == "audio" for s in streams),
            size_mb=0.0,
        )

    def _probe_by_av(self, path: Path) -> VideoInfo:
        """ffprobe 不可用时，用 PyAV（faster-whisper 自带依赖）读取同样的信息"""
        import av

        with av.open(str(path)) as container:
            vstream = next((s for s in container.streams if s.type == "video"), None)
            if vstream is None:
                raise ValueError(f"文件中没有视频流：{path}")
            duration = (
                float(container.duration / av.time_base) if container.duration else 0.0
            )
            fps = round(float(vstream.average_rate), 3) if vstream.average_rate else 0.0
            return VideoInfo(
                duration=duration,
                width=int(vstream.codec_context.width),
                height=int(vstream.codec_context.height),
                fps=fps,
                has_audio=any(s.type == "audio" for s in container.streams),
                size_mb=0.0,
            )

    # ---------- 音频提取 ----------
    def extract_audio(self, video_path: str | Path, video_id: str) -> Path:
        """提取音频为 16kHz 单声道 wav，返回音频文件路径"""
        path = Path(video_path)
        self._check_file(path)
        self.audio_out_dir.mkdir(parents=True, exist_ok=True)
        audio_path = self.audio_out_dir / f"{video_id}.wav"

        cmd = [
            self.ffmpeg,
            "-y",
            "-i",
            str(path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(audio_path),
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore"
        )
        if result.returncode != 0 or not audio_path.is_file():
            raise RuntimeError(f"提取音频失败：\n{result.stderr[-1500:]}")
        return audio_path

    # ---------- 校验 ----------
    @staticmethod
    def _check_file(path: Path) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"视频文件不存在：{path}")
        if path.suffix.lower() not in {
            ".mp4",
            ".mkv",
            ".mov",
            ".avi",
            ".flv",
            ".webm",
            ".ts",
            ".m4v",
        }:
            raise ValueError(f"暂不支持的视频格式：{path.suffix}")