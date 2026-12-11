"""Unified optional dual-engine entry: Whisper JSON + Paraformer worker.

Whisper remains the default engine; this script only writes new comparison
artifacts.  It does not modify the supplied Whisper transcript.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "backend"))

from app.core.asr_comparison import build_comparison, render_markdown
from app.core.paraformer_engine import (
    ParaformerConfig,
    ParaformerEngine,
    ParaformerRunError,
    ParaformerUnavailableError,
)


def _parse() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Whisper + Paraformer dual-engine comparison")
    p.add_argument("--audio", required=True, type=Path)
    p.add_argument("--video-id", required=True)
    p.add_argument("--whisper", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--json-indent", type=int, default=2)
    return p


def main() -> int:
    args = _parse().parse_args()
    output = args.output_dir.resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"refusing to overwrite non-empty output dir: {output}")
    output.mkdir(parents=True, exist_ok=True)
    whisper_path = args.whisper.resolve()
    if not whisper_path.is_file():
        raise SystemExit(f"Whisper transcript not found: {whisper_path}")
    whisper = json.loads(whisper_path.read_text(encoding="utf-8"))
    if whisper.get("video_id") != args.video_id:
        raise SystemExit("Whisper transcript video_id mismatch")

    engine = ParaformerEngine(ParaformerConfig.from_env())
    if not engine.available():
        print(json.dumps(engine.config.describe(), ensure_ascii=False, indent=2))
        raise SystemExit(
            "Paraformer external environment unavailable; set PARAFORMER_HOME, "
            "PARAFORMER_PYTHON, PARAFORMER_MODEL, PARAFORMER_VAD_MODEL"
        )
    try:
        para = engine.transcribe(args.audio, args.video_id, output)
    except (ParaformerUnavailableError, ParaformerRunError, OSError) as exc:
        raise SystemExit(str(exc)) from None

    # Preserve the original Whisper JSON byte-for-byte in the result directory.
    (output / "whisper_raw.json").write_bytes(whisper_path.read_bytes())
    (output / "paraformer_raw.json").write_text(
        json.dumps(para, ensure_ascii=False, indent=args.json_indent), encoding="utf-8"
    )

    comparison = build_comparison(whisper, para)
    (output / "whisper_vs_paraformer.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=args.json_indent),
        encoding="utf-8",
    )
    (output / "whisper_vs_paraformer.md").write_text(
        render_markdown(comparison), encoding="utf-8"
    )
    metadata: dict[str, Any] = {
        "video_id": args.video_id,
        "whisper": str(whisper_path),
        "paraformer": engine.config.describe(),
        "output_dir": str(output),
        "whisper_default": True,
        "automatic_fusion": False,
        "formal_transcript_modified": False,
    }
    (output / "run_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=args.json_indent),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "output": str(output),
                "rows": len(comparison["rows"]),
                "summary": comparison["summary"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
