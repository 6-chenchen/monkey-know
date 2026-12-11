"""视频上传、分析、结果、检索和导出路由。"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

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
    FrameListResponse,
    FrameSummary,
    GlobalTranscriptSearchItem,
    GlobalTranscriptSearchResponse,
    GlobalTranscriptSearchSkipped,
    KnowledgePointSearchItem,
    KnowledgePointSearchResponse,
    SlideDeckResponse,
    SlidePageResponse,
    TaskStatusResponse,
    TranscriptAnomalyItem,
    TranscriptAnomalyResponse,
    TranscriptSearchItem,
    TranscriptSearchResponse,
    TranscriptSegmentItem,
    TranscriptSegmentsResponse,
    UploadVideoResponse,
    VideoDeleteResponse,
    VideoListResponse,
    VideoMetadataResponse,
)
from app.api.tasks import TaskRegistry, TaskSnapshot
from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.frame_index import add_image_urls, find_frame, load_frames, match_frames_for_interval
from app.core.ppt_builder import default_output_name
from app.core.schemas import VIDEO_ID_PATTERN
from app.core.slide_detector import SlideDetectionError, SlidePageDetector
from app.core.slide_detector_v2 import SlideDetectionV2Error, SlidePageDetectorV2
from app.core.slide_ppt_builder import SlidePptError, build_original_ppt, original_output_name
from app.core.slide_storage import (
    SlideDeckConflictError,
    SlideDeckIOError,
    SlideDeckNotFoundError,
    SlideDeckSchemaError,
    SlideStorage,
)
from app.core.storage import (
    AnalysisStorage,
    StorageCorruptError,
    StorageIOError,
    StorageNotFoundError,
    StorageSchemaError,
    StorageVideoIdMismatchError,
)
from app.core.transcript import normalize_for_match
from app.core.transcript_anomaly import find_transcript_anomalies
from app.core.transcript_search import search_transcript
from app.core.transcript_storage import (
    TranscriptStorage,
    TranscriptStorageIOError,
    TranscriptStorageNotFoundError,
    TranscriptStorageSchemaError,
)
from app.core.video_analysis_service import SUPPORTED_VIDEO_SUFFIXES
from app.core.video_catalog import (
    VideoAmbiguousError,
    VideoCatalog,
    VideoCatalogIOError,
    VideoCatalogSchemaError,
    VideoDeleteResult,
    VideoNotFoundError,
    build_export_plan,
)
from app.core.video_processor import VideoProcessor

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


def _ensure_not_deleting(settings: Settings, video_id: str) -> None:
    """Reject normal API writes while a tombstone owns this video_id."""
    try:
        deleting = VideoCatalog(settings=settings).is_deleting(video_id)
    except Exception as exc:  # noqa: BLE001
        raise _catalog_error(exc) from None
    if deleting:
        raise ApiError(409, "VIDEO_DELETING", "视频正在删除，不能生成新的派生数据")


def cleanup_exports(
    exports_dir: Path,
    video_id: str,
    *,
    document: Any | None = None,
    analyses_dir: Path | None = None,
    videos_dir: Path | None = None,
) -> list[str]:
    """删除当前 video_id 的确定归属导出；模糊导出返回原因并保留。"""
    base = Path(exports_dir)
    if not base.exists():
        return []
    if not base.is_dir():
        raise ExportCleanupError("导出目录不可用")

    plan = build_export_plan(
        base,
        video_id,
        analyses_dir,
        videos_dir,
        document=document,
    )
    try:
        for path in plan.owned:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                raise ExportCleanupError("旧导出文件清理失败") from None
    except OSError:
        raise ExportCleanupError("旧导出文件清理失败") from None
    if plan.reasons:
        logger.warning("保留无法确认归属的旧导出: %s", "; ".join(plan.reasons))
    return plan.reasons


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


def _point_matches(point: Any, needle: str) -> bool:
    fields = [
        point.name,
        *point.aliases,
        *point.tags,
        point.definition,
        point.explanation,
    ]
    return any(needle in normalize_for_match(value) for value in fields)


def _search_item(
    document: Any,
    point: Any,
    frames: list[dict],
) -> KnowledgePointSearchItem:
    matched_frames, strategy = match_frames_for_interval(
        frames,
        point.start_sec,
        point.end_sec,
    )
    frame_items = [
        FrameSummary(**item)
        for item in add_image_urls(matched_frames, document.video_id)
    ]
    return KnowledgePointSearchItem(
        id=point.id,
        video_id=document.video_id,
        knowledge_point_id=point.id,
        name=point.name,
        definition=point.definition,
        explanation=point.explanation,
        start_sec=point.start_sec,
        end_sec=point.end_sec,
        tags=point.tags,
        aliases=point.aliases,
        evidence_quote=point.evidence.quote,
        segment_ids=list(point.evidence.segment_ids),
        frames=frame_items,
        match_strategy=strategy,
    )


def _video_metadata_response(item: Any) -> VideoMetadataResponse:
    data = item.model_dump()
    return VideoMetadataResponse(**data)


def _catalog_error(exc: Exception) -> ApiError:
    if isinstance(exc, VideoNotFoundError):
        return ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    if isinstance(exc, VideoAmbiguousError):
        return ApiError(409, "VIDEO_AMBIGUOUS", "同一 video_id 存在多个视频文件")
    if isinstance(exc, VideoCatalogSchemaError):
        return ApiError(422, "INVALID_VIDEO_ID", "video_id 不合法")
    if isinstance(exc, VideoCatalogIOError):
        return ApiError(500, "VIDEO_CATALOG_IO", "视频目录读写失败")
    logger.exception("视频目录操作失败")
    return ApiError(500, "VIDEO_CATALOG_ERROR", "视频目录操作失败")


def _slide_response(deck: Any) -> SlideDeckResponse:
    return SlideDeckResponse(
        video_id=deck.video_id,
        detection_mode=deck.detection_mode,
        warnings=list(deck.warnings),
        pages=[
            SlidePageResponse(
                page_id=page.page_id,
                page_index=page.page_index,
                start_sec=page.start_sec,
                end_sec=page.end_sec,
                timestamp=page.timestamp,
                image_url=f"/api/v1/videos/{deck.video_id}/slides/{page.page_id}/image",
                kind=page.kind,
                source=page.source,
                confidence=page.confidence,
                review_required=page.review_required,
            )
            for page in deck.pages
        ],
    )


def _parse_segment_ids(raw: str) -> list[int]:
    parts = [part.strip() for part in raw.split(",")]
    if not parts or any(not part for part in parts):
        raise ApiError(422, "INVALID_SEGMENT_IDS", "segment ids 不能为空")
    if any(re.fullmatch(r"[0-9]+", part) is None for part in parts):
        raise ApiError(422, "INVALID_SEGMENT_IDS", "segment id 必须是非负整数")
    ids = [int(part) for part in parts]
    if len(set(ids)) != len(ids):
        raise ApiError(422, "DUPLICATE_SEGMENT_IDS", "segment ids 不能重复")
    return ids


def _parse_range_header(value: str, size: int) -> tuple[int, int]:
    if not value.startswith("bytes=") or "," in value:
        raise ApiError(416, "RANGE_NOT_SATISFIABLE", "只支持单个字节范围")
    spec = value[len("bytes=") :].strip()
    if "-" not in spec:
        raise ApiError(416, "RANGE_NOT_SATISFIABLE", "字节范围格式不合法")
    start_text, end_text = spec.split("-", 1)
    try:
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0:
                raise ValueError
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
    except ValueError:
        raise ApiError(416, "RANGE_NOT_SATISFIABLE", "字节范围格式不合法") from None
    if start < 0 or start >= size or end < start:
        raise ApiError(416, "RANGE_NOT_SATISFIABLE", "字节范围越界")
    return start, min(end, size - 1)


def _iter_file(path: Path, start: int, length: int) -> Iterator[bytes]:
    with open(path, "rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            chunk = fh.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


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

    try:
        VideoCatalog(settings=settings).register_upload(
            video_id,
            Path(original_name).name,
            total,
            target,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("上传视频元数据写入失败")
        try:
            target.unlink(missing_ok=True)
        except OSError:
            logger.warning("上传视频元数据失败后清理视频文件失败: %s", target.name)
        raise _catalog_error(exc) from None

    return UploadVideoResponse(
        video_id=video_id,
        filename=Path(original_name).name,
        size_bytes=total,
        status="uploaded",
    )


@router.get(
    "/videos",
    response_model=VideoListResponse,
)
def list_videos(
    settings: Settings = Depends(get_app_settings),
) -> VideoListResponse:
    try:
        result = VideoCatalog(settings=settings).list_videos()
    except Exception as exc:  # noqa: BLE001
        raise _catalog_error(exc) from None
    return VideoListResponse(
        items=[_video_metadata_response(item) for item in result.items],
        total=len(result.items),
        warnings=result.warnings,
    )


@router.get(
    "/videos/{video_id}",
    response_model=VideoMetadataResponse,
)
def get_video_metadata(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
) -> VideoMetadataResponse:
    _validate_video_id(video_id)
    try:
        item = VideoCatalog(settings=settings).get_video(video_id)
    except Exception as exc:  # noqa: BLE001
        raise _catalog_error(exc) from None
    return _video_metadata_response(item)


@router.delete(
    "/videos/{video_id}",
    response_model=VideoDeleteResponse,
)
def delete_video(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
) -> VideoDeleteResponse | JSONResponse:
    _validate_video_id(video_id)
    try:
        result: VideoDeleteResult = VideoCatalog(settings=settings).delete_video(
            video_id
        )
    except Exception as exc:  # noqa: BLE001
        raise _catalog_error(exc) from None
    payload = VideoDeleteResponse(
        video_id=result.video_id,
        status=result.status,
        deleted=result.deleted,
        not_deleted=result.not_deleted,
        errors=result.errors,
        preserved=result.preserved,
    )
    if result.status == "partial":
        return JSONResponse(status_code=500, content=payload.model_dump(mode="json"))
    return payload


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
    _ensure_not_deleting(settings, video_id)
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
    settings: Settings = Depends(get_app_settings),
    storage: AnalysisStorage = Depends(get_storage),
    registry: TaskRegistry = Depends(get_task_registry),
) -> KnowledgePointSearchResponse:
    _validate_video_id(video_id)
    needle = normalize_for_match(q)
    if not needle:
        raise ApiError(422, "INVALID_QUERY", "查询关键词归一化后为空")

    document = _load_document(video_id, registry, storage)
    frames = load_frames(settings, video_id)
    matched = [
        _search_item(document, point, frames)
        for point in document.content.knowledge_points
        if _point_matches(point, needle)
    ]
    total = len(matched)
    page = matched[offset : offset + limit]
    return KnowledgePointSearchResponse(
        video_id=video_id,
        query=q,
        total=total,
        items=page,
        skipped=0,
    )


@router.get(
    "/knowledge-points",
    response_model=KnowledgePointSearchResponse,
)
def search_all_knowledge_points(
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    settings: Settings = Depends(get_app_settings),
    storage: AnalysisStorage = Depends(get_storage),
) -> KnowledgePointSearchResponse:
    needle = normalize_for_match(q)
    if not needle:
        raise ApiError(422, "INVALID_QUERY", "查询关键词归一化后为空")

    matched: list[KnowledgePointSearchItem] = []
    for document in storage.iter_documents():
        frames = load_frames(settings, document.video_id)
        for point in document.content.knowledge_points:
            if _point_matches(point, needle):
                matched.append(_search_item(document, point, frames))
    matched.sort(key=lambda item: (item.video_id or "", item.start_sec, item.id))
    total = len(matched)
    page = matched[offset : offset + limit]
    return KnowledgePointSearchResponse(
        video_id=None,
        query=q,
        total=total,
        items=page,
        skipped=0,
    )


@router.get(
    "/videos/{video_id}/segments",
    response_model=TranscriptSegmentsResponse,
)
def get_transcript_segments(
    video_id: str,
    ids: str = Query(..., min_length=1, max_length=2000),
    settings: Settings = Depends(get_app_settings),
) -> TranscriptSegmentsResponse:
    _validate_video_id(video_id)
    if _find_video(settings, video_id) is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    segment_ids = _parse_segment_ids(ids)
    try:
        transcript = TranscriptStorage(settings=settings).load(video_id)
    except TranscriptStorageNotFoundError:
        raise ApiError(404, "TRANSCRIPT_NOT_FOUND", "转录文件不存在") from None
    except TranscriptStorageSchemaError:
        raise ApiError(500, "TRANSCRIPT_CORRUPT", "转录文件损坏") from None
    except TranscriptStorageIOError:
        raise ApiError(500, "TRANSCRIPT_IO_ERROR", "转录文件读取失败") from None
    by_id = {segment.id: segment for segment in transcript.segments}
    missing = [segment_id for segment_id in segment_ids if segment_id not in by_id]
    if missing:
        raise ApiError(
            404,
            "SEGMENT_NOT_FOUND",
            f"转录片段不存在: {missing[0]}",
        )
    return TranscriptSegmentsResponse(
        video_id=video_id,
        items=[
            TranscriptSegmentItem(
                id=by_id[segment_id].id,
                start=by_id[segment_id].start,
                end=by_id[segment_id].end,
                text=by_id[segment_id].text,
            )
            for segment_id in segment_ids
        ],
    )


@router.get(
    "/videos/{video_id}/transcript-search",
    response_model=TranscriptSearchResponse,
)
def search_transcript_content(
    video_id: str,
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    settings: Settings = Depends(get_app_settings),
) -> TranscriptSearchResponse:
    """Search the original transcript; never invokes AI or rewrites text."""
    _validate_video_id(video_id)
    if _find_video(settings, video_id) is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    try:
        transcript = TranscriptStorage(settings=settings).load(video_id)
    except TranscriptStorageNotFoundError:
        raise ApiError(404, "TRANSCRIPT_NOT_FOUND", "转录文件不存在") from None
    except TranscriptStorageSchemaError:
        raise ApiError(500, "TRANSCRIPT_CORRUPT", "转录文件损坏") from None
    except TranscriptStorageIOError:
        raise ApiError(500, "TRANSCRIPT_IO_ERROR", "转录文件读取失败") from None
    try:
        result = search_transcript(
            transcript,
            q,
            settings=settings,
            limit=limit,
            offset=offset,
        )
    except ValueError:
        raise ApiError(422, "INVALID_QUERY", "查询关键词归一化后为空") from None

    def to_item(item) -> TranscriptSearchItem:
        return TranscriptSearchItem(
            segment_id=item.segment_id,
            start=item.start,
            end=item.end,
            text=item.text,
            corrected_text=item.corrected_text,
            corrections=[
                {
                    "original": correction.original,
                    "corrected": correction.corrected,
                    "status": correction.status,
                    "reason": correction.reason,
                }
                for correction in item.corrections
            ],
            match_strategy=item.match_strategy,
            matched_terms=item.matched_terms,
            frames=[FrameSummary(**frame) for frame in item.frames],
            slide_ids=item.slide_ids,
        )

    first_match = to_item(result.first_match) if result.first_match else None
    return TranscriptSearchResponse(
        video_id=result.video_id,
        query=result.query,
        found=first_match is not None,
        total=result.total,
        limit=result.limit,
        offset=result.offset,
        first_match=first_match,
        items=[to_item(item) for item in result.items],
    )


@router.get(
    "/transcript-search",
    response_model=GlobalTranscriptSearchResponse,
)
def search_all_transcript_content(
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    settings: Settings = Depends(get_app_settings),
) -> GlobalTranscriptSearchResponse:
    """Search all catalogued videos' formal transcripts, one first match each."""
    try:
        catalog = VideoCatalog(settings=settings).list_videos()
    except Exception as exc:  # noqa: BLE001
        raise _catalog_error(exc) from None

    def to_item(item) -> TranscriptSearchItem:
        return TranscriptSearchItem(
            segment_id=item.segment_id,
            start=item.start,
            end=item.end,
            text=item.text,
            corrected_text=item.corrected_text,
            corrections=[
                {
                    "original": correction.original,
                    "corrected": correction.corrected,
                    "status": correction.status,
                    "reason": correction.reason,
                }
                for correction in item.corrections
            ],
            match_strategy=item.match_strategy,
            matched_terms=item.matched_terms,
            frames=[FrameSummary(**frame) for frame in item.frames],
            slide_ids=item.slide_ids,
        )

    def correction_status(item) -> str:
        if any(correction.status == "confirmed" for correction in item.corrections):
            return "confirmed"
        if any(correction.status == "pending" for correction in item.corrections):
            return "pending"
        return "none"

    matches: list[GlobalTranscriptSearchItem] = []
    skipped: list[GlobalTranscriptSearchSkipped] = []
    total_matches = 0
    for entry in catalog.items:
        if entry.status != "available":
            skipped.append(
                GlobalTranscriptSearchSkipped(
                    video_id=entry.video_id,
                    video_name=entry.filename,
                    reason=f"VIDEO_{entry.status.upper()}",
                )
            )
            continue
        try:
            transcript = TranscriptStorage(settings=settings).load(entry.video_id)
        except TranscriptStorageNotFoundError:
            skipped.append(
                GlobalTranscriptSearchSkipped(
                    video_id=entry.video_id,
                    video_name=entry.filename,
                    reason="TRANSCRIPT_NOT_FOUND",
                )
            )
            continue
        except TranscriptStorageSchemaError:
            skipped.append(
                GlobalTranscriptSearchSkipped(
                    video_id=entry.video_id,
                    video_name=entry.filename,
                    reason="TRANSCRIPT_CORRUPT",
                )
            )
            continue
        except TranscriptStorageIOError:
            skipped.append(
                GlobalTranscriptSearchSkipped(
                    video_id=entry.video_id,
                    video_name=entry.filename,
                    reason="TRANSCRIPT_IO_ERROR",
                )
            )
            continue
        try:
            result = search_transcript(
                transcript,
                q,
                settings=settings,
                limit=1,
                offset=0,
            )
        except ValueError:
            raise ApiError(422, "INVALID_QUERY", "查询关键词归一化后为空") from None
        if result.first_match is None:
            continue
        total_matches += result.total
        first = result.first_match
        matches.append(
            GlobalTranscriptSearchItem(
                video_id=entry.video_id,
                video_name=entry.filename,
                match_count=result.total,
                correction_status=correction_status(first),
                first_match=to_item(first),
            )
        )

    # Stable and explicit ordering for reproducible pagination.
    matches.sort(key=lambda item: (item.video_name.casefold(), item.video_id))
    total = len(matches)
    page = matches[offset : offset + limit]
    return GlobalTranscriptSearchResponse(
        query=q.strip(),
        found=total > 0,
        total=total,
        total_matches=total_matches,
        limit=limit,
        offset=offset,
        items=page,
        skipped=skipped,
        warnings=list(catalog.warnings),
    )


