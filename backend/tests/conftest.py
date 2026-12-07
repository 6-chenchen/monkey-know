"""离线测试公共 fixture：不发起任何网络请求，不加载 Whisper 模型。"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from app.core.transcript import normalize_transcript


@pytest.fixture
def whisper_payload() -> dict[str, Any]:
    """模拟 faster-whisper 的原始输出：没有 id 字段。"""
    return {
        "video_id": "video_001",
        "language": "zh",
        "segments": [
            {"start": 0.0, "end": 3.2, "text": "今天我们讲进程。"},
            {"start": 3.2, "end": 7.8, "text": "进程是程序的一次执行过程。"},
            {"start": 7.8, "end": 12.4, "text": "它拥有独立的地址空间。"},
            {"start": 12.4, "end": 18.0, "text": "线程是进程内的执行单元。"},
            {"start": 18.0, "end": 23.5, "text": "同一进程的线程共享地址空间。"},
            {"start": 23.5, "end": 30.0, "text": "这就是进程与线程的核心区别。"},
        ],
    }


@pytest.fixture
def sample_transcript(whisper_payload: dict[str, Any]):
    return normalize_transcript(whisper_payload)


@pytest.fixture
def valid_ai_payload() -> dict[str, Any]:
    """完全符合 AI 输出契约的样例，知识点只带 evidence，不带任何时间。"""
    return {
        "title": "进程与线程",
        "subject": "操作系统",
        "grade_level": "大二",
        "summary": "本讲从进程的定义出发，比较进程与线程的地址空间与调度单位。",
        "learning_objectives": [
            {"id": "lo1", "text": "能说明进程的定义", "level": "理解"},
            {"id": "lo2", "text": "能区分进程与线程", "level": "应用"},
        ],
        "outline": [
            {
                "id": "sec1",
                "title": "进程的定义",
                "summary": "从程序与执行过程切入。",
                "knowledge_point_ids": ["kp1"],
            },
            {
                "id": "sec2",
                "title": "线程与地址空间",
                "summary": "比较线程与进程的资源边界。",
                "knowledge_point_ids": ["kp2"],
            },
        ],
        "knowledge_points": [
            {
                "id": "kp1",
                "name": "进程的定义",
                "aliases": ["Process"],
                "tags": ["进程", "操作系统"],
                "definition": "进程是程序的一次执行过程。",
                "explanation": "它拥有独立的地址空间。",
                "importance": 5,
                "difficulty": 2,
                "evidence": {
                    "quote": "进程是程序的一次执行过程",
                    "segment_ids": [1, 2],
                },
            },
            {
                "id": "kp2",
                "name": "线程",
                "aliases": [],
                "tags": ["线程"],
                "definition": "线程是进程内的执行单元。",
                "explanation": "同一进程的线程共享地址空间。",
                "importance": 4,
                "difficulty": 3,
                "evidence": {
                    "quote": "线程是进程内的执行单元",
                    "segment_ids": [3],
                },
            },
        ],
        "quiz": [
            {
                "id": "q1",
                "knowledge_point_id": "kp1",
                "type": "single_choice",
                "stem": "进程是什么？",
                "options": [
                    {"key": "A", "text": "程序的一次执行过程"},
                    {"key": "B", "text": "一段静态代码"},
                ],
                "answer": "A",
                "explanation": "进程是动态的执行实例。",
                "difficulty": 1,
            },
            {
                "id": "q2",
                "knowledge_point_id": "kp2",
                "type": "multiple_choice",
                "stem": "线程共享哪些资源？",
                "options": [
                    {"key": "A", "text": "地址空间"},
                    {"key": "B", "text": "寄存器"},
                    {"key": "C", "text": "打开的文件"},
                ],
                "answer": "A,C",
                "explanation": "线程共享地址空间与文件，寄存器独立。",
                "difficulty": 3,
            },
        ],
        "lecture_plan": {
            "total_minutes": 45,
            "stages": [
                {
                    "id": "st1",
                    "name": "导入",
                    "duration_min": 5,
                    "teacher_actions": ["提问"],
                    "student_actions": ["回答"],
                    "key_questions": ["什么是进程？"],
                    "knowledge_point_ids": ["kp1"],
                },
                {
                    "id": "st2",
                    "name": "对比",
                    "duration_min": 15,
                    "teacher_actions": ["讲解"],
                    "student_actions": ["讨论"],
                    "key_questions": ["线程与进程的区别？"],
                    "knowledge_point_ids": ["kp2"],
                },
            ],
        },
        "ppt": {
            "deck_title": "进程与线程",
            "slides": [
                {
                    "no": 1,
                    "title": "进程",
                    "bullets": ["程序的一次执行"],
                    "speaker_notes": "强调动态性。",
                    "knowledge_point_ids": ["kp1"],
                    "visual_hint": "进程地址空间示意图",
                },
                {
                    "no": 2,
                    "title": "线程",
                    "bullets": ["执行单元"],
                    "speaker_notes": "对比进程。",
                    "knowledge_point_ids": ["kp2"],
                    "visual_hint": "进程与线程对比表",
                },
            ],
        },
        "misconceptions": [
            {
                "knowledge_point_id": "kp1",
                "misconception": "进程就是程序",
                "correction": "进程是程序的执行实例。",
            }
        ],
    }


@pytest.fixture
def valid_content_payload(valid_ai_payload: dict[str, Any]) -> dict[str, Any]:
    """可信内容样例：知识点已回填程序计算的时间与 quote 校验结果。"""
    payload = copy.deepcopy(valid_ai_payload)
    spans = {"kp1": (3.2, 12.4), "kp2": (12.4, 23.5)}
    enriched = []
    for point in payload["knowledge_points"]:
        start_sec, end_sec = spans[point["id"]]
        point.update(
            {"start_sec": start_sec, "end_sec": end_sec, "quote_verified": True}
        )
        enriched.append(point)
    payload["knowledge_points"] = enriched
    return payload


@pytest.fixture
def valid_document_payload(valid_content_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "video_id": "video_001",
        "source": {
            "duration_sec": 30.0,
            "language": "zh",
            "segment_count": 6,
            "transcript_hash": "sha256:" + "a" * 64,
        },
        "generation": {
            "model": "deepseek-flash",
            "prompt_version": "analysis-v1",
            "created_at": "2026-12-07T20:30:00+08:00",
            "latency_ms": 1234,
            "finish_reason": "stop",
            "thinking_enabled": False,
            "attempts": 1,
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 500,
                "total_tokens": 1500,
            },
        },
        "warnings": [
            {
                "code": "QUOTE_DROPPED",
                "message": "丢弃 1 个知识点",
                "ref": "kp9",
            }
        ],
        "content": valid_content_payload,
    }
