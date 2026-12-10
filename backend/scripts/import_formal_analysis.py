"""Import an already-validated real AnalysisDocument into formal storage."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "backend"))

from app.core.analysis_import import (  # noqa: E402
    AnalysisImportConflictError,
    AnalysisImportError,
    import_analysis_document,
)
from app.core.config import get_settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Import a real AnalysisDocument")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--video-id", default="video_002")
    args = parser.parse_args()

    try:
        result = import_analysis_document(
            args.source,
            settings=get_settings(),
            video_id=args.video_id,
        )
    except AnalysisImportConflictError as exc:
        print(json.dumps({"status": "conflict", "error": str(exc)}, ensure_ascii=False))
        return 3
    except AnalysisImportError as exc:
        print(json.dumps({"status": "rejected", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(
        json.dumps(
            {
                "status": result.status,
                "path": str(result.path),
                "video_id": result.video_id,
                "generation": result.document.generation.model_dump(mode="json"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
