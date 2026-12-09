"""AnalysisDocument 的 JSON 持久化。

安全边界：
- video_id 复用 Schema 的 VIDEO_ID_PATTERN；
- 只允许访问 Settings.analyses_dir 下的 ``{video_id}.json``；
- 默认拒绝覆盖；
- 同目录临时文件 + fsync + os.replace 原子写入。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterator

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.errors import MonkeyKnowError
from app.core.schemas import AnalysisDocument, VIDEO_ID_PATTERN


class StorageError(MonkeyKnowError):
    """分析结果存储相关异常基类。"""

    code = "STORAGE_ERROR"


class StorageValidationError(StorageError):
    """document、video_id 或路径参数不合法。"""

    code = "STORAGE_VALIDATION"


class StorageNotFoundError(StorageError):
    """分析文件不存在。"""

    code = "STORAGE_NOT_FOUND"


class StorageCorruptError(StorageError):
    """JSON 文件损坏或编码不合法。"""

    code = "STORAGE_CORRUPT"


class StorageSchemaError(StorageError):
    """JSON 内容不符合 AnalysisDocument Schema。"""

    code = "STORAGE_SCHEMA"


class StorageVideoIdMismatchError(StorageError):
    """文件内 video_id 与请求的 video_id 不一致。"""

    code = "STORAGE_VIDEO_ID_MISMATCH"


class StorageConflictError(StorageError):
    """目标文件已存在，且未允许覆盖。"""

    code = "STORAGE_CONFLICT"


class StorageIOError(StorageError):
    """读取或写入分析文件失败。"""

    code = "STORAGE_IO"


class AnalysisStorage:
    """AnalysisDocument 的 JSON 文件存储。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.analyses_dir = Path(self.settings.analyses_dir).resolve()

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------

    def save(self, document: AnalysisDocument, *, overwrite: bool = False) -> Path:
        """保存 AnalysisDocument；默认不覆盖已有文件。"""
        if not isinstance(document, AnalysisDocument):
            raise StorageValidationError("document 必须是 AnalysisDocument")

        try:
            validated = AnalysisDocument.model_validate(document.model_dump())
        except ValidationError:
            raise StorageValidationError("AnalysisDocument 校验失败") from None

        video_id = validated.video_id
        path = self._path_for(video_id)
        if path.exists() and not overwrite:
            raise StorageConflictError(f"分析文件已存在: {video_id}")

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise StorageIOError(f"创建分析目录失败: {video_id}") from None
        payload = validated.model_dump(mode="json")
        self._write_atomic(path, payload, overwrite=overwrite)
        return path

    def load(self, video_id: str) -> AnalysisDocument:
        """按 video_id 读取并校验 AnalysisDocument。"""
        path = self._path_for(video_id)
        if not path.is_file():
            raise StorageNotFoundError(f"分析文件不存在: {video_id}")

        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise StorageCorruptError(f"分析文件编码不合法: {video_id}") from None
        except OSError:
            raise StorageIOError(f"读取分析文件失败: {video_id}") from None

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise StorageCorruptError(f"分析 JSON 损坏: {video_id}") from None

        if not isinstance(data, dict):
            raise StorageSchemaError(f"分析 JSON 顶层必须是对象: {video_id}")
        if data.get("video_id") != video_id:
            raise StorageVideoIdMismatchError(
                f"文件中的 video_id 与请求不一致: {video_id}"
            )

        try:
            return AnalysisDocument.model_validate(data)
        except ValidationError:
            raise StorageSchemaError(
                f"分析 JSON 不符合 AnalysisDocument Schema: {video_id}"
            ) from None

    def exists(self, video_id: str) -> bool:
        """判断对应分析文件是否存在。"""
        return self._path_for(video_id).is_file()

    def iter_documents(self) -> Iterator[AnalysisDocument]:
        """遍历可读取的分析文件；单个损坏文件被安全跳过。"""
        if not self.analyses_dir.is_dir():
            return
        for path in sorted(self.analyses_dir.glob("*.json")):
            video_id = path.stem
            try:
                yield self.load(video_id)
            except Exception:
                # 损坏、编码错误、Schema 不符或权限问题不能拖垮全局检索。
                continue

    # ------------------------------------------------------------------
    # 路径与写入
    # ------------------------------------------------------------------

    def _path_for(self, video_id: str) -> Path:
        _validate_video_id(video_id)
        base = self.analyses_dir
        path = (base / f"{video_id}.json").resolve()
        if path.parent != base:
            raise StorageValidationError("分析文件路径越界")
        return path

    def _write_atomic(
        self,
        path: Path,
        payload: dict[str, Any],
        *,
        overwrite: bool,
    ) -> None:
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

            if not overwrite and path.exists():
                raise StorageConflictError(f"分析文件已存在: {path.stem}")

            os.replace(temp_path, path)
            temp_path = None
        except StorageError:
            self._cleanup_temp(temp_path)
            raise
        except OSError:
            self._cleanup_temp(temp_path)
            raise StorageIOError(f"写入分析文件失败: {path.stem}") from None
        except Exception:
            self._cleanup_temp(temp_path)
            raise StorageIOError(f"写入分析文件失败: {path.stem}") from None

    @staticmethod
    def _cleanup_temp(temp_path: Path | None) -> None:
        if temp_path is None:
            return
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _validate_video_id(video_id: str) -> None:
    if not isinstance(video_id, str) or re.fullmatch(VIDEO_ID_PATTERN, video_id) is None:
        raise StorageValidationError("video_id 不合法")
