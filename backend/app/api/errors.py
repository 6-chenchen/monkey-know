"""API 统一异常响应与异常到 HTTP 的映射。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.ai_analyzer import (
    AIContentQualityError,
    AIAnalyzerError,
    AIResponseFormatError,
)
from app.core.ai_service import (
    AIEmptyResponseError,
    AIProviderError,
    AIServiceError,
    AITimeoutError,
)
from app.core.config import ConfigError
from app.core.errors import (
    AnalysisValidationError,
    MonkeyKnowError,
    TranscriptEmptyError,
    TranscriptError,
    TranscriptFormatError,
)
from app.core.storage import (
    StorageConflictError,
    StorageCorruptError,
    StorageError,
    StorageIOError,
    StorageNotFoundError,
    StorageSchemaError,
    StorageVideoIdMismatchError,
)
from app.core.video_analysis_service import (
    VideoAnalysisError,
    VideoInputError,
    VideoTranscriptEmptyError,
)

logger = logging.getLogger(__name__)


class ApiError(Exception):
    """路由层可直接抛出的 HTTP 错误。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class ExportCleanupError(MonkeyKnowError):
    """覆盖分析前无法清理旧导出文件。"""

    code = "EXPORT_CLEANUP_FAILED"


def _error_spec(exc: Exception) -> tuple[int, str, str]:
    """返回 (HTTP 状态码, 稳定错误码, 安全消息)。

    顺序必须具体异常在前，避免父类抢先匹配。
    """
    if isinstance(exc, ApiError):
        return exc.status_code, exc.code, exc.message
    if isinstance(exc, AITimeoutError):
        return 504, "AI_TIMEOUT", "AI 请求超时"
    if isinstance(exc, AIContentQualityError):
        return 502, "AI_CONTENT_QUALITY", "AI 生成内容质量不达标"
    if isinstance(exc, AIResponseFormatError):
        return 502, "AI_CONTENT_INVALID", "AI 返回内容格式不合法"
    if isinstance(exc, AIProviderError):
        return 502, "AI_PROVIDER_ERROR", "AI 服务调用失败"
    if isinstance(exc, AIEmptyResponseError):
        return 502, "AI_PROVIDER_ERROR", "AI 返回内容为空"
    if isinstance(exc, AIServiceError):
        return 502, "AI_SERVICE_ERROR", "AI 服务调用失败"
    if isinstance(exc, AIAnalyzerError):
        return 502, "AI_CONTENT_INVALID", "AI 返回内容校验失败"
    if isinstance(exc, AnalysisValidationError):
        return 502, "AI_CONTENT_INVALID", "AI 分析结果校验失败"

    if isinstance(exc, ConfigError):
        return 503, "CONFIG_ERROR", "服务配置不完整"
    if isinstance(exc, ExportCleanupError):
        return 500, "EXPORT_CLEANUP_FAILED", "旧导出文件清理失败"
    if isinstance(exc, StorageConflictError):
        return 409, "STORAGE_CONFLICT", "分析结果已存在"
    if isinstance(exc, StorageNotFoundError):
        return 404, "ANALYSIS_NOT_FOUND", "分析结果不存在"
    if isinstance(exc, (StorageCorruptError, StorageVideoIdMismatchError)):
        return 500, "ANALYSIS_CORRUPT", "分析结果文件损坏"
    if isinstance(exc, StorageSchemaError):
        return 500, "ANALYSIS_SCHEMA_INVALID", "分析结果不符合数据契约"
    if isinstance(exc, StorageIOError):
        return 500, "STORAGE_IO_ERROR", "分析结果存储失败"
    if isinstance(exc, StorageError):
        return 500, "STORAGE_ERROR", "分析结果存储失败"

    if isinstance(exc, VideoTranscriptEmptyError):
        return 422, "TRANSCRIPT_EMPTY", "视频没有可用语音片段"
    if isinstance(exc, VideoInputError):
        return 422, "VIDEO_INPUT_INVALID", "视频输入不合法"
    if isinstance(exc, VideoAnalysisError):
        return 500, "VIDEO_ANALYSIS_ERROR", "视频分析失败"

    if isinstance(exc, TranscriptEmptyError):
        return 422, "TRANSCRIPT_EMPTY", "转录内容为空"
    if isinstance(exc, (TranscriptFormatError, TranscriptError)):
        return 422, "TRANSCRIPT_ERROR", "转录内容不合法"

    if isinstance(exc, FileExistsError):
        return 409, "STORAGE_CONFLICT", "目标文件已存在"
    if isinstance(exc, MonkeyKnowError):
        return 500, "INTERNAL_ERROR", "服务器内部错误"
    if isinstance(exc, OSError):
        return 500, "EXPORT_FAILED", "文件操作失败"
    return 500, "INTERNAL_ERROR", "服务器内部错误"


def _payload(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def task_error(exc: Exception) -> tuple[str, str]:
    """后台任务使用的安全错误信息，不包含 traceback/内部路径。"""
    status_code, code, message = _error_spec(exc)
    if status_code >= 500 and code == "INTERNAL_ERROR":
        logger.exception("后台分析任务失败", exc_info=exc)
        return code, "分析任务失败"
    if status_code == 500:
        logger.warning("后台分析任务失败: %s", type(exc).__name__)
    return code, message


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_payload(exc.code, exc.message),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_payload("VALIDATION_ERROR", "请求参数校验失败"),
        )

    @app.exception_handler(MonkeyKnowError)
    async def handle_domain(
        _request: Request, exc: MonkeyKnowError
    ) -> JSONResponse:
        status_code, code, message = _error_spec(exc)
        return JSONResponse(
            status_code=status_code,
            content=_payload(code, message),
        )

    @app.exception_handler(Exception)
    async def handle_unknown(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("未处理的 API 异常", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=_payload("INTERNAL_ERROR", "服务器内部错误"),
        )
