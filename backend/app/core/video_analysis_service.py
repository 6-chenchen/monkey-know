"""视频处理 + AI 分析 + JSON 存储的集成服务。

不修改队友视频模块；通过一次 VideoProcessor 获取 VideoInfo，直接调用
Transcriber/FrameExtractor，避免 run_pipeline 内部无法返回真实时长而导致的
重复 ffprobe。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from app.core.ai_service import AIAnalysisService
from app.core.config import Settings, get_settings
from app.core.errors import MonkeyKnowError
from app.core.frame_extractor import FrameExtractor
from app.core.schemas import (
    AnalysisDocument,
    Transcript,
    VIDEO_ID_PATTERN,
)
from app.core.storage import AnalysisStorage, StorageConflictError
from app.core.transcriber import Transcriber
from app.core.transcript import normalize_transcript
from app.core.video_processor import VideoInfo, VideoProcessor


SUPPORTED_VIDEO_SUFFIXES = {
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".flv",
    ".webm",
    ".ts",
    ".m4v",
}


class VideoAnalysisError(MonkeyKnowError):
    """视频分析集成层业务异常基类。"""

    code = "VIDEO_ANALYSIS_ERROR"


class VideoInputError(VideoAnalysisError):
    """视频 ID、文件、格式或音轨不满足分析条件。"""

    code = "VIDEO_INPUT_ERROR"


class VideoTranscriptEmptyError(VideoAnalysisError):
    """视频没有可用语音片段。"""

    code = "VIDEO_TRANSCRIPT_EMPTY"


class VideoAnalysisService:
    """把视频处理、AI 分析、JSON 存储串成一个同步流程。"""

    def __init__(
        self,
        settings: Settings | None = None,
        ai_service: Any | None = None,
        storage: Any | None = None,
        *,
        video_processor: Any | None = None,
        transcriber_factory: Callable[[], Any] | None = None,
        frame_extractor: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.ai_service = ai_service or AIAnalysisService(settings=self.settings)
        self.storage = storage or AnalysisStorage(settings=self.settings)

        # 默认组件跟随 Settings；显式注入的组件保持优先。
        self.video_processor = video_processor or VideoProcessor(
            audio_out_dir=self.settings.transcripts_dir / "audio"
        )
        self.transcriber_factory = transcriber_factory
        # 默认复用同一个 Transcriber；显式 factory 保持“每次 analyze 调用一次”的语义。
        self._transcriber = (
            None
            if transcriber_factory is not None
            else Transcriber(model_root=self.settings.models_dir)
        )
        self.frame_extractor = frame_extractor or FrameExtractor(
            frame_root=self.settings.frames_dir,
            path_root=self.settings.data_dir,
        )

        self.last_video_info: VideoInfo | None = None
        self.last_transcript: Transcript | None = None
        self.last_frames: list[dict] = []
        self.last_document: AnalysisDocument | None = None
        self.last_storage_path: Path | None = None

    def analyze_video(
        self,
        video_path: str | Path,
        video_id: str,
        *,
        overwrite: bool = False,
    ) -> AnalysisDocument:
        """处理一个视频并返回已保存到 JSON 存储的 AnalysisDocument。"""
        self.last_video_info = None
        self.last_transcript = None
        self.last_frames = []
        self.last_document = None
        self.last_storage_path = None

        # 1. 任何路径拼接/视频处理前校验 ID。
        _validate_video_id(video_id)

        path = Path(video_path)
        if not path.is_file():
            raise VideoInputError("视频文件不存在")
        if path.suffix.lower() not in SUPPORTED_VIDEO_SUFFIXES:
            raise VideoInputError(f"不支持的视频格式: {path.suffix or '<无扩展名>'}")

        # 1.5 已有结果时在 ffmpeg/Whisper/AI 之前拒绝；save() 内部仍保留冲突检查。
        if not overwrite and self.storage.exists(video_id):
            raise StorageConflictError(f"分析文件已存在: {video_id}")

        # 2. 只 probe 一次。
        info = self.video_processor.get_video_info(path)
        if info.duration <= 0:
            raise VideoInputError("视频时长无效")
        if not info.has_audio:
            raise VideoInputError("视频没有音轨")
        self.last_video_info = info

        # 3. 现有视频模块处理：音频 → 转录 → 关键帧。
        audio_path = self.video_processor.extract_audio(path, video_id)
        transcriber = (
            self.transcriber_factory()
            if self.transcriber_factory is not None
            else self._transcriber
        )
        assert transcriber is not None
        segments = transcriber.transcribe(audio_path)
        language = _detected_language(getattr(transcriber, "last_info", None))

        # 关键帧独立于 AI，先保留；即使空转录也不删除。
        self.last_frames = self.frame_extractor.extract(
            path, video_id, info.duration
        )

        if not segments:
            raise VideoTranscriptEmptyError("视频没有可用语音片段")

        # 4. 归一化为 Transcript；真实时长/语言一并带入。
        raw_transcript = {
            "video_id": video_id,
            "language": language,
            "duration_sec": info.duration,
            "segments": segments,
        }
        transcript = normalize_transcript(raw_transcript)
        self.last_transcript = transcript

        # 5. AI 分析；失败不会进入存储。
        document = self.ai_service.analyze(
            transcript,
            source_duration_sec=info.duration,
        )

        # 6. AI 成功后才保存；保存成功后才发布 last_document/last_storage_path。
        storage_path = self.storage.save(
            document,
            overwrite=overwrite,
        )
        self.last_document = document
        self.last_storage_path = storage_path
        return document


def _validate_video_id(video_id: str) -> None:
    if not isinstance(video_id, str) or re.fullmatch(VIDEO_ID_PATTERN, video_id) is None:
        raise VideoInputError("video_id 不合法")


def _detected_language(last_info: Any) -> str | None:
    if not isinstance(last_info, dict):
        return None
    value = last_info.get("detected_language")
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    return value if len(value) <= 16 else None
