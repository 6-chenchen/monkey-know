"""AI 分析结果的纯逻辑处理（不调用 DeepSeek / OpenAI）。

本模块负责：

- 解析模型返回的 JSON（支持完整 Markdown 代码块，但不做正则截取）；
- 在 Pydantic 校验前扫描模型可能编造的时间字段；
- 校验 ``AIAnalysisPayload``；
- 通过原始转录回填知识点时间并校验 quote；
- 清理被丢弃知识点留下的悬空引用。

不负责：调用 API、读写文件、缓存或异步任务。
"""

from __future__ import annotations

import json
from collections.abc import Collection
from typing import Any

from pydantic import ValidationError

from app.core.errors import (
    AnalysisValidationError,
    MonkeyKnowError,
    SegmentNotFoundError,
    TranscriptFormatError,
)
from app.core.schemas import (
    AIAnalysisPayload,
    KnowledgePoint,
    Transcript,
    ValidationWarning,
)
from app.core.transcript import segment_span, verify_quote

__all__ = [
    "AIAnalyzerError",
    "AIContentQualityError",
    "AIResponseFormatError",
    "cleanup_dangling_references",
    "enrich_knowledge_points",
    "find_suspicious_time_fields",
    "parse_ai_response",
    "validate_ai_payload",
]

_SUSPICIOUS_TIME_FIELDS = frozenset(
    {
        "start_sec",
        "end_sec",
        "timestamp",
        "frame_no",
        "frame_number",
        "time_sec",
        "start_time",
        "end_time",
    }
)

#: 只输出安全的通用原因，绝不使用 Pydantic 的 input 或可能含值的原始 msg。
_SAFE_VALIDATION_REASONS = {
    "missing": "缺少必填字段",
    "string_type": "类型错误",
    "int_type": "类型错误",
    "float_type": "类型错误",
    "bool_type": "类型错误",
    "list_type": "类型错误",
    "dict_type": "类型错误",
    "int_parsing": "类型错误",
    "float_parsing": "类型错误",
    "bool_parsing": "类型错误",
    "string_too_short": "长度不足",
    "string_too_long": "长度超限",
    "too_short": "数量不足",
    "too_long": "数量超限",
    "string_pattern_mismatch": "格式不符合要求",
    "literal_error": "取值不在允许范围",
    "greater_than": "数值超出范围",
    "greater_than_equal": "数值超出范围",
    "less_than": "数值超出范围",
    "less_than_equal": "数值超出范围",
    "value_error": "字段校验失败",
}


class AIAnalyzerError(MonkeyKnowError):
    """AI 分析纯逻辑层异常基类。"""

    code = "AI_ANALYZER_ERROR"


class AIResponseFormatError(AIAnalyzerError):
    """AI 响应不是可用的 JSON 对象。"""

    code = "AI_RESPONSE_FORMAT"


class AIContentQualityError(AIAnalyzerError):
    """知识点证据质量不达标，或清理后内容不完整。"""

    code = "AI_CONTENT_QUALITY"


def parse_ai_response(content: str) -> dict[str, Any]:
    """解析 AI 返回的 JSON 对象。

    支持：

    - 标准 JSON 对象；
    - 完整包裹在 ```json ... ``` 或 ``` ... ``` 中的 JSON。

    只接受顶层 JSON 对象。空响应、空白、无效 JSON、非对象顶层结果都抛
    :class:`AIResponseFormatError`；错误消息不包含原始响应。
    """
    if not isinstance(content, str):
        raise AIResponseFormatError("AI 响应必须是字符串")

    text = content.strip()
    if not text:
        raise AIResponseFormatError("AI 响应为空")

    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) < 2:
            raise AIResponseFormatError("AI 响应的 Markdown 代码块不完整")

        opening = lines[0].strip().lower()
        if opening not in {"```", "```json"}:
            raise AIResponseFormatError("AI 响应使用了不支持的 Markdown 代码块标记")
        if lines[-1].strip() != "```":
            raise AIResponseFormatError("AI 响应的 Markdown 代码块未正确闭合")

        text = "\n".join(lines[1:-1]).strip()
        if not text:
            raise AIResponseFormatError("AI 响应的 Markdown 代码块为空")

    invalid_json = object()
    data: Any = invalid_json
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError, RecursionError):
        # 不在 except 内抛出：避免新异常通过 __context__ 挂载 JSONDecodeError
        # （其 .doc 可能包含完整原始响应）。
        pass

    if data is invalid_json:
        raise AIResponseFormatError("AI 响应不是有效 JSON") from None

    if not isinstance(data, dict):
        raise AIResponseFormatError("AI 响应顶层必须是 JSON 对象")
    return data


