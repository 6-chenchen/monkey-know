"""数据契约离线测试：AI 契约无时间字段、可信结构强制回填、引用完整性。"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.schemas import (
    AIAnalysisPayload,
    AnalysisContent,
    AnalysisDocument,
    Evidence,
    KnowledgePoint,
    QuizItem,
    SCHEMA_VERSION,
    SourceInfo,
    Transcript,
)


class TestAIAnalysisPayload:
    def test_accepts_valid_payload(self, valid_ai_payload: dict[str, Any]) -> None:
        payload = AIAnalysisPayload.model_validate(valid_ai_payload)
        assert payload.title == "进程与线程"
        assert len(payload.knowledge_points) == 2

    def test_json_schema_has_no_absolute_time_fields(self) -> None:
        schema_text = json.dumps(
            AIAnalysisPayload.model_json_schema(), ensure_ascii=False
        )
        for forbidden in ("start_sec", "end_sec", "quote_verified", "frame_no"):
            assert forbidden not in schema_text

    def test_extra_fields_are_ignored(self, valid_ai_payload: dict[str, Any]) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["raw_response"] = "should be ignored"
        payload["knowledge_points"][0]["start_sec"] = 999.0
        payload["knowledge_points"][0]["frame_no"] = 123

        validated = AIAnalysisPayload.model_validate(payload)
        dumped = validated.knowledge_points[0].model_dump()

        assert "raw_response" not in validated.model_dump()
        assert "start_sec" not in dumped
        assert "frame_no" not in dumped

    def test_duplicate_global_ids_are_rejected(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["quiz"][0]["id"] = "kp1"

        with pytest.raises(ValidationError, match="实体 id 重复"):
            AIAnalysisPayload.model_validate(payload)

    def test_unknown_outline_reference_is_rejected(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["outline"][0]["knowledge_point_ids"] = ["kp9"]

        with pytest.raises(ValidationError, match="引用了不存在的知识点"):
            AIAnalysisPayload.model_validate(payload)

    def test_unknown_quiz_reference_is_rejected(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["quiz"][0]["knowledge_point_id"] = "kp9"

        with pytest.raises(ValidationError, match="引用了不存在的知识点"):
            AIAnalysisPayload.model_validate(payload)

    def test_unknown_ppt_reference_is_rejected(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["ppt"]["slides"][0]["knowledge_point_ids"] = ["kp9"]

        with pytest.raises(ValidationError, match="引用了不存在的知识点"):
            AIAnalysisPayload.model_validate(payload)

    def test_slide_numbers_must_be_sequential(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["ppt"]["slides"][1]["no"] = 3

        with pytest.raises(ValidationError, match="幻灯片 no"):
            AIAnalysisPayload.model_validate(payload)

    def test_outline_requires_at_least_one_reference(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["outline"][0]["knowledge_point_ids"] = []

        with pytest.raises(ValidationError):
            AIAnalysisPayload.model_validate(payload)

    def test_invalid_entity_id_pattern_is_rejected(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["knowledge_points"][0]["id"] = "1bad"

        with pytest.raises(ValidationError):
            AIAnalysisPayload.model_validate(payload)


class TestQuizValidation:
    def test_single_choice_answer_must_be_an_option(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["quiz"][0]["answer"] = "C"

        with pytest.raises(ValidationError, match="不在选项"):
            AIAnalysisPayload.model_validate(payload)

    def test_multiple_choice_answer_is_normalized(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["quiz"][1]["answer"] = "c, a"

        validated = AIAnalysisPayload.model_validate(payload)
        assert validated.quiz[1].answer == "A,C"

    def test_multiple_choice_requires_two_answers(
        self, valid_ai_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_ai_payload)
        payload["quiz"][1]["answer"] = "A"

        with pytest.raises(ValidationError, match="至少需要两个答案"):
            AIAnalysisPayload.model_validate(payload)

    def test_true_false_answer_is_normalized(self) -> None:
        item = QuizItem.model_validate(
            {
                "id": "q_tf",
                "knowledge_point_id": "kp1",
                "type": "true_false",
                "stem": "进程是程序的执行实例。",
                "answer": "对",
            }
        )
        assert item.answer == "正确"

    def test_true_false_rejects_unknown_answer(self) -> None:
        with pytest.raises(ValidationError, match="判断题答案无法识别"):
            QuizItem.model_validate(
                {
                    "id": "q_tf",
                    "knowledge_point_id": "kp1",
                    "type": "true_false",
                    "stem": "进程是程序的执行实例。",
                    "answer": "maybe",
                }
            )


class TestKnowledgePoint:
    def test_requires_computed_times(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        point = copy.deepcopy(valid_content_payload["knowledge_points"][0])
        point.pop("start_sec")

        with pytest.raises(ValidationError):
            KnowledgePoint.model_validate(point)

    def test_rejects_negative_time(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        point = copy.deepcopy(valid_content_payload["knowledge_points"][0])
        point["start_sec"] = -1.0

        with pytest.raises(ValidationError):
            KnowledgePoint.model_validate(point)

    def test_rejects_end_before_start(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        point = copy.deepcopy(valid_content_payload["knowledge_points"][0])
        point["end_sec"] = point["start_sec"] - 1.0

        with pytest.raises(ValidationError, match="小于"):
            KnowledgePoint.model_validate(point)

    def test_rejects_unverified_quote(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        point = copy.deepcopy(valid_content_payload["knowledge_points"][0])
        point["quote_verified"] = False

        with pytest.raises(ValidationError):
            KnowledgePoint.model_validate(point)

    def test_quote_verified_is_required(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        point = copy.deepcopy(valid_content_payload["knowledge_points"][0])
        point.pop("quote_verified")

        with pytest.raises(ValidationError):
            KnowledgePoint.model_validate(point)

    def test_quote_verified_true_is_accepted(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        point = copy.deepcopy(valid_content_payload["knowledge_points"][0])
        point["quote_verified"] = True

        assert KnowledgePoint.model_validate(point).quote_verified is True


class TestAnalysisContent:
    def test_accepts_enriched_content(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        content = AnalysisContent.model_validate(valid_content_payload)
        assert content.knowledge_points[0].start_sec == 3.2

    def test_rejects_dangling_reference_after_drop(
        self, valid_content_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_content_payload)
        payload["knowledge_points"] = [payload["knowledge_points"][0]]

        with pytest.raises(ValidationError, match="引用了不存在的知识点"):
            AnalysisContent.model_validate(payload)


class TestAnalysisDocument:
    def test_roundtrip(self, valid_document_payload: dict[str, Any]) -> None:
        document = AnalysisDocument.model_validate(valid_document_payload)
        dumped = document.model_dump(mode="json")

        assert dumped["schema_version"] == SCHEMA_VERSION
        assert AnalysisDocument.model_validate(dumped) == document

    def test_rejects_unknown_schema_version(
        self, valid_document_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_document_payload)
        payload["schema_version"] = "2.0"

        with pytest.raises(ValidationError):
            AnalysisDocument.model_validate(payload)

    def test_rejects_knowledge_point_beyond_duration(
        self, valid_document_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_document_payload)
        payload["content"]["knowledge_points"][0]["end_sec"] = 100.0

        with pytest.raises(ValidationError, match="超出视频时长"):
            AnalysisDocument.model_validate(payload)

    def test_rejects_invalid_transcript_hash(
        self, valid_document_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_document_payload)
        payload["source"]["transcript_hash"] = "not-a-hash"

        with pytest.raises(ValidationError):
            AnalysisDocument.model_validate(payload)

    def test_schema_version_defaults_to_current(
        self, valid_document_payload: dict[str, Any]
    ) -> None:
        payload = copy.deepcopy(valid_document_payload)
        payload.pop("schema_version")

        assert AnalysisDocument.model_validate(payload).schema_version == "1.0"


class TestTranscriptSchema:
    def test_duration_defaults_to_last_end(self) -> None:
        transcript = Transcript.model_validate(
            {
                "video_id": "video_001",
                "segments": [{"id": 0, "start": 0.0, "end": 5.0, "text": "内容"}],
            }
        )
        assert transcript.duration_sec == 5.0

    def test_duplicate_segment_ids_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="id 重复"):
            Transcript.model_validate(
                {
                    "video_id": "video_001",
                    "segments": [
                        {"id": 1, "start": 0.0, "end": 1.0, "text": "A"},
                        {"id": 1, "start": 1.0, "end": 2.0, "text": "B"},
                    ],
                }
            )


class TestStrictIntegerIds:
    @pytest.mark.parametrize(
        "bad_id",
        [True, False, 1.9, 1.0, "1", -1],
        ids=["bool-true", "bool-false", "float", "integral-float", "string", "negative"],
    )
    def test_transcript_segment_id_rejects_non_strict_int(self, bad_id) -> None:
        with pytest.raises(ValidationError):
            Transcript.model_validate(
                {
                    "video_id": "video_001",
                    "segments": [
                        {"id": bad_id, "start": 0.0, "end": 1.0, "text": "内容"}
                    ],
                }
            )

    @pytest.mark.parametrize(
        "bad_ids",
        [[True], [False], [1.9], [1.0], ["1"], [-1]],
        ids=["bool-true", "bool-false", "float", "integral-float", "string", "negative"],
    )
    def test_evidence_segment_ids_reject_non_strict_int(self, bad_ids) -> None:
        with pytest.raises(ValidationError):
            Evidence.model_validate({"quote": "原文", "segment_ids": bad_ids})

    def test_evidence_accepts_builtin_ints(self) -> None:
        evidence = Evidence.model_validate({"quote": "原文", "segment_ids": [0, 1]})
        assert evidence.segment_ids == [0, 1]


class TestFiniteDuration:
    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
    def test_transcript_rejects_non_finite_duration(self, bad) -> None:
        with pytest.raises(ValidationError):
            Transcript.model_validate(
                {
                    "video_id": "video_001",
                    "duration_sec": bad,
                    "segments": [
                        {"id": 0, "start": 0.0, "end": 1.0, "text": "内容"}
                    ],
                }
            )

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
    def test_source_info_rejects_non_finite_duration(self, bad) -> None:
        with pytest.raises(ValidationError):
            SourceInfo.model_validate(
                {
                    "duration_sec": bad,
                    "language": "zh",
                    "segment_count": 1,
                    "transcript_hash": "sha256:" + "a" * 64,
                }
            )

    def test_source_info_accepts_finite_duration(self) -> None:
        source = SourceInfo.model_validate(
            {
                "duration_sec": 30.0,
                "language": "zh",
                "segment_count": 1,
                "transcript_hash": "sha256:" + "a" * 64,
            }
        )
        assert source.duration_sec == 30.0
