# -*- coding: utf-8 -*-
"""中文语音转文字：加载 faster-whisper，输出带起止时间的文本片段，并保存 JSON。"""

from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

try:  # 作为包导入
    from .video_processor import PROJECT_ROOT
except ImportError:  # 直接运行脚本
    from video_processor import PROJECT_ROOT

SAMPLE_RATE = 16000


def _read_wav_as_float32(wav_path: Path) -> np.ndarray:
    """
    直接把 16kHz 单声道 wav 读成 float32 数组。

    说明：faster-whisper 传入文件路径时，内部会用 av.open(metadata_errors=...)
    解码音频；而 requirements.txt 锁定的 av 19.0.2 已移除该参数，会抛
    TypeError。这里改为传 numpy 数组，绕开它自带的解码逻辑。
    """
    with wave.open(str(wav_path), "rb") as w:
        if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(
                f"音频格式不符，需 16kHz 单声道 16bit：{wav_path}"
                f"（当前 {w.getframerate()}Hz / {w.getnchannels()}ch / {w.getsampwidth() * 8}bit）"
            )
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


class Transcriber:
    """faster-whisper 封装，模型懒加载，只初始化一次"""

    def __init__(
        self,
        model_size: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "zh",
        model_root: str | Path | None = None,
        initial_prompt: str | None = None,
        model_path: str | Path | None = None,
    ):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.model_root = Path(model_root or PROJECT_ROOT / "data" / "models")
        self.initial_prompt = initial_prompt
        self.model_path = Path(model_path) if model_path is not None else None
        self._model = None
        self.last_info: dict | None = None

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self.model_root.mkdir(parents=True, exist_ok=True)
            if self.model_path is not None:
                model_dir = self.model_path.expanduser().resolve()
                required = (
                    model_dir / "config.json",
                    model_dir / "model.bin",
                    model_dir / "tokenizer.json",
                    model_dir / "vocabulary.txt",
                )
                missing = [path for path in required if not path.is_file()]
                if missing:
                    raise FileNotFoundError(
                        "本地 Whisper 模型不完整，缺少: "
                        + ", ".join(path.name for path in missing)
                        + f"（目录: {model_dir}）"
                    )
                self._model = WhisperModel(
                    str(model_dir),
                    device=self.device,
                    compute_type=self.compute_type,
                    download_root=str(self.model_root),
                    local_files_only=True,
                )
            else:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    download_root=str(self.model_root),
                )
        return self._model

    def transcribe(self, audio_path: str | Path) -> list[dict]:
        """返回 [{"start": 15.2, "end": 24.8, "text": "..."}, ...]"""
        audio = Path(audio_path)
        if not audio.is_file():
            raise FileNotFoundError(f"音频文件不存在：{audio}")

        model = self._load()
        audio_array = _read_wav_as_float32(audio)
        kwargs = dict(
            language=self.language,
            beam_size=5,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,  # 抑制长音频复读幻觉
            no_repeat_ngram_size=3,
        )
        if self.initial_prompt:
            # 术语提示：把课程领域词喂给模型，显著降低专业名词的同音错字
            kwargs["initial_prompt"] = self.initial_prompt

        segments, info = model.transcribe(audio_array, **kwargs)

        result: list[dict] = []
        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue
            result.append(
                {
                    "start": round(float(seg.start), 2),
                    "end": round(float(seg.end), 2),
                    "text": text,
                }
            )

        self.last_info = {
            "detected_language": getattr(info, "language", None),
            "duration": round(float(getattr(info, "duration", 0.0)), 2),
            "segment_count": len(result),
        }
        return result

    @staticmethod
    def save_json(video_id: str, segments: list[dict], out_path: str | Path) -> Path:
        """转录结果落盘（只含 video_id + segments）"""
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc = {"video_id": video_id, "segments": segments}
        with open(out, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        return out