def find_suspicious_time_fields(data: dict[str, Any]) -> list[str]:
    """递归扫描模型返回的时间/帧字段，返回去重后的规范化字段名。

    字段名大小写不敏感；只返回字段名，不返回值，也不记录原始响应。
    """
    found: set[str] = set()

    def scan(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                key_text = str(key).lower()
                if key_text in _SUSPICIOUS_TIME_FIELDS:
                    found.add(key_text)
                scan(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                scan(child)

    scan(data)
    return sorted(found)


def _format_validation_errors(exc: ValidationError, limit: int = 10) -> str:
    """只保留安全的 loc 与通用原因，不输出 input 或原始 msg。"""
    parts: list[str] = []
    for error in exc.errors()[:limit]:
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        error_type = str(error.get("type", "validation_error"))
        reason = _SAFE_VALIDATION_REASONS.get(error_type, "校验失败")
        parts.append(f"{location}: {reason}")
    if not parts:
        return "AI 结果校验失败"
    return "AI 结果校验失败: " + "; ".join(parts)


def validate_ai_payload(data: dict[str, Any]) -> AIAnalysisPayload:
    """校验 AI 返回的字典并返回 ``AIAnalysisPayload``。

    Pydantic ``ValidationError`` 会转换为 ``AnalysisValidationError``，
    仅保留安全 loc/原因，不包含输入值，并用 ``from None`` 切断异常链。
    """
    try:
        return AIAnalysisPayload.model_validate(data)
    except ValidationError as exc:
        message = _format_validation_errors(exc)

    # 在 except 外抛出，避免 __context__ 挂载含 input_value 的原始异常。
    raise AnalysisValidationError(message) from None


def enrich_knowledge_points(
    payload: AIAnalysisPayload,
    transcript: Transcript,
) -> tuple[list[KnowledgePoint], list[ValidationWarning]]:
    """校验知识点证据、回填可信时间，并返回有效知识点与安全 warning。

    返回 ``(valid_knowledge_points, warnings)``。

    规则：

    - 时间只能来自 ``segment_span(transcript, evidence.segment_ids)``；
    - quote 必须通过 ``verify_quote``；
    - 无效知识点被剔除并记录 warning；
    - 全部无效，或无效比例严格大于 30%（按原始知识点总数）时，
      抛 ``AIContentQualityError``；恰好 30% 放行；
    - 不修改输入 payload 与 transcript。
    """
    total = len(payload.knowledge_points)
    valid_points: list[KnowledgePoint] = []
    warnings: list[ValidationWarning] = []

    for point in payload.knowledge_points:
        try:
            span = segment_span(transcript, point.evidence.segment_ids)
        except (SegmentNotFoundError, TranscriptFormatError):
            warnings.append(
                ValidationWarning(
                    code="INVALID_SEGMENT_REFERENCE",
                    message=f"知识点 {point.id} 的 segment_ids 无法回查，已丢弃",
                    ref=point.id,
                )
            )
            continue

        if not verify_quote(point.evidence.quote, span.text):
            warnings.append(
                ValidationWarning(
                    code="QUOTE_MISMATCH",
                    message=f"知识点 {point.id} 的 quote 与引用片段不匹配，已丢弃",
                    ref=point.id,
                )
            )
            continue

        point_data = point.model_dump()
        point_data.update(
            {
                "start_sec": span.start_sec,
                "end_sec": span.end_sec,
                "quote_verified": True,
            }
        )

        point: KnowledgePoint | None = None
        try:
            point = KnowledgePoint.model_validate(point_data)
        except ValidationError as exc:
            # 这不是普通的证据不匹配，而是可信结构无法构造；
            # 安全转换后中止，不伪装成“知识点无效”。
            message = _format_validation_errors(exc)

        if point is None:
            raise AnalysisValidationError(message) from None
        valid_points.append(point)

    invalid_count = total - len(valid_points)
    if not valid_points:
        raise AIContentQualityError(
            f"全部知识点证据校验失败（{invalid_count}/{total}）"
        )

    # 严格大于 30% 才失败：invalid * 10 > total * 3；恰好 30% 放行。
    if invalid_count * 10 > total * 3:
        raise AIContentQualityError(
            f"无效知识点比例超过 30%（{invalid_count}/{total}）"
        )

    return valid_points, warnings


def cleanup_dangling_references(
    payload: AIAnalysisPayload,
    valid_knowledge_point_ids: Collection[str],
) -> AIAnalysisPayload:
    """清理被丢弃知识点留下的引用，并返回通过 Schema 校验的新 payload。

    - Quiz、Misconceptions 删除引用无效知识点的条目；
    - Outline 移除无效 ID，清理后为空的章节删除；若 Outline 为空则失败；
    - LectureStage、PptSlide 保留，仅移除无效 ID；
    - 不修改输入 payload，不创建虚构知识点或引用。

    说明：本函数只清理引用；``knowledge_points`` 列表仍保留原 draft，
    最终可信知识点由 :func:`enrich_knowledge_points` 的结果替换。
    """
    valid_ids = set(valid_knowledge_point_ids)
    data = payload.model_dump()

    cleaned_outline: list[dict[str, Any]] = []
    for section in data["outline"]:
        section["knowledge_point_ids"] = [
            point_id
            for point_id in section["knowledge_point_ids"]
            if point_id in valid_ids
        ]
        if section["knowledge_point_ids"]:
            cleaned_outline.append(section)

    if not cleaned_outline:
        raise AIContentQualityError("清理后 outline 为空")

    data["outline"] = cleaned_outline
    data["quiz"] = [
        item for item in data["quiz"] if item["knowledge_point_id"] in valid_ids
    ]
    data["misconceptions"] = [
        item
        for item in data["misconceptions"]
        if item["knowledge_point_id"] in valid_ids
    ]

    for stage in data["lecture_plan"]["stages"]:
        stage["knowledge_point_ids"] = [
            point_id
            for point_id in stage["knowledge_point_ids"]
            if point_id in valid_ids
        ]

    for slide in data["ppt"]["slides"]:
        slide["knowledge_point_ids"] = [
            point_id
            for point_id in slide["knowledge_point_ids"]
            if point_id in valid_ids
        ]

    try:
        return AIAnalysisPayload.model_validate(data)
    except ValidationError as exc:
        message = _format_validation_errors(exc)

    # 在 except 外抛出，避免 __context__ 挂载含 input_value 的原始异常。
    raise AnalysisValidationError(message) from None
