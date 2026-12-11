"""Whisper-timestamp-driven Paraformer window review CLI.

Pipeline:
  Whisper JSON -> short windows -> suspicious filter -> one-window-per-process
  Paraformer worker (one model load for all windows) -> window-level review.

Whisper is read-only; no automatic fusion or formal transcript modification.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "backend"))

from app.core.asr_segment_review import (
    ReviewConfig,
    add_manual_windows,
    annotate_windows,
    build_windows,
    merge_review,
    render_review_markdown,
    select_windows,
)
from app.core.paraformer_engine import (
    ParaformerConfig,
    ParaformerEngine,
    ParaformerRunError,
    ParaformerUnavailableError,
)


def _parse() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Whisper-timestamp short-window review")
    p.add_argument("--audio", required=True, type=Path)
    p.add_argument("--video-id", required=True)
    p.add_argument("--whisper", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--mode", choices=["all", "suspicious"], default="suspicious")
    p.add_argument("--target-seconds", type=float, default=10.0)
    p.add_argument("--min-seconds", type=float, default=5.0)
    p.add_argument("--max-seconds", type=float, default=12.0)
    p.add_argument("--overlap-seconds", type=float, default=1.5)
    p.add_argument("--min-text-chars", type=int, default=4)
    p.add_argument("--avg-logprob-threshold", type=float, default=-1.0)
    p.add_argument("--no-speech-threshold", type=float, default=0.6)
    p.add_argument("--compression-threshold", type=float, default=2.4)
    p.add_argument(
        "--manual-window",
        action="append",
        default=[],
        help="manual review window start:end (repeatable); included in all/suspicious",
    )
    return p


def main() -> int:
    args = _parse().parse_args()
    audio = args.audio.resolve()
    whisper_path = args.whisper.resolve()
    output = args.output_dir.resolve()
    if not audio.is_file():
        raise SystemExit(f"audio not found: {audio}")
    if not whisper_path.is_file():
        raise SystemExit(f"Whisper transcript not found: {whisper_path}")
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"refusing to overwrite non-empty output dir: {output}")

    config = ReviewConfig(
        target_seconds=args.target_seconds,
        min_seconds=args.min_seconds,
        max_seconds=args.max_seconds,
        overlap_seconds=args.overlap_seconds,
        min_text_chars=args.min_text_chars,
        avg_logprob_threshold=args.avg_logprob_threshold,
        no_speech_prob_threshold=args.no_speech_threshold,
        compression_ratio_threshold=args.compression_threshold,
    )
    whisper = json.loads(whisper_path.read_text(encoding="utf-8"))
    if whisper.get("video_id") != args.video_id:
        raise SystemExit("Whisper transcript video_id mismatch")
    all_windows = annotate_windows(build_windows(whisper, config), config)
    if args.manual_window:
        all_windows = add_manual_windows(
            whisper, all_windows, list(args.manual_window)
        )
    selected = select_windows(all_windows, args.mode)
    output.mkdir(parents=True, exist_ok=True)
    review_windows_path = output / "review_windows.json"
    review_windows_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "video_id": args.video_id,
                "mode": args.mode,
                "config": asdict(config),
                "all_window_count": len(all_windows),
                "selected_window_count": len(selected),
                "windows": selected,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (output / "whisper_raw.json").write_bytes(whisper_path.read_bytes())

    if not selected:
        review = merge_review(args.video_id, selected, {"mode": args.mode, "windows": []})
        (output / "whisper_paraformer_review.json").write_text(
            json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (output / "whisper_paraformer_review.md").write_text(
            render_review_markdown(review), encoding="utf-8"
        )
        print(json.dumps({"windows": 0, "selected": 0}, ensure_ascii=False))
        return 0

    engine = ParaformerEngine(ParaformerConfig.from_env())
    if not engine.available():
        print(json.dumps(engine.config.describe(), ensure_ascii=False, indent=2))
        raise SystemExit(
            "Paraformer environment unavailable; set PARAFORMER_HOME/PYTHON/MODEL/VAD_MODEL"
        )
    try:
        candidates = engine.transcribe_windows(
            audio, args.video_id, review_windows_path, output
        )
    except (ParaformerUnavailableError, ParaformerRunError, OSError) as exc:
        raise SystemExit(str(exc)) from None

    review = merge_review(args.video_id, selected, candidates)
    (output / "whisper_paraformer_review.json").write_text(
        json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output / "whisper_paraformer_review.md").write_text(
        render_review_markdown(review), encoding="utf-8"
    )
    metadata = {
        "video_id": args.video_id,
        "mode": args.mode,
        "whisper": str(whisper_path),
        "audio": str(audio),
        "all_window_count": len(all_windows),
        "selected_window_count": len(selected),
        "review_status": "pending",
        "automatic_fusion": False,
        "formal_transcript_modified": False,
        "whisper_default": True,
        "paraformer": engine.config.describe(),
    }
    (output / "run_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "output": str(output),
                "all_windows": len(all_windows),
                "selected_windows": len(selected),
                "candidate_windows": len(candidates.get("windows", [])),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
