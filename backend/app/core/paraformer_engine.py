"""Optional Paraformer engine process adapter.

The project's Python 3.14 virtualenv must never import FunASR, ModelScope, or
PyTorch.  This module only launches the external Python 3.10 worker via
subprocess.  Whisper remains the default and is not touched.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_HOME = Path(
    os.environ.get(
        "LOCALAPPDATA",
        str(Path.home() / "AppData" / "Local"),
    )
) / "monkey-know" / "asr"


class ParaformerUnavailableError(RuntimeError):
    """The external environment/model is not configured or complete."""


class ParaformerRunError(RuntimeError):
    """The external Paraformer worker failed."""


@dataclass(frozen=True)
class ParaformerConfig:
    python: Path
    model: Path
    vad_model: Path
    worker: Path
    cache_dir: Path | None = None
    timeout_seconds: float = 900.0
    window_worker: Path | None = None

    @classmethod
    def from_env(cls) -> "ParaformerConfig":
        home = Path(os.environ.get("PARAFORMER_HOME", _DEFAULT_HOME)).expanduser()
        python = Path(
            os.environ.get(
                "PARAFORMER_PYTHON", home / "venv" / "Scripts" / "python.exe"
            )
        )
        model = Path(
            os.environ.get(
                "PARAFORMER_MODEL",
                home
                / "modelscope-cache"
                / "models"
                / "iic--speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
                / "snapshots"
                / "master",
            )
        )
        vad = Path(
            os.environ.get(
                "PARAFORMER_VAD_MODEL",
                home
                / "modelscope-cache"
                / "models"
                / "iic--speech_fsmn_vad_zh-cn-16k-common-pytorch"
                / "snapshots"
                / "master",
            )
        )
        cache = Path(
            os.environ.get("PARAFORMER_CACHE", home / "modelscope-cache")
        )
        worker = Path(
            os.environ.get(
                "PARAFORMER_WORKER",
                _PROJECT_ROOT / "backend" / "scripts" / "paraformer_worker.py",
            )
        )
        window_worker = Path(
            os.environ.get(
                "PARAFORMER_WINDOW_WORKER",
                _PROJECT_ROOT / "backend" / "scripts" / "paraformer_window_worker.py",
            )
        )
        timeout = float(os.environ.get("PARAFORMER_TIMEOUT_SECONDS", "900"))
        return cls(
            python=python,
            model=model,
            vad_model=vad,
            worker=worker,
            cache_dir=cache,
            timeout_seconds=timeout,
            window_worker=window_worker,
        )

    def missing(self) -> list[str]:
        missing: list[str] = []
        if not self.python.is_file():
            missing.append(f"python: {self.python}")
        if not self.worker.is_file():
            missing.append(f"worker: {self.worker}")
        for label, model in (("model", self.model), ("vad", self.vad_model)):
            required = model / "model.pt"
            if not required.is_file() or required.stat().st_size <= 0:
                missing.append(f"{label}: {required}")
        return missing

    def describe(self) -> dict[str, Any]:
        return {
            "python": str(self.python),
            "model": str(self.model),
            "vad_model": str(self.vad_model),
            "worker": str(self.worker),
            "window_worker": str(self.window_worker) if self.window_worker else None,
            "cache_dir": str(self.cache_dir) if self.cache_dir else None,
            "timeout_seconds": self.timeout_seconds,
            "available": not self.missing(),
        }


class ParaformerEngine:
    def __init__(self, config: ParaformerConfig | None = None) -> None:
        self.config = config or ParaformerConfig.from_env()

    def available(self) -> bool:
        return not self.config.missing()

    def require_available(self) -> None:
        missing = self.config.missing()
        if missing:
            raise ParaformerUnavailableError(
                "Paraformer 外部环境不可用，请设置 PARAFORMER_PYTHON、"
                "PARAFORMER_MODEL、PARAFORMER_VAD_MODEL 或 PARAFORMER_HOME；"
                "缺失项: " + "; ".join(missing)
            )

    def transcribe(
        self,
        audio_path: str | Path,
        video_id: str,
        output_dir: str | Path,
    ) -> dict[str, Any]:
        """Run the isolated worker and return its raw JSON.

        The caller owns the output directory and must use a new/empty result
        directory.  This method never calls Whisper or modifies formal data.
        """
        self.require_available()
        audio = Path(audio_path).resolve()
        output = Path(output_dir).resolve()
        if not audio.is_file():
            raise FileNotFoundError(f"audio not found: {audio}")
        if output.exists() and any(output.iterdir()):
            raise ParaformerRunError(
                f"refusing to use non-empty output directory: {output}"
            )
        output.mkdir(parents=True, exist_ok=True)

        raw_path = output / "paraformer_raw.json"
        runtime_path = output / "runtime_benchmark.json"
        if raw_path.exists() or runtime_path.exists():
            raise ParaformerRunError("refusing to overwrite Paraformer outputs")

        cmd = [
            str(self.config.python),
            str(self.config.worker),
            "--audio",
            str(audio),
            "--video-id",
            video_id,
            "--model",
            str(self.config.model),
            "--vad-model",
            str(self.config.vad_model),
            "--output-dir",
            str(output),
            "--device",
            "cpu",
            "--batch-size-s",
            "60",
        ]
        if self.config.cache_dir:
            cmd.extend(["--cache-dir", str(self.config.cache_dir)])

        env = os.environ.copy()
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")
        if self.config.cache_dir:
            env["MODELSCOPE_CACHE"] = str(self.config.cache_dir)
        env["PARAFORMER_CHILD"] = "1"

        try:
            completed = subprocess.run(
                cmd,
                cwd=str(_PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise ParaformerRunError(
                f"Paraformer worker timed out after {self.config.timeout_seconds}s"
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ParaformerRunError(
                f"Paraformer worker failed ({completed.returncode}): {detail[-1500:]}"
            )
        try:
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ParaformerRunError(
                f"Paraformer worker returned unreadable raw JSON: {exc}"
            ) from exc
        if raw.get("video_id") != video_id:
            raise ParaformerRunError("Paraformer raw video_id mismatch")
        return raw

    def transcribe_windows(
        self,
        audio_path: str | Path,
        video_id: str,
        windows_json: str | Path,
        output_dir: str | Path,
    ) -> dict[str, Any]:
        """Run one external model process for all short review windows."""
        self.require_available()
        audio = Path(audio_path).resolve()
        windows = Path(windows_json).resolve()
        output = Path(output_dir).resolve()
        worker = self.config.window_worker
        if worker is None or not worker.is_file():
            raise ParaformerUnavailableError(
                "Paraformer window worker missing; set PARAFORMER_WINDOW_WORKER"
            )
        if not audio.is_file():
            raise FileNotFoundError(f"audio not found: {audio}")
        if not windows.is_file():
            raise FileNotFoundError(f"review windows not found: {windows}")
        output.mkdir(parents=True, exist_ok=True)
        candidates = output / "paraformer_candidates.json"
        runtime = output / "runtime_benchmark.json"
        if candidates.exists() or runtime.exists():
            raise ParaformerRunError("refusing to overwrite Paraformer window outputs")

        cmd = [
            str(self.config.python),
            str(worker),
            "--audio",
            str(audio),
            "--video-id",
            video_id,
            "--windows-json",
            str(windows),
            "--model",
            str(self.config.model),
            "--vad-model",
            str(self.config.vad_model),
            "--output-dir",
            str(output),
            "--device",
            "cpu",
            "--batch-size-s",
            "60",
        ]
        if self.config.cache_dir:
            cmd.extend(["--cache-dir", str(self.config.cache_dir)])
        env = os.environ.copy()
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")
        if self.config.cache_dir:
            env["MODELSCOPE_CACHE"] = str(self.config.cache_dir)
        env["PARAFORMER_CHILD"] = "1"
        try:
            completed = subprocess.run(
                cmd,
                cwd=str(_PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise ParaformerRunError(
                f"Paraformer window worker timed out after {self.config.timeout_seconds}s"
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ParaformerRunError(
                f"Paraformer window worker failed ({completed.returncode}): "
                f"{detail[-1500:]}"
            )
        try:
            raw = json.loads(candidates.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ParaformerRunError(
                f"Paraformer candidate JSON unreadable: {exc}"
            ) from exc
        if raw.get("video_id") != video_id:
            raise ParaformerRunError("Paraformer candidate video_id mismatch")
        return raw
