"""规范化 Transcript 的 JSON 持久化与读取。"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.errors import MonkeyKnowError
from app.core.schemas import Transcript, VIDEO_ID_PATTERN


class TranscriptStorageError(MonkeyKnowError):
    code = "TRANSCRIPT_STORAGE_ERROR"


class TranscriptStorageNotFoundError(TranscriptStorageError):
    code = "TRANSCRIPT_NOT_FOUND"


class TranscriptStorageConflictError(TranscriptStorageError):
    code = "TRANSCRIPT_STORAGE_CONFLICT"


class TranscriptStorageSchemaError(TranscriptStorageError):
    code = "TRANSCRIPT_STORAGE_SCHEMA"


class TranscriptStorageIOError(TranscriptStorageError):
    code = "TRANSCRIPT_STORAGE_IO"


class TranscriptStorage:
    """保存 ``data/transcripts/{video_id}.json``，不触碰音频目录或手工文件。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.transcripts_dir = Path(self.settings.transcripts_dir).resolve()

    def _path_for(self, video_id: str) -> Path:
        if not isinstance(video_id, str) or re.fullmatch(
            VIDEO_ID_PATTERN, video_id
        ) is None:
            raise TranscriptStorageError("video_id 不合法")
        path = (self.transcripts_dir / f"{video_id}.json").resolve()
        if path.parent != self.transcripts_dir:
            raise TranscriptStorageError("转录文件路径越界")
        return path

    def exists(self, video_id: str) -> bool:
        return self._path_for(video_id).is_file()

    def save(
        self,
        transcript: Transcript,
        *,
        overwrite: bool = True,
    ) -> Path:
        if not isinstance(transcript, Transcript):
            raise TranscriptStorageSchemaError("transcript 必须是 Transcript")
        try:
            validated = Transcript.model_validate(transcript.model_dump())
        except ValidationError:
            raise TranscriptStorageSchemaError("Transcript 校验失败") from None

        path = self._path_for(validated.video_id)
        if path.exists() and not overwrite:
            raise TranscriptStorageConflictError(
                f"转录文件已存在: {validated.video_id}"
            )
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise TranscriptStorageIOError("创建转录目录失败") from None

        payload = validated.model_dump(mode="json")
        self._write_atomic(path, payload)
        return path

    def load(self, video_id: str) -> Transcript:
        path = self._path_for(video_id)
        if not path.is_file():
            raise TranscriptStorageNotFoundError(f"转录文件不存在: {video_id}")
        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise TranscriptStorageSchemaError("转录文件编码不合法") from None
        except OSError:
            raise TranscriptStorageIOError("读取转录文件失败") from None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise TranscriptStorageSchemaError("转录 JSON 损坏") from None
        if not isinstance(data, dict) or data.get("video_id") != video_id:
            raise TranscriptStorageSchemaError("转录文件 video_id 不匹配")
        try:
            return Transcript.model_validate(data)
        except ValidationError:
            raise TranscriptStorageSchemaError("转录文件 Schema 校验失败") from None

    def _write_atomic(self, path: Path, payload: dict[str, Any]) -> None:
        temp_path: Path | None = None
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{path.stem}.",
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
        except OSError:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise TranscriptStorageIOError("写入转录文件失败") from None
