import copy
import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

import app.core.ai_service as ai_service_module
from app.core.ai_analyzer import (
    AIContentQualityError,
    AIResponseFormatError,
)
from app.core.ai_service import (
    AIAnalysisService,
    AIEmptyResponseError,
)
from app.core.config import ConfigError, Settings
from app.core.errors import AnalysisValidationError
from app.core.prompts import MAX_TRANSCRIPT_CHARS, PROMPT_VERSION, TranscriptTooLongError
from app.core.schemas import (
    AnalysisDocument,
    Transcript,
    TranscriptSegment,
    ValidationWarning,
)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("fake client 没有更多响应")
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeChatClient:
    def __init__(self, responses):
        self.completions = _FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)

    @property
    def calls(self) -> list[dict]:
        return self.completions.calls


def _usage(prompt=10, completion=20, total=30):
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
    )


def _response(
    content,
    *,
    finish_reason="stop",
    model="deepseek-flash",
    usage=_usage(),
):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
                finish_reason=finish_reason,
            )
        ],
        model=model,
        usage=usage,
    )


def _empty_response():
    return SimpleNamespace(choices=[], model="deepseek-flash", usage=None)


def _settings(**overrides) -> Settings:
    values = {
        "deepseek_api_key": SecretStr("sk-test-key"),
        "deepseek_model": "deepseek-flash",
        "deepseek_base_url": "https://api.deepseek.com",
        "deepseek_timeout_sec": 180.0,
        "deepseek_max_retries": 2,
        "deepseek_max_tokens": 16000,
        "deepseek_temperature": 0.2,
        "deepseek_thinking": "disabled",
    }
    values.update(overrides)
    return Settings(**values)


def _valid_content(valid_ai_payload: dict) -> str:
    return json.dumps(valid_ai_payload, ensure_ascii=False)


def _valid_response(valid_ai_payload: dict, **kwargs):
    return _response(_valid_content(valid_ai_payload), **kwargs)


