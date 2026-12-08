"""AI 分析调用与编排服务。

职责边界：

- 调用 DeepSeek（通过 OpenAI SDK 的 Chat Completions）；
- 复用 ``prompts`` 构建消息；
- 复用 ``ai_analyzer`` 解析、校验、回填、清理；
- 组装 ``AnalysisDocument``。

不负责文件存储、Word/PPT 导出、FastAPI 路由。
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any

import openai
from openai import OpenAI
from pydantic import ValidationError

from app.core.ai_analyzer import (
    AIAnalyzerError,
    AIResponseFormatError,
    cleanup_dangling_references,
    enrich_knowledge_points,
    find_suspicious_time_fields,
    parse_ai_response,
    validate_ai_payload,
)
from app.core.config import ConfigError, Settings, get_settings
from app.core.errors import AnalysisValidationError
from app.core.prompts import (
    PROMPT_VERSION,
    build_messages,
)
from app.core.schemas import (
    AnalysisContent,
    AnalysisDocument,
    GenerationInfo,
    SourceInfo,
    TokenUsage,
    Transcript,
    ValidationWarning,
)
from app.core.transcript import compute_transcript_hash

__all__ = [
    "AIEmptyResponseError",
    "AIAnalysisService",
    "AIProviderError",
    "AIServiceError",
    "AITimeoutError",
]


class AIServiceError(AIAnalyzerError):
    """AI 调用/编排层安全异常基类。"""

    code = "AI_SERVICE_ERROR"


class AIEmptyResponseError(AIServiceError):
    """模型返回空 choices/message/content。"""

    code = "AI_EMPTY_RESPONSE"


class AIProviderError(AIServiceError):
    """DeepSeek/OpenAI 调用失败；消息不包含响应正文。"""

    code = "AI_PROVIDER_ERROR"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.request_id = request_id


class AITimeoutError(AIProviderError):
    """AI 请求超时。"""

    code = "AI_TIMEOUT"

    def __init__(self) -> None:
        super().__init__("AI 请求超时", retryable=True)


#: 仅供服务层把 Pydantic 错误转换为安全消息；不使用 input/原始 msg。
_SAFE_DOCUMENT_REASONS = {
    "missing": "缺少必填字段",
    "string_type": "类型错误",
    "int_type": "类型错误",
    "float_type": "类型错误",
    "bool_type": "类型错误",
    "list_type": "类型错误",
    "dict_type": "类型错误",
    "string_too_short": "长度不足",
    "string_too_long": "长度超限",
    "too_short": "数量不足",
    "too_long": "数量超限",
    "literal_error": "取值不在允许范围",
    "value_error": "字段校验失败",
    "greater_than": "数值超出范围",
    "greater_than_equal": "数值超出范围",
    "less_than": "数值超出范围",
    "less_than_equal": "数值超出范围",
    "string_pattern_mismatch": "格式不符合要求",
}


def _format_document_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors()[:10]:
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        error_type = str(error.get("type", "validation_error"))
        reason = _SAFE_DOCUMENT_REASONS.get(error_type, "校验失败")
        parts.append(f"{location}: {reason}")
    return "AI 文档校验失败: " + "; ".join(parts)


class AIAnalysisService:
    """同步 AI 分析编排服务。

    ``client`` 为可选注入的鸭子类型对象，只需提供
    ``client.chat.completions.create(...)``。注入后不会再创建真实客户端。
    """

    def __init__(
        self,
        settings: Settings | None = None,
        client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._client = client

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = get_settings()
        return self._settings

    def analyze(
        self,
        transcript: Transcript,
        *,
        source_duration_sec: float | None = None,
    ) -> AnalysisDocument:
        """执行完整 AI 分析并返回 AnalysisDocument。"""
        settings = self.settings

        # 1. API Key 必须是安全读取且非空；空 Key 不发起请求。
        api_key = settings.deepseek_api_key.get_secret_value()
        if not api_key.strip():
            raise ConfigError([("DEEPSEEK_API_KEY", "未配置")])

        # 2. 构建消息；超长转录在此直接失败，不进行内容重试。
        messages = build_messages(transcript)

        # 3-5. 请求、空响应/坏 JSON 内容重试、解析 JSON。
        started_at = time.perf_counter()
        response, raw_dict, attempts = self._request_with_content_retries(
            messages, settings
        )
        latency_ms = max(0, int(round((time.perf_counter() - started_at) * 1000)))

        # 6. 必须在 Schema 校验前扫描可疑时间字段。
        suspicious_fields = find_suspicious_time_fields(raw_dict)

        # 7. Schema 校验；失败不重试。
        payload = validate_ai_payload(raw_dict)

        # 8-10. 证据回填、有效 ID、引用清理。
        points, warnings = enrich_knowledge_points(payload, transcript)
        valid_ids = {point.id for point in points}
        cleaned = cleanup_dangling_references(payload, valid_ids)

        # 11-12. 用可信 KnowledgePoint 替换 cleanup 返回的 draft。
        content = self._build_content(cleaned, points)

        # 13. SourceInfo：真实视频时长优先，其次 transcript.duration_sec。
        duration_sec = self._resolve_duration(transcript, source_duration_sec)
        source = SourceInfo(
            duration_sec=duration_sec,
            language=transcript.language,
            segment_count=len(transcript.segments),
            transcript_hash=compute_transcript_hash(transcript),
        )

        # 14. GenerationInfo。
        generation = GenerationInfo(
            model=self._response_model(response, settings),
            prompt_version=PROMPT_VERSION,
            created_at=datetime.now(timezone.utc),
            latency_ms=latency_ms,
            finish_reason=self._finish_reason(response),
            thinking_enabled=settings.thinking_enabled,
            attempts=attempts,
            usage=self._token_usage(response),
        )

        # 15. 合并 warning 并返回 AnalysisDocument。
        return self._build_document(
            transcript=transcript,
            source=source,
            generation=generation,
            content=content,
            warnings=warnings,
            suspicious_fields=suspicious_fields,
        )

    # ------------------------------------------------------------------
    # 请求与响应
    # ------------------------------------------------------------------

    def _get_client(self, settings: Settings) -> Any:
        if self._client is not None:
            return self._client

        api_key = settings.deepseek_api_key.get_secret_value()
        if not api_key.strip():
            raise ConfigError([("DEEPSEEK_API_KEY", "未配置")])

        self._client = OpenAI(
            api_key=api_key,
            base_url=settings.deepseek_base_url,
            timeout=settings.deepseek_timeout_sec,
            max_retries=settings.deepseek_max_retries,
        )
        return self._client

    def _call_model(
        self,
        messages: list[dict[str, str]],
        settings: Settings,
    ) -> Any:
        client = self._get_client(settings)
        kwargs: dict[str, Any] = {
            "model": settings.deepseek_model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "max_tokens": settings.deepseek_max_tokens,
            "temperature": settings.deepseek_temperature,
            "extra_body": {"thinking": {"type": settings.deepseek_thinking}},
        }

        error: AIServiceError | None = None
        try:
            return client.chat.completions.create(**kwargs)
        except openai.APITimeoutError:
            error = AITimeoutError()
        except openai.AuthenticationError:
            error = AIProviderError("AI 服务认证失败", retryable=False)
        except openai.RateLimitError:
            error = AIProviderError("AI 服务限流", retryable=True)
        except openai.BadRequestError:
            error = AIProviderError("AI 请求参数不合法", retryable=False)
        except openai.APIStatusError as exc:
            status_code = getattr(exc, "status_code", None)
            request_id = getattr(exc, "request_id", None)
            error = AIProviderError(
                f"AI 服务返回 HTTP {status_code}",
                retryable=bool(status_code and status_code >= 500),
                status_code=status_code,
                request_id=request_id,
            )
        except openai.APIConnectionError:
            error = AIProviderError("AI 服务连接失败", retryable=True)
        except openai.APIError:
            error = AIProviderError("AI 服务调用失败", retryable=False)

        if error is not None:
            # 在 except 外抛出，避免 __context__ 挂载 SDK 原始异常/响应对象。
            raise error from None

        raise AIProviderError("AI 服务调用失败", retryable=False)

    def _request_with_content_retries(
        self,
        messages: list[dict[str, str]],
        settings: Settings,
    ) -> tuple[Any, dict[str, Any], int]:
        """应用层内容重试：空 content / 坏 JSON 最多额外请求一次。

        返回 ``(成功响应, 解析后的 dict, 应用层请求次数)``。
        SDK 的 max_retries 是网络层重试，不计入这里的 attempts。
        """
        attempts = 0
        last_error: AIResponseFormatError | AIEmptyResponseError | None = None

        for _ in range(2):
            attempts += 1
            response = self._call_model(messages, settings)

            if self._finish_reason(response) == "length":
                # 截断的 JSON 不能作为有效结果；内容重试预计仍会截断。
                raise AIResponseFormatError("AI 响应因长度截断")

            content = self._content(response)
            if not content or not content.strip():
                last_error = AIEmptyResponseError("AI 返回空响应")
                continue

            try:
                raw_dict = parse_ai_response(content)
            except AIResponseFormatError as exc:
                last_error = exc
                continue

            return response, raw_dict, attempts

        if last_error is None:
            last_error = AIEmptyResponseError("AI 返回空响应")
        raise last_error

    @staticmethod
    def _content(response: Any) -> str | None:
        choices = getattr(response, "choices", None) or []
        if not choices:
            return None
        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)
        if not isinstance(content, str):
            return None
        return content

    @staticmethod
    def _finish_reason(response: Any) -> str | None:
        choices = getattr(response, "choices", None) or []
        if not choices:
            return None
        return getattr(choices[0], "finish_reason", None)

    @staticmethod
    def _response_model(response: Any, settings: Settings) -> str:
        model = getattr(response, "model", None)
        if isinstance(model, str) and model.strip():
            return model
        return settings.deepseek_model

    @staticmethod
    def _token_usage(response: Any) -> TokenUsage:
        usage = getattr(response, "usage", None)

        def token(name: str) -> int:
            if usage is None:
                return 0
            value = getattr(usage, name, 0)
            try:
                return max(0, int(value or 0))
            except (TypeError, ValueError):
                return 0

        prompt = token("prompt_tokens")
        completion = token("completion_tokens")
        total = token("total_tokens")
        if total == 0:
            total = prompt + completion
        return TokenUsage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
        )

    # ------------------------------------------------------------------
    # 文档组装
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_duration(
        transcript: Transcript,
        source_duration_sec: float | None,
    ) -> float:
        duration = (
            source_duration_sec
            if source_duration_sec is not None
            else transcript.duration_sec
        )
        if duration is None:
            raise AnalysisValidationError("无法确定有效视频时长")
        if not math.isfinite(duration) or duration <= 0:
            raise AnalysisValidationError("无法确定有效视频时长")
        return float(duration)

    @staticmethod
    def _build_content(cleaned: Any, points: list[Any]) -> AnalysisContent:
        data = cleaned.model_dump()
        data["knowledge_points"] = [point.model_dump() for point in points]

        try:
            return AnalysisContent.model_validate(data)
        except ValidationError as exc:
            message = _format_document_validation_error(exc)

        # 在 except 外抛出，避免 __context__ 挂载含 input 的 ValidationError。
        raise AnalysisValidationError(message) from None

    def _build_document(
        self,
        *,
        transcript: Transcript,
        source: SourceInfo,
        generation: GenerationInfo,
        content: AnalysisContent,
        warnings: list[ValidationWarning],
        suspicious_fields: list[str],
    ) -> AnalysisDocument:
        all_warnings = list(warnings)
        if suspicious_fields:
            all_warnings.append(
                ValidationWarning(
                    code="SUSPICIOUS_TIME_FIELDS",
                    message="AI 响应包含可疑时间字段: "
                    + ", ".join(suspicious_fields),
                )
            )

        try:
            return AnalysisDocument(
                video_id=transcript.video_id,
                source=source,
                generation=generation,
                warnings=all_warnings,
                content=content,
            )
        except ValidationError as exc:
            message = _format_document_validation_error(exc)

        raise AnalysisValidationError(message) from None
