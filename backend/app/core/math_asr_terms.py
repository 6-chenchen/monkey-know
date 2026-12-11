"""High-school mathematics ASR vocabulary and hint configuration.

This is the single source of truth for Whisper prompting and transcript
anomaly hints.  It does not modify transcripts and does not perform replacement.
"""

from __future__ import annotations

from dataclasses import dataclass

MATH_TERMS: tuple[str, ...] = (
    "三角形",
    "外心",
    "内心",
    "垂心",
    "重心",
    "外接圆",
    "内切圆",
    "圆心",
    "半径",
    "内接四边形",
    "圆周角",
    "圆心角",
    "垂直平分线",
    "中垂线",
    "对顶角",
    "内错角",
    "一元一次方程",
    "公式",
    "定理",
    "勾股定理",
    "相似三角形",
    "全等三角形",
    "平行四边形",
    "矩形",
    "菱形",
    "正方形",
    "梯形",
)

WHISPER_INITIAL_PROMPT = (
    "以下是高中数学课堂内容，涉及：三角形、外心、内心、垂心、重心、"
    "外接圆、内切圆、圆心、半径、内接四边形、圆周角、圆心角、"
    "垂直平分线、中垂线、对顶角、内错角、一元一次方程、公式、定理。"
    "请准确识别数学术语。"
)


@dataclass(frozen=True)
class ErrorVariant:
    suspicious: str
    suggested: str
    # At least one context term must appear in the segment or its immediate
    # neighbours before a hint is emitted.  This prevents e.g. the ordinary
    # word "外星" from being blindly turned into "外心".
    context_terms: tuple[str, ...]
    reason: str


ERROR_VARIANTS: tuple[ErrorVariant, ...] = (
    ErrorVariant(
        "外星",
        "外心",
        ("三角形", "三角", "外接", "圆心", "垂直平分", "顶点", "几何"),
        "几何语境下“外星”与“外心”同音/近音，需人工确认",
    ),
    ErrorVariant(
        "外接源",
        "外接圆",
        ("三角形", "外接", "圆心", "顶点", "圆"),
        "“外接源”疑似“外接圆”同音误识，需结合几何语境",
    ),
    ErrorVariant(
        "内队四边形",
        "内接四边形",
        ("四边形", "内接", "圆", "顶点"),
        "“内队四边形”疑似“内接四边形”同音误识",
    ),
    ErrorVariant(
        "中锤线",
        "中垂线",
        ("三角形", "外心", "垂直平分", "三边", "中点"),
        "“中锤线”疑似“中垂线”同音误识",
    ),
    ErrorVariant(
        "原周角",
        "圆周角",
        ("圆", "弧", "圆心角", "圆周角"),
        "“原周角”疑似“圆周角”同音误识",
    ),
    ErrorVariant(
        "原心",
        "圆心",
        ("圆", "圆心", "外接圆", "三角形"),
        "“原心”疑似“圆心”同音误识",
    ),
    ErrorVariant(
        "三角行",
        "三角形",
        ("外心", "外接", "几何", "三边", "顶点", "角"),
        "“三角行”疑似“三角形”同音误识",
    ),
    ErrorVariant(
        "三脚形",
        "三角形",
        ("三角形", "三边", "角", "几何", "外心"),
        "“三脚形”疑似“三角形”同音误识，需结合几何语境",
    ),
)

CONTEXT_WINDOW_SEGMENTS = 1
