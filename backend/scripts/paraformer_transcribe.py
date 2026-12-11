"""Optional Paraformer + VAD transcription entry.

Run this file with the external Python 3.10 ASR environment, never with the
project Python 3.14 virtualenv.  It is deliberately separate from the Whisper
default path and does not import or modify the application's ASR code.

Example:
    C:\\...\\asr-comparison\\venv_sys\\Scripts\\python.exe ^
      backend/scripts/paraformer_transcribe.py ^
      --audio data/transcripts/audio/video_002.wav ^
      --video-id video_002 ^
      --model C:\\...\\paraformer-model ^
      --vad-model C:\\...\\vad-model ^
      --output-dir data/outputs/asr_comparison/video_002

The script never overwrites an existing result file.  VAD segment boundaries
are preserved as timestamps with timestamp_source="vad"; they are coarse VAD
boundaries, not Paraformer word/sentence timestamps.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import tempfile
import wave
from pathlib import Path
from typing import Any

TARGET_WINDOWS = [
    {"name": "target_0_4", "start": 0.0, "end": 4.0, "kind": "target"},
    {"name": "target_30_34", "start": 30.0, "end": 34.0, "kind": "target"},
    {"name": "target_75_79", "start": 75.0, "end": 79.0, "kind": "target"},
    {"name": "target_127_133", "start": 127.0, "end": 133.0, "kind": "target"},
    {"name": "target_188_195", "start": 188.0, "end": 195.0, "kind": "target"},
    {"name": "target_349_354", "start": 349.0, "end": 354.0, "kind": "target"},
]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Optional Paraformer+VAD transcription")
    p.add_argument("--audio", required=True, type=Path)
    p.add_argument("--video-id", required=True)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--vad-model", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--device", default="cpu")
    p.add_argument(
        "--compute-type",
        default="framework-default",
        help="recorded for provenance; AutoModel uses framework default unless supported explicitly",
    )
    p.add_argument("--batch-size-s", type=int, default=60)
    p.add_argument("--random-count", type=int, default=5)
    p.add_argument("--seed", type=int, default=20261210)
    p.add_argument(
        "--skip-target-windows",
        action="store_true",
        help="do not add the video_002-specific target windows; use random windows only",
    )
    p.add_argument("--cache-dir", type=Path, default=None)
    return p


def _check_local_model(path: Path, label: str) -> None:
    if not path.is_dir():
        raise SystemExit(f"{label} directory not found: {path}")
    required = path / "model.pt"
    if not required.is_file() or required.stat().st_size <= 0:
        raise SystemExit(f"{label} model.pt missing/empty: {required}")


def _read_wav(path: Path) -> tuple[wave._wave_params, bytes]:
    with wave.open(str(path), "rb") as fh:
        params = fh.getparams()
        if (
            params.framerate != 16000
            or params.nchannels != 1
            or params.sampwidth != 2
        ):
            raise SystemExit(
                "audio must be 16 kHz mono 16-bit PCM: "
                f"{params.framerate}Hz/{params.nchannels}ch/{params.sampwidth * 8}bit"
            )
        return params, fh.readframes(params.nframes)


def _slice_wav(params: wave._wave_params, raw: bytes, start: float, end: float) -> bytes:
    fps = params.framerate
    total = params.nframes
    a = max(0, min(total, int(round(start * fps))))
    b = max(a, min(total, int(round(end * fps))))
    return raw[a * params.sampwidth : b * params.sampwidth]


def _write_temp_wav(tmp: Path, params: wave._wave_params, raw: bytes) -> Path:
    path = tmp / f"segment_{len(list(tmp.glob('segment_*.wav'))):05d}.wav"
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(params.nchannels)
        fh.setsampwidth(params.sampwidth)
        fh.setframerate(params.framerate)
        fh.writeframes(raw)
    return path


def _text_of(result: Any) -> str:
    if not isinstance(result, list) or not result:
        return ""
    item = result[0]
    if not isinstance(item, dict):
        return ""
    return str(item.get("text") or "").strip()


def _vad_segments(result: Any) -> list[tuple[float, float]]:
    if not isinstance(result, list) or not result:
        raise SystemExit("VAD returned no result")
    item = result[0]
    if not isinstance(item, dict):
        raise SystemExit("VAD result item is not an object")
    values = item.get("value") or item.get("timestamp") or item.get("segments") or []
    if not isinstance(values, list):
        raise SystemExit("VAD result has no segment list")
    segments: list[tuple[float, float]] = []
    for entry in values:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        try:
            a, b = float(entry[0]), float(entry[1])
        except (TypeError, ValueError):
            continue
        if b > a:
            # FSMN VAD reports milliseconds in current FunASR versions.
            segments.append((a / 1000.0, b / 1000.0))
    if not segments:
        raise SystemExit("VAD returned no usable segment boundaries")
    return segments


def _window_texts(
    asr: Any,
    params: wave._wave_params,
    raw: bytes,
    tmp: Path,
    windows: list[dict[str, Any]],
    batch_size_s: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for window in windows:
        start = float(window["start"])
        end = float(window["end"])
        clip = _write_temp_wav(tmp, params, _slice_wav(params, raw, start, end))
        result = asr.generate(input=str(clip), batch_size_s=batch_size_s)
        out.append(
            {
                "name": window["name"],
                "kind": window.get("kind", "window"),
                "start": start,
                "end": end,
                "text": _text_of(result),
                "timestamp_source": "external_window",
                "timestamp_precision": "window",
            }
        )
    return out


def _random_windows(
    duration: float,
    seed: int,
    count: int,
    targets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    reserved = [(float(w["start"]), float(w["end"])) for w in targets]
    windows: list[dict[str, Any]] = []
    attempts = 0
    while len(windows) < count and attempts < 1000:
        attempts += 1
        width = rng.choice([4.0, 5.0, 6.0])
        if duration <= width:
            break
        start = round(rng.uniform(0.0, duration - width), 2)
        end = round(start + width, 2)
        if any(start < b and end > a for a, b in reserved):
            continue
        if any(abs(start - w["start"]) < 5.0 for w in windows):
            continue
        windows.append(
            {
                "name": f"random_{len(windows) + 1}",
                "start": start,
                "end": end,
                "kind": "random",
            }
        )
    return windows


def main() -> int:
    args = _parser().parse_args()
    audio = args.audio.resolve()
    output = args.output_dir.resolve()
    if not audio.is_file():
        raise SystemExit(f"audio not found: {audio}")
    _check_local_model(args.model.resolve(), "Paraformer")
    _check_local_model(args.vad_model.resolve(), "VAD")
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"refusing to overwrite non-empty output dir: {output}")
    output.mkdir(parents=True, exist_ok=True)

    raw_path = output / "paraformer_raw.json"
    windows_path = output / "paraformer_windows.json"
    meta_path = output / "run_metadata.json"
    if raw_path.exists() or windows_path.exists() or meta_path.exists():
        raise SystemExit("refusing to overwrite existing result files")

    params, raw_audio = _read_wav(audio)
    duration = params.nframes / params.framerate

    from funasr import AutoModel
    import time

    try:
        import psutil
    except Exception:  # optional diagnostics only
        psutil = None

    cache_dir = str(args.cache_dir.resolve()) if args.cache_dir else None
    common = {
        "device": args.device,
        "disable_update": True,
    }
    if cache_dir:
        common["cache_dir"] = cache_dir

    load_start = time.perf_counter()
    try:
        rss_before = psutil.Process().memory_info().rss if psutil else None
    except Exception:
        rss_before = None
    vad = AutoModel(model=str(args.vad_model.resolve()), **common)
    asr = AutoModel(model=str(args.model.resolve()), **common)
    load_seconds = time.perf_counter() - load_start
    try:
        rss_after_load = psutil.Process().memory_info().rss if psutil else None
    except Exception:
        rss_after_load = None

    vad_start = time.perf_counter()
    vad_result = vad.generate(input=str(audio), batch_size_s=args.batch_size_s)
    vad_seconds = time.perf_counter() - vad_start
    vad_boundaries = _vad_segments(vad_result)

    targets = [] if args.skip_target_windows else TARGET_WINDOWS
    segments: list[dict[str, Any]] = []
    asr_seconds = 0.0
    tmp_parent = output
    with tempfile.TemporaryDirectory(prefix=".segments-", dir=str(tmp_parent)) as tmp_name:
        tmp = Path(tmp_name)
        for idx, (start, end) in enumerate(vad_boundaries):
            clip = _write_temp_wav(tmp, params, _slice_wav(params, raw_audio, start, end))
            seg_start = time.perf_counter()
            result = asr.generate(input=str(clip), batch_size_s=args.batch_size_s)
            asr_seconds += time.perf_counter() - seg_start
            segments.append(
                {
                    "id": idx,
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "text": _text_of(result),
                    "timestamp_source": "vad",
                    "timestamp_precision": "vad_segment",
                }
            )

        random_windows = _random_windows(
            duration, args.seed, max(0, args.random_count), targets
        )
        all_windows = targets + random_windows
        windows_start = time.perf_counter()
        windows = _window_texts(asr, params, raw_audio, tmp, all_windows, args.batch_size_s)
        windows_seconds = time.perf_counter() - windows_start

    raw_payload = {
        "schema_version": "1.0",
        "video_id": args.video_id,
        "audio": str(audio),
        "duration_sec": round(duration, 6),
        "engine": "paraformer_zh",
        "model": str(args.model.resolve()),
        "vad_model": str(args.vad_model.resolve()),
        "timestamp_source": "vad",
        "timestamp_precision": "vad_segment",
        "segments": segments,
        "full_text": "".join(s["text"] for s in segments),
    }
    windows_payload = {
        "schema_version": "1.0",
        "video_id": args.video_id,
        "audio": str(audio),
        "duration_sec": round(duration, 6),
        "engine": "paraformer_zh",
        "timestamp_source": "external_window",
        "timestamp_precision": "window",
        "windows": windows,
    }
    metadata = {
        "video_id": args.video_id,
        "engine": "paraformer_zh",
        "model": str(args.model.resolve()),
        "vad_model": str(args.vad_model.resolve()),
        "device": args.device,
        "compute_type": args.compute_type,
        "batch_size_s": args.batch_size_s,
        "random_count": args.random_count,
        "seed": args.seed,
        "audio_duration_sec": round(duration, 6),
        "vad_segment_count": len(vad_boundaries),
        "target_windows": targets,
        "versions": {
            "python": __import__("platform").python_version(),
            "torch": __import__("torch").__version__,
            "funasr": __import__("funasr").__version__,
            "modelscope": __import__("modelscope").__version__,
        },
        "timestamp_note": (
            "Segment start/end are FSMN VAD boundaries. They are coarse VAD "
            "boundaries, not Paraformer word/sentence timestamps. Target and "
            "random windows are externally cut windows, not model timestamps."
        ),
    }
    runtime_path = output / "runtime_benchmark.json"
    if runtime_path.exists():
        raise SystemExit("refusing to overwrite runtime_benchmark.json")
    runtime_payload = {
        "video_id": args.video_id,
        "load_seconds": round(load_seconds, 3),
        "vad_seconds": round(vad_seconds, 3),
        "asr_seconds": round(asr_seconds, 3),
        "windows_seconds": round(windows_seconds, 3),
        "total_seconds": round(load_seconds + vad_seconds + asr_seconds + windows_seconds, 3),
        "rss_before_mb": round(rss_before / 1024 / 1024, 1) if rss_before else None,
        "rss_after_load_mb": round(rss_after_load / 1024 / 1024, 1) if rss_after_load else None,
        "vad_segments": len(vad_boundaries),
        "windows": len(windows),
        "device": args.device,
        "cuda": False,
        "torch": __import__("torch").__version__,
    }
    raw_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    windows_path.write_text(
        json.dumps(windows_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    runtime_path.write_text(
        json.dumps(runtime_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "raw": str(raw_path),
                "windows": str(windows_path),
                "metadata": str(meta_path),
                "vad_segments": len(vad_boundaries),
                "window_count": len(windows),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
