"""第二版原课件页面检测。

与第一版相比：
- 3 FPS 采样；
- 使用场景切换候选 + 稳定帧重锚定；
- 保留稳定短页面；
- 用顶部页面区域的结构差异辅助白底 PPT；
- 不再把长区间直接选一个方差最高帧。
"""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import numpy as np

from app.core.config import Settings
from app.core.slide_detector import SampleFrame, SlidePageDetector
from app.core.slide_schemas import SlideDeck, SlidePage
from app.core.slide_storage import SlideStorage


class SlideDetectionV2Error(Exception):
    code = "SLIDE_DETECTION_V2_ERROR"


class SlidePageDetectorV2(SlidePageDetector):
    def __init__(
        self,
        settings: Settings,
        *,
        sample_fps: float = 3.0,
        sample_width: int = 320,
        sample_height: int = 180,
        scene_threshold: float = 0.10,
        scene_cluster_seconds: float = 0.8,
        anchor_max_seconds: float = 5.0,
        stable_seconds: float = 0.34,
        min_page_seconds: float = 0.50,
        structural_threshold: float = 0.018,
    ) -> None:
        super().__init__(
            settings=settings,
            sample_fps=sample_fps,
            sample_width=sample_width,
            sample_height=sample_height,
            change_threshold=0.05,
            changed_fraction_threshold=0.12,
            stable_threshold=0.03,
            stable_seconds=stable_seconds,
            min_page_seconds=min_page_seconds,
            dedupe_threshold=0.04,
            image_width=1920,
        )
        self.storage = SlideStorage(
            settings=settings,
            slides_dir=settings.slides_v2_dir,
        )
        self.scene_threshold = float(scene_threshold)
        self.scene_cluster_seconds = float(scene_cluster_seconds)
        self.anchor_max_seconds = float(anchor_max_seconds)
        self.structural_threshold = float(structural_threshold)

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
            raise SlideDetectionV2Error(f"视频文件不存在：{video}")
        if not math.isfinite(duration) or duration <= 0:
            raise SlideDetectionV2Error("视频时长无效")
        self.storage.deck_dir(video_id)
        if self.storage.exists(video_id) and not overwrite:
            raise SlideDetectionV2Error(f"V2 幻灯片数据已存在：{video_id}")

        samples = self._sample_low_res(video, duration)
        if len(samples) < 3:
            raise SlideDetectionV2Error("采样帧不足")

        scene_times = self._scene_candidates(video, duration)
        starts = self._build_page_starts(samples, scene_times, duration)
        if len(starts) < 1:
            raise SlideDetectionV2Error("未建立页面起点")

        pages: list[SlidePage] = []
        out_dir = self.storage.deck_dir(video_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        interval = 1.0 / self.sample_fps
        for index, start in enumerate(starts):
            end_time = (
                starts[index + 1] - interval
                if index + 1 < len(starts)
                else duration
            )
            start_time = start
            if end_time <= start_time:
                continue
            start_idx = self._index_at(samples, start_time)
            end_idx = self._index_at(samples, end_time)
            rep_idx = self._representative_index_v2(samples, start_idx, end_idx)
            timestamp = round(samples[rep_idx].timestamp, 3)
            page_id = f"p{len(pages) + 1:04d}"
            image_file = out_dir / f"page_{len(pages) + 1:04d}.jpg"
            self._extract_page_image(video, timestamp, image_file)
            image_path = self.storage.relative_image_path(image_file)
            page_duration = max(0.0, end_time - start_time)
            confidence = min(
                0.95,
                0.60 + min(page_duration, 5.0) * 0.06,
            )
            if page_duration < 1.0:
                confidence = min(confidence, 0.55)
            pages.append(
                SlidePage(
                    page_id=page_id,
                    page_index=len(pages) + 1,
                    start_sec=round(start_time, 3),
                    end_sec=round(end_time, 3),
                    timestamp=timestamp,
                    image_path=image_path,
                    kind="unknown",
                    source="video_frame",
                    confidence=round(confidence, 3),
                    review_required=True,
                )
            )

        if not pages:
            raise SlideDetectionV2Error("未生成有效页面候选")
        deck = SlideDeck(
            video_id=video_id,
            detection_mode="local_v2",
            pages=pages,
            warnings=[
                "V2 页面候选仍需人工复核；短页面、过渡附近页面置信度较低",
            ],
        )
        self.storage.save(deck, overwrite=overwrite)
        return deck

    def _scene_candidates(self, video: Path, duration: float) -> list[float]:
        cmd = [
            self.ffmpeg,
            "-hide_banner",
            "-an",
            "-i",
            str(video),
            "-vf",
            f"select='gt(scene,{self.scene_threshold})',showinfo",
            "-f",
            "null",
            "-",
        ]
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode != 0:
            return []
        text = result.stderr.decode("utf-8", errors="ignore")
        times = [
            float(value)
            for value in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", text)
        ]
        times = [value for value in times if 0.1 < value < duration - 0.1]
        times.sort()
        clusters: list[list[float]] = []
        for value in times:
            if not clusters or value - clusters[-1][-1] > self.scene_cluster_seconds:
                clusters.append([value])
            else:
                clusters[-1].append(value)
        return [sum(cluster) / len(cluster) for cluster in clusters]

    def _build_page_starts(
        self,
        samples: list[SampleFrame],
        scene_times: list[float],
        duration: float,
    ) -> list[float]:
        starts = [0.0]
        anchors = [samples[0].data]
        for candidate in scene_times:
            anchor_timestamp = self._find_stable_anchor(samples, candidate, duration)
            if anchor_timestamp is None:
                continue
            if anchor_timestamp - starts[-1] < self.min_page_seconds:
                continue
            anchor_idx = self._index_at(samples, anchor_timestamp)
            score = self._structural_score(anchors[-1], samples[anchor_idx].data)
            if score < self.structural_threshold:
                # 同页面的教师移动/鼠标变化，不新增页面。
                continue
            starts.append(anchor_timestamp)
            anchors.append(samples[anchor_idx].data)
        starts = sorted(set(round(value, 3) for value in starts))
        return starts

    def _find_stable_anchor(
        self,
        samples: list[SampleFrame],
        candidate: float,
        duration: float,
    ) -> float | None:
        begin = max(0, self._index_at(samples, max(0.0, candidate - 0.1)))
        limit = min(
            len(samples) - 1,
            self._index_at(samples, min(duration, candidate + self.anchor_max_seconds)),
        )
        stable_n = max(1, int(round(self.stable_seconds * self.sample_fps)))
        for index in range(begin, limit + 1):
            good = True
            for future in range(index + 1, min(len(samples), index + stable_n + 1)):
                mean_diff, fraction = self._frame_diff(
                    samples[index].data, samples[future].data
                )
                if mean_diff > self.stable_threshold or fraction > 0.12:
                    good = False
                    break
            if good:
                if samples[index].timestamp - candidate < -0.1:
                    continue
                return samples[index].timestamp
        return None

    @staticmethod
    def _index_at(samples: list[SampleFrame], timestamp: float) -> int:
        return min(
            range(len(samples)),
            key=lambda index: abs(samples[index].timestamp - timestamp),
        )

    def _representative_index_v2(
        self,
        samples: list[SampleFrame],
        start: int,
        end: int,
    ) -> int:
        if end <= start:
            return start
        # 优先使用区间中部，避开首尾过渡；短页面退回中点。
        midpoint = (start + end) // 2
        margin = max(1, int(round(0.34 * self.sample_fps)))
        low = min(end, max(start, midpoint - margin))
        high = max(low, min(end, midpoint + margin))
        best = midpoint
        best_score = -1.0
        for index in range(low, high + 1):
            data = samples[index].data
            top = data[: int(data.shape[0] * 0.78), :]
            variance = float(np.var(top))
            # 与相邻帧差异越小，越可能是稳定画面。
            motion = 0.0
            if index > start:
                motion = max(
                    motion,
                    self._frame_diff(samples[index - 1].data, data)[0],
                )
            if index < end:
                motion = max(
                    motion,
                    self._frame_diff(data, samples[index + 1].data)[0],
                )
            score = variance * 0.01 - motion * 20.0 - abs(index - midpoint) * 0.001
            if score > best_score:
                best_score = score
                best = index
        return best

    @staticmethod
    def _structural_score(a: np.ndarray, b: np.ndarray) -> float:
        if a.shape != b.shape:
            return 1.0
        height = int(a.shape[0] * 0.78)
        left = a[:height, :].astype(np.int16)
        right = b[:height, :].astype(np.int16)
        delta = np.abs(left - right)
        mean_diff = float(delta.mean()) / 255.0
        gx_a = np.abs(np.diff(left, axis=1)).mean() if left.shape[1] > 1 else 0.0
        gx_b = np.abs(np.diff(right, axis=1)).mean() if right.shape[1] > 1 else 0.0
        gy_a = np.abs(np.diff(left, axis=0)).mean() if left.shape[0] > 1 else 0.0
        gy_b = np.abs(np.diff(right, axis=0)).mean() if right.shape[0] > 1 else 0.0
        edge_delta = (abs(gx_a - gx_b) + abs(gy_a - gy_b)) / 2.0 / 255.0
        return max(mean_diff, edge_delta)
