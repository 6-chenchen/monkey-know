"""TaskRegistry 单元测试：状态、重复提交、队列容量和提交失败。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

import pytest

from app.api.errors import ApiError
from app.api.tasks import TaskRegistry
from app.core.video_analysis_service import VideoInputError


class ImmediateExecutor:
    def submit(self, fn, *args, **kwargs):
        future: Future = Future()
        try:
            fn(*args, **kwargs)
        except Exception as exc:  # pragma: no cover - 由任务内部捕获
            future.set_exception(exc)
        else:
            future.set_result(None)
        return future


class FailingExecutor:
    def submit(self, fn, *args, **kwargs):
        raise RuntimeError("submit failed")


def wait_status(registry: TaskRegistry, video_id: str, status: str, timeout=3):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snapshot = registry.get(video_id)
        if snapshot is not None and snapshot.status == status:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"任务未进入 {status}: {registry.get(video_id)}")


def test_submit_success_and_failed_status() -> None:
    calls = []

    def analyze(video_path, video_id, *, overwrite=False):
        calls.append((video_path, video_id, overwrite))

    registry = TaskRegistry(
        ImmediateExecutor(),
        analyze=analyze,
        storage_exists=lambda _video_id: False,
    )
    snapshot = registry.submit("v_001", "video.mp4")

    assert snapshot.video_id == "v_001"
    assert snapshot.status == "pending"
    completed = registry.get("v_001")
    assert completed is not None and completed.status == "completed"
    assert calls == [("video.mp4", "v_001", False)]


def test_worker_exception_becomes_safe_failed_status() -> None:
    def analyze(video_path, video_id, *, overwrite=False):
        raise VideoInputError("内部细节不应泄露")

    registry = TaskRegistry(
        ImmediateExecutor(),
        analyze=analyze,
        storage_exists=lambda _video_id: False,
    )
    registry.submit("v_001", "video.mp4")

    snapshot = registry.get("v_001")
    assert snapshot is not None
    assert snapshot.status == "failed"
    assert snapshot.error == {
        "code": "VIDEO_INPUT_INVALID",
        "message": "视频输入不合法",
    }


def test_submit_failure_removes_pending_record() -> None:
    registry = TaskRegistry(
        FailingExecutor(),
        analyze=lambda *args, **kwargs: None,
        storage_exists=lambda _video_id: False,
    )

    with pytest.raises(ApiError) as excinfo:
        registry.submit("v_001", "video.mp4")

    assert excinfo.value.status_code == 500
    assert excinfo.value.code == "TASK_SUBMIT_ERROR"
    assert registry.get("v_001") is None


def test_duplicate_pending_or_processing_is_rejected() -> None:
    started = threading.Event()
    release = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)

    def analyze(video_path, video_id, *, overwrite=False):
        started.set()
        release.wait(5)

    registry = TaskRegistry(
        pool,
        analyze=analyze,
        storage_exists=lambda _video_id: False,
    )
    try:
        registry.submit("v_001", "video.mp4")
        assert started.wait(2)
        with pytest.raises(ApiError) as excinfo:
            registry.submit("v_001", "video.mp4")
        assert excinfo.value.code == "ANALYSIS_IN_PROGRESS"
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_queue_capacity_allows_one_processing_and_three_waiting() -> None:
    started = threading.Event()
    release = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)

    def analyze(video_path, video_id, *, overwrite=False):
        started.set()
        release.wait(5)

    registry = TaskRegistry(
        pool,
        analyze=analyze,
        storage_exists=lambda _video_id: False,
    )
    try:
        registry.submit("v_001", "video.mp4")
        assert started.wait(2)
        for index in range(2, 5):
            registry.submit(f"v_00{index}", "video.mp4")

        with pytest.raises(ApiError) as excinfo:
            registry.submit("v_005", "video.mp4")
        assert excinfo.value.status_code == 429
        assert excinfo.value.code == "TASK_QUEUE_FULL"
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_concurrent_duplicate_submit_has_single_winner() -> None:
    started = threading.Event()
    release = threading.Event()
    barrier = threading.Barrier(2)
    pool = ThreadPoolExecutor(max_workers=1)
    results: list[object] = []

    def analyze(video_path, video_id, *, overwrite=False):
        started.set()
        release.wait(5)

    registry = TaskRegistry(
        pool,
        analyze=analyze,
        storage_exists=lambda _video_id: False,
    )

    def submit():
        barrier.wait()
        try:
            results.append(registry.submit("v_001", "video.mp4"))
        except ApiError as exc:
            results.append(exc)

    try:
        threads = [threading.Thread(target=submit) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)

        assert len(results) == 2
        errors = [item for item in results if isinstance(item, ApiError)]
        successes = [item for item in results if not isinstance(item, ApiError)]
        assert len(successes) == 1
        assert len(errors) == 1
        assert errors[0].code in {"ANALYSIS_IN_PROGRESS", "ANALYSIS_EXISTS"}
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_completed_status_recovered_from_storage_after_restart() -> None:
    registry = TaskRegistry(
        ImmediateExecutor(),
        analyze=lambda *args, **kwargs: None,
        storage_exists=lambda video_id: video_id == "v_done",
    )

    snapshot = registry.get("v_done")
    assert snapshot is not None
    assert snapshot.status == "completed"
    assert registry.get("v_missing") is None
