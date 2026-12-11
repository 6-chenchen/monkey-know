"""External Paraformer short-window review worker.

One model instance is loaded for all windows.  Each window is sliced from the
original WAV; VAD sentence boundaries returned by FunASR are offset by the
window start before being stored.  No Whisper text is accepted.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from funasr import AutoModel


def _parse() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Paraformer short-window review")
    p.add_argument("--audio", required=True, type=Path)
    p.add_argument("--video-id", required=True)
    p.add_argument("--windows-json", required=True, type=Path)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--vad-model", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--cache-dir", type=Path, default=None)
    p.add_argument("--device", default="cpu")
    p.add_argument("--batch-size-s", type=int, default=60)
    return p


def _check_model(path: Path, label: str) -> None:
    if not path.is_dir() or not (path / "model.pt").is_file():
        raise SystemExit(f"{label} local model missing/incomplete: {path / 'model.pt'}")


def _wav(path: Path) -> tuple[wave._wave_params, bytes, float]:
    with wave.open(str(path), "rb") as fh:
        params = fh.getparams()
        raw = fh.readframes(params.nframes)
    if params.framerate != 16000 or params.nchannels != 1 or params.sampwidth != 2:
        raise SystemExit("audio must be 16 kHz mono 16-bit PCM")
    return params, raw, params.nframes / params.framerate


def _slice(params: wave._wave_params, raw: bytes, start: float, end: float) -> bytes:
    a = max(0, min(params.nframes, int(round(start * params.framerate))))
    b = max(a, min(params.nframes, int(round(end * params.framerate))))
    return raw[a * params.sampwidth : b * params.sampwidth]


def _write_wav(path: Path, params: wave._wave_params, raw: bytes) -> None:
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(params.nchannels)
        fh.setsampwidth(params.sampwidth)
        fh.setframerate(params.framerate)
        fh.writeframes(raw)


def _windows(payload: dict[str, Any], duration: float) -> list[dict[str, Any]]:
    values = payload.get("windows")
    if not isinstance(values, list) or not values:
        raise SystemExit("windows JSON has no windows")
    result = []
    for item in values:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item["window_start"])
            end = float(item["window_end"])
        except (KeyError, TypeError, ValueError):
            raise SystemExit("window missing numeric window_start/window_end")
        if start < 0 or end <= start or end > duration + 0.5:
            raise SystemExit(f"window outside audio timeline: {start}-{end}")
        result.append(
            {
                "window_id": str(item["window_id"]),
                "window_start": start,
                "window_end": min(end, duration),
            }
        )
    if not result:
        raise SystemExit("no valid windows")
    return result


def _sentence_segments(
    result: Any, window_start: float, window_end: float, total_duration: float
) -> tuple[list[dict[str, Any]], str, str]:
    if not isinstance(result, list) or not result or not isinstance(result[0], dict):
        raise ValueError("Paraformer returned no result object")
    item = result[0]
    text = str(item.get("text") or "").strip()
    infos = item.get("sentence_info") or []
    if not isinstance(infos, list) or not infos:
        # No sentence_info: preserve only the external window, never claim a
        # model-native timestamp.
        return (
            [
                {
                    "start": round(window_start, 3),
                    "end": round(window_end, 3),
                    "text": text,
                    "timestamp_source": "external_window",
                    "timestamp_precision": "window",
                }
            ],
            "external_window",
            "window",
        )

    local_duration = window_end - window_start
    segments: list[dict[str, Any]] = []
    offset = window_start
    # AutoModel generally returns local ms for a clipped input.  If the model
    # returns values already on the full timeline, detect and keep them.
    starts = [float(x.get("start", 0)) for x in infos if isinstance(x, dict)]
    if starts and min(starts) > local_duration * 1000 + 500:
        offset = 0.0
    for raw in infos:
        if not isinstance(raw, dict):
            continue
        try:
            start = float(raw["start"]) / 1000.0 + offset
            end = float(raw["end"]) / 1000.0 + offset
        except (KeyError, TypeError, ValueError):
            continue
        start = max(0.0, min(start, total_duration))
        end = max(start, min(end, total_duration))
        seg_text = str(raw.get("text") or raw.get("sentence") or "").strip()
        if not seg_text or end <= start:
            continue
        segments.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "text": seg_text,
                "timestamp_source": "vad_segment",
                "timestamp_precision": "sentence_boundary",
            }
        )
    if not segments:
        return (
            [
                {
                    "start": round(window_start, 3),
                    "end": round(window_end, 3),
                    "text": text,
                    "timestamp_source": "external_window",
                    "timestamp_precision": "window",
                }
            ],
            "external_window",
            "window",
        )
    return segments, "vad_segment", "sentence_boundary"


def main() -> int:
    args = _parse().parse_args()
    audio = args.audio.resolve()
    output = args.output_dir.resolve()
    _check_model(args.model.resolve(), "Paraformer")
    _check_model(args.vad_model.resolve(), "VAD")
    if not audio.is_file():
        raise SystemExit(f"audio not found: {audio}")
    output.mkdir(parents=True, exist_ok=True)
    candidates_path = output / "paraformer_candidates.json"
    runtime_path = output / "runtime_benchmark.json"
    if candidates_path.exists() or runtime_path.exists():
        raise SystemExit("refusing to overwrite Paraformer candidate outputs")

    payload = json.loads(args.windows_json.read_text(encoding="utf-8"))
    if payload.get("video_id") != args.video_id:
        raise SystemExit("windows JSON video_id mismatch")
    params, raw_audio, duration = _wav(audio)
    windows = _windows(payload, duration)

    try:
        import psutil
    except Exception:
        psutil = None
    try:
        rss_before = psutil.Process().memory_info().rss if psutil else None
    except Exception:
        rss_before = None
    load_start = time.perf_counter()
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

    results = []
    infer_start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix=".windows-", dir=str(output)) as tmp_name:
        tmp = Path(tmp_name)
        for index, window in enumerate(windows):
            clip = tmp / f"{index:05d}.wav"
            _write_wav(
                clip,
                params,
                _slice(params, raw_audio, window["window_start"], window["window_end"]),
            )
            try:
                result = model.generate(
                    input=str(clip),
                    batch_size_s=args.batch_size_s,
                    sentence_timestamp=True,
                    return_raw_text=True,
                )
                segs, source, precision = _sentence_segments(
                    result,
                    window["window_start"],
                    window["window_end"],
                    duration,
                )
                text = " ".join(seg["text"] for seg in segs).strip()
                results.append(
                    {
                        "window_id": window["window_id"],
                        "start": round(window["window_start"], 3),
                        "end": round(window["window_end"], 3),
                        "status": "ok",
                        "text": text,
                        "segments": segs,
                        "timestamp_source": source,
                        "timestamp_precision": precision,
                        "error": None,
                    }
                )
            except Exception as exc:  # isolate one failed window
                results.append(
                    {
                        "window_id": window["window_id"],
                        "start": round(window["window_start"], 3),
                        "end": round(window["window_end"], 3),
                        "status": "error",
                        "text": "",
                        "segments": [],
                        "timestamp_source": "unknown",
                        "timestamp_precision": "unknown",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
    infer_seconds = time.perf_counter() - infer_start
    candidates = {
        "schema_version": "1.0",
        "video_id": args.video_id,
        "mode": payload.get("mode"),
        "engine": "paraformer_zh",
        "model": str(args.model.resolve()),
        "vad_model": str(args.vad_model.resolve()),
        "windows": results,
    }
    runtime = {
        "video_id": args.video_id,
        "load_seconds": round(load_seconds, 3),
        "infer_seconds": round(infer_seconds, 3),
        "total_seconds": round(load_seconds + infer_seconds, 3),
        "rss_before_mb": round(rss_before / 1024 / 1024, 1) if rss_before else None,
        "rss_after_load_mb": round(rss_after / 1024 / 1024, 1) if rss_after else None,
        "window_count": len(results),
        "error_count": sum(1 for r in results if r["status"] == "error"),
        "model_loads": 1,
        "device": args.device,
        "cuda": False,
        "torch": __import__("torch").__version__,
    }
    candidates_path.write_text(
        json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    runtime_path.write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "candidates": str(candidates_path),
                "runtime": str(runtime_path),
                "windows": len(results),
                "errors": runtime["error_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
