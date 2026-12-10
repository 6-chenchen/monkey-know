"""FastAPI 应用入口与生命周期。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from app.api.errors import install_exception_handlers
from app.api.tasks import TaskRegistry
from app.api.videos import cleanup_exports, router
from app.core.config import Settings, get_settings
from app.core.export_service import ExportService
from app.core.storage import AnalysisStorage
from app.core.video_analysis_service import VideoAnalysisService


def create_app(
    *,
    settings: Settings | None = None,
    analysis_service: Any | None = None,
    storage: Any | None = None,
    export_service: Any | None = None,
) -> FastAPI:
    """创建应用；测试可注入 Settings/服务，生产使用默认实现。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app_settings = settings or get_settings()
        app_storage = storage or AnalysisStorage(settings=app_settings)
        app_export = export_service or ExportService(settings=app_settings)
        worker_service = analysis_service or VideoAnalysisService(
            settings=app_settings
        )

        def analyze_with_cleanup(
            video_path: str,
            video_id: str,
            *,
            overwrite: bool = False,
        ):
            if overwrite:
                # 清理失败会向上抛 ExportCleanupError，任务变为 failed，
                # 不会继续调用 analyze_video。
                old_document = None
                try:
                    old_document = app_storage.load(video_id)
                except Exception:
                    pass
                cleanup_exports(
                    Path(app_settings.exports_dir),
                    video_id,
                    document=old_document,
                    analyses_dir=Path(app_settings.analyses_dir),
                    videos_dir=Path(app_settings.videos_dir),
                )
            return worker_service.analyze_video(
                video_path,
                video_id,
                overwrite=overwrite,
            )

        executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="monkey-video-analysis",
        )
        registry = TaskRegistry(
            executor,
            analyze=analyze_with_cleanup,
            storage_exists=app_storage.exists,
        )

        app.state.settings = app_settings
        app.state.storage = app_storage
        app.state.export_service = app_export
        app.state.task_registry = registry
        app.state.executor = executor
        try:
            yield
        finally:
            # 明确不支持可靠取消正在执行的 ffmpeg/Whisper 任务。
            executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(
        title="猴知了 API",
        version="0.1.0",
        lifespan=lifespan,
    )
    install_exception_handlers(app)
    app.include_router(router)
    return app


app = create_app()