@router.get(
    "/videos/{video_id}/transcript-anomalies",
    response_model=TranscriptAnomalyResponse,
)
def get_transcript_anomalies(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
) -> TranscriptAnomalyResponse:
    """Read-only review hints for possible ASR term errors.

    The original transcript is loaded and never rewritten.  A term hint is not
    a definitive correction; every item starts in review_status="pending".
    """
    _validate_video_id(video_id)
    if _find_video(settings, video_id) is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    try:
        transcript = TranscriptStorage(settings=settings).load(video_id)
    except TranscriptStorageNotFoundError:
        raise ApiError(404, "TRANSCRIPT_NOT_FOUND", "转录文件不存在") from None
    except TranscriptStorageSchemaError:
        raise ApiError(500, "TRANSCRIPT_CORRUPT", "转录文件损坏") from None
    except TranscriptStorageIOError:
        raise ApiError(500, "TRANSCRIPT_IO_ERROR", "转录文件读取失败") from None
    anomalies = find_transcript_anomalies(transcript)
    return TranscriptAnomalyResponse(
        video_id=video_id,
        total=len(anomalies),
        items=[TranscriptAnomalyItem(**item.to_dict()) for item in anomalies],
    )


@router.get(
    "/videos/{video_id}/frames",
    response_model=FrameListResponse,
)
def get_video_frames(
    video_id: str,
    start_sec: float | None = Query(None, ge=0),
    end_sec: float | None = Query(None, ge=0),
    settings: Settings = Depends(get_app_settings),
) -> FrameListResponse:
    _validate_video_id(video_id)
    if start_sec is not None and end_sec is not None and end_sec < start_sec:
        raise ApiError(422, "INVALID_FRAME_RANGE", "结束时间不能小于开始时间")
    frames = load_frames(settings, video_id)
    if start_sec is not None:
        frames = [frame for frame in frames if frame["timestamp"] >= start_sec]
    if end_sec is not None:
        frames = [frame for frame in frames if frame["timestamp"] <= end_sec]
    return FrameListResponse(
        video_id=video_id,
        items=[FrameSummary(**item) for item in add_image_urls(frames, video_id)],
    )


