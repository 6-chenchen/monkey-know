"""API 依赖：从 app.state 获取生命周期内初始化好的对象。"""

from __future__ import annotations

from fastapi import Request

from app.api.tasks import TaskRegistry
from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.storage import AnalysisStorage


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_storage(request: Request) -> AnalysisStorage:
    return request.app.state.storage


def get_export_service(request: Request) -> ExportService:
    return request.app.state.export_service


def get_task_registry(request: Request) -> TaskRegistry:
    return request.app.state.task_registry
