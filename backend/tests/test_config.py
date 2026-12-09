"""config 模块离线测试。

全部使用 tmp_path 与显式 environ/env_file/project_root，不读取真实 ``.env``，
不需要真实 API Key，不访问网络。
"""

from __future__ import annotations

import json
import os
import shutil
import traceback
import uuid
from pathlib import Path

import pytest

from app.core.config import (
    ENV_FIELD_MAP,
    PROJECT_ROOT,
    ConfigError,
    Settings,
    get_settings,
    load_settings,
    reset_settings_cache,
    resolve_project_root,
)

# 沙箱禁止写系统临时目录，改用仓库内被 .gitignore 忽略的 .pytest_cache。
_TMP_BASE = Path(__file__).resolve().parents[1] / ".pytest_cache" / "config-tests"


@pytest.fixture
def tmp_path() -> Path:
    """覆盖 pytest 内置 tmp_path，避免写入被拒绝的系统临时目录。"""
    _TMP_BASE.mkdir(parents=True, exist_ok=True)
    path = _TMP_BASE / uuid.uuid4().hex
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clean_config_env(monkeypatch):
    """隔离真实进程环境，并清理 get_settings 缓存。"""
    for key in ENV_FIELD_MAP:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("MONKEY_KNOW_ROOT", raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


def _missing(tmp_path: Path) -> Path:
    return tmp_path / "missing.env"


def _load(tmp_path: Path, environ: dict[str, str] | None = None) -> Settings:
    return load_settings(
        environ={} if environ is None else environ,
        env_file=_missing(tmp_path),
        project_root=tmp_path,
    )


class TestDefaults:
    def test_defaults_without_env_or_file(self, tmp_path: Path) -> None:
        settings = _load(tmp_path)

        assert settings.project_root == tmp_path.resolve()
        assert settings.deepseek_api_key.get_secret_value() == ""
        assert settings.deepseek_base_url == "https://api.deepseek.com"
        assert settings.deepseek_model == "deepseek-flash"
        assert settings.deepseek_timeout_sec == 180.0
        assert settings.deepseek_max_retries == 2
        assert settings.deepseek_max_tokens == 16000
        assert settings.deepseek_temperature == 0.2
        assert settings.deepseek_thinking == "disabled"
        assert settings.thinking_enabled is False

    def test_default_paths_resolve_under_project_root(self, tmp_path: Path) -> None:
        settings = _load(tmp_path)

        assert settings.data_dir == (tmp_path / "data").resolve()
        assert settings.videos_dir == (tmp_path / "data" / "videos").resolve()
        assert settings.models_dir == (tmp_path / "data" / "models").resolve()
        assert settings.transcripts_dir == (
            tmp_path / "data" / "transcripts"
        ).resolve()
        assert settings.frames_dir == (tmp_path / "data" / "frames").resolve()
        assert settings.analyses_dir == (tmp_path / "data" / "analyses").resolve()
        assert settings.exports_dir == (tmp_path / "data" / "exports").resolve()

    def test_transcripts_dir_matches_video_pipeline_default(
        self, tmp_path: Path
    ) -> None:
        settings = _load(tmp_path)
        assert settings.transcripts_dir == (
            settings.project_root / "data" / "transcripts"
        )

    def test_loading_does_not_create_directories(self, tmp_path: Path) -> None:
        _load(tmp_path)
        assert not (tmp_path / "data").exists()


class TestEnvOverrides:
    def test_env_overrides_defaults(self, tmp_path: Path) -> None:
        settings = _load(
            tmp_path,
            {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": "https://example.test/v1",
                "DEEPSEEK_MODEL": "deepseek-v4-pro",
                "DEEPSEEK_TIMEOUT_SEC": "45.5",
                "DEEPSEEK_MAX_RETRIES": "4",
                "DEEPSEEK_MAX_TOKENS": "9000",
                "DEEPSEEK_TEMPERATURE": "1.1",
                "DEEPSEEK_THINKING": "enabled",
                "DATA_DIR": "storage",
                "ANALYSES_DIR": "storage/analyses",
                "TRANSCRIPTS_DIR": "storage/transcripts",
            },
        )

        assert settings.deepseek_api_key.get_secret_value() == "sk-test"
        assert settings.deepseek_base_url == "https://example.test/v1"
        assert settings.deepseek_model == "deepseek-v4-pro"
        assert settings.deepseek_timeout_sec == 45.5
        assert settings.deepseek_max_retries == 4
        assert settings.deepseek_max_tokens == 9000
        assert settings.deepseek_temperature == 1.1
        assert settings.deepseek_thinking == "enabled"
        assert settings.thinking_enabled is True
        assert settings.data_dir == (tmp_path / "storage").resolve()
        assert settings.videos_dir == (tmp_path / "storage" / "videos").resolve()
        assert settings.models_dir == (tmp_path / "storage" / "models").resolve()
        assert settings.transcripts_dir == (
            tmp_path / "storage" / "transcripts"
        ).resolve()
        assert settings.frames_dir == (tmp_path / "storage" / "frames").resolve()
        assert settings.analyses_dir == (
            tmp_path / "storage" / "analyses"
        ).resolve()
        assert settings.exports_dir == (tmp_path / "storage" / "exports").resolve()

    def test_env_takes_precedence_over_dotenv(self, tmp_path: Path) -> None:
        env_file = tmp_path / "custom.env"
        env_file.write_text("DEEPSEEK_MODEL=file-model\n", encoding="utf-8")

        settings = load_settings(
            environ={"DEEPSEEK_MODEL": "env-model"},
            env_file=env_file,
            project_root=tmp_path,
        )
        assert settings.deepseek_model == "env-model"

    def test_dotenv_values_are_loaded(self, tmp_path: Path) -> None:
        env_file = tmp_path / "custom.env"
        env_file.write_text(
            "\n".join(
                [
                    "DEEPSEEK_API_KEY=",
                    "DEEPSEEK_BASE_URL=https://file.test",
                    "DEEPSEEK_MODEL=file-model",
                    "DEEPSEEK_TIMEOUT_SEC=33",
                    "DEEPSEEK_MAX_RETRIES=1",
                    "DEEPSEEK_MAX_TOKENS=7000",
                    "DEEPSEEK_TEMPERATURE=0.5",
                    "DEEPSEEK_THINKING=enabled",
                    "DATA_DIR=file-data",
                    "ANALYSES_DIR=file-data/analyses",
                    "TRANSCRIPTS_DIR=file-data/transcripts",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        settings = load_settings(
            environ={}, env_file=env_file, project_root=tmp_path
        )
        assert settings.deepseek_api_key.get_secret_value() == ""
        assert settings.deepseek_model == "file-model"
        assert settings.deepseek_timeout_sec == 33.0
        assert settings.data_dir == (tmp_path / "file-data").resolve()

    def test_dotenv_is_read_from_project_root_not_cwd(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        root = tmp_path / "root"
        root.mkdir()
        (root / ".env").write_text("DEEPSEEK_MODEL=root-model\n", encoding="utf-8")

        # 切到仓库内另一个目录，证明 .env 不依赖当前工作目录。
        monkeypatch.chdir(Path(__file__).resolve().parent)

        settings = load_settings(environ={}, project_root=root)
        assert settings.project_root == root.resolve()
        assert settings.deepseek_model == "root-model"

    def test_relative_env_file_is_resolved_against_root(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "root"
        root.mkdir()
        (root / "config.env").write_text(
            "DEEPSEEK_MODEL=relative-model\n", encoding="utf-8"
        )

        settings = load_settings(
            environ={}, env_file="config.env", project_root=root
        )
        assert settings.deepseek_model == "relative-model"

    def test_missing_env_file_is_allowed(self, tmp_path: Path) -> None:
        settings = _load(tmp_path)
        assert settings.deepseek_model == "deepseek-flash"


class TestNumbers:
    def test_numeric_values_are_converted(self, tmp_path: Path) -> None:
        settings = _load(
            tmp_path,
            {
                "DEEPSEEK_TIMEOUT_SEC": "45.5",
                "DEEPSEEK_MAX_RETRIES": "4",
                "DEEPSEEK_MAX_TOKENS": "9000",
                "DEEPSEEK_TEMPERATURE": "1.1",
            },
        )

        assert isinstance(settings.deepseek_timeout_sec, float)
        assert isinstance(settings.deepseek_max_retries, int)
        assert isinstance(settings.deepseek_max_tokens, int)
        assert isinstance(settings.deepseek_temperature, float)
        assert settings.deepseek_timeout_sec == 45.5

    @pytest.mark.parametrize("value", ["0.1", "600"])
    def test_timeout_boundaries_are_accepted(
        self, tmp_path: Path, value: str
    ) -> None:
        settings = _load(tmp_path, {"DEEPSEEK_TIMEOUT_SEC": value})
        assert settings.deepseek_timeout_sec == float(value)

    @pytest.mark.parametrize("value", ["0", "-1", "601", "abc", ""])
    def test_invalid_timeout_is_rejected(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(tmp_path, {"DEEPSEEK_TIMEOUT_SEC": value})
        assert "DEEPSEEK_TIMEOUT_SEC" in str(excinfo.value)

    @pytest.mark.parametrize("value", ["-1", "11", "abc", ""])
    def test_invalid_retries_is_rejected(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(tmp_path, {"DEEPSEEK_MAX_RETRIES": value})
        assert "DEEPSEEK_MAX_RETRIES" in str(excinfo.value)

    @pytest.mark.parametrize("value", ["0", "384001", "abc", ""])
    def test_invalid_max_tokens_is_rejected(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(tmp_path, {"DEEPSEEK_MAX_TOKENS": value})
        assert "DEEPSEEK_MAX_TOKENS" in str(excinfo.value)

    @pytest.mark.parametrize("value", ["-0.1", "2.1", "abc", ""])
    def test_invalid_temperature_is_rejected(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(tmp_path, {"DEEPSEEK_TEMPERATURE": value})
        assert "DEEPSEEK_TEMPERATURE" in str(excinfo.value)

    @pytest.mark.parametrize("value", ["0", "2"])
    def test_temperature_boundaries_are_accepted(
        self, tmp_path: Path, value: str
    ) -> None:
        settings = _load(tmp_path, {"DEEPSEEK_TEMPERATURE": value})
        assert settings.deepseek_temperature == float(value)


class TestThinking:
    @pytest.mark.parametrize("value", ["enabled", "disabled"])
    def test_thinking_accepts_only_two_values(
        self, tmp_path: Path, value: str
    ) -> None:
        settings = _load(tmp_path, {"DEEPSEEK_THINKING": value})
        assert settings.deepseek_thinking == value
        assert settings.thinking_enabled is (value == "enabled")

    @pytest.mark.parametrize("value", ["on", "true", "", "ENABLED", "off"])
    def test_invalid_thinking_is_rejected(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(tmp_path, {"DEEPSEEK_THINKING": value})
        assert "DEEPSEEK_THINKING" in str(excinfo.value)


class TestSecret:
    def test_empty_api_key_is_allowed(self, tmp_path: Path) -> None:
        settings = _load(tmp_path, {"DEEPSEEK_API_KEY": ""})
        assert settings.deepseek_api_key.get_secret_value() == ""

    def test_api_key_is_masked_in_repr_and_json(self, tmp_path: Path) -> None:
        settings = _load(tmp_path, {"DEEPSEEK_API_KEY": "sk-test-secret"})

        assert settings.deepseek_api_key.get_secret_value() == "sk-test-secret"
        assert "sk-test-secret" not in repr(settings)
        assert "sk-test-secret" not in str(settings)

        dumped = json.dumps(settings.model_dump(mode="json"), ensure_ascii=False)
        assert "sk-test-secret" not in dumped
        assert "**********" in dumped

    def test_error_message_hides_api_key(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(
                tmp_path,
                {
                    "DEEPSEEK_API_KEY": "sk-test-secret",
                    "DEEPSEEK_TIMEOUT_SEC": "abc",
                },
            )

        message = str(excinfo.value)
        assert "DEEPSEEK_TIMEOUT_SEC" in message
        assert "sk-test-secret" not in message

    def test_validation_error_traceback_hides_api_key(
        self, tmp_path: Path
    ) -> None:
        secret = "sk-test-traceback-secret"
        with pytest.raises(ConfigError) as excinfo:
            _load(
                tmp_path,
                {"DEEPSEEK_API_KEY": secret, "DEEPSEEK_TIMEOUT_SEC": "abc"},
            )

        error = excinfo.value
        formatted = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )

        assert secret not in str(error)
        assert secret not in formatted
        assert error.__cause__ is None
        assert error.__suppress_context__ is True
        assert "ValidationError" not in formatted
        assert "input_value" not in formatted


class TestPaths:
    def test_relative_paths_are_resolved_under_root(self, tmp_path: Path) -> None:
        settings = _load(
            tmp_path,
            {
                "DATA_DIR": "mydata",
                "ANALYSES_DIR": "out/analyses",
                "TRANSCRIPTS_DIR": "tx",
                "FRAMES_DIR": "mydata/custom/frames",
                "MODELS_DIR": "custom/models",
                "EXPORTS_DIR": "custom/exports",
                "VIDEOS_DIR": "custom/videos",
            },
        )
        assert settings.data_dir == (tmp_path / "mydata").resolve()
        assert settings.analyses_dir == (tmp_path / "out" / "analyses").resolve()
        assert settings.transcripts_dir == (tmp_path / "tx").resolve()
        assert settings.frames_dir == (tmp_path / "mydata" / "custom" / "frames").resolve()
        assert settings.models_dir == (tmp_path / "custom" / "models").resolve()
        assert settings.exports_dir == (tmp_path / "custom" / "exports").resolve()
        assert settings.videos_dir == (tmp_path / "custom" / "videos").resolve()

    def test_absolute_paths_are_preserved(self, tmp_path: Path) -> None:
        absolute = tmp_path / "absolute-data"
        settings = _load(tmp_path, {"DATA_DIR": str(absolute)})
        assert settings.data_dir == absolute.resolve()

    def test_custom_data_dir_derives_all_subdirs(self, tmp_path: Path) -> None:
        settings = _load(tmp_path, {"DATA_DIR": "custom-data"})

        base = (tmp_path / "custom-data").resolve()
        assert settings.data_dir == base
        assert settings.videos_dir == base / "videos"
        assert settings.models_dir == base / "models"
        assert settings.transcripts_dir == base / "transcripts"
        assert settings.frames_dir == base / "frames"
        assert settings.analyses_dir == base / "analyses"
        assert settings.exports_dir == base / "exports"

    @pytest.mark.parametrize(
        ("env_name", "field_name", "dirname"),
        [
            ("VIDEOS_DIR", "videos_dir", "videos"),
            ("MODELS_DIR", "models_dir", "models"),
            ("TRANSCRIPTS_DIR", "transcripts_dir", "transcripts"),
            ("ANALYSES_DIR", "analyses_dir", "analyses"),
            ("EXPORTS_DIR", "exports_dir", "exports"),
        ],
    )
    def test_explicit_subdir_overrides_data_dir(
        self, tmp_path: Path, env_name: str, field_name: str, dirname: str
    ) -> None:
        custom = tmp_path / "custom" / dirname
        settings = _load(
            tmp_path,
            {"DATA_DIR": "base", env_name: str(custom)},
        )

        assert getattr(settings, field_name) == custom.resolve()
        # 其他未显式配置的目录仍跟随 data_dir。
        other = "videos_dir" if field_name != "videos_dir" else "transcripts_dir"
        assert getattr(settings, other) == (tmp_path / "base" / other.split("_")[0]).resolve()

    def test_explicit_frames_inside_data_dir_is_allowed(
        self, tmp_path: Path
    ) -> None:
        data = tmp_path / "base"
        frames = data / "custom" / "frames"
        settings = _load(
            tmp_path,
            {"DATA_DIR": str(data), "FRAMES_DIR": str(frames)},
        )

        assert settings.data_dir == data.resolve()
        assert settings.frames_dir == frames.resolve()

    def test_explicit_frames_outside_data_dir_is_rejected(
        self, tmp_path: Path
    ) -> None:
        data = tmp_path / "base"
        outside = tmp_path / "outside"

        with pytest.raises(ConfigError) as excinfo:
            _load(
                tmp_path,
                {"DATA_DIR": str(data), "FRAMES_DIR": str(outside)},
            )

        message = str(excinfo.value)
        assert "FRAMES_DIR" in message
        assert "DATA_DIR" in message

    def test_frames_parent_traversal_is_rejected(self, tmp_path: Path) -> None:
        data = tmp_path / "base"
        escaped = data / ".." / "outside"

        with pytest.raises(ConfigError) as excinfo:
            _load(
                tmp_path,
                {"DATA_DIR": str(data), "FRAMES_DIR": str(escaped)},
            )

        assert "FRAMES_DIR" in str(excinfo.value)
        assert "DATA_DIR" in str(excinfo.value)

    def test_frames_symlink_escape_is_rejected(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        outside = tmp_path / "outside"
        data.mkdir()
        outside.mkdir()
        link = data / "frames"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"当前环境不支持创建符号链接: {exc}")

        with pytest.raises(ConfigError) as excinfo:
            _load(
                tmp_path,
                {"DATA_DIR": str(data), "FRAMES_DIR": str(link)},
            )

        assert "FRAMES_DIR" in str(excinfo.value)
        assert "DATA_DIR" in str(excinfo.value)

    def test_dotenv_loads_new_directory_fields(self, tmp_path: Path) -> None:
        env_file = tmp_path / "custom.env"
        env_file.write_text(
            "\n".join(
                [
                    "DATA_DIR=file-data",
                    "EXPORTS_DIR=file-exports",
                    "FRAMES_DIR=file-data/frames",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        settings = load_settings(
            environ={}, env_file=env_file, project_root=tmp_path
        )

        assert settings.data_dir == (tmp_path / "file-data").resolve()
        assert settings.exports_dir == (tmp_path / "file-exports").resolve()
        assert settings.frames_dir == (
            tmp_path / "file-data" / "frames"
        ).resolve()
        assert settings.analyses_dir == (tmp_path / "file-data" / "analyses").resolve()
        assert settings.models_dir == (tmp_path / "file-data" / "models").resolve()

    @pytest.mark.parametrize(
        "name",
        [
            "DATA_DIR",
            "VIDEOS_DIR",
            "MODELS_DIR",
            "TRANSCRIPTS_DIR",
            "FRAMES_DIR",
            "ANALYSES_DIR",
            "EXPORTS_DIR",
        ],
    )
    def test_empty_path_is_rejected(
        self, tmp_path: Path, name: str
    ) -> None:
        with pytest.raises(ConfigError) as excinfo:
            _load(tmp_path, {name: ""})
        assert name in str(excinfo.value)


class TestProjectRoot:
    def test_env_root_has_priority(self, tmp_path: Path) -> None:
        root = tmp_path / "relocated"
        root.mkdir()

        resolved = resolve_project_root(
            environ={"MONKEY_KNOW_ROOT": str(root)}
        )
        assert resolved == root.resolve()

    def test_marker_search_finds_repository_root(self) -> None:
        root = resolve_project_root(environ={})
        assert (root / "requirements.txt").is_file() or (root / "data").is_dir()

    def test_missing_env_root_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="MONKEY_KNOW_ROOT"):
            resolve_project_root(
                environ={"MONKEY_KNOW_ROOT": str(tmp_path / "missing")}
            )

    def test_file_env_root_raises(self, tmp_path: Path) -> None:
        file_path = tmp_path / "not-a-dir"
        file_path.write_text("x", encoding="utf-8")

        with pytest.raises(ConfigError, match="不是目录"):
            resolve_project_root(
                environ={"MONKEY_KNOW_ROOT": str(file_path)}
            )

    def test_empty_env_root_raises(self) -> None:
        with pytest.raises(ConfigError, match="不能为空"):
            resolve_project_root(environ={"MONKEY_KNOW_ROOT": "   "})

    def test_load_settings_uses_same_environ_for_root_and_env_file(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "relocated"
        root.mkdir()
        (root / ".env").write_text(
            "DEEPSEEK_MODEL=relocated-model\n", encoding="utf-8"
        )

        settings = load_settings(environ={"MONKEY_KNOW_ROOT": str(root)})
        assert settings.project_root == root.resolve()
        assert settings.deepseek_model == "relocated-model"
        assert settings.data_dir == (root / "data").resolve()

    def test_load_settings_ignores_process_env_when_environ_given(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        process_root = tmp_path / "process-root"
        process_root.mkdir()
        arg_root = tmp_path / "arg-root"
        arg_root.mkdir()

        monkeypatch.setenv("MONKEY_KNOW_ROOT", str(process_root))
        monkeypatch.setenv("DEEPSEEK_MODEL", "from-process")

        settings = load_settings(
            environ={"MONKEY_KNOW_ROOT": str(arg_root)},
            env_file=_missing(tmp_path),
        )

        assert settings.project_root == arg_root.resolve()
        assert settings.deepseek_model == "deepseek-flash"

    def test_explicit_project_root_wins_over_env_root(
        self, tmp_path: Path
    ) -> None:
        env_root = tmp_path / "env-root"
        env_root.mkdir()
        arg_root = tmp_path / "arg-root"
        arg_root.mkdir()

        settings = load_settings(
            environ={"MONKEY_KNOW_ROOT": str(env_root)},
            env_file=_missing(tmp_path),
            project_root=arg_root,
        )
        assert settings.project_root == arg_root.resolve()

    def test_invalid_env_root_raises_even_with_explicit_root(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(ConfigError, match="MONKEY_KNOW_ROOT"):
            load_settings(
                environ={"MONKEY_KNOW_ROOT": str(tmp_path / "missing")},
                env_file=_missing(tmp_path),
                project_root=tmp_path,
            )

    def test_missing_env_root_error_hides_actual_path(
        self, tmp_path: Path
    ) -> None:
        secret_path = tmp_path / "do-not-leak-env-root"
        with pytest.raises(ConfigError) as excinfo:
            resolve_project_root(
                environ={"MONKEY_KNOW_ROOT": str(secret_path)}
            )

        message = str(excinfo.value)
        assert "MONKEY_KNOW_ROOT" in message
        assert str(secret_path) not in message
        assert secret_path.name not in message

    def test_file_env_root_error_hides_actual_path(
        self, tmp_path: Path
    ) -> None:
        secret_path = tmp_path / "do-not-leak-env-file"
        secret_path.write_text("x", encoding="utf-8")

        with pytest.raises(ConfigError) as excinfo:
            resolve_project_root(
                environ={"MONKEY_KNOW_ROOT": str(secret_path)}
            )

        message = str(excinfo.value)
        assert "MONKEY_KNOW_ROOT" in message
        assert str(secret_path) not in message
        assert secret_path.name not in message

    def test_explicit_root_error_hides_actual_path(
        self, tmp_path: Path
    ) -> None:
        secret_path = tmp_path / "do-not-leak-project-root"
        with pytest.raises(ConfigError) as excinfo:
            load_settings(
                environ={},
                env_file=_missing(tmp_path),
                project_root=secret_path,
            )

        message = str(excinfo.value)
        assert "PROJECT_ROOT" in message
        assert str(secret_path) not in message
        assert secret_path.name not in message

    def test_settings_project_root_error_hides_actual_path(
        self, tmp_path: Path
    ) -> None:
        secret_path = tmp_path / "do-not-leak-settings-root"
        with pytest.raises(ConfigError) as excinfo:
            Settings(project_root=secret_path)

        message = str(excinfo.value)
        assert "PROJECT_ROOT" in message
        assert str(secret_path) not in message
        assert secret_path.name not in message

    def test_invalid_explicit_root_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="PROJECT_ROOT"):
            load_settings(
                environ={},
                env_file=_missing(tmp_path),
                project_root=tmp_path / "missing",
            )

    def test_project_root_constant_is_a_directory(self) -> None:
        assert PROJECT_ROOT.is_dir()
        assert PROJECT_ROOT == PROJECT_ROOT.resolve()


class TestGetSettings:
    def test_get_settings_is_dynamic_and_cached(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        root = tmp_path / "dynamic-root"
        root.mkdir()
        (root / ".env").write_text(
            "DEEPSEEK_MODEL=dynamic-file\n", encoding="utf-8"
        )

        monkeypatch.setenv("MONKEY_KNOW_ROOT", str(root))
        reset_settings_cache()

        first = get_settings()
        assert first.project_root == root.resolve()
        assert first.deepseek_model == "dynamic-file"
        assert get_settings() is first

        monkeypatch.setenv("DEEPSEEK_MODEL", "from-process")
        assert get_settings() is first

        reset_settings_cache()
        second = get_settings()
        assert second is not first
        assert second.deepseek_model == "from-process"

    def test_get_settings_uses_marker_root_without_env(self) -> None:
        settings = get_settings()
        assert (settings.project_root / "requirements.txt").is_file() or (
            settings.project_root / "data"
        ).is_dir()


class TestSideEffects:
    def test_dotenv_does_not_mutate_os_environ(self, tmp_path: Path) -> None:
        env_file = tmp_path / "custom.env"
        env_file.write_text("DEEPSEEK_MODEL=file-model\n", encoding="utf-8")

        before = dict(os.environ)
        settings = load_settings(
            environ={}, env_file=env_file, project_root=tmp_path
        )
        assert settings.deepseek_model == "file-model"
        assert dict(os.environ) == before

    def test_settings_can_be_constructed_directly(self, tmp_path: Path) -> None:
        settings = Settings(project_root=tmp_path)
        assert settings.project_root == tmp_path.resolve()
        assert settings.data_dir == (tmp_path / "data").resolve()
        assert settings.deepseek_api_key.get_secret_value() == ""
