"""视频处理 + AI 分析 + JSON 存储的集成服务。

不修改队友视频模块；通过一次 VideoProcessor 获取 VideoInfo，直接调用
Transcriber/FrameExtractor，避免 run_pipeline 内部无法返回真实时长而导致的
重复 ffprobe。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from app.core.ai_service import AIAnalysisService
from app.core.config import Settings, get_settings
from app.core.errors import MonkeyKnowError
from app.core.frame_extractor import FrameExtractor
from app.core.math_asr_terms import WHISPER_INITIAL_PROMPT
from app.core.schemas import (
    AnalysisDocument,
    Transcript,
    VIDEO_ID_PATTERN,
)
from app.core.storage import AnalysisStorage, StorageConflictError
from app.core.transcriber import Transcriber
from app.core.transcript import load_transcript_payload, normalize_transcript
from app.core.transcript_anomaly import TranscriptAnomaly, find_transcript_anomalies
from app.core.transcript_storage import TranscriptStorage
from app.core.video_processor import VideoInfo, VideoProcessor

logger = logging.getLogger(__name__)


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
        transcript_storage: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.ai_service = ai_service or AIAnalysisService(settings=self.settings)
        self.storage = storage or AnalysisStorage(settings=self.settings)
        self.transcript_storage = transcript_storage or TranscriptStorage(
            settings=self.settings
        )

        # 默认组件跟随 Settings；显式注入的组件保持优先。
        self.video_processor = video_processor or VideoProcessor(
            audio_out_dir=self.settings.transcripts_dir / "audio"
        )
        self.transcriber_factory = transcriber_factory
        # 默认复用同一个 Transcriber；显式 factory 保持“每次 analyze 调用一次”的语义。
        if transcriber_factory is not None:
            self._transcriber = None
        else:
            self._transcriber = Transcriber(model_root=self.settings.models_dir)
            # Set after construction for compatibility with injected/legacy
            # Transcriber-shaped objects that only accept model_root.
            self._transcriber.initial_prompt = WHISPER_INITIAL_PROMPT
            configured_model_path = getattr(self.settings, "whisper_model_dir", None)
            if configured_model_path is not None:
                self._transcriber.model_path = configured_model_path
        self.frame_extractor = frame_extractor or FrameExtractor(
            frame_root=self.settings.frames_dir,
            path_root=self.settings.data_dir,
        )

        self.last_video_info: VideoInfo | None = None
        self.last_transcript: Transcript | None = None
        self.last_frames: list[dict] = []
        self.last_document: AnalysisDocument | None = None
        self.last_storage_path: Path | None = None
        self.last_anomalies: list[TranscriptAnomaly] = []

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
        self.last_anomalies = []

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

        # 5. AI 前先持久化转录；AI 失败时仍可复用，不依赖 Whisper。
        self.transcript_storage.save(transcript, overwrite=True)
        self._refresh_anomalies(transcript)

        # 6. AI 分析；失败不会进入 AnalysisDocument 存储。
        document = self.ai_service.analyze(
            transcript,
            source_duration_sec=info.duration,
        )

        # 7. AI 成功后保存 AnalysisDocument，并发布最后结果。
        storage_path = self.storage.save(
            document,
            overwrite=overwrite,
        )
        self.last_document = document
        self.last_storage_path = storage_path
        return document

    def _refresh_anomalies(self, transcript: Transcript) -> None:
        """Compute review hints without ever failing the transcription flow."""
        try:
            self.last_anomalies = find_transcript_anomalies(transcript)
        except Exception:
            logger.exception("转录术语异常检查失败，已跳过，不影响转录")
            self.last_anomalies = []

    def analyze_transcript(
        self,
        transcript: Transcript | Mapping[str, Any],
        *,
        source_duration_sec: float | None = None,
        overwrite: bool = False,
    ) -> AnalysisDocument:
        """从已有转录直接分析，跳过视频解码、音频提取、Whisper 和关键帧。"""
        self.last_video_info = None
        self.last_transcript = None
        self.last_frames = []
        self.last_document = None
        self.last_storage_path = None
        self.last_anomalies = []

        if not isinstance(transcript, Transcript):
            try:
                transcript = load_transcript_payload(
                    transcript,
                    source_duration_sec=source_duration_sec,
                )
            except Exception as exc:
                raise VideoInputError(f"转录输入不合法: {exc}") from None

        _validate_video_id(transcript.video_id)
        if source_duration_sec is None:
            source_duration_sec = transcript.duration_sec
        if source_duration_sec is None or source_duration_sec <= 0:
            raise VideoInputError("无法确定有效视频时长")

        # 手工数据最后一段可能略超出视频时长；只在分析副本中裁剪，不改原文件。
        if transcript.duration_sec is None or transcript.duration_sec > source_duration_sec:
            transcript = _clip_transcript(transcript, source_duration_sec)
        elif any(segment.end > source_duration_sec for segment in transcript.segments):
            transcript = _clip_transcript(transcript, source_duration_sec)

        if not overwrite and self.storage.exists(transcript.video_id):
            raise StorageConflictError(f"分析文件已存在: {transcript.video_id}")

        self.last_transcript = transcript

        # 先持久化转录；AI 失败时仍保留有效 Transcript，重试无需 Whisper。
        self.transcript_storage.save(transcript, overwrite=True)
        self._refresh_anomalies(transcript)

        document = self.ai_service.analyze(
            transcript,
            source_duration_sec=source_duration_sec,
        )
        storage_path = self.storage.save(document, overwrite=overwrite)
        self.last_document = document
        self.last_storage_path = storage_path
        return document


def _clip_transcript(transcript: Transcript, duration: float) -> Transcript:
    """把超出视频时长的片段结束时间裁剪到视频时长，保留原文与 id。"""
    segments = []
    for segment in transcript.segments:
        if segment.start >= duration:
            continue
        end = min(segment.end, duration)
        if end < segment.start:
            continue
        segments.append(segment.model_copy(update={"end": end}))
    if not segments:
        raise VideoInputError("转录片段全部超出视频时长")
    return transcript.model_copy(
        update={"segments": segments, "duration_sec": duration}
    )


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
