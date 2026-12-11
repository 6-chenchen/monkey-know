"""线程安全的内存任务注册表与单 worker 提交逻辑。"""

from __future__ import annotations

import logging
from concurrent.futures import Executor
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Callable, Literal

from app.api.errors import ApiError, task_error

logger = logging.getLogger(__name__)

TaskStatus = Literal["pending", "processing", "completed", "failed"]
_MAX_PENDING = 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class TaskSnapshot:
    video_id: str
    status: TaskStatus
    error: dict[str, str] | None
    created_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


@dataclass
class _TaskRecord:
    video_id: str
    status: TaskStatus
    error: dict[str, str] | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskRegistry:
    """内存任务状态；所有状态变更都在同一把锁内完成。"""

    def __init__(
        self,
        executor: Executor,
        analyze: Callable[..., Any],
        storage_exists: Callable[[str], bool],
        *,
        max_pending: int = _MAX_PENDING,
    ) -> None:
        self._executor = executor
        self._analyze = analyze
        self._storage_exists = storage_exists
        self._max_pending = max_pending
        self._lock = Lock()
        self._tasks: dict[str, _TaskRecord] = {}

    # ------------------------------------------------------------------
    # 提交
    # ------------------------------------------------------------------
    def submit(
        self,
        video_id: str,
        video_path: str,
        *,
        overwrite: bool = False,
    ) -> TaskSnapshot:
        """原子地登记 pending 并提交线程池；失败不会遗留 pending。"""
        with self._lock:
            existing = self._tasks.get(video_id)
            if existing is not None and existing.status in ("pending", "processing"):
                raise ApiError(
                    409,
                    "ANALYSIS_IN_PROGRESS",
                    "该视频已有分析任务在排队或执行",
                )
            if existing is not None and existing.status == "completed" and not overwrite:
                raise ApiError(409, "ANALYSIS_EXISTS", "分析结果已存在")
            if self._storage_exists(video_id) and not overwrite:
                raise ApiError(
                    409,
                    "ANALYSIS_EXISTS",
                    "已有最后一次成功结果，需要显式设置 overwrite=true 才能覆盖",
                )

            pending_count = sum(
                1 for record in self._tasks.values() if record.status == "pending"
            )
            if pending_count >= self._max_pending:
                raise ApiError(429, "TASK_QUEUE_FULL", "分析任务队列已满")

            record = _TaskRecord(
                video_id=video_id,
                status="pending",
                created_at=_now(),
            )
            self._tasks[video_id] = record
            snapshot = self._snapshot(record)

        # 不在锁内 submit：即使是同步执行的测试 executor，也不会与 _run 的锁互锁。
        # 锁内已登记 pending，因此提交成功前重复请求也只会得到 409。
        try:
            self._executor.submit(
                self._run,
                video_id,
                video_path,
                overwrite,
            )
        except Exception:
            # 提交失败必须撤销刚登记的 pending。
            with self._lock:
                self._tasks.pop(video_id, None)
            raise ApiError(
                500,
                "TASK_SUBMIT_ERROR",
                "分析任务提交失败",
            ) from None
        return snapshot

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, video_id: str) -> TaskSnapshot | None:
        with self._lock:
            record = self._tasks.get(video_id)
            if record is not None:
                return self._snapshot(record)

            # 第一版不持久化任务；重启后仅从分析 JSON 恢复 completed。
            if self._storage_exists(video_id):
                now = _now()
                return TaskSnapshot(
                    video_id=video_id,
                    status="completed",
                    error=None,
                    created_at=now,
                    started_at=None,
                    finished_at=now,
                )
            return None

    # ------------------------------------------------------------------
    # worker
    # ------------------------------------------------------------------
    def _run(self, video_id: str, video_path: str, overwrite: bool) -> None:
        with self._lock:
            record = self._tasks.get(video_id)
            if record is None or record.status != "pending":
                return
            record.status = "processing"
            record.started_at = _now()

        try:
            self._analyze(video_path, video_id, overwrite=overwrite)
        except Exception as exc:
            # Keep the full traceback in server logs for diagnosis; the API
            # response remains the sanitized code/message below.
            logger.exception(
                "后台分析任务失败: video_id=%s",
                video_id,
            )
            code, message = task_error(exc)
            with self._lock:
                record = self._tasks.get(video_id)
                if record is not None:
                    record.status = "failed"
                    record.error = {"code": code, "message": message}
                    record.finished_at = _now()
        else:
            with self._lock:
                record = self._tasks.get(video_id)
                if record is not None:
                    record.status = "completed"
                    record.finished_at = _now()

    @staticmethod
    def _snapshot(record: _TaskRecord) -> TaskSnapshot:
        error = dict(record.error) if record.error is not None else None
        return TaskSnapshot(
            video_id=record.video_id,
            status=record.status,
            error=error,
            created_at=record.created_at,
            started_at=record.started_at,
            finished_at=record.finished_at,
        )
