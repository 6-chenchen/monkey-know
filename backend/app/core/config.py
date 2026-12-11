"""项目配置：统一读取 ``.env`` 与环境变量，完成类型、范围和路径校验。

与视频处理模块的关系：
- 根目录解析优先级与 ``video_processor.resolve_project_root`` 保持一致：
  ``MONKEY_KNOW_ROOT`` → 向上查找含 ``requirements.txt`` 或 ``data`` 的祖先
  → 当前工作目录。
- ``PROJECT_ROOT`` 是导入时的快照，仅用于兼容旧代码；读取配置请调用
  ``get_settings()`` 或 ``load_settings()``，它们会基于调用时的 environ /
  project_root 重新解析，保证 ``.env`` 与相对路径使用**同一个根目录**。

安全与副作用：
- 导入模块时不读取 ``.env``、不创建任何目录、不发起网络请求；
- API Key 使用 ``SecretStr``，``repr`` 与 JSON dump 均为掩码；
- 配置错误只报告配置项名称与原因，不输出任何配置值。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.errors import MonkeyKnowError

__all__ = [
    "ConfigError",
    "DEFAULT_ENV_FILENAME",
    "ENV_FIELD_MAP",
    "FIELD_ENV_MAP",
    "PROJECT_ROOT",
    "ROOT_ENV_VAR",
    "Settings",
    "get_settings",
    "load_settings",
    "reset_settings_cache",
    "resolve_project_root",
]

ROOT_ENV_VAR = "MONKEY_KNOW_ROOT"
DEFAULT_ENV_FILENAME = ".env"

#: 配置文件中的目录项，顺序便于阅读
ENV_FIELD_MAP: dict[str, str] = {
    "DEEPSEEK_API_KEY": "deepseek_api_key",
    "DEEPSEEK_BASE_URL": "deepseek_base_url",
    "DEEPSEEK_MODEL": "deepseek_model",
    "DEEPSEEK_TIMEOUT_SEC": "deepseek_timeout_sec",
    "DEEPSEEK_MAX_RETRIES": "deepseek_max_retries",
    "DEEPSEEK_MAX_TOKENS": "deepseek_max_tokens",
    "DEEPSEEK_TEMPERATURE": "deepseek_temperature",
    "DEEPSEEK_THINKING": "deepseek_thinking",
    "DATA_DIR": "data_dir",
    "VIDEOS_DIR": "videos_dir",
    "MODELS_DIR": "models_dir",
    "WHISPER_MODEL_DIR": "whisper_model_dir",
    "TRANSCRIPTS_DIR": "transcripts_dir",
    "FRAMES_DIR": "frames_dir",
    "SLIDES_DIR": "slides_dir",
    "SLIDES_V2_DIR": "slides_v2_dir",
    "ANALYSES_DIR": "analyses_dir",
    "EXPORTS_DIR": "exports_dir",
}
FIELD_ENV_MAP: dict[str, str] = {
    field_name: env_name for env_name, field_name in ENV_FIELD_MAP.items()
}


class ConfigError(MonkeyKnowError):
    """配置读取失败。

    ``errors`` 为 ``[(配置项名称, 原因), ...]``，消息中只包含名称与原因，
    不包含任何配置值。
    """

    code = "CONFIG_ERROR"

    def __init__(self, errors: list[tuple[str, str]]) -> None:
        self.errors = errors
        detail = "; ".join(f"{name}: {message}" for name, message in errors)
        super().__init__(f"配置读取失败: {detail}")


def _root_override_from_env(environ: Mapping[str, str]) -> Path | None:
    """读取并严格校验 ``MONKEY_KNOW_ROOT``；未设置时返回 None。

    显式设置但为空、不存在或不是目录时直接抛 ``ConfigError``，
    不静默回退到其他根目录。
    """
    raw = environ.get(ROOT_ENV_VAR)
    if raw is None:
        return None

    text = str(raw).strip()
    if not text:
        raise ConfigError([(ROOT_ENV_VAR, "不能为空")])

    candidate = Path(text).expanduser()
    if not candidate.exists():
        raise ConfigError([(ROOT_ENV_VAR, "路径不存在")])
    if not candidate.is_dir():
        raise ConfigError([(ROOT_ENV_VAR, "不是目录")])
    return candidate.resolve()


def _find_project_root() -> Path:
    """向上查找含 ``requirements.txt`` 或 ``data`` 的祖先，找不到则用 CWD。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "requirements.txt").is_file() or (parent / "data").is_dir():
            return parent
    return Path.cwd().resolve()