@router.get("/videos/{video_id}/frames/{frame_id}")
def get_frame_image(
    video_id: str,
    frame_id: str,
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    _validate_video_id(video_id)
    try:
        frame = find_frame(settings, video_id, frame_id)
    except ValueError:
        raise ApiError(422, "INVALID_FRAME_ID", "frame_id 不合法") from None
    if frame is None:
        raise ApiError(404, "FRAME_NOT_FOUND", "关键帧不存在")
    return FileResponse(
        frame["path"],
        media_type="image/jpeg",
        filename=f"{frame_id}.jpg",
    )


@router.get("/videos/{video_id}/stream")
def stream_video(
    video_id: str,
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> Response:
    _validate_video_id(video_id)
    path = _find_video(settings, video_id)
    if path is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    size = path.stat().st_size
    if size <= 0:
        raise ApiError(404, "VIDEO_EMPTY", "视频文件为空")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    range_header = request.headers.get("range")
    if not range_header:
        headers = {
            "Content-Length": str(size),
            "Accept-Ranges": "bytes",
            "Content-Disposition": f'inline; filename="{path.name}"',
        }
        return StreamingResponse(
            _iter_file(path, 0, size),
            media_type=media_type,
            headers=headers,
        )
    try:
        start, end = _parse_range_header(range_header, size)
    except ApiError as exc:
        if exc.status_code == 416:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{size}"},
            )
        raise
    if start < 0 or end < start:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{size}"},
        )
    length = end - start + 1
    headers = {
        "Content-Length": str(length),
        "Content-Range": f"bytes {start}-{end}/{size}",
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'inline; filename="{path.name}"',
    }
    return StreamingResponse(
        _iter_file(path, start, length),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )


