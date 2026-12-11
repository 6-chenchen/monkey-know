"""Offline tests for first-response diagnosis before retry blocking."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.ai_response_diagnostics import (
    DiagnosticCompletions,
    SecondRequestBlocked,
)


def _response(content, *, finish_reason="stop"):
    return SimpleNamespace(
        id="resp_test",
        model="deepseek-flash",
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=11,
            completion_tokens=22,
            total_tokens=33,
        ),
    )


class _Real:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        return self.response


def test_valid_first_response_is_recorded_and_second_is_blocked():
    real = _Real(_response('{"title": "ok"}'))
    diagnostic = DiagnosticCompletions(real)

    result = diagnostic.create(model="deepseek-flash")
    assert result.id == "resp_test"
    snapshot = diagnostic.snapshot()
    assert snapshot["http_calls"] == 1
    assert snapshot["first_failure"] is None
    assert snapshot["first_response"]["parsed_top_level_keys"] == ["title"]
    assert snapshot["first_response"]["usage"]["total_tokens"] == 33

    with pytest.raises(SecondRequestBlocked):
        diagnostic.create(model="deepseek-flash")
    assert diagnostic.snapshot()["second_attempts"] == 1
    assert diagnostic.snapshot()["second_request_blocked"] is True


def test_invalid_json_records_original_parse_failure_before_retry():
    real = _Real(_response("not-json"))
    diagnostic = DiagnosticCompletions(real)

    diagnostic.create(model="deepseek-flash")
    failure = diagnostic.snapshot()["first_failure"]
    assert failure["stage"] == "parse_ai_response"
    assert failure["error_type"] == "AIResponseFormatError"
    assert failure["error"] == "AI 响应不是有效 JSON"
    assert failure["content"] == "not-json"

    with pytest.raises(SecondRequestBlocked):
        diagnostic.create(model="deepseek-flash")
    # The guard still reports the first failure, not itself as the root cause.
    assert diagnostic.snapshot()["first_failure"] == failure
    assert diagnostic.snapshot()["http_calls"] == 1


def test_empty_content_records_extraction_failure():
    real = _Real(_response("   "))
    diagnostic = DiagnosticCompletions(real)

    diagnostic.create(model="deepseek-flash")
    failure = diagnostic.snapshot()["first_failure"]
    assert failure["stage"] == "content_extraction"
    assert failure["error_type"] == "AIEmptyResponseError"
    assert diagnostic.snapshot()["first_response"]["content_type"] == "str"


def test_transport_error_is_recorded_and_not_masked():
    class _Boom:
        def create(self, **kwargs):
            raise RuntimeError("network down")

    diagnostic = DiagnosticCompletions(_Boom())
    with pytest.raises(RuntimeError, match="network down"):
        diagnostic.create(model="deepseek-flash")
    assert diagnostic.snapshot()["first_failure"] == {
        "stage": "transport",
        "error_type": "RuntimeError",
        "error": "network down",
    }
