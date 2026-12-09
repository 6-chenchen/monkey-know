"""SlideDeck/manifest 和页面图片的安全持久化。"""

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
from app.core.schemas import VIDEO_ID_PATTERN
from app.core.slide_schemas import SlideDeck

MANIFEST_NAME = "manifest.json"
_PAGE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class SlideStorageError(MonkeyKnowError):
    code = "SLIDE_STORAGE_ERROR"


class SlideDeckNotFoundError(SlideStorageError):
    code = "SLIDES_NOT_FOUND"


class SlideDeckConflictError(SlideStorageError):
    code = "SLIDES_EXIST"


class SlideDeckSchemaError(SlideStorageError):
    code = "SLIDES_CORRUPT"


class SlideDeckIOError(SlideStorageError):
    code = "SLIDES_IO_ERROR"


class SlideStorage:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        slides_dir: str | Path | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.slides_dir = Path(
            slides_dir if slides_dir is not None else self.settings.slides_dir
        ).resolve()
        self.project_root = Path(self.settings.project_root).resolve()

    def _validate_video_id(self, video_id: str) -> None:
        if not isinstance(video_id, str) or re.fullmatch(
            VIDEO_ID_PATTERN, video_id
        ) is None:
            raise SlideDeckSchemaError("video_id 不合法")

    def deck_dir(self, video_id: str) -> Path:
        self._validate_video_id(video_id)
        path = (self.slides_dir / video_id).resolve()
        try:
            path.relative_to(self.slides_dir)
        except ValueError:
            raise SlideDeckSchemaError("幻灯片目录越界") from None
        return path

    def manifest_path(self, video_id: str) -> Path:
        return self.deck_dir(video_id) / MANIFEST_NAME

    def exists(self, video_id: str) -> bool:
        return self.manifest_path(video_id).is_file()

    def relative_image_path(self, image_path: Path) -> str:
        try:
            return image_path.resolve().relative_to(self.project_root).as_posix()
        except ValueError:
            raise SlideDeckSchemaError("幻灯片图片必须位于项目根目录内") from None

    def save(self, deck: SlideDeck, *, overwrite: bool = False) -> Path:
        try:
            validated = SlideDeck.model_validate(deck.model_dump())
        except ValidationError:
            raise SlideDeckSchemaError("SlideDeck 校验失败") from None

        manifest = self.manifest_path(validated.video_id)
        if manifest.exists() and not overwrite:
            raise SlideDeckConflictError(f"幻灯片数据已存在: {validated.video_id}")
        try:
            manifest.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise SlideDeckIOError("创建幻灯片目录失败") from None

        payload = validated.model_dump(mode="json")
        self._write_atomic(manifest, payload)
        return manifest

    def load(self, video_id: str) -> SlideDeck:
        path = self.manifest_path(video_id)
        if not path.is_file():
            raise SlideDeckNotFoundError(f"幻灯片数据不存在: {video_id}")
        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise SlideDeckSchemaError("幻灯片 manifest 编码不合法") from None
        except OSError:
            raise SlideDeckIOError("读取幻灯片 manifest 失败") from None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise SlideDeckSchemaError("幻灯片 manifest JSON 损坏") from None
        if not isinstance(data, dict) or data.get("video_id") != video_id:
            raise SlideDeckSchemaError("幻灯片 manifest video_id 不匹配")
        try:
            return SlideDeck.model_validate(data)
        except ValidationError:
            raise SlideDeckSchemaError("幻灯片 manifest Schema 校验失败") from None

    def resolve_image(self, video_id: str, page_id: str) -> Path:
        self._validate_video_id(video_id)
        if not isinstance(page_id, str) or _PAGE_ID_RE.fullmatch(page_id) is None:
            raise SlideDeckSchemaError("page_id 不合法")
        deck = self.load(video_id)
        page = next((item for item in deck.pages if item.page_id == page_id), None)
        if page is None:
            raise SlideDeckNotFoundError(f"页面不存在: {page_id}")
        image = (self.project_root / page.image_path).resolve()
        try:
            image.relative_to(self.slides_dir)
        except ValueError:
            raise SlideDeckSchemaError("页面图片路径越界") from None
        if not image.is_file():
            raise SlideDeckNotFoundError(f"页面图片不存在: {page_id}")
        return image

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
            raise SlideDeckIOError("写入幻灯片 manifest 失败") from None