# ---------------------------------------------------------------------------
# 原课件页面检测 / 截图
# ---------------------------------------------------------------------------
@router.post(
    "/videos/{video_id}/slides/detect",
    response_model=SlideDeckResponse,
)
def detect_slides(
    video_id: str,
    overwrite: bool = Query(False),
    settings: Settings = Depends(get_app_settings),
) -> SlideDeckResponse:
    _validate_video_id(video_id)
    _ensure_not_deleting(settings, video_id)
    video_path = _find_video(settings, video_id)
    if video_path is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    slide_storage = SlideStorage(settings=settings)
    if slide_storage.exists(video_id) and not overwrite:
        raise ApiError(409, "SLIDES_EXIST", "幻灯片页面数据已存在")
    try:
        info = VideoProcessor(
            audio_out_dir=Path(settings.transcripts_dir) / "audio"
        ).get_video_info(video_path)
    except Exception:
        logger.exception("幻灯片检测读取视频信息失败")
        raise ApiError(422, "VIDEO_INPUT_INVALID", "无法读取视频信息") from None
    try:
        deck = SlidePageDetector(settings=settings).detect(
            video_path,
            video_id,
            info.duration,
            overwrite=overwrite,
        )
    except SlideDeckConflictError:
        raise ApiError(409, "SLIDES_EXIST", "幻灯片页面数据已存在") from None
    except SlideDetectionError as exc:
        logger.warning("幻灯片页面检测失败: %s", type(exc).__name__)
        raise ApiError(500, "SLIDE_DETECTION_FAILED", "幻灯片页面检测失败") from None
    return _slide_response(deck)