def _service(
    *,
    settings: Settings | None = None,
    responses=None,
) -> tuple[AIAnalysisService, FakeChatClient]:
    if responses is None:
        responses = []
    client = FakeChatClient(responses)
    return AIAnalysisService(settings=settings or _settings(), client=client), client


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestAIAnalysisService:
    def test_full_success_returns_analysis_document(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        document = service.analyze(
            sample_transcript, source_duration_sec=45.0
        )

        assert isinstance(document, AnalysisDocument)
        assert document.video_id == sample_transcript.video_id
        assert document.source.duration_sec == 45.0
        assert document.source.segment_count == len(sample_transcript.segments)
        assert document.source.transcript_hash.startswith("sha256:")
        assert document.source.language == sample_transcript.language

        assert document.generation.model == "deepseek-flash"
        assert document.generation.prompt_version == PROMPT_VERSION
        assert document.generation.created_at.tzinfo is not None
        assert document.generation.attempts == 1
        assert document.generation.usage.prompt_tokens == 10
        assert document.generation.usage.completion_tokens == 20
        assert document.generation.usage.total_tokens == 30

        assert len(document.content.knowledge_points) == 2
        assert all(
            point.quote_verified is True
            for point in document.content.knowledge_points
        )
        assert all(
            point.start_sec <= point.end_sec
            for point in document.content.knowledge_points
        )
        assert document.warnings == []

        assert len(client.calls) == 1
        call = client.calls[0]
        assert call["model"] == "deepseek-flash"
        assert call["response_format"] == {"type": "json_object"}
        assert call["max_tokens"] == 16000
        assert call["temperature"] == 0.2
        assert call["extra_body"] == {"thinking": {"type": "disabled"}}
        assert call["messages"][0]["role"] == "system"
        assert call["messages"][1]["role"] == "user"

    def test_missing_api_key_fails_without_request(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            settings=_settings(deepseek_api_key=SecretStr("")),
            responses=[_valid_response(valid_ai_payload)],
        )

        with pytest.raises(ConfigError) as excinfo:
            service.analyze(sample_transcript)

        assert client.calls == []
        assert "sk-test-key" not in str(excinfo.value)

    def test_injected_client_does_not_create_real_client(
        self, sample_transcript, valid_ai_payload, monkeypatch
    ) -> None:
        def boom(**kwargs):
            raise AssertionError("注入 client 时不应创建真实 OpenAI 客户端")

        monkeypatch.setattr(ai_service_module, "OpenAI", boom)
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        document = service.analyze(sample_transcript)

        assert isinstance(document, AnalysisDocument)
        assert len(client.calls) == 1

    def test_client_creation_uses_settings(
        self, sample_transcript, valid_ai_payload, monkeypatch
    ) -> None:
        captured = {}

        def fake_openai(**kwargs):
            captured.update(kwargs)
            return FakeChatClient([_valid_response(valid_ai_payload)])

        monkeypatch.setattr(ai_service_module, "OpenAI", fake_openai)
        settings = _settings(
            deepseek_timeout_sec=12.5,
            deepseek_max_retries=3,
            deepseek_base_url="https://example.invalid/v1",
            deepseek_max_tokens=2048,
            deepseek_temperature=0.7,
        )
        service = AIAnalysisService(settings=settings)

        document = service.analyze(sample_transcript, source_duration_sec=40.0)

        assert isinstance(document, AnalysisDocument)
        assert captured["api_key"] == "sk-test-key"
        assert captured["base_url"] == "https://example.invalid/v1"
        assert captured["timeout"] == 12.5
        assert captured["max_retries"] == 3

    def test_empty_response_retries_once_then_succeeds(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[
                _empty_response(),
                _valid_response(valid_ai_payload),
            ]
        )

        document = service.analyze(sample_transcript)

        assert document.generation.attempts == 2
        assert len(client.calls) == 2

    def test_empty_response_twice_fails(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[_empty_response(), _empty_response()]
        )

        with pytest.raises(AIEmptyResponseError):
            service.analyze(sample_transcript)

        assert len(client.calls) == 2

    def test_invalid_json_retries_once_then_succeeds(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[
                _response("not-json"),
                _valid_response(valid_ai_payload),
            ]
        )

        document = service.analyze(sample_transcript)

        assert document.generation.attempts == 2
        assert len(client.calls) == 2

    def test_invalid_json_twice_fails(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[_response("not-json"), _response("{broken")]
        )

        with pytest.raises(AIResponseFormatError):
            service.analyze(sample_transcript)

        assert len(client.calls) == 2

    def test_schema_error_is_not_retried(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        invalid = copy.deepcopy(valid_ai_payload)
        invalid.pop("title")
        service, client = _service(
            responses=[_response(_valid_content(invalid))]
        )

        with pytest.raises(AnalysisValidationError):
            service.analyze(sample_transcript)

        assert len(client.calls) == 1

    def test_quality_error_is_not_retried(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        invalid = copy.deepcopy(valid_ai_payload)
        for point in invalid["knowledge_points"]:
            point["evidence"]["quote"] = "完全不存在的原文"
        service, client = _service(
            responses=[_response(_valid_content(invalid))]
        )

        with pytest.raises(AIContentQualityError):
            service.analyze(sample_transcript)

        assert len(client.calls) == 1

    def test_transcript_too_long_fails_before_request(self) -> None:
        transcript = Transcript(
            video_id="video-long",
            language="zh",
            duration_sec=10.0,
            segments=[
                TranscriptSegment(
                    id=0,
                    start=0.0,
                    end=10.0,
                    text="x" * (MAX_TRANSCRIPT_CHARS + 1),
                )
            ],
        )
        service, client = _service()

        with pytest.raises(TranscriptTooLongError):
            service.analyze(transcript)

        assert client.calls == []

    def test_finish_reason_length_fails_without_retry(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[
                _valid_response(valid_ai_payload, finish_reason="length")
            ]
        )

        with pytest.raises(AIResponseFormatError):
            service.analyze(sample_transcript)

        assert len(client.calls) == 1

    def test_suspicious_fields_are_scanned_before_schema_validation(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        data = copy.deepcopy(valid_ai_payload)
        data["start_sec"] = 999.0
        data["nested"] = {"frame_no": 42}
        service, client = _service(
            responses=[_response(_valid_content(data))]
        )

        document = service.analyze(sample_transcript)

        assert len(client.calls) == 1
        assert any(
            warning.code == "SUSPICIOUS_TIME_FIELDS"
            for warning in document.warnings
        )
        warning = next(
            warning
            for warning in document.warnings
            if warning.code == "SUSPICIOUS_TIME_FIELDS"
        )
        assert "start_sec" in warning.message
        assert "frame_no" in warning.message
        assert isinstance(warning, ValidationWarning)

    def test_source_duration_takes_precedence(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        document = service.analyze(
            sample_transcript, source_duration_sec=45.0
        )

        assert document.source.duration_sec == 45.0
        assert len(client.calls) == 1

    def test_transcript_duration_is_used_when_source_missing(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        document = service.analyze(sample_transcript)

        assert document.source.duration_sec == sample_transcript.duration_sec
        assert len(client.calls) == 1

    def test_missing_duration_fails_safely(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        transcript = Transcript.model_construct(
            video_id=sample_transcript.video_id,
            language=sample_transcript.language,
            duration_sec=None,
            segments=sample_transcript.segments,
        )
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        with pytest.raises(AnalysisValidationError):
            service.analyze(transcript)

        assert len(client.calls) == 1

    def test_usage_none_defaults_to_zero(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[
                _valid_response(valid_ai_payload, usage=None)
            ]
        )

        document = service.analyze(sample_transcript)

        assert document.generation.usage.prompt_tokens == 0
        assert document.generation.usage.completion_tokens == 0
        assert document.generation.usage.total_tokens == 0
        assert len(client.calls) == 1

    def test_missing_response_model_uses_settings(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            settings=_settings(deepseek_model="custom-model"),
            responses=[
                _valid_response(valid_ai_payload, model=None)
            ],
        )

        document = service.analyze(sample_transcript)

        assert document.generation.model == "custom-model"
        assert len(client.calls) == 1

    def test_attempts_matches_application_request_count(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[
                _empty_response(),
                _valid_response(valid_ai_payload),
            ]
        )

        document = service.analyze(sample_transcript)

        assert document.generation.attempts == 2
        assert len(client.calls) == 2

    def test_sensitive_raw_response_not_in_exception(
        self, sample_transcript
    ) -> None:
        marker = "RAW_RESPONSE_SECRET_MARKER"
        service, client = _service(
            responses=[_response(marker), _response(marker)]
        )

        with pytest.raises(AIResponseFormatError) as excinfo:
            service.analyze(sample_transcript)

        assert marker not in str(excinfo.value)
        assert excinfo.value.__context__ is None
        assert excinfo.value.__cause__ is None
        assert len(client.calls) == 2

    def test_analysis_content_uses_enriched_points(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        document = service.analyze(
            sample_transcript, source_duration_sec=40.0
        )

        points = document.content.knowledge_points
        assert len(points) == 2
        for point in points:
            assert point.start_sec >= 0
            assert point.end_sec >= point.start_sec
            assert point.quote_verified is True

        # cleanup 的原 draft 没有 start_sec/end_sec/quote_verified，
        # 能构造成功说明使用的是 enrich 的可信列表。
        assert all(hasattr(point, "quote_verified") for point in points)
        assert len(client.calls) == 1

    def test_warning_structure_is_valid(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        data = copy.deepcopy(valid_ai_payload)
        data["start_sec"] = 1.0
        service, client = _service(
            responses=[_response(_valid_content(data))]
        )

        document = service.analyze(sample_transcript)

        assert document.warnings
        assert all(
            isinstance(warning, ValidationWarning)
            for warning in document.warnings
        )
        assert all(
            warning.code and warning.message
            for warning in document.warnings
        )
        assert len(client.calls) == 1

    def test_inputs_are_not_mutated(
        self, sample_transcript, valid_ai_payload
    ) -> None:
        before = copy.deepcopy(sample_transcript.model_dump())
        service, client = _service(
            responses=[_valid_response(valid_ai_payload)]
        )

        service.analyze(sample_transcript, source_duration_sec=40.0)

        assert sample_transcript.model_dump() == before
        assert len(client.calls) == 1

    def test_api_key_not_in_safe_exception(
        self, sample_transcript
    ) -> None:
        service, client = _service(
            settings=_settings(deepseek_api_key=SecretStr("sk-super-secret")),
            responses=[_response("not-json"), _response("not-json")],
        )

        with pytest.raises(AIResponseFormatError) as excinfo:
            service.analyze(sample_transcript)

        message = str(excinfo.value)
        assert "sk-super-secret" not in message
        assert "RAW_RESPONSE" not in message
        assert len(client.calls) == 2
