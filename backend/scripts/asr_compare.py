"""Build a human-readable Whisper vs Paraformer comparison.

This script is intentionally read-only with respect to the existing Whisper
transcript and the Paraformer raw result. It writes only into the dedicated
comparison output directory and refuses to overwrite files.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path
from typing import Any

NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
FOCUS_TERMS = [
    "五百零二",
    "502",
    "内接四边形",
    "三角形",
    "中垂线",
    "交点",
    "外心",
    "外形",
    "外接圆",
    "圆心",
    "圆的面积",
    "九派",
    "9派",
]


def _parse() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Compare Whisper and Paraformer results")
    p.add_argument("--whisper", required=True, type=Path)
    p.add_argument("--paraformer-windows", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    return p


def _normalize(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE).lower()


def _whisper_text_for_window(whisper: dict[str, Any], start: float, end: float) -> str:
    segments = whisper.get("segments") or []
    chosen = []
    for segment in segments:
        try:
            s = float(segment["start"])
            e = float(segment["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if e > start and s < end:
            chosen.append((s, str(segment.get("text") or "")))
    chosen.sort(key=lambda item: item[0])
    return " ".join(text for _, text in chosen).strip()


def _diff(a: str, b: str) -> tuple[float, list[str]]:
    a_norm, b_norm = _normalize(a), _normalize(b)
    ratio = difflib.SequenceMatcher(None, a_norm, b_norm).ratio() if a_norm and b_norm else 0.0
    notes: list[str] = []
    if not b:
        notes.append("Paraformer 返回空文本")
    if not a:
        notes.append("Whisper 窗口内无文本")
    if ratio < 0.65:
        notes.append("文本差异大，需人工复核")
    if NUMBER_RE.findall(a) != NUMBER_RE.findall(b):
        notes.append("数字表达不同")
    return round(ratio, 4), notes


def main() -> int:
    args = _parse().parse_args()
    whisper_path = args.whisper.resolve()
    para_path = args.paraformer_windows.resolve()
    out = args.output_dir.resolve()
    if not whisper_path.is_file():
        raise SystemExit(f"Whisper transcript missing: {whisper_path}")
    if not para_path.is_file():
        raise SystemExit(f"Paraformer windows missing: {para_path}")
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "whisper_vs_paraformer.json"
    md_path = out / "whisper_vs_paraformer.md"
    if json_path.exists() or md_path.exists():
        raise SystemExit("refusing to overwrite comparison files")

    whisper = json.loads(whisper_path.read_text(encoding="utf-8"))
    para = json.loads(para_path.read_text(encoding="utf-8"))
    windows = para.get("windows") or []
    if not isinstance(windows, list):
        raise SystemExit("Paraformer windows file has no windows list")

    rows: list[dict[str, Any]] = []
    for window in windows:
        try:
            start = float(window["start"])
            end = float(window["end"])
        except (KeyError, TypeError, ValueError):
            continue
        wt = _whisper_text_for_window(whisper, start, end)
        pt = str(window.get("text") or "").strip()
        ratio, notes = _diff(wt, pt)
        term_status = {
            term: {"whisper": term in wt, "paraformer": term in pt}
            for term in FOCUS_TERMS
        }
        rows.append(
            {
                "name": window.get("name", ""),
                "kind": window.get("kind", "window"),
                "start": start,
                "end": end,
                "whisper_text": wt,
                "paraformer_text": pt,
                "text_similarity": ratio,
                "timestamp_source": window.get("timestamp_source", "external_window"),
                "timestamp_precision": window.get("timestamp_precision", "window"),
                "timestamp_note": (
                    "外部窗口边界；不是 Paraformer 模型原生时间戳"
                    if window.get("timestamp_source") == "external_window"
                    else "VAD 片段边界；不是 Paraformer 词级/句级时间戳"
                ),
                "focus_terms": term_status,
                "notes": notes,
                "needs_review": bool(notes) or ratio < 0.8,
            }
        )

    payload = {
        "schema_version": "1.0",
        "video_id": para.get("video_id"),
        "whisper_source": str(whisper_path),
        "paraformer_source": str(para_path),
        "whisper_engine": "faster-whisper",
        "paraformer_engine": "paraformer_zh + fsmn_vad",
        "paraformer_timestamp_source": para.get("timestamp_source"),
        "paraformer_timestamp_precision": para.get("timestamp_precision"),
        "target_window_count": sum(1 for r in rows if r["kind"] == "target"),
        "random_window_count": sum(1 for r in rows if r["kind"] == "random"),
        "rows": rows,
        "disclaimer": (
            "目标窗口是定向排查样本，不能代表整段视频总体准确率。"
            "Paraformer 的窗口文本来自外部切分窗口；不是模型原生时间戳。"
        ),
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# Whisper vs Paraformer — {payload['video_id']}",
        "",
        f"- video_id: `{payload['video_id']}`",
        f"- Whisper: `{whisper_path}`",
        f"- Paraformer: `{para_path}`",
        "- 时间来源：外部窗口（target/random）与 VAD 粗分段；不是 Paraformer 原生时间戳",
        "- 目标窗口是定向样本，不代表整段视频总体准确率",
        "",
        "## 定向窗口",
        "",
        "| 窗口 | 时间 | Whisper | Paraformer | 相似度 | 复核 |",
        "|---|---:|---|---|---:|---|",
    ]
    for row in rows:
        if row["kind"] != "target":
            continue
        lines.append(
            f"| {row['name']} | {row['start']:.1f}–{row['end']:.1f}s | "
            f"{row['whisper_text'][:100]} | {row['paraformer_text'][:100]} | "
            f"{row['text_similarity']:.3f} | {'是' if row['needs_review'] else '否'} |"
        )
    lines += ["", "## 随机抽查窗口", "", "| 窗口 | 时间 | Whisper | Paraformer | 相似度 |", "|---|---:|---|---|---:|"]
    for row in rows:
        if row["kind"] != "random":
            continue
        lines.append(
            f"| {row['name']} | {row['start']:.1f}–{row['end']:.1f}s | "
            f"{row['whisper_text'][:100]} | {row['paraformer_text'][:100]} | "
            f"{row['text_similarity']:.3f} |"
        )
    lines += [
        "",
        "## 说明",
        "",
        "- `target_*` 是按上次暴露的问题定向选择的时间窗，不能用于计算总体准确率。",
        "- `random_*` 是随机抽取的非重点窗口，仅作辅助查看。",
        "- Paraformer 的窗口文本是独立识别结果；Whisper 文本只用于对照，未输入 Paraformer。",
        "- 窗口起止与 VAD 起止均不能当作 Paraformer 原生词/句时间戳。",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "json": str(json_path),
                "markdown": str(md_path),
                "rows": len(rows),
                "targets": payload["target_window_count"],
                "random": payload["random_window_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
