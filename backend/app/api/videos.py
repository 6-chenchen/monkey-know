"""视频上传、分析、结果、检索和导出路由。"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse

from app.api.dependencies import (
    get_app_settings,
    get_export_service,
    get_storage,
    get_task_registry,
)
from app.api.errors import ApiError, ExportCleanupError
from app.api.schemas import (
    AnalysisResultResponse,
    AnalyzeAcceptedResponse,
    AnalyzeRequest,
    KnowledgePointSearchItem,
    KnowledgePointSearchResponse,
    TaskStatusResponse,
    UploadVideoResponse,
)
from app.api.tasks import TaskRegistry, TaskSnapshot
from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.ppt_builder import default_output_name
from app.core.schemas import VIDEO_ID_PATTERN
from app.core.storage import (
    AnalysisStorage,
    StorageCorruptError,
    StorageIOError,
    StorageNotFoundError,
    StorageSchemaError,
    StorageVideoIdMismatchError,
)
from app.core.transcript import normalize_for_match
from app.core.video_analysis_service import SUPPORTED_VIDEO_SUFFIXES

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["videos"])

MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 1024 * 1024

_WORD_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
_PPT_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)


# ---------------------------------------------------------------------------
# 基础校验
# ---------------------------------------------------------------------------
def _validate_video_id(video_id: str) -> None:
    if not isinstance(video_id, str) or re.fullmatch(
        VIDEO_ID_PATTERN, video_id
    ) is None:
        raise ApiError(422, "INVALID_VIDEO_ID", "video_id 不合法")


def _find_video(settings: Settings, video_id: str) -> Path | None:
    matches: list[Path] = []
    for suffix in SUPPORTED_VIDEO_SUFFIXES:
        candidate = (Path(settings.videos_dir) / f"{video_id}{suffix}").resolve()
        if candidate.is_file():
            matches.append(candidate)
    if len(matches) > 1:
        raise ApiError(
            409,
            "VIDEO_AMBIGUOUS",
            "同一 video_id 对应多个视频文件，无法确定分析目标",
        )
    return matches[0] if matches else None


def cleanup_exports(exports_dir: Path, video_id: str) -> None:
    """删除当前 video_id 的旧导出；失败时要求任务失败，不得继续分析。"""
    base = Path(exports_dir)
    if not base.exists():
        return
    if not base.is_dir():
        raise ExportCleanupError("导出目录不可用")

    exact_names = {f"{video_id}.docx", f"{video_id}.pptx"}
    prefix = f"{video_id}-"
    try:
        for path in base.iterdir():
            if not path.is_file():
                continue
            name = path.name
            is_current = name in exact_names or (
                name.startswith(prefix) and name.endswith(".pptx")
            )
            if not is_current:
                continue
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                raise ExportCleanupError("旧导出文件清理失败") from None
    except OSError:
        raise ExportCleanupError("旧导出文件清理失败") from None


def _load_document(
    video_id: str,
    registry: TaskRegistry,
    storage: AnalysisStorage,
) -> Any:
    snapshot = registry.get(video_id)
    if snapshot is not None and snapshot.status in ("pending", "processing"):
        raise ApiError(409, "ANALYSIS_NOT_READY", "分析任务尚未完成")

    try:
        return storage.load(video_id)
    except StorageNotFoundError:
        if snapshot is not None and snapshot.status == "failed":
            raise ApiError(
                409,
                "ANALYSIS_NOT_READY",
                "分析任务未成功完成，且没有可用的历史结果",
            ) from None
        raise ApiError(404, "ANALYSIS_NOT_FOUND", "分析结果不存在") from None
    except (StorageCorruptError, StorageVideoIdMismatchError):
        raise ApiError(500, "ANALYSIS_CORRUPT", "分析结果文件损坏") from None
    except StorageSchemaError:
        raise ApiError(
            500,
            "ANALYSIS_SCHEMA_INVALID",
            "分析结果不符合数据契约",
        ) from None
    except StorageIOError:
        raise ApiError(500, "STORAGE_IO_ERROR", "分析结果读取失败") from None


def _status_response(snapshot: TaskSnapshot) -> TaskStatusResponse:
    return TaskStatusResponse(
        video_id=snapshot.video_id,
        status=snapshot.status,
        error=snapshot.error,
        created_at=snapshot.created_at,
        started_at=snapshot.started_at,
        finished_at=snapshot.finished_at,
    )


def _safe_export_path(path: Path, exports_dir: Path) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(exports_dir.resolve())
    except ValueError:
        raise ApiError(500, "EXPORT_FAILED", "导出文件路径不合法") from None
    return resolved


# ---------------------------------------------------------------------------
# 上传
# ---------------------------------------------------------------------------
@router.post(
    "/videos",
    response_model=UploadVideoResponse,
    status_code=201,
)
async def upload_video(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_app_settings),
) -> UploadVideoResponse:
    original_name = file.filename or ""
    suffix = Path(original_name).suffix.lower()
    if not original_name:
        await file.close()
        raise ApiError(400, "EMPTY_UPLOAD", "上传文件名为空")
    if suffix not in SUPPORTED_VIDEO_SUFFIXES:
        await file.close()
        raise ApiError(415, "UNSUPPORTED_VIDEO_TYPE", "不支持的视频格式")

    videos_dir = Path(settings.videos_dir)
    videos_dir.mkdir(parents=True, exist_ok=True)
    video_id = f"v_{uuid.uuid4().hex}"
    target = (videos_dir / f"{video_id}{suffix}").resolve()
    try:
        target.relative_to(videos_dir.resolve())
    except ValueError:
        await file.close()
        raise ApiError(500, "UPLOAD_FAILED", "视频保存路径不合法") from None

    fd, temp_name = tempfile.mkstemp(
        prefix=f".{video_id}.",
        suffix=".upload",
        dir=str(videos_dir),
    )
    temp_path = Path(temp_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := await file.read(UPLOAD_CHUNK_SIZE):
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise ApiError(413, "VIDEO_TOO_LARGE", "视频文件过大")
                out.write(chunk)
            if total == 0:
                raise ApiError(400, "EMPTY_UPLOAD", "上传文件为空")
            out.flush()
            os.fsync(out.fileno())

        if target.exists():
            raise ApiError(409, "VIDEO_ALREADY_EXISTS", "视频已存在")
        os.replace(temp_path, target)
    except ApiError:
        raise
    except OSError:
        logger.exception("视频上传保存失败")
        raise ApiError(500, "UPLOAD_FAILED", "视频保存失败") from None
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                logger.warning("上传临时文件清理失败: %s", temp_path.name)
        await file.close()

    return UploadVideoResponse(
        video_id=video_id,
        filename=Path(original_name).name,
        size_bytes=total,
        status="uploaded",
    )


# ---------------------------------------------------------------------------
# 启动分析 / 状态
# ---------------------------------------------------------------------------
@router.post(
    "/videos/{video_id}/analyze",
    response_model=AnalyzeAcceptedResponse,
    status_code=202,
)
def analyze_video(
    video_id: str,
    payload: AnalyzeRequest | None = None,
    settings: Settings = Depends(get_app_settings),
    registry: TaskRegistry = Depends(get_task_registry),
) -> AnalyzeAcceptedResponse:
    _validate_video_id(video_id)
    video_path = _find_video(settings, video_id)
    if video_path is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")

    overwrite = bool(payload.overwrite) if payload is not None else False
    registry.submit(video_id, str(video_path), overwrite=overwrite)
    return AnalyzeAcceptedResponse(video_id=video_id, status="pending")


@router.get(
    "/videos/{video_id}/status",
    response_model=TaskStatusResponse,
)
def get_status(
    video_id: str,
    registry: TaskRegistry = Depends(get_task_registry),
) -> TaskStatusResponse:
    _validate_video_id(video_id)
    snapshot = registry.get(video_id)
    if snapshot is None:
        raise ApiError(404, "TASK_NOT_FOUND", "分析任务不存在")
    return _status_response(snapshot)


# ---------------------------------------------------------------------------
# 结果 / 检索
# ---------------------------------------------------------------------------
@router.get(
    "/videos/{video_id}/result",
    response_model=AnalysisResultResponse,
)
def get_result(
    video_id: str,
    storage: AnalysisStorage = Depends(get_storage),
    registry: TaskRegistry = Depends(get_task_registry),
) -> AnalysisResultResponse:
    _validate_video_id(video_id)
    snapshot = registry.get(video_id)
    document = _load_document(video_id, registry, storage)
    failed = snapshot is not None and snapshot.status == "failed"
    return AnalysisResultResponse(
        video_id=video_id,
        status="failed" if failed else "completed",
        document=document.model_dump(mode="json"),
        is_last_successful_result=failed,
        error=snapshot.error if failed else None,
    )


@router.get(
    "/videos/{video_id}/knowledge-points",
    response_model=KnowledgePointSearchResponse,
)
def search_knowledge_points(
    video_id: str,
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    storage: AnalysisStorage = Depends(get_storage),
    registry: TaskRegistry = Depends(get_task_registry),
) -> KnowledgePointSearchResponse:
    _validate_video_id(video_id)
    needle = normalize_for_match(q)
    if not needle:
        raise ApiError(422, "INVALID_QUERY", "查询关键词归一化后为空")

    document = _load_document(video_id, registry, storage)
    matched: list[KnowledgePointSearchItem] = []
    for point in document.content.knowledge_points:
        fields = [
            point.name,
            *point.aliases,
            *point.tags,
            point.definition,
            point.explanation,
        ]
        if any(needle in normalize_for_match(value) for value in fields):
            matched.append(
                KnowledgePointSearchItem(
                    id=point.id,
                    name=point.name,
                    definition=point.definition,
                    explanation=point.explanation,
                    start_sec=point.start_sec,
                    end_sec=point.end_sec,
                    tags=point.tags,
                    aliases=point.aliases,
                )
            )

    total = len(matched)
    page = matched[offset : offset + limit]
    return KnowledgePointSearchResponse(
        video_id=video_id,
        query=q,
        total=total,
        items=page,
    )


# ---------------------------------------------------------------------------
# Word / PPT 下载
# ---------------------------------------------------------------------------
@router.get("/videos/{video_id}/exports/word")
def download_word(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
    storage: AnalysisStorage = Depends(get_storage),
    registry: TaskRegistry = Depends(get_task_registry),
    export_service: ExportService = Depends(get_export_service),
) -> FileResponse:
    _validate_video_id(video_id)
    document = _load_document(video_id, registry, storage)
    exports_dir = Path(settings.exports_dir)
    path = _safe_export_path(exports_dir / f"{video_id}.docx", exports_dir)
    if not path.is_file():
        try:
            export_service.export_word(document)
        except FileExistsError:
            if not path.is_file():
                raise ApiError(
                    500,
                    "EXPORT_FAILED",
                    "Word 文件生成失败",
                ) from None
        except Exception:
            logger.exception("Word 导出失败")
            raise ApiError(500, "EXPORT_FAILED", "Word 文件生成失败") from None
    if not path.is_file():
        raise ApiError(500, "EXPORT_FAILED", "Word 文件生成失败")
    return FileResponse(
        path,
        media_type=_WORD_MEDIA_TYPE,
        filename=path.name,
    )


@router.get("/videos/{video_id}/exports/ppt")
def download_ppt(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
    storage: AnalysisStorage = Depends(get_storage),
    registry: TaskRegistry = Depends(get_task_registry),
    export_service: ExportService = Depends(get_export_service),
) -> FileResponse:
    _validate_video_id(video_id)
    document = _load_document(video_id, registry, storage)
    exports_dir = Path(settings.exports_dir)
    path = _safe_export_path(
        exports_dir / default_output_name(document),
        exports_dir,
    )
    if not path.is_file():
        try:
            exported = export_service.export_ppt(document)
            path = _safe_export_path(Path(exported), exports_dir)
        except FileExistsError:
            if not path.is_file():
                raise ApiError(
                    500,
                    "EXPORT_FAILED",
                    "PPT 文件生成失败",
                ) from None
        except Exception:
            logger.exception("PPT 导出失败")
            raise ApiError(500, "EXPORT_FAILED", "PPT 文件生成失败") from None
    if not path.is_file():
        raise ApiError(500, "EXPORT_FAILED", "PPT 文件生成失败")
    return FileResponse(
        path,
        media_type=_PPT_MEDIA_TYPE,
        filename=path.name,
    )