def _validate_explicit_root(value: str | Path) -> Path:
    text = str(value).strip()
    if not text:
        raise ConfigError([("PROJECT_ROOT", "不能为空")])
    root = Path(text).expanduser()
    if not root.is_dir():
        raise ConfigError([("PROJECT_ROOT", "不是目录")])
    return root.resolve()


def resolve_project_root(environ: Mapping[str, str] | None = None) -> Path:
    """解析项目根目录，优先级与视频处理模块保持一致。"""
    source = os.environ if environ is None else environ
    override = _root_override_from_env(source)
    if override is not None:
        return override
    return _find_project_root()


#: 导入时快照，仅用于兼容旧代码；配置读取以 ``get_settings().project_root`` 为准。
PROJECT_ROOT = resolve_project_root()


class Settings(BaseModel):
    """全部配置项。字段名与 ``ENV_FIELD_MAP`` 一一对应。"""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    project_root: Path = Field(default_factory=resolve_project_root)

    # DeepSeek / OpenAI 兼容接口
    deepseek_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    deepseek_base_url: str = Field(
        default="https://api.deepseek.com", min_length=1
    )
    deepseek_model: str = Field(default="deepseek-flash", min_length=1)

    # 模型调用参数（集中配置，避免散落在调用方）
    deepseek_timeout_sec: float = Field(default=180.0, gt=0, le=600)
    deepseek_max_retries: int = Field(default=2, ge=0, le=10)
    deepseek_max_tokens: int = Field(default=16000, ge=1, le=384_000)
    deepseek_temperature: float = Field(default=0.2, ge=0, le=2)
    deepseek_thinking: Literal["enabled", "disabled"] = "disabled"

    # 数据目录（显式相对路径以 project_root 为基准；未设置的子目录跟随 data_dir）
    data_dir: Path = Path("data")
    videos_dir: Path | None = None
    models_dir: Path | None = None
    whisper_model_dir: Path | None = None
    transcripts_dir: Path | None = None
    frames_dir: Path | None = None
    slides_dir: Path | None = None
    slides_v2_dir: Path | None = None
    analyses_dir: Path | None = None
    exports_dir: Path | None = None

    @property
    def thinking_enabled(self) -> bool:
        return self.deepseek_thinking == "enabled"

    @field_validator("deepseek_base_url", "deepseek_model")
    @classmethod
    def _non_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value

    @field_validator(
        "data_dir",
        "videos_dir",
        "models_dir",
        "whisper_model_dir",
        "transcripts_dir",
        "frames_dir",
        "slides_dir",
        "slides_v2_dir",
        "analyses_dir",
        "exports_dir",
        mode="before",
    )
    @classmethod
    def _non_empty_path(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            raise ValueError("路径不能为空")
        return value

    @model_validator(mode="after")
    def _resolve_paths(self) -> "Settings":
        root = self.project_root.expanduser()
        if not root.is_dir():
            raise ConfigError([("PROJECT_ROOT", "必须是已存在目录")])
        root = root.resolve()
        object.__setattr__(self, "project_root", root)

        data = self.data_dir.expanduser()
        if not data.is_absolute():
            data = root / data
        data = data.resolve()
        object.__setattr__(self, "data_dir", data)

        subdir_names = {
            "videos_dir": "videos",
            "models_dir": "models",
            "transcripts_dir": "transcripts",
            "frames_dir": "frames",
            "slides_dir": "slides",
            "slides_v2_dir": "slides_v2",
            "analyses_dir": "analyses",
            "exports_dir": "exports",
        }
        for field_name, dirname in subdir_names.items():
            value = getattr(self, field_name)
            if value is None:
                value = data / dirname
            else:
                value = value.expanduser()
                if not value.is_absolute():
                    value = root / value
            object.__setattr__(self, field_name, value.resolve())

        # The complete local Whisper model is separate from the HF cache
        # directory.  Default to data/models/manual-small; an explicit
        # WHISPER_MODEL_DIR can override it.
        whisper_value = self.whisper_model_dir
        if whisper_value is None:
            whisper_value = self.models_dir / "manual-small"
        else:
            whisper_value = whisper_value.expanduser()
            if not whisper_value.is_absolute():
                whisper_value = root / whisper_value
        object.__setattr__(self, "whisper_model_dir", whisper_value.resolve())

        # 关键帧目录必须位于数据根内，避免 VideoAnalysisService 的
        # FrameExtractor(path_root=data_dir) 在运行期才失败。
        try:
            self.frames_dir.relative_to(self.data_dir)
        except ValueError:
            raise ConfigError(
                [("FRAMES_DIR", "必须位于 DATA_DIR 内部")]
            ) from None
        return self


def load_settings(
    *,
    environ: Mapping[str, str] | None = None,
    env_file: str | Path | None = None,
    project_root: str | Path | None = None,
) -> Settings:
    """加载配置。

    参数均为可选，且只影响本次调用：

    - ``environ``：环境变量映射；传入后不会再读取真实进程环境；
    - ``env_file``：``.env`` 路径；相对路径以 ``project_root`` 为基准，
      缺省为 ``project_root/.env``；
    - ``project_root``：显式指定根目录；缺省时按与队友一致的优先级解析。

    优先级：``environ`` > ``.env`` > 代码默认值。
    """
    source = os.environ if environ is None else environ

    # 即使显式给了 project_root，也先校验 MONKEY_KNOW_ROOT：
    # 显式设置但非法时必须报错，不能因为传了 project_root 就静默忽略。
    env_override = _root_override_from_env(source)

    if project_root is not None:
        root = _validate_explicit_root(project_root)
    elif env_override is not None:
        root = env_override
    else:
        root = _find_project_root()

    if env_file is None:
        env_path = root / DEFAULT_ENV_FILENAME
    else:
        env_path = Path(env_file).expanduser()
        if not env_path.is_absolute():
            env_path = root / env_path

    file_values = dotenv_values(env_path)

    values: dict[str, object] = {}
    for env_name, field_name in ENV_FIELD_MAP.items():
        if env_name in source:
            raw = source[env_name]
        elif env_name in file_values:
            raw = file_values[env_name]
        else:
            continue
        if raw is None:
            continue
        values[field_name] = raw
    values["project_root"] = root

    try:
        return Settings(**values)
    except ValidationError as exc:
        # 不使用 from exc：原始 ValidationError 的 input_value 可能包含密钥。
        raise ConfigError(_format_validation_errors(exc)) from None


def _format_validation_errors(exc: ValidationError) -> list[tuple[str, str]]:
    formatted: list[tuple[str, str]] = []
    for error in exc.errors():
        location = error.get("loc") or ()
        field_name = str(location[0]) if location else "SETTINGS"
        name = FIELD_ENV_MAP.get(field_name, field_name)
        message = str(error.get("msg", "invalid"))
        formatted.append((name, message))
    return formatted


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """生产入口：按当前进程环境加载一次并缓存。"""
    return load_settings()


def reset_settings_cache() -> None:
    """清除 ``get_settings()`` 缓存，供测试或配置重载使用。"""
    get_settings.cache_clear()
