"""Persistent video catalog and safe per-video deletion.

The catalog lives beside the videos (``data/videos/index.json``) and is
ignored by Git.  It stores only video metadata plus derived-data flags;
derived flags are recomputed from the filesystem on every catalog read.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import Settings
from app.core.schemas import VIDEO_ID_PATTERN


SCHEMA_VERSION = "1.0"
INDEX_NAME = "index.json"


class VideoCatalogError(Exception):
    code = "VIDEO_CATALOG_ERROR"


class VideoNotFoundError(VideoCatalogError):
    code = "VIDEO_NOT_FOUND"


class VideoAmbiguousError(VideoCatalogError):
    code = "VIDEO_AMBIGUOUS"


class VideoCatalogIOError(VideoCatalogError):
    code = "VIDEO_CATALOG_IO"


class VideoCatalogSchemaError(VideoCatalogError):
    code = "VIDEO_CATALOG_SCHEMA"


class VideoMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    video_id: str = Field(pattern=VIDEO_ID_PATTERN)
    filename: str = Field(min_length=1)
    size_bytes: int = Field(ge=0)
    uploaded_at: datetime
    duration_seconds: float | None = Field(default=None, ge=0)
    format: str = ""
    status: Literal["available", "missing", "deleting"] = "available"
    has_transcript: bool = False
    has_frames: bool = False
    has_analysis: bool = False
    has_exports: bool = False

    @field_validator("uploaded_at")
    @classmethod
    def _timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


@dataclass(frozen=True)
class CatalogListResult:
    items: list[VideoMetadata]
    warnings: list[str]


@dataclass(frozen=True)
class VideoDeleteResult:
    video_id: str
    status: Literal["deleted", "partial"]
    deleted: list[str]
    not_deleted: list[str]
    errors: list[str]
    preserved: list[str]


class DeletionTask(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    schema_version: str = "1.0"
    video_id: str = Field(pattern=VIDEO_ID_PATTERN)
    status: Literal["deleting"] = "deleting"
    created_at: datetime
    updated_at: datetime
    targets: list[str] = Field(default_factory=list)
    preserved: list[str] = Field(default_factory=list)
    deleted: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class ExportPlan:
    owned: list[Path]
    preserved: list[Path]
    reasons: list[str]


def _video_ids_from_dir(videos_dir: Path) -> set[str]:
    ids: set[str] = set()
    if not videos_dir.is_dir():
        return ids
    for path in videos_dir.iterdir():
        if not path.is_file():
            continue
        if path.suffix.lower() not in {
            ".mp4", ".mkv", ".mov", ".avi", ".flv", ".webm", ".ts", ".m4v"
        }:
            continue
        try:
            _validate_video_id(path.stem)
        except VideoCatalogError:
            continue
        ids.add(path.stem)
    return ids


def _analysis_export_owners(analyses_dir: Path) -> dict[str, set[str]]:
    owners: dict[str, set[str]] = {}
    if not analyses_dir.is_dir():
        return owners
    try:
        from app.core.ppt_builder import default_output_name
        from app.core.schemas import AnalysisDocument
    except Exception:
        return owners
    for path in analyses_dir.glob("*.json"):
        try:
            document = AnalysisDocument.model_validate(
                json.loads(path.read_text(encoding="utf-8"))
            )
            name = default_output_name(document)
        except Exception:
            continue
        owners.setdefault(name, set()).add(document.video_id)
    return owners


def build_export_plan(
    exports_dir: Path,
    video_id: str,
    analyses_dir: Path | None,
    videos_dir: Path | None,
    *,
    document: Any | None = None,
) -> ExportPlan:
    """Compute exactly-owned and deliberately-preserved exports.

    A title-derived name is owned only if:
    - it comes from the target video_id's AnalysisDocument;
    - it is unique across all readable AnalysisDocuments;
    - it does not start with another existing video_id + "-".
    """
    _validate_video_id(video_id)
    exports = Path(exports_dir)
    analyses = Path(analyses_dir) if analyses_dir is not None else None
    videos = Path(videos_dir) if videos_dir is not None else None
    if not exports.is_dir():
        return ExportPlan([], [], [])

    exact = {
        f"{video_id}.docx",
        f"{video_id}.pptx",
        f"{video_id}-original-slides.pptx",
    }
    owners = _analysis_export_owners(analyses) if analyses is not None else {}
    other_ids = _video_ids_from_dir(videos) - {video_id} if videos is not None else set()

    candidates: set[str] = set()
    if document is not None and getattr(document, "video_id", None) == video_id:
        try:
            from app.core.ppt_builder import default_output_name

            candidates.add(default_output_name(document))
        except Exception:
            pass
    for name, owner_ids in owners.items():
        if video_id in owner_ids:
            candidates.add(name)

    owned: list[Path] = []
    preserved: list[Path] = []
    reasons: list[str] = []
    prefix = f"{video_id}-"
    for path in exports.iterdir():
        if not path.is_file():
            continue
        name = path.name
        if name in exact:
            owned.append(path)
            continue
        if name not in candidates:
            if name.startswith(prefix) and path.suffix.lower() in {".docx", ".pptx"}:
                preserved.append(path)
                reasons.append(f"unconfirmed_export:{name}")
            continue
        if owners.get(name) != {video_id}:
            preserved.append(path)
            reasons.append(f"ambiguous_owner:{name}")
            continue
        if any(name.startswith(f"{other}-") for other in other_ids):
            preserved.append(path)
            reasons.append(f"other_video_prefix:{name}")
            continue
        owned.append(path)
    return ExportPlan(sorted(owned), sorted(preserved), reasons)


_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


class VideoCatalog:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.videos_dir = Path(settings.videos_dir).resolve()
        self.transcripts_dir = Path(settings.transcripts_dir).resolve()
        self.frames_dir = Path(settings.frames_dir).resolve()
        self.analyses_dir = Path(settings.analyses_dir).resolve()
        self.exports_dir = Path(settings.exports_dir).resolve()
        self.slides_dir = Path(settings.slides_dir).resolve()
        self.slides_v2_dir = Path(settings.slides_v2_dir).resolve()
        self.index_path = self.videos_dir / INDEX_NAME
        self.deletions_dir = self.videos_dir / "deletions"
        self._lock = _lock_for(self.index_path)

    # ------------------------------------------------------------------
    # Read/list
    # ------------------------------------------------------------------
    def list_videos(self) -> CatalogListResult:
        with self._lock:
            warnings: list[str] = []
            entries, index_warnings = self._read_index()
            warnings.extend(index_warnings)
            files = self._video_files()
            deleting_ids = self._deletion_ids()
            by_id = {entry.video_id: entry for entry in entries}

            # Drop invalid/duplicate entries are handled in _read_index.
            for video_id, paths in files.items():
                if video_id not in by_id:
                    by_id[video_id] = self._entry_from_file(
                        video_id, paths[0], probe=True
                    )
                    warnings.append(f"发现未登记视频并已补齐元数据：{video_id}")

            for video_id, entry in list(by_id.items()):
                paths = files.get(video_id)
                if not paths:
                    by_id[video_id] = entry.model_copy(
                        update={"status": "missing", "has_transcript": False,
                                "has_frames": False, "has_analysis": False,
                                "has_exports": False}
                    )
                else:
                    by_id[video_id] = self._with_current_state(entry, paths[0])
                if video_id in deleting_ids:
                    by_id[video_id] = by_id[video_id].model_copy(
                        update={"status": "deleting"}
                    )

            items = sorted(
                by_id.values(),
                key=lambda item: (-item.uploaded_at.timestamp(), item.video_id),
            )
            # Persist discovered/refreshed entries so restart can recover them.
            self._write_index(items)
            return CatalogListResult(items=items, warnings=warnings)

    def get_video(self, video_id: str) -> VideoMetadata:
        _validate_video_id(video_id)
        result = self.list_videos()
        for item in result.items:
            if item.video_id == video_id and item.status in {"available", "deleting"}:
                return item
        raise VideoNotFoundError(f"视频不存在：{video_id}")

    def is_deleting(self, video_id: str) -> bool:
        _validate_video_id(video_id)
        return self._read_deletion_task(video_id) is not None

    # ------------------------------------------------------------------
    # Upload registration
    # ------------------------------------------------------------------
    def register_upload(
        self,
        video_id: str,
        filename: str,
        size_bytes: int,
        video_path: Path,
    ) -> VideoMetadata:
        _validate_video_id(video_id)
        path = Path(video_path).resolve()
        try:
            path.relative_to(self.videos_dir)
        except ValueError:
            raise VideoCatalogSchemaError("上传视频路径越界") from None
        entry = self._entry_from_file(
            video_id,
            path,
            filename=Path(filename).name,
            size_bytes=size_bytes,
            probe=True,
        )
        with self._lock:
            entries, warnings = self._read_index()
            by_id = {item.video_id: item for item in entries}
            by_id[video_id] = entry
            self._write_index(list(by_id.values()))
        return entry

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------
    def delete_video(self, video_id: str) -> VideoDeleteResult:
        _validate_video_id(video_id)
        with self._lock:
            files = self._video_files()
            matches = list(files.get(video_id, []))
            if len(matches) > 1:
                raise VideoAmbiguousError(
                    f"同一 video_id 存在多个视频文件：{video_id}"
                )
            task = self._read_deletion_task(video_id)
            if task is None and not matches:
                targets, preserved = self._deletion_targets(video_id)
                # A lost tombstone can be recovered only when at least one
                # exact, safely-owned derived path still exists. Ambiguous
                # exports are preserved and do not trigger recovery.
                if not any(path.exists() or path.is_symlink() for path, _ in targets):
                    raise VideoNotFoundError(f"视频不存在：{video_id}")
            else:
                targets, preserved = self._deletion_targets(video_id)
            if task is None:
                now = datetime.now(timezone.utc)
                task = DeletionTask(
                    video_id=video_id,
                    created_at=now,
                    updated_at=now,
                    targets=[self._display_path(path) for path, _ in targets],
                    preserved=[self._display_path(path) for path in preserved],
                )
                self._write_deletion_task(task)

            # Delete derived data first and the original video last. The
            # tombstone remains until the index update and all targets succeed.
            deleted: list[str] = []
            not_deleted: list[str] = []
            errors: list[str] = []

            def delete_targets(items: list[tuple[Path, str]]) -> None:
                for path, label in items:
                    if not path.exists() and not path.is_symlink():
                        continue
                    try:
                        self._ensure_owned(path)
                        if path.is_symlink():
                            raise VideoCatalogError("拒绝删除符号链接")
                        if path.is_dir():
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                        deleted.append(f"{label}:{self._display_path(path)}")
                    except Exception as exc:  # noqa: BLE001
                        not_deleted.append(f"{label}:{self._display_path(path)}")
                        errors.append(f"{label}:{type(exc).__name__}")
                        # Stop before the original video is touched. A retry
                        # can continue from the persistent tombstone.
                        break

            delete_targets(targets)

            # Re-scan once immediately before finalize so a derivation created
            # during the first pass is not silently orphaned.
            if not errors:
                refresh_targets, preserved = self._deletion_targets(video_id)
                refresh_paths = {path for path, _ in refresh_targets}
                initial_paths = {path for path, _ in targets}
                new_items = [
                    (path, label)
                    for path, label in refresh_targets
                    if path not in initial_paths and path in refresh_paths
                ]
                if new_items:
                    delete_targets(new_items)
                    targets = targets + new_items

            task = task.model_copy(
                update={
                    "updated_at": datetime.now(timezone.utc),
                    "targets": [self._display_path(path) for path, _ in targets],
                    "preserved": [self._display_path(path) for path in preserved],
                    "deleted": deleted,
                    "errors": errors,
                }
            )
            self._write_deletion_task(task)

            if errors:
                return VideoDeleteResult(
                    video_id=video_id,
                    status="partial",
                    deleted=deleted,
                    not_deleted=not_deleted,
                    errors=errors,
                    preserved=task.preserved,
                )

            # Remove metadata only after every target succeeded. A missing
            # index is rebuilt from real files; a corrupt existing index is
            # never treated as empty.
            try:
                if self.index_path.is_file():
                    entries = self._read_index_strict()
                else:
                    entries = [
                        self._entry_from_file(paths[0].stem, paths[0], probe=False)
                        for other_id, paths in self._video_files().items()
                        if other_id != video_id
                    ]
                remaining = [item for item in entries if item.video_id != video_id]
                self._write_index(remaining)
                self._delete_deletion_task(video_id)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"metadata:{type(exc).__name__}")
                task = task.model_copy(update={"errors": errors})
                try:
                    self._write_deletion_task(task)
                except Exception:
                    pass
                return VideoDeleteResult(
                    video_id=video_id,
                    status="partial",
                    deleted=deleted,
                    not_deleted=not_deleted,
                    errors=errors,
                    preserved=task.preserved,
                )

            return VideoDeleteResult(
                video_id=video_id,
                status="deleted",
                deleted=deleted,
                not_deleted=not_deleted,
                errors=[],
                preserved=task.preserved,
            )

    # ------------------------------------------------------------------
    # Deletion task and targets
    # ------------------------------------------------------------------
    def _deletion_targets(self, video_id: str) -> tuple[list[tuple[Path, str]], list[Path]]:
        targets: list[tuple[Path, str]] = [
            (self.transcripts_dir / "audio" / f"{video_id}.wav", "audio"),
            (self.transcripts_dir / f"{video_id}.json", "transcript"),
            (
                self.transcripts_dir / f"{video_id}_manual_transcript.json",
                "manual_transcript",
            ),
            (self.analyses_dir / f"{video_id}.json", "analysis"),
            (self.frames_dir / video_id, "frames"),
            (self.slides_dir / video_id, "slides"),
            (self.slides_v2_dir / video_id, "slides_v2"),
        ]
        owned_exports, preserved_exports = self._export_plan(video_id)
        targets.extend((path, "export") for path in owned_exports)
        # Original video last: a partial failure must not make retry impossible.
        matches = self._video_files().get(video_id, [])
        if len(matches) == 1:
            targets.append((matches[0], "video"))
        return targets, preserved_exports

    def _deletion_task_path(self, video_id: str) -> Path:
        _validate_video_id(video_id)
        return self.deletions_dir / f"{video_id}.json"

    def _read_deletion_task(self, video_id: str) -> DeletionTask | None:
        path = self._deletion_task_path(video_id)
        if not path.is_file():
            return None
        try:
            task = DeletionTask.model_validate(
                json.loads(path.read_text(encoding="utf-8"))
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError):
            return None
        if task.video_id != video_id:
            return None
        return task

    def _write_deletion_task(self, task: DeletionTask) -> None:
        self.deletions_dir.mkdir(parents=True, exist_ok=True)
        path = self._deletion_task_path(task.video_id)
        temp_path: Path | None = None
        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{task.video_id}.", suffix=".tmp", dir=str(self.deletions_dir)
            )
            temp_path = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(task.model_dump(mode="json"), fh, ensure_ascii=False, indent=2)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp_path, path)
            temp_path = None
        except OSError:
            raise VideoCatalogIOError("写入删除任务失败") from None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _delete_deletion_task(self, video_id: str) -> None:
        path = self._deletion_task_path(video_id)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            raise VideoCatalogIOError("清理删除任务失败") from None

    def _deletion_ids(self) -> set[str]:
        if not self.deletions_dir.is_dir():
            return set()
        ids: set[str] = set()
        for path in self.deletions_dir.glob("*.json"):
            try:
                task = DeletionTask.model_validate(
                    json.loads(path.read_text(encoding="utf-8"))
                )
            except Exception:
                continue
            if path.stem == task.video_id:
                ids.add(task.video_id)
        return ids

    # ------------------------------------------------------------------
    # Index persistence
    # ------------------------------------------------------------------
    def _read_index(self) -> tuple[list[VideoMetadata], list[str]]:
        warnings: list[str] = []
        if not self.index_path.is_file():
            return [], warnings
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            warnings.append("视频目录 index.json 损坏，已从视频文件重建元数据")
            return [], warnings
        if not isinstance(raw, dict) or not isinstance(raw.get("videos"), list):
            warnings.append("视频目录 index.json 结构异常，已从视频文件重建元数据")
            return [], warnings

        items: list[VideoMetadata] = []
        seen: set[str] = set()
        for raw_item in raw["videos"]:
            try:
                item = VideoMetadata.model_validate(raw_item)
            except ValidationError:
                warnings.append("视频目录存在无效条目，已跳过并尝试从文件恢复")
                continue
            if item.video_id in seen:
                warnings.append(f"视频目录存在重复 video_id，已跳过：{item.video_id}")
                continue
            seen.add(item.video_id)
            items.append(item)
        return items, warnings

    def _read_index_strict(self) -> list[VideoMetadata]:
        """Read index for destructive finalize; never treat corruption as empty."""
        if not self.index_path.is_file():
            raise VideoCatalogIOError("视频目录 index.json 不存在")
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise VideoCatalogIOError("视频目录 index.json 损坏或不可读") from None
        if not isinstance(raw, dict) or not isinstance(raw.get("videos"), list):
            raise VideoCatalogSchemaError("视频目录 index.json 结构异常")
        items: list[VideoMetadata] = []
        seen: set[str] = set()
        for raw_item in raw["videos"]:
            try:
                item = VideoMetadata.model_validate(raw_item)
            except ValidationError:
                raise VideoCatalogSchemaError("视频目录 index.json 存在无效条目") from None
            if item.video_id in seen:
                raise VideoCatalogSchemaError("视频目录 index.json 存在重复 video_id")
            seen.add(item.video_id)
            items.append(item)
        return items

    def _write_index(self, items: list[VideoMetadata]) -> None:
        self.videos_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "videos": [item.model_dump(mode="json") for item in items],
        }
        temp_path: Path | None = None
        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{INDEX_NAME}.", suffix=".tmp", dir=str(self.videos_dir)
            )
            temp_path = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp_path, self.index_path)
            temp_path = None
        except OSError:
            raise VideoCatalogIOError("写入视频目录失败") from None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # Filesystem helpers
    # ------------------------------------------------------------------
    def _video_files(self) -> dict[str, list[Path]]:
        if not self.videos_dir.is_dir():
            return {}
        result: dict[str, list[Path]] = {}
        for path in sorted(self.videos_dir.iterdir()):
            if not path.is_file() or path.name == INDEX_NAME:
                continue
            if path.suffix.lower() not in {
                ".mp4", ".mkv", ".mov", ".avi", ".flv", ".webm", ".ts", ".m4v"
            }:
                continue
            video_id = path.stem
            try:
                _validate_video_id(video_id)
            except VideoCatalogError:
                continue
            result.setdefault(video_id, []).append(path)
        return result

    def _entry_from_file(
        self,
        video_id: str,
        path: Path,
        *,
        filename: str | None = None,
        size_bytes: int | None = None,
        probe: bool,
    ) -> VideoMetadata:
        duration, file_format = self._probe(path) if probe else (None, "")
        try:
            stat = path.stat()
            uploaded_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
            actual_size = stat.st_size
        except OSError:
            uploaded_at = datetime.now(timezone.utc)
            actual_size = 0
        return self._with_current_state(
            VideoMetadata(
                video_id=video_id,
                filename=filename or path.name,
                size_bytes=actual_size if size_bytes is None else size_bytes,
                uploaded_at=uploaded_at,
                duration_seconds=duration,
                format=file_format or path.suffix.lower().lstrip("."),
                status="available",
            ),
            path,
        )

    def _with_current_state(self, entry: VideoMetadata, path: Path) -> VideoMetadata:
        try:
            size = path.stat().st_size
        except OSError:
            size = entry.size_bytes
        return entry.model_copy(
            update={
                "status": "available",
                "size_bytes": size,
                "has_transcript": self._has_transcript(entry.video_id),
                "has_frames": self._has_frames(entry.video_id),
                "has_analysis": self._has_analysis(entry.video_id),
                "has_exports": self._has_exports(entry.video_id),
            }
        )

    def _has_transcript(self, video_id: str) -> bool:
        return (
            (self.transcripts_dir / f"{video_id}.json").is_file()
            or (self.transcripts_dir / f"{video_id}_manual_transcript.json").is_file()
        )

    def _has_frames(self, video_id: str) -> bool:
        folder = self.frames_dir / video_id
        return (folder / "manifest.json").is_file() or any(folder.glob("*.jpg"))

    def _has_analysis(self, video_id: str) -> bool:
        return (self.analyses_dir / f"{video_id}.json").is_file()

    def _has_exports(self, video_id: str) -> bool:
        owned, preserved = self._export_plan(video_id)
        return bool(owned or preserved)

    def _export_plan(self, video_id: str) -> tuple[list[Path], list[Path]]:
        plan = build_export_plan(
            self.exports_dir,
            video_id,
            self.analyses_dir,
            self.videos_dir,
        )
        return plan.owned, plan.preserved

    def _export_targets(self, video_id: str) -> list[tuple[Path, str]]:
        owned, _preserved = self._export_plan(video_id)
        return [(path, "export") for path in owned]

    def _file_targets(self, path: Path, label: str) -> list[tuple[Path, str]]:
        return [(path, label)]

    def _directory_targets(self, path: Path, label: str) -> list[tuple[Path, str]]:
        return [(path, label)]

    def _ensure_owned(self, path: Path) -> None:
        resolved = path.resolve()
        roots = [
            self.videos_dir,
            self.transcripts_dir,
            self.frames_dir,
            self.analyses_dir,
            self.exports_dir,
            self.slides_dir,
            self.slides_v2_dir,
        ]
        for root in roots:
            try:
                resolved.relative_to(root)
                return
            except ValueError:
                continue
        raise VideoCatalogError(f"拒绝删除目录外路径：{path}")

    def _display_path(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.settings.project_root).as_posix()
        except ValueError:
            return path.name

    def _probe(self, path: Path) -> tuple[float | None, str]:
        # ffprobe is allowed here: it is read-only and does not run Whisper/AI.
        try:
            from app.core.video_processor import VideoProcessor

            info = VideoProcessor(
                audio_out_dir=self.transcripts_dir / "audio"
            ).get_video_info(path)
            return float(info.duration), path.suffix.lower().lstrip(".")
        except Exception:
            return None, path.suffix.lower().lstrip(".")


def _validate_video_id(video_id: str) -> None:
    if not isinstance(video_id, str) or not __import__("re").fullmatch(
        VIDEO_ID_PATTERN, video_id
    ):
        raise VideoCatalogSchemaError("video_id 不合法")
