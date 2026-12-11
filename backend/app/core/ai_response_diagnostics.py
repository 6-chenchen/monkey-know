"""Safe diagnostics for a deliberately single-call AI acceptance run.

No API client is created here.  The wrapper records the first response and its
parse failure before any second call is blocked, so a retry guard can never
hide the original failure.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.core.ai_analyzer import parse_ai_response


class SecondRequestBlocked(RuntimeError):
    """Raised instead of issuing a second paid request."""


def _token(usage: Any, name: str) -> int:
    try:
        return max(0, int(getattr(usage, name, 0) or 0))
    except (TypeError, ValueError):
        return 0


class DiagnosticCompletions:
    """Wrap ``client.chat.completions``; allow exactly one HTTP request."""

    def __init__(self, real: Any) -> None:
        self.real = real
        self.calls = 0
        self.second_attempts = 0
        self.first_response: dict[str, Any] | None = None
        self.first_failure: dict[str, Any] | None = None

    def create(self, **kwargs: Any) -> Any:
        if self.calls:
            self.second_attempts += 1
            raise SecondRequestBlocked(
                "acceptance forbids a second DeepSeek request"
            ) from None
        self.calls += 1
        try:
            response = self.real.create(**kwargs)
        except Exception as exc:
            self.first_failure = {
                "stage": "transport",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            raise
        self._record(response)
        return response

    def _record(self, response: Any) -> None:
        choices = getattr(response, "choices", None) or []
        choice = choices[0] if choices else None
        message = getattr(choice, "message", None) if choice else None
        content = getattr(message, "content", None) if message else None
        usage = getattr(response, "usage", None)
        record: dict[str, Any] = {
            "response_id": getattr(response, "id", None),
            "model": getattr(response, "model", None),
            "choices": len(choices),
            "finish_reason": getattr(choice, "finish_reason", None)
            if choice
            else None,
            "content_type": type(content).__name__,
            "content_length": len(content) if isinstance(content, str) else None,
            "content_sha256": (
                hashlib.sha256(content.encode("utf-8")).hexdigest()
                if isinstance(content, str)
                else None
            ),
            "usage": {
                "prompt_tokens": _token(usage, "prompt_tokens"),
                "completion_tokens": _token(usage, "completion_tokens"),
                "total_tokens": _token(usage, "total_tokens"),
            },
            "content": content if isinstance(content, str) else None,
        }
        self.first_response = record

        if not isinstance(content, str) or not content.strip():
            self.first_failure = {
                "stage": "content_extraction",
                "error_type": "AIEmptyResponseError",
                "error": "AI response content is empty or not a string",
                "content_type": type(content).__name__,
            }
            return
        try:
            parsed = parse_ai_response(content)
        except Exception as exc:
            self.first_failure = {
                "stage": "parse_ai_response",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "content": content,
            }
            return
        self.first_failure = None
        record["parsed_top_level_keys"] = sorted(str(key) for key in parsed)

    def snapshot(self) -> dict[str, Any]:
        return {
            "http_calls": self.calls,
            "second_attempts": self.second_attempts,
            "second_request_blocked": self.second_attempts > 0,
            "first_response": self.first_response,
            "first_failure": self.first_failure,
        }