@router.get(
    "/videos/{video_id}/slides",
    response_model=SlideDeckResponse,
)
def get_slides(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
) -> SlideDeckResponse:
    _validate_video_id(video_id)
    try:
        deck = SlideStorage(settings=settings).load(video_id)
    except SlideDeckNotFoundError:
        raise ApiError(404, "SLIDES_NOT_FOUND", "幻灯片页面数据不存在") from None
    except SlideDeckSchemaError:
        raise ApiError(500, "SLIDES_CORRUPT", "幻灯片页面数据损坏") from None
    except SlideDeckIOError:
        raise ApiError(500, "SLIDES_IO_ERROR", "幻灯片页面数据读取失败") from None
    return _slide_response(deck)


@router.get("/videos/{video_id}/slides/{page_id}/image")
def get_slide_image(
    video_id: str,
    page_id: str,
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    _validate_video_id(video_id)
    try:
        image = SlideStorage(settings=settings).resolve_image(video_id, page_id)
    except SlideDeckNotFoundError:
        raise ApiError(404, "SLIDE_IMAGE_NOT_FOUND", "页面或页面图片不存在") from None
    except SlideDeckSchemaError:
        raise ApiError(422, "INVALID_PAGE_ID", "页面标识不合法") from None
    except SlideDeckIOError:
        raise ApiError(500, "SLIDES_IO_ERROR", "幻灯片页面图片读取失败") from None
    return FileResponse(image, media_type="image/jpeg", filename=image.name)


@router.post(
    "/videos/{video_id}/slides/v2/detect",
    response_model=SlideDeckResponse,
)
def detect_slides_v2(
    video_id: str,
    overwrite: bool = Query(False),
    settings: Settings = Depends(get_app_settings),
) -> SlideDeckResponse:
    _validate_video_id(video_id)
    _ensure_not_deleting(settings, video_id)
    video_path = _find_video(settings, video_id)
    if video_path is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "视频不存在")
    storage_v2 = SlideStorage(
        settings=settings,
        slides_dir=settings.slides_v2_dir,
    )
    if storage_v2.exists(video_id) and not overwrite:
        raise ApiError(409, "SLIDES_EXIST", "V2 幻灯片页面数据已存在")
    try:
        info = VideoProcessor(
            audio_out_dir=Path(settings.transcripts_dir) / "audio"
        ).get_video_info(video_path)
    except Exception:
        logger.exception("V2 幻灯片检测读取视频信息失败")
        raise ApiError(422, "VIDEO_INPUT_INVALID", "无法读取视频信息") from None
    try:
        deck = SlidePageDetectorV2(settings=settings).detect(
            video_path,
            video_id,
            info.duration,
            overwrite=overwrite,
        )
    except SlideDetectionV2Error as exc:
        logger.warning("V2 幻灯片页面检测失败: %s", type(exc).__name__)
        raise ApiError(500, "SLIDE_V2_DETECTION_FAILED", "V2 幻灯片页面检测失败") from None
    return _slide_response(deck)


