"""One-off real acceptance harness for video_002.

Stages:
  asr       retranscribe with the math initial_prompt; compare; no DeepSeek
  analysis  one DeepSeek analysis + Word/PPT + keyword HTML; never auto-retries

This script writes only under data/outputs/acceptance/video_002.
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "backend"))

from openai import OpenAI

from app.core.ai_response_diagnostics import (
    DiagnosticCompletions,
    SecondRequestBlocked,
)
from app.core.ai_service import AIAnalysisService
from app.core.asr_segment_review import ReviewConfig
from app.core.config import get_settings
from app.core.export_service import ExportService
from app.core.frame_index import load_frames, match_frames_for_interval
from app.core.math_asr_terms import MATH_TERMS, WHISPER_INITIAL_PROMPT
from app.core.schemas import Transcript
from app.core.storage import AnalysisStorage
from app.core.transcriber import Transcriber
from app.core.transcript import normalize_for_match, normalize_transcript
from app.core.transcript_storage import TranscriptStorage
from app.core.video_analysis_service import VideoAnalysisService

ACCEPT = PROJECT / "data" / "outputs" / "acceptance" / "video_002"
ASR_DIR = ACCEPT / "asr"
TRANSCRIPTS_DIR = ACCEPT / "transcripts"
ANALYSES_DIR = ACCEPT / "analyses"
EXPORTS_DIR = ACCEPT / "exports"
FRAMES_OUT = ACCEPT / "frames"
KEYWORDS = ("外心", "外接圆", "中垂线", "圆心")
TARGETS = ((0.0, 4.0), (30.0, 34.0), (75.0, 79.0), (127.0, 133.0), (188.0, 195.0), (349.0, 354.0))


def _read_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as fh:
        return fh.getnframes() / fh.getframerate()


def _json_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _new_transcript_path() -> Path:
    return ASR_DIR / "whisper_prompt_transcript.json"


def stage_asr() -> None:
    ACCEPT.mkdir(parents=True, exist_ok=True)
    ASR_DIR.mkdir(parents=True, exist_ok=True)
    audio = PROJECT / "data" / "transcripts" / "audio" / "video_002.wav"
    if not audio.is_file():
        raise SystemExit(f"audio missing: {audio}")
    settings = get_settings()
    model_root = Path(settings.models_dir)
    local_model = model_root / "manual-small"
    if not local_model.is_dir():
        raise SystemExit(f"local Whisper model missing: {local_model}")
    started = time.perf_counter()
    transcriber = Transcriber(
        model_size=str(local_model),
        model_root=model_root,
        initial_prompt=WHISPER_INITIAL_PROMPT,
    )
    segments = transcriber.transcribe(audio)
    elapsed = time.perf_counter() - started
    duration = _read_duration(audio)
    payload = {
        "video_id": "video_002",
        "language": "zh",
        "duration_sec": round(duration, 6),
        "segments": segments,
        "generation": {
            "engine": "faster-whisper",
            "model_size": transcriber.model_size,
            "initial_prompt": WHISPER_INITIAL_PROMPT,
            "elapsed_sec": round(elapsed, 3),
            "segment_count": len(segments),
            "model_root": str(model_root),
        },
    }
    _json_write(_new_transcript_path(), payload)
    _json_write(ASR_DIR / "asr_run_metadata.json", {
        "video_id": "video_002",
        "audio": str(audio),
        "duration_sec": duration,
        "elapsed_sec": round(elapsed, 3),
        "segment_count": len(segments),
        "initial_prompt": WHISPER_INITIAL_PROMPT,
        "formal_transcript": str(PROJECT / "data" / "transcripts" / "video_002.json"),
        "formal_transcript_overwritten": False,
        "deepseek_calls": 0,
    })
    print(json.dumps({"stage": "asr", "segments": len(segments), "elapsed_sec": round(elapsed, 3)}, ensure_ascii=False))
    diff_asr(payload)


def diff_asr(new_payload: dict[str, Any]) -> None:
    old_payload = json.loads((PROJECT / "data" / "transcripts" / "video_002.json").read_text(encoding="utf-8"))
    new = normalize_transcript(new_payload)
    old = Transcript.model_validate(old_payload)
    rows = []
    for start, end in TARGETS:
        old_segments = [s for s in old.segments if s.end > start and s.start < end]
        new_segments = [s for s in new.segments if s.end > start and s.start < end]
        rows.append({
            "start": start,
            "end": end,
            "old_text": " ".join(s.text for s in old_segments),
            "new_text": " ".join(s.text for s in new_segments),
            "old_segments": [s.model_dump(mode="json") for s in old_segments],
            "new_segments": [s.model_dump(mode="json") for s in new_segments],
        })
    term_counts = {
        term: {
            "old": sum(s.text.count(term) for s in old.segments),
            "new": sum(s.text.count(term) for s in new.segments),
        }
        for term in MATH_TERMS
        if term in ("外心", "外接圆", "中垂线", "圆心", "圆周角", "三角形", "内接四边形")
    }
    diff = {
        "video_id": "video_002",
        "old_path": str(PROJECT / "data" / "transcripts" / "video_002.json"),
        "new_path": str(_new_transcript_path()),
        "old_segment_count": len(old.segments),
        "new_segment_count": len(new.segments),
        "old_chars": sum(len(s.text) for s in old.segments),
        "new_chars": sum(len(s.text) for s in new.segments),
        "targets": rows,
        "term_counts": term_counts,
        "note": "文本差异是观察结果，不是准确率；不改正式转录。",
    }
    _json_write(ASR_DIR / "asr_diff.json", diff)
    lines = [
        "# video_002 Whisper prompt 重转录对照",
        "",
        f"- 旧转录：`{diff['old_path']}`",
        f"- 新转录：`{diff['new_path']}`",
        f"- 旧段数/字数：{diff['old_segment_count']} / {diff['old_chars']}",
        f"- 新段数/字数：{diff['new_segment_count']} / {diff['new_chars']}",
        "",
        "## 重点位置",
        "",
    ]
    for row in rows:
        lines += [
            f"### {row['start']:.0f}–{row['end']:.0f}s",
            "",
            "旧：",
            "",
            row["old_text"] or "（无）",
            "",
            "新：",
            "",
            row["new_text"] or "（无）",
            "",
        ]
    lines += ["## 术语计数", "", "| 术语 | 旧 | 新 |", "|---|---:|---:|"]
    for term, value in term_counts.items():
        lines.append(f"| {term} | {value['old']} | {value['new']} |")
    lines += ["", "> 计数和相似度都不是准确率；不自动修订正式转录。", ""]
    (ASR_DIR / "asr_diff.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"stage": "asr_diff", "targets": len(rows)}, ensure_ascii=False))


class _SingleCallClient:
    def __init__(self, real: Any) -> None:
        self.completions = DiagnosticCompletions(real.chat.completions)
        self.chat = SimpleNamespace(completions=self.completions)


def _acceptance_settings(base: Any) -> Any:
    return base.model_copy(
        update={
            "transcripts_dir": TRANSCRIPTS_DIR,
            "analyses_dir": ANALYSES_DIR,
            "exports_dir": EXPORTS_DIR,
        }
    )


def stage_analysis() -> None:
    new_payload = json.loads(_new_transcript_path().read_text(encoding="utf-8"))
    new_transcript = normalize_transcript(new_payload)
    base = get_settings()
    settings = _acceptance_settings(base)
    ACCEPT.mkdir(parents=True, exist_ok=True)
    ASR_DIR.mkdir(parents=True, exist_ok=True)

    client = OpenAI(
        api_key=base.deepseek_api_key.get_secret_value(),
        base_url=base.deepseek_base_url,
        timeout=base.deepseek_timeout_sec,
        max_retries=0,
    )
    single = _SingleCallClient(client)
    ai = AIAnalysisService(settings=settings, client=single)
    service = VideoAnalysisService(
        settings=settings,
        ai_service=ai,
        storage=AnalysisStorage(settings=settings),
        transcript_storage=TranscriptStorage(settings=settings),
    )
    started = time.perf_counter()
    try:
        document = service.analyze_transcript(new_transcript, source_duration_sec=new_transcript.duration_sec)
    except Exception as exc:
        diagnostics = single.completions.snapshot()
        diagnostics["final_exception"] = {
            "error_type": type(exc).__name__,
            "error": str(exc)[:1000],
        }
        diagnostics["retry_triggered"] = diagnostics["second_attempts"] > 0
        diagnostics["retry_blocked"] = single.completions.second_attempts > 0
        diagnostics["note"] = (
            "first_failure is populated before any retry attempt; "
            "the retry guard cannot replace it."
        )
        _json_write(ASR_DIR / "analysis_diagnostics.json", diagnostics)
        _json_write(ASR_DIR / "analysis_error.json", {
            "error_type": type(exc).__name__,
            "error": str(exc)[:1000],
            "deepseek_calls": single.completions.calls,
            "automatic_retry": False,
            "first_failure": diagnostics.get("first_failure"),
            "retry_triggered": diagnostics["retry_triggered"],
            "retry_blocked": diagnostics["retry_blocked"],
        })
        print(json.dumps({"stage": "analysis", "error": type(exc).__name__, "calls": single.completions.calls, "first_failure": diagnostics.get("first_failure")}, ensure_ascii=False))
        raise
    elapsed = time.perf_counter() - started
    doc_path = ANALYSES_DIR / "video_002.json"
    _json_write(ACCEPT / "analysis_document.json", document.model_dump(mode="json"))
    if doc_path.is_file():
        shutil.copy2(doc_path, ACCEPT / "analysis_document_storage_copy.json")
    usage = document.generation.usage
    usage_report = {
        "deepseek_calls": single.completions.calls,
        "response_ids": [
            record["response_id"]
            for record in [single.completions.first_response]
            if record and record.get("response_id")
        ],
        "model": document.generation.model,
        "prompt_version": document.generation.prompt_version,
        "attempts": document.generation.attempts,
        "latency_ms": document.generation.latency_ms,
        "total_elapsed_sec": round(elapsed, 3),
        "finish_reason": document.generation.finish_reason,
        "token_usage": {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
        },
        "cost": "DeepSeek response did not return a billable amount; no fee is fabricated.",
        "automatic_retry": False,
        "sdk_max_retries": 0,
    }
    _json_write(ACCEPT / "api_usage_report.json", usage_report)
    print(json.dumps({"stage": "analysis", "calls": single.completions.calls, "tokens": usage.total_tokens, "model": document.generation.model}, ensure_ascii=False))

    exporter = ExportService(settings=settings)
    word_path = exporter.export_word(document)
    ppt_path = exporter.export_ppt(document)
    shutil.copy2(word_path, ACCEPT / "lesson_handout.docx")
    shutil.copy2(ppt_path, ACCEPT / "teaching_slides.pptx")
    _json_write(ACCEPT / "export_manifest.json", {
        "word": str(ACCEPT / "lesson_handout.docx"),
        "ppt": str(ACCEPT / "teaching_slides.pptx"),
        "actual_word_path": str(word_path),
        "actual_ppt_path": str(ppt_path),
        "reused_same_analysis_document": True,
    })
    print(json.dumps({"stage": "export", "word": str(ACCEPT / "lesson_handout.docx"), "ppt": str(ACCEPT / "teaching_slides.pptx")}, ensure_ascii=False))
    build_keyword_demo(new_transcript, base)


def build_keyword_demo(transcript: Transcript, settings: Any) -> None:
    frames = load_frames(settings, transcript.video_id)
    FRAMES_OUT.mkdir(parents=True, exist_ok=True)
    all_matches: dict[str, list[dict[str, Any]]] = {}
    used_frames: set[str] = set()
    for keyword in KEYWORDS:
        needle = normalize_for_match(keyword)
        matches = []
        for segment in transcript.segments:
            if needle not in normalize_for_match(segment.text):
                continue
            matched, strategy = match_frames_for_interval(frames, segment.start, segment.end)
            frame_items = []
            for frame in matched:
                source = Path(frame["path"])
                if not source.is_file():
                    continue
                target = FRAMES_OUT / f"{frame['frame_id']}.jpg"
                if frame["frame_id"] not in used_frames:
                    shutil.copy2(source, target)
                    used_frames.add(frame["frame_id"])
                frame_items.append({
                    "frame_id": frame["frame_id"],
                    "timestamp": frame["timestamp"],
                    "image": f"frames/{target.name}",
                    "match_strategy": strategy,
                })
            matches.append({
                "video_id": transcript.video_id,
                "segment_id": segment.id,
                "start": segment.start,
                "end": segment.end,
                "text": segment.text,
                "frames": frame_items,
                "slide_id": None,
                "slide_note": "video_002 没有原课件 slide 数据",
            })
        matches.sort(key=lambda item: (item["start"], item["segment_id"]))
        all_matches[keyword] = matches
    _json_write(ACCEPT / "keyword_retrieval.json", {
        "video_id": transcript.video_id,
        "keywords": KEYWORDS,
        "matches": all_matches,
        "source": "transcript segments + existing frame manifest",
        "slides_available": False,
        "video_path": str(PROJECT / "data" / "videos" / "video_002.mp4"),
        "note": "无匹配时明确返回空列表；没有编造结果。",
    })
    cards = []
    for keyword in KEYWORDS:
        matches = all_matches[keyword]
        cards.append(f"<section class='keyword-block'><h2>{keyword} <span class='count'>{len(matches)} 条</span></h2>")
        if not matches:
            cards.append("<p class='empty'>无匹配结果</p></section>")
            continue
        for item in matches:
            frames_html = "".join(
                f"<figure><img src='{frame['image']}' alt='{frame['frame_id']}'><figcaption>{frame['frame_id']} · {frame['timestamp']:.2f}s</figcaption></figure>"
                for frame in item["frames"]
            ) or "<p class='empty'>该时间段没有关键帧</p>"
            t = float(item["start"])
            video_url = f"file:///{str(PROJECT / 'data' / 'videos' / 'video_002.mp4').replace(chr(92), '/')}#t={t:.2f}"
            cards.append(
                "<article class='result'>"
                f"<div class='meta'>{item['start']:.2f}–{item['end']:.2f}s · segment {item['segment_id']}</div>"
                f"<p class='text'>{item['text']}</p>"
                f"<div class='frames'>{frames_html}</div>"
                f"<p class='slide'>原课件 slide：未提供</p>"
                f"<a href='{video_url}'>打开本地视频并尝试跳转到 {t:.2f}s</a>"
                "</article>"
            )
        cards.append("</section>")
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>video_002 关键词定位验收</title>
<style>
body{{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#172b3a;background:#f7f9fb}}
h1{{font-size:26px}} h2{{font-size:20px;border-bottom:2px solid #d7e3ec;padding-bottom:6px}}
.count{{font-size:14px;color:#5d7283}} .result{{background:#fff;border:1px solid #d8e1e8;border-radius:10px;padding:16px;margin:14px 0;box-shadow:0 2px 8px #0000000a}}
.meta{{color:#0f766e;font-size:13px}} .text{{font-size:17px;line-height:1.6}} .frames{{display:flex;gap:14px;overflow:auto;flex-wrap:wrap}}
figure{{margin:0;width:280px}} img{{width:280px;height:auto;border-radius:6px;border:1px solid #d8e1e8}} figcaption{{font-size:12px;color:#5d7283;margin-top:4px}}
.empty{{color:#a15c00}} .slide{{font-size:13px;color:#5d7283}} a{{color:#1d4ed8}}
</style></head><body>
<h1>video_002 关键词定位真实结果</h1>
<p>数据来自新转录文件和现有 keyframe manifest；未调用 DeepSeek，未编造结果。</p>
<p>视频：<code>{PROJECT / 'data' / 'videos' / 'video_002.mp4'}</code>；本地 HTML 直接打开。浏览器对本地文件锚点的 seek 支持不一致；链接会尽量带上开始秒数，同时显示精确时间。</p>
{''.join(cards)}
</body></html>"""
    (ACCEPT / "keyword_retrieval_demo.html").write_text(html, encoding="utf-8")
    print(json.dumps({"stage": "keywords", "counts": {k: len(v) for k, v in all_matches.items()}}, ensure_ascii=False))


def stage_keywords() -> None:
    new_payload = json.loads(_new_transcript_path().read_text(encoding="utf-8"))
    new_transcript = normalize_transcript(new_payload)
    build_keyword_demo(new_transcript, get_settings())


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--stage", choices=["asr", "analysis", "keywords"], required=True)
    args = p.parse_args()
    if args.stage == "asr":
        stage_asr()
    elif args.stage == "keywords":
        stage_keywords()
    else:
        stage_analysis()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
