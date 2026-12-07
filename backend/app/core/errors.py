"""领域异常基类。

约定：
- 所有可预期异常继承 ``MonkeyKnowError``，便于后续 API 层统一映射；
- ``message`` 面向用户与日志，**不得**包含 API Key 或完整转录正文；
- ``code`` 用于前端与日志分类，稳定且为大写下划线格式。
"""

from __future__ import annotations


class MonkeyKnowError(Exception):
    """项目所有可预期异常的基类。"""

    code = "MONKEY_KNOW_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code

    def __str__(self) -> str:
        return self.message


class TranscriptError(MonkeyKnowError):
    """转录相关异常的基类。"""

    code = "TRANSCRIPT_ERROR"


class TranscriptEmptyError(TranscriptError):
    """转录为空：没有可分析的语音片段。"""

    code = "TRANSCRIPT_EMPTY"


class TranscriptFormatError(TranscriptError):
    """转录结构不合法：字段缺失、类型错误、时间倒置等。"""

    code = "TRANSCRIPT_FORMAT"


class SegmentNotFoundError(TranscriptError):
    """引用了不存在的转录片段。"""

    code = "SEGMENT_NOT_FOUND"

    def __init__(self, segment_id: int) -> None:
        super().__init__(f"转录片段不存在: {segment_id}")
        self.segment_id = segment_id


class AnalysisValidationError(MonkeyKnowError):
    """AI 分析结果无法通过结构或业务校验。"""

    code = "ANALYSIS_VALIDATION"