@router.get(
    "/videos/{video_id}/slides/v2",
    response_model=SlideDeckResponse,
)
def get_slides_v2(
    video_id: str,
    settings: Settings = Depends(get_app_settings),
) -> SlideDeckResponse:
    _validate_video_id(video_id)
    try:
        deck = SlideStorage(
            settings=settings,
            slides_dir=settings.slides_v2_dir,
        ).load(video_id)
    except SlideDeckNotFoundError:
        raise ApiError(404, "SLIDES_NOT_FOUND", "V2 幻灯片页面数据不存在") from None
    except SlideDeckSchemaError:
        raise ApiError(500, "SLIDES_CORRUPT", "V2 幻灯片页面数据损坏") from None
    except SlideDeckIOError:
        raise ApiError(500, "SLIDES_IO_ERROR", "V2 幻灯片页面数据读取失败") from None
    return _slide_response(deck)


@router.get("/videos/{video_id}/slides/v2/{page_id}/image")
def get_slide_image_v2(
    video_id: str,
    page_id: str,
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    _validate_video_id(video_id)
    try:
        image = SlideStorage(
            settings=settings,
            slides_dir=settings.slides_v2_dir,
        ).resolve_image(video_id, page_id)
    except SlideDeckNotFoundError:
        raise ApiError(404, "SLIDE_IMAGE_NOT_FOUND", "页面或页面图片不存在") from None
    except SlideDeckSchemaError:
        raise ApiError(422, "INVALID_PAGE_ID", "页面标识不合法") from None
    except SlideDeckIOError:
        raise ApiError(500, "SLIDES_IO_ERROR", "幻灯片页面图片读取失败") from None
    return FileResponse(image, media_type="image/jpeg", filename=image.name)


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
    _ensure_not_deleting(settings, video_id)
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
    mode: str | None = Query(None, pattern="^(ai|original)$"),
    settings: Settings = Depends(get_app_settings),
    storage: AnalysisStorage = Depends(get_storage),
    registry: TaskRegistry = Depends(get_task_registry),
    export_service: ExportService = Depends(get_export_service),
) -> FileResponse:
    _validate_video_id(video_id)
    _ensure_not_deleting(settings, video_id)
    exports_dir = Path(settings.exports_dir)
    if mode == "original":
        path = _safe_export_path(
            exports_dir / original_output_name(video_id),
            exports_dir,
        )
        if not path.is_file():
            try:
                deck = SlideStorage(settings=settings).load(video_id)
                build_original_ppt(
                    deck,
                    project_root=settings.project_root,
                    slides_dir=settings.slides_dir,
                    output_path=path,
                    overwrite=False,
                )
            except SlideDeckNotFoundError:
                raise ApiError(
                    404, "SLIDES_NOT_FOUND", "幻灯片页面数据不存在"
                ) from None
            except SlideDeckSchemaError:
                raise ApiError(500, "SLIDES_CORRUPT", "幻灯片页面数据损坏") from None
            except SlideDeckIOError:
                raise ApiError(
                    500, "SLIDES_IO_ERROR", "幻灯片页面数据读取失败"
                ) from None
            except SlidePptError:
                raise ApiError(
                    500, "SLIDE_PPT_FAILED", "原始截图 PPT 生成失败"
                ) from None
            except FileExistsError:
                if not path.is_file():
                    raise ApiError(
                        500, "SLIDE_PPT_FAILED", "原始截图 PPT 生成失败"
                    ) from None
        if not path.is_file():
            raise ApiError(500, "SLIDE_PPT_FAILED", "原始截图 PPT 生成失败")
        return FileResponse(
            path,
            media_type=_PPT_MEDIA_TYPE,
            filename=path.name,
        )

    document = _load_document(video_id, registry, storage)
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
