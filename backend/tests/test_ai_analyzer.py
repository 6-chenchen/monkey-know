"""ai_analyzer 纯逻辑层离线测试：不调用真实 API。"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.ai_analyzer import (
    AIContentQualityError,
    AIResponseFormatError,
    cleanup_dangling_references,
    enrich_knowledge_points,
    find_suspicious_time_fields,
    parse_ai_response,
    validate_ai_payload,
)
from app.core.errors import AnalysisValidationError
from app.core.schemas import AIAnalysisPayload, AnalysisContent, KnowledgePoint


def _payload_with_points(
    valid_ai_payload: dict[str, Any],
    invalid_count: int,
    *,
    total: int = 10,
    invalid_mode: str = "quote",
) -> AIAnalysisPayload:
    """构造 total 个知识点的 payload；最后 invalid_count 个无效。"""
    data = copy.deepcopy(valid_ai_payload)
    base_point = data["knowledge_points"][0]
    points: list[dict[str, Any]] = []

    for index in range(1, total + 1):
        point = copy.deepcopy(base_point)
        point.update(
            {
                "id": f"kp{index}",
                "name": f"知识点 {index}",
                "aliases": [],
                "tags": [],
                "definition": f"知识点 {index} 的定义。",
                "explanation": "",
                "importance": 3,
                "difficulty": 3,
                "evidence": {
                    "quote": "进程是程序的一次执行过程",
                    "segment_ids": [1],
                },
            }
        )
        if index > total - invalid_count:
            if invalid_mode == "segment":
                point["evidence"] = {
                    "quote": "进程是程序的一次执行过程",
                    "segment_ids": [999],
                }
            else:
                point["evidence"] = {
                    "quote": "这段原文不存在于转录中",
                    "segment_ids": [1],
                }
        points.append(point)

    data["knowledge_points"] = points
    data["outline"] = [
        {
            "id": "sec1",
            "title": "全部知识点",
            "summary": "",
            "knowledge_point_ids": [point["id"] for point in points],
        }
    ]
    return AIAnalysisPayload.model_validate(data)


class TestParseAiResponse:
    def test_parses_standard_json_object(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        data = parse_ai_response(
            json.dumps(valid_ai_payload, ensure_ascii=False)
        )

        assert isinstance(data, dict)
        assert data["title"] == valid_ai_payload["title"]

    @pytest.mark.parametrize("opening", ["```json", "```", "```JSON"])
    def test_parses_complete_markdown_fence(
        self, valid_ai_payload: dict[str, Any], opening: str
    ) -> None:
        body = json.dumps(valid_ai_payload, ensure_ascii=False)
        content = f"{opening}\n{body}\n```"

        data = parse_ai_response(content)

        assert data["subject"] == valid_ai_payload["subject"]

    @pytest.mark.parametrize(
        "content",
        [
            "",
            "   \n\t",
            "{",
            "not json",
            "[]",
            '"string"',
            "123",
            "null",
            "true",
            "prefix {}",
            "```json\n{}\n",
            "```python\n{}\n```",
            "```json\n{}\n```\ntrailing",
            "before\n```json\n{}\n```",
            "```json\n{}\n```\n```json\n{}\n```",
        ],
    )
    def test_rejects_empty_invalid_or_non_object(self, content: str) -> None:
        with pytest.raises(AIResponseFormatError):
            parse_ai_response(content)

    def test_error_does_not_include_raw_response(self) -> None:
        content = "SECRET_RAW_MARKER not json"

        with pytest.raises(AIResponseFormatError) as excinfo:
            parse_ai_response(content)

        assert "SECRET_RAW_MARKER" not in str(excinfo.value)

    def test_error_context_is_cleared(self) -> None:
        marker = "PARSE_CONTEXT_SECRET_MARKER"
        content = '{"broken": "' + marker

        with pytest.raises(AIResponseFormatError) as excinfo:
            parse_ai_response(content)

        error = excinfo.value
        assert error.__context__ is None
        assert error.__cause__ is None
        assert error.__suppress_context__ is True
        assert marker not in repr(error)

    def test_non_string_is_rejected(self) -> None:
        with pytest.raises(AIResponseFormatError):
            parse_ai_response(123)  # type: ignore[arg-type]


class TestSuspiciousTimeFields:
    def test_finds_nested_case_insensitive_unique_names(self) -> None:
        data = {
            "title": "正常字段",
            "start_sec": 1,
            "nested": {
                "Start_Sec": 2,
                "timestamp": 3,
                "unrelated": {"value": 4},
            },
            "items": [
                {"frame_no": 5},
                {"frame_number": 6},
                {"time_sec": 7},
            ],
            "start_time": 8,
            "end_time": 9,
            "end_sec": 10,
        }

        fields = find_suspicious_time_fields(data)

        assert fields == [
            "end_sec",
            "end_time",
            "frame_no",
            "frame_number",
            "start_sec",
            "start_time",
            "time_sec",
            "timestamp",
        ]
        assert all(isinstance(field, str) for field in fields)
        assert "正常字段" not in fields

    def test_empty_data_returns_empty_list(self) -> None:
        assert find_suspicious_time_fields({}) == []


class TestValidateAiPayload:
    def test_accepts_valid_payload(self, valid_ai_payload: dict[str, Any]) -> None:
        payload = validate_ai_payload(valid_ai_payload)

        assert isinstance(payload, AIAnalysisPayload)
        assert payload.title == "进程与线程"

    def test_missing_field_is_reported_safely(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        data = copy.deepcopy(valid_ai_payload)
        data.pop("title")

        with pytest.raises(AnalysisValidationError) as excinfo:
            validate_ai_payload(data)

        message = str(excinfo.value)
        assert "title" in message
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__suppress_context__ is True

    def test_error_does_not_leak_input_value(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        data = copy.deepcopy(valid_ai_payload)
        data["quiz"][0]["answer"] = "LEAK_ANSWER_VALUE"

        with pytest.raises(AnalysisValidationError) as excinfo:
            validate_ai_payload(data)

        message = str(excinfo.value)
        assert "LEAK_ANSWER_VALUE" not in message
        assert "quiz" in message
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__suppress_context__ is True

    def test_error_context_is_cleared(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        marker = "VALIDATE_CONTEXT_SECRET_MARKER"
        data = copy.deepcopy(valid_ai_payload)
        data["quiz"][0]["answer"] = marker

        with pytest.raises(AnalysisValidationError) as excinfo:
            validate_ai_payload(data)

        error = excinfo.value
        assert error.__context__ is None
        assert error.__cause__ is None
        assert error.__suppress_context__ is True
        assert marker not in repr(error)


class TestEnrichKnowledgePoints:
    def test_valid_points_get_times_from_transcript(
        self, valid_ai_payload: dict[str, Any], sample_transcript
    ) -> None:
        payload = validate_ai_payload(valid_ai_payload)

        points, warnings = enrich_knowledge_points(payload, sample_transcript)

        assert warnings == []
        assert len(points) == 2
        assert points[0].id == "kp1"
        assert points[0].start_sec == 3.2
        assert points[0].end_sec == 12.4
        assert points[0].quote_verified is True
        assert points[1].start_sec == 12.4
        assert points[1].end_sec == 18.0

    def test_missing_segment_is_dropped_with_warning(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
    ) -> None:
        payload = _payload_with_points(
            valid_ai_payload, invalid_count=1, invalid_mode="segment"
        )

        points, warnings = enrich_knowledge_points(payload, sample_transcript)

        assert len(points) == 9
        assert len(warnings) == 1
        assert warnings[0].code == "INVALID_SEGMENT_REFERENCE"
        assert warnings[0].ref == "kp10"
        assert "进程是程序的一次执行过程" not in warnings[0].message

    def test_quote_mismatch_is_dropped_with_warning(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
    ) -> None:
        payload = _payload_with_points(
            valid_ai_payload, invalid_count=1, invalid_mode="quote"
        )

        points, warnings = enrich_knowledge_points(payload, sample_transcript)

        assert len(points) == 9
        assert len(warnings) == 1
        assert warnings[0].code == "QUOTE_MISMATCH"
        assert warnings[0].ref == "kp10"
        assert "这段原文不存在于转录中" not in warnings[0].message

    def test_exactly_thirty_percent_is_allowed(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
    ) -> None:
        payload = _payload_with_points(valid_ai_payload, invalid_count=3)

        points, warnings = enrich_knowledge_points(payload, sample_transcript)

        assert len(points) == 7
        assert len(warnings) == 3

    def test_one_of_three_invalid_fails(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
    ) -> None:
        payload = _payload_with_points(
            valid_ai_payload, invalid_count=1, total=3
        )

        with pytest.raises(AIContentQualityError) as excinfo:
            enrich_knowledge_points(payload, sample_transcript)

        assert "1/3" in str(excinfo.value)

    def test_knowledge_point_construction_failure_is_safe(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
        monkeypatch,
    ) -> None:
        payload = validate_ai_payload(valid_ai_payload)
        original = KnowledgePoint.model_validate
        marker = "CONSTRUCTION_CONTEXT_SECRET_MARKER"

        def boom(data):
            return original(
                {
                    "id": data["id"],
                    "name": data["name"],
                    "definition": data["definition"],
                    "evidence": {
                        "quote": marker,
                        "segment_ids": [1],
                    },
                }
            )

        monkeypatch.setattr(KnowledgePoint, "model_validate", boom)

        with pytest.raises(AnalysisValidationError) as excinfo:
            enrich_knowledge_points(payload, sample_transcript)

        error = excinfo.value
        assert marker not in str(error)
        assert error.__context__ is None
        assert error.__cause__ is None
        assert error.__suppress_context__ is True

    def test_more_than_thirty_percent_fails(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
    ) -> None:
        payload = _payload_with_points(valid_ai_payload, invalid_count=4)

        with pytest.raises(AIContentQualityError) as excinfo:
            enrich_knowledge_points(payload, sample_transcript)

        message = str(excinfo.value)
        assert "4/10" in message
        assert "这段原文不存在于转录中" not in message

    def test_all_invalid_fails(
        self,
        valid_ai_payload: dict[str, Any],
        sample_transcript,
    ) -> None:
        payload = _payload_with_points(valid_ai_payload, invalid_count=10)

        with pytest.raises(AIContentQualityError) as excinfo:
            enrich_knowledge_points(payload, sample_transcript)

        assert "10/10" in str(excinfo.value)

    def test_inputs_are_not_mutated(
        self, valid_ai_payload: dict[str, Any], sample_transcript
    ) -> None:
        payload = validate_ai_payload(valid_ai_payload)
        payload_before = copy.deepcopy(payload.model_dump())
        transcript_before = copy.deepcopy(sample_transcript.model_dump())

        enrich_knowledge_points(payload, sample_transcript)

        assert payload.model_dump() == payload_before
        assert sample_transcript.model_dump() == transcript_before


class TestCleanupDanglingReferences:
    def _payload_with_second_misconception(self, valid_ai_payload: dict[str, Any]):
        data = copy.deepcopy(valid_ai_payload)
        data["misconceptions"].append(
            {
                "knowledge_point_id": "kp2",
                "misconception": "线程就是进程",
                "correction": "线程是进程内的执行单元。",
            }
        )
        return validate_ai_payload(data)

    def test_quiz_misconception_outline_are_cleaned(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = self._payload_with_second_misconception(valid_ai_payload)

        cleaned = cleanup_dangling_references(payload, {"kp1"})

        assert [item.id for item in cleaned.quiz] == ["q1"]
        assert [item.knowledge_point_id for item in cleaned.misconceptions] == ["kp1"]
        assert [section.id for section in cleaned.outline] == ["sec1"]
        assert len(cleaned.knowledge_points) == 2

    def test_stages_and_slides_are_kept_with_empty_refs(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = self._payload_with_second_misconception(valid_ai_payload)

        cleaned = cleanup_dangling_references(payload, {"kp1"})

        assert len(cleaned.lecture_plan.stages) == 2
        assert cleaned.lecture_plan.stages[0].knowledge_point_ids == ["kp1"]
        assert cleaned.lecture_plan.stages[1].knowledge_point_ids == []

        assert len(cleaned.ppt.slides) == 2
        assert cleaned.ppt.slides[0].knowledge_point_ids == ["kp1"]
        assert cleaned.ppt.slides[1].knowledge_point_ids == []

    def test_all_references_are_subset_of_valid_ids(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = self._payload_with_second_misconception(valid_ai_payload)
        valid_ids = {"kp1"}

        cleaned = cleanup_dangling_references(payload, valid_ids)

        references = set()
        for section in cleaned.outline:
            references.update(section.knowledge_point_ids)
        for item in cleaned.quiz:
            references.add(item.knowledge_point_id)
        for stage in cleaned.lecture_plan.stages:
            references.update(stage.knowledge_point_ids)
        for slide in cleaned.ppt.slides:
            references.update(slide.knowledge_point_ids)
        for item in cleaned.misconceptions:
            references.add(item.knowledge_point_id)

        assert references <= valid_ids

    def test_empty_outline_after_cleanup_fails(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        data = copy.deepcopy(valid_ai_payload)
        data["outline"] = [
            {
                "id": "sec1",
                "title": "只剩 kp2",
                "summary": "",
                "knowledge_point_ids": ["kp2"],
            }
        ]
        payload = validate_ai_payload(data)

        with pytest.raises(AIContentQualityError):
            cleanup_dangling_references(payload, {"kp1"})

    def test_input_is_not_mutated(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = self._payload_with_second_misconception(valid_ai_payload)
        before = copy.deepcopy(payload.model_dump())

        cleanup_dangling_references(payload, {"kp1"})

        assert payload.model_dump() == before

    def test_mixed_references_are_filtered(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        data = copy.deepcopy(valid_ai_payload)
        data["outline"] = [
            {
                "id": "sec1",
                "title": "混合引用",
                "summary": "",
                "knowledge_point_ids": ["kp1", "kp2"],
            }
        ]
        data["lecture_plan"]["stages"][0]["knowledge_point_ids"] = ["kp1", "kp2"]
        data["ppt"]["slides"][0]["knowledge_point_ids"] = ["kp1", "kp2"]
        payload = validate_ai_payload(data)

        cleaned = cleanup_dangling_references(payload, {"kp1"})

        assert cleaned.outline[0].knowledge_point_ids == ["kp1"]
        assert cleaned.lecture_plan.stages[0].knowledge_point_ids == ["kp1"]
        assert cleaned.ppt.slides[0].knowledge_point_ids == ["kp1"]
        assert [item.id for item in cleaned.quiz] == ["q1"]

    def test_final_validation_context_is_cleared(
        self, valid_ai_payload: dict[str, Any], monkeypatch
    ) -> None:
        payload = validate_ai_payload(valid_ai_payload)
        original = AIAnalysisPayload.model_validate
        marker = "CLEANUP_CONTEXT_SECRET_MARKER"

        def boom(data):
            return original({"broken": marker})

        monkeypatch.setattr(AIAnalysisPayload, "model_validate", boom)

        with pytest.raises(AnalysisValidationError) as excinfo:
            cleanup_dangling_references(payload, {"kp1"})

        error = excinfo.value
        assert marker not in str(error)
        assert error.__context__ is None
        assert error.__cause__ is None
        assert error.__suppress_context__ is True


class TestAnalysisContentComposition:
    def test_content_must_use_enriched_knowledge_points(
        self, valid_ai_payload: dict[str, Any], sample_transcript
    ) -> None:
        payload = validate_ai_payload(valid_ai_payload)
        points, warnings = enrich_knowledge_points(payload, sample_transcript)
        assert warnings == []

        cleaned = cleanup_dangling_references(
            payload, {point.id for point in points}
        )

        with pytest.raises(ValidationError):
            AnalysisContent.model_validate(cleaned.model_dump())

        content_data = cleaned.model_dump()
        content_data["knowledge_points"] = [
            point.model_dump() for point in points
        ]
        content = AnalysisContent.model_validate(content_data)

        assert [point.id for point in content.knowledge_points] == ["kp1", "kp2"]

