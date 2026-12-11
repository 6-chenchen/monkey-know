"""External Paraformer + VAD worker.

Run only with the independent Python 3.10 environment.  It never imports or
touches the project's Python 3.14 environment.  The worker writes the raw
Paraformer result and a runtime benchmark; it does not merge with Whisper.
"""

from __future__ import annotations

import argparse
import json
import time
import wave
from pathlib import Path
from typing import Any

from funasr import AutoModel


def _parse() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Paraformer + VAD external worker")
    p.add_argument("--audio", required=True, type=Path)
    p.add_argument("--video-id", required=True)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--vad-model", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--cache-dir", type=Path, default=None)
    p.add_argument("--device", default="cpu")
    p.add_argument("--batch-size-s", type=int, default=60)
    return p


def _check_model(path: Path, label: str) -> None:
    required = path / "model.pt"
    if not path.is_dir() or not required.is_file() or required.stat().st_size <= 0:
        raise SystemExit(f"{label} local model missing/incomplete: {required}")


def _wav_info(audio: Path) -> dict[str, Any]:
    with wave.open(str(audio), "rb") as fh:
        params = fh.getparams()
    if params.framerate != 16000 or params.nchannels != 1 or params.sampwidth != 2:
        raise SystemExit(
            "audio must be 16 kHz mono 16-bit PCM: "
            f"{params.framerate}Hz/{params.nchannels}ch/{params.sampwidth * 8}bit"
        )
    return {
        "duration_sec": round(params.nframes / params.framerate, 6),
        "sample_rate": params.framerate,
        "channels": params.nchannels,
        "sample_width": params.sampwidth,
    }


def _sentence_items(result: Any, duration: float) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(result, list) or not result or not isinstance(result[0], dict):
        raise SystemExit("Paraformer returned no result object")
    item = result[0]
    text = str(item.get("text") or "").strip()
    infos = item.get("sentence_info") or []
    if not isinstance(infos, list) or not infos:
        raise SystemExit("Paraformer did not return sentence_info")

    segments: list[dict[str, Any]] = []
    for idx, raw in enumerate(infos):
        if not isinstance(raw, dict):
            raise SystemExit(f"sentence_info[{idx}] is not an object")
        try:
            start_ms = float(raw["start"])
            end_ms = float(raw["end"])
        except (KeyError, TypeError, ValueError):
            raise SystemExit(f"sentence_info[{idx}] missing numeric start/end")
        start = start_ms / 1000.0
        end = end_ms / 1000.0
        if start < 0 or end < start or end > duration + 0.5:
            raise SystemExit(
                f"sentence_info[{idx}] outside audio timeline: {start_ms}-{end_ms}ms, "
                f"duration={duration:.3f}s"
            )
        seg_text = str(raw.get("text") or raw.get("sentence") or "").strip()
        if not seg_text:
            continue
        segments.append(
            {
                "id": idx,
                "start": round(start, 3),
                "end": round(end, 3),
                "text": seg_text,
                "timestamp_source": "vad_segment",
                "timestamp_precision": "sentence_boundary",
                "timestamp_unit": "milliseconds",
                "review_status": "pending",
            }
        )
    if not segments:
        raise SystemExit("sentence_info has no non-empty segment")
    return segments, text


def main() -> int:
    args = _parse().parse_args()
    audio = args.audio.resolve()
    output = args.output_dir.resolve()
    _check_model(args.model.resolve(), "Paraformer")
    _check_model(args.vad_model.resolve(), "VAD")
    if not audio.is_file():
        raise SystemExit(f"audio not found: {audio}")
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"refusing to overwrite non-empty output dir: {output}")
    output.mkdir(parents=True, exist_ok=True)
    raw_path = output / "paraformer_raw.json"
    runtime_path = output / "runtime_benchmark.json"
    if raw_path.exists() or runtime_path.exists():
        raise SystemExit("refusing to overwrite existing Paraformer outputs")

    wav = _wav_info(audio)
    try:
        import psutil
    except Exception:
        psutil = None

    load_start = time.perf_counter()
    try:
        rss_before = psutil.Process().memory_info().rss if psutil else None
    except Exception:
        rss_before = None
    cache = str(args.cache_dir.resolve()) if args.cache_dir else None
    kwargs: dict[str, Any] = {"device": args.device, "disable_update": True}
    if cache:
        kwargs["cache_dir"] = cache
    model = AutoModel(
        model=str(args.model.resolve()),
        vad_model=str(args.vad_model.resolve()),
        **kwargs,
    )
    load_seconds = time.perf_counter() - load_start
    try:
        rss_after = psutil.Process().memory_info().rss if psutil else None
    except Exception:
        rss_after = None

    infer_start = time.perf_counter()
    result = model.generate(
        input=str(audio),
        batch_size_s=args.batch_size_s,
        sentence_timestamp=True,
        return_raw_text=True,
    )
    infer_seconds = time.perf_counter() - infer_start
    segments, full_text = _sentence_items(result, wav["duration_sec"])

    raw = {
        "schema_version": "1.0",
        "video_id": args.video_id,
        "audio": str(audio),
        "duration_sec": wav["duration_sec"],
        "engine": "paraformer_zh",
        "model": str(args.model.resolve()),
        "vad_model": str(args.vad_model.resolve()),
        "timestamp_source": "vad_segment",
        "timestamp_precision": "sentence_boundary",
        "timestamp_unit": "milliseconds",
        "native_token_timestamps": False,
        "sentence_timestamp_requested": True,
        "sentence_info_available": True,
        "sentence_info": result[0].get("sentence_info", []),
        "native_timestamp": result[0].get("timestamp", []),
        "segments": segments,
        "full_text": full_text,
    }
    runtime = {
        "video_id": args.video_id,
        "load_seconds": round(load_seconds, 3),
        "infer_seconds": round(infer_seconds, 3),
        "total_seconds": round(load_seconds + infer_seconds, 3),
        "rss_before_mb": round(rss_before / 1024 / 1024, 1) if rss_before else None,
        "rss_after_load_mb": round(rss_after / 1024 / 1024, 1) if rss_after else None,
        "segment_count": len(segments),
        "device": args.device,
        "cuda": False,
        "torch": __import__("torch").__version__,
    }
    raw_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    runtime_path.write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "raw": str(raw_path),
                "runtime": str(runtime_path),
                "segments": len(segments),
                "timestamp_source": raw["timestamp_source"],
                "timestamp_precision": raw["timestamp_precision"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
