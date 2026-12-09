"""本地 PPT 页面候选检测。

算法的目标不是“自动理解课件”，而是：
- 低分辨率连续采样；
- 找到持续稳定的新画面；
- 过滤短暂遮挡/鼠标/镜头抖动；
- 输出页面候选、时间范围和截图。
"""

from __future__ import annotations

import hashlib
import math
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core.config import Settings, get_settings
from app.core.errors import MonkeyKnowError
from app.core.slide_schemas import SlideDeck, SlidePage
from app.core.slide_storage import SlideStorage
from app.core.video_processor import find_ffmpeg


class SlideDetectionError(MonkeyKnowError):
    code = "SLIDE_DETECTION_ERROR"


@dataclass(frozen=True)
class SampleFrame:
    timestamp: float
    data: np.ndarray


@dataclass
class PageInterval:
    start_index: int
    end_index: int
    representative_index: int
    confidence: float


class SlidePageDetector:
    """低分辨率检测页面切换，再回到原视频提取高清代表帧。"""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        sample_fps: float = 1.0,
        sample_width: int = 160,
        sample_height: int = 90,
        change_threshold: float = 0.05,
        changed_fraction_threshold: float = 0.12,
        stable_threshold: float = 0.03,
        stable_seconds: float = 1.0,
        min_page_seconds: float = 1.5,
        dedupe_threshold: float = 0.04,
        image_width: int = 1920,
    ) -> None:
        if sample_fps <= 0 or sample_width <= 0 or sample_height <= 0:
            raise ValueError("采样参数必须为正数")
        self.settings = settings or get_settings()
        self.storage = SlideStorage(settings=self.settings)
        self.sample_fps = float(sample_fps)
        self.sample_width = int(sample_width)
        self.sample_height = int(sample_height)
        self.change_threshold = float(change_threshold)
        self.changed_fraction_threshold = float(changed_fraction_threshold)
        self.stable_threshold = float(stable_threshold)
        self.stable_seconds = float(stable_seconds)
        self.min_page_seconds = float(min_page_seconds)
        self.dedupe_threshold = float(dedupe_threshold)
        self.image_width = int(image_width)
        self.ffmpeg = find_ffmpeg()

    def detect(
        self,
        video_path: str | Path,
        video_id: str,
        duration: float,
        *,
        overwrite: bool = False,
    ) -> SlideDeck:
        video = Path(video_path)
        if not video.is_file():
            raise SlideDetectionError(f"视频文件不存在：{video}")
        if not math.isfinite(duration) or duration <= 0:
            raise SlideDetectionError("视频时长无效")
        self.storage.deck_dir(video_id)
        if self.storage.exists(video_id) and not overwrite:
            raise SlideDetectionError(f"幻灯片数据已存在：{video_id}")

        samples = self._sample_low_res(video, duration)
        if len(samples) < 2:
            raise SlideDetectionError("采样帧不足，无法检测页面")

        intervals, warnings = self._detect_intervals(samples)
        if not intervals:
            raise SlideDetectionError("未检测到稳定页面")

        out_dir = self.storage.deck_dir(video_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        pages: list[SlidePage] = []
        for page_index, interval in enumerate(intervals, start=1):
            page_id = f"p{page_index:04d}"
            timestamp = round(
                samples[interval.representative_index].timestamp, 3
            )
            image_file = out_dir / f"page_{page_index:04d}.jpg"
            self._extract_page_image(video, timestamp, image_file)
            image_path = self.storage.relative_image_path(image_file)
            image_hash = hashlib.sha256(
                samples[interval.representative_index].data.tobytes()
            ).hexdigest()[:32]
            pages.append(
                SlidePage(
                    page_id=page_id,
                    page_index=page_index,
                    start_sec=round(
                        samples[interval.start_index].timestamp, 3
                    ),
                    end_sec=round(
                        min(duration, samples[interval.end_index].timestamp + 1.0 / self.sample_fps),
                        3,
                    ),
                    timestamp=timestamp,
                    image_path=image_path,
                    kind="unknown",
                    source="video_frame",
                    confidence=interval.confidence,
                    review_required=True,
                    image_hash=image_hash,
                )
            )

        deck = SlideDeck(
            video_id=video_id,
            pages=pages,
            warnings=warnings + ["页面类型未自动分类，需人工复核"],
        )
        self.storage.save(deck, overwrite=overwrite)
        return deck

    def _sample_low_res(self, video: Path, duration: float) -> list[SampleFrame]:
        """低分辨率灰度连续采样，不读取完整视频。"""
        frame_size = self.sample_width * self.sample_height
        cmd = [
            self.ffmpeg,
            "-v",
            "error",
            "-i",
            str(video),
            "-t",
            f"{duration:.3f}",
            "-an",
            "-vf",
            (
                f"fps={self.sample_fps},"
                f"scale={self.sample_width}:{self.sample_height}:flags=fast_bilinear,"
                "format=gray"
            ),
            "-f",
            "rawvideo",
            "-",
        ]
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", errors="ignore")[-300:]
            raise SlideDetectionError(f"低分辨率采样失败：{message}")
        if len(result.stdout) < frame_size:
            raise SlideDetectionError("低分辨率采样为空")
        count = len(result.stdout) // frame_size
        usable = result.stdout[: count * frame_size]
        frames = np.frombuffer(usable, dtype=np.uint8).reshape(
            count, self.sample_height, self.sample_width
        )
        return [
            SampleFrame(timestamp=index / self.sample_fps, data=frames[index])
            for index in range(count)
            if index / self.sample_fps < duration
        ]

    def _detect_intervals(
        self, samples: list[SampleFrame]
    ) -> tuple[list[PageInterval], list[str]]:
        if len(samples) < 2:
            return [], ["采样帧不足"]
        stable_n = max(1, int(round(self.stable_seconds * self.sample_fps)))
        min_samples = max(1, int(round(self.min_page_seconds * self.sample_fps)))
        intervals: list[PageInterval] = []
        warnings: list[str] = []
        start = 0

        for index in range(1, len(samples)):
            mean_diff, changed_fraction = self._frame_diff(
                samples[start].data, samples[index].data
            )
            candidate = (
                mean_diff > self.change_threshold
                or changed_fraction > self.changed_fraction_threshold
            )
            if not candidate:
                continue

            # 候选变化必须在新画面上持续稳定；短暂遮挡/鼠标变化会被拒绝。
            stable = True
            for future in range(index + 1, min(len(samples), index + stable_n + 1)):
                future_diff, future_fraction = self._frame_diff(
                    samples[index].data, samples[future].data
                )
                if (
                    future_diff > self.stable_threshold
                    or future_fraction > self.changed_fraction_threshold
                ):
                    stable = False
                    break
            if not stable:
                continue
            if index - start < min_samples:
                continue

            intervals.append(
                self._make_interval(samples, start, index - 1)
            )
            start = index

        intervals.append(self._make_interval(samples, start, len(samples) - 1))

        merged: list[PageInterval] = []
        for interval in intervals:
            if merged and self._too_short(samples, interval):
                previous = merged[-1]
                previous.end_index = max(previous.end_index, interval.end_index)
                previous.representative_index = self._representative_index(
                    samples, previous.start_index, previous.end_index
                )
                warnings.append("已合并过短的页面候选")
                continue
            merged.append(interval)

        deduped: list[PageInterval] = []
        for interval in merged:
            if deduped:
                previous = deduped[-1]
                mean_diff, changed_fraction = self._frame_diff(
                    samples[previous.representative_index].data,
                    samples[interval.representative_index].data,
                )
                if (
                    mean_diff <= self.dedupe_threshold
                    and changed_fraction <= 0.10
                ):
                    previous.end_index = max(previous.end_index, interval.end_index)
                    warnings.append("已合并连续相似页")
                    continue
            deduped.append(interval)

        return deduped, warnings

    def _make_interval(
        self, samples: list[SampleFrame], start: int, end: int
    ) -> PageInterval:
        representative = self._representative_index(samples, start, end)
        duration = max(
            0.0, samples[end].timestamp - samples[start].timestamp
        )
        confidence = min(0.95, 0.55 + min(duration, 5.0) * 0.06)
        return PageInterval(
            start_index=start,
            end_index=end,
            representative_index=representative,
            confidence=round(confidence, 3),
        )

    @staticmethod
    def _frame_diff(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
        if a.shape != b.shape:
            raise SlideDetectionError("采样帧尺寸不一致")
        delta = np.abs(a.astype(np.int16) - b.astype(np.int16))
        return float(delta.mean()) / 255.0, float((delta > 25).mean())

    @staticmethod
    def _representative_index(
        samples: list[SampleFrame], start: int, end: int
    ) -> int:
        return max(
            range(start, end + 1),
            key=lambda index: float(np.var(samples[index].data)),
        )

    def _too_short(self, samples: list[SampleFrame], interval: PageInterval) -> bool:
        return (
            samples[interval.end_index].timestamp
            - samples[interval.start_index].timestamp
        ) < self.min_page_seconds

    def _extract_page_image(
        self, video: Path, timestamp: float, output: Path
    ) -> None:
        # 临时文件仍使用 .jpg 后缀，避免 ffmpeg 无法推断输出格式。
        temp_path = output.with_name(f".{output.stem}.tmp.jpg")
        cmd = [
            self.ffmpeg,
            "-y",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-an",
            "-vf",
            f"scale='min({self.image_width},iw)':-2",
            "-q:v",
            "2",
            str(temp_path),
        ]
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode != 0 or not temp_path.is_file() or temp_path.stat().st_size <= 0:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            message = result.stderr.decode("utf-8", errors="ignore")[-300:]
            raise SlideDetectionError(f"代表帧提取失败：{message}")
        try:
            os.replace(temp_path, output)
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
