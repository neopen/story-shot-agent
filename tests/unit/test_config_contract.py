"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: test_config_contract.py
@Description: 配置契约测试：YAML 键必须被 Settings 模型接收，环境变量走原生解析
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/12/14
"""

import json
import os
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml
from pydantic import BaseModel

from penshot.config.config import Settings, get_settings, use_settings
from penshot.config.config_loader import (
    DEFAULT_ENVIRONMENT,
    ENVIRONMENT_ENV_VAR,
    resolve_environment,
)
from penshot.config.config_models import AppConfig, LLMBaseConfig
from penshot.config.shot_config import ShotConfig
from penshot.providers import hf_runtime
from penshot.version import __version__

CONFIG_DIR = Path(__file__).resolve().parents[2] / "src" / "penshot" / "config"
YAML_FILES = [
    CONFIG_DIR / "settings.yaml",
    *sorted((CONFIG_DIR / "env").glob("*.yaml")),
]


def _flatten_items(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """把嵌套配置展开为「点分路径 -> 叶子值」；列表与标量都视为叶子节点"""
    items: dict[str, Any] = {}
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            items.update(_flatten_items(value, f"{path}."))
        else:
            items[path] = value
    return items


def _model_paths(model: type[BaseModel]) -> set[str]:
    """递归收集模型可接收的配置路径（含联合类型中的子模型）"""
    paths: set[str] = set()
    for name, field in model.model_fields.items():
        paths.add(name)
        for annotation in (field.annotation, *get_args(field.annotation)):
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                paths.update(f"{name}.{sub}" for sub in _model_paths(annotation))
    return paths


# ${VAR} 展开只对 api_key 生效，其他字段写成引用会保留字面量字符串
_EXPANDABLE_FIELD = "api_key"


@pytest.mark.parametrize("yaml_file", YAML_FILES, ids=lambda path: path.name)
def test_yaml_keys_are_declared_in_settings(yaml_file: Path):
    """YAML 中的键必须能被模型接收，否则会被静默丢弃"""
    data = yaml.safe_load(yaml_file.read_text(encoding="utf-8")) or {}
    allowed = _model_paths(Settings)
    unknown = [path for path in _flatten_items(data) if path not in allowed]
    assert unknown == [], f"{yaml_file.name} 存在未被模型接收的键: {unknown}"


@pytest.mark.parametrize("yaml_file", YAML_FILES, ids=lambda path: path.name)
def test_env_reference_only_used_on_api_key(yaml_file: Path):
    """除 api_key 外不得写 ${VAR} 引用，否则会以字面量进入运行时配置"""
    data = yaml.safe_load(yaml_file.read_text(encoding="utf-8")) or {}
    offenders = [
        path
        for path, value in _flatten_items(data).items()
        if isinstance(value, str)
        and "${" in value
        and path.rsplit(".", 1)[-1] != _EXPANDABLE_FIELD
    ]
    assert offenders == [], f"{yaml_file.name} 存在不会被展开的引用: {offenders}"


def test_environment_defaults_to_development(monkeypatch):
    """未设置环境变量时使用 development"""
    monkeypatch.delenv(ENVIRONMENT_ENV_VAR, raising=False)
    assert resolve_environment() == DEFAULT_ENVIRONMENT


def test_prefixed_environment_selects_env_yaml(monkeypatch):
    """PENSHOT_APP__ENVIRONMENT 决定叠加哪个环境覆盖文件"""
    monkeypatch.setenv(ENVIRONMENT_ENV_VAR, "production")
    settings = Settings()

    assert settings.app.environment == "production"
    assert settings.api.workers == 4  # production.yaml 覆盖值
    assert settings.paths.data.output == "/data/script-to-shot/output"


def test_env_var_list_is_parsed_as_json(monkeypatch):
    """列表字段通过环境变量配置时按 JSON 解析"""
    monkeypatch.setenv(
        "PENSHOT_API__CORS_ORIGINS",
        json.dumps(["http://a.example", "http://b.example"]),
    )
    assert Settings().api.cors_origins == ["http://a.example", "http://b.example"]


def test_env_var_numeric_string_kept_as_text(monkeypatch):
    """数字形态的字符串不得被启发式转换（模型名、纯数字密钥）"""
    monkeypatch.setenv("PENSHOT_LLM__DEFAULT__MODEL_NAME", "004")
    monkeypatch.setenv("PENSHOT_LLM__DEFAULT__API_KEY", "12345678")

    llm = Settings().llm.default

    assert llm.model_name == "004"
    assert llm.api_key.get_secret_value() == "12345678"


def test_seed_uses_factory_per_instance():
    """seed 默认值必须每个实例重新求值，避免全进程共用一个固定种子"""
    assert LLMBaseConfig.model_fields["seed"].default_factory is not None
    assert LLMBaseConfig().seed != LLMBaseConfig().seed


def test_app_version_has_single_source():
    """版本号只保留运行时包版本这一个事实源"""
    assert Settings().app.version == __version__


def test_config_module_exposes_no_import_time_instance():
    """配置模块不再提供导入期单例，调用方必须通过 get_settings() 取当前配置"""
    import penshot.config.config as config_module

    assert not hasattr(config_module, "settings")


def test_get_settings_returns_process_default_instance():
    """未显式注入时返回同一个进程默认实例"""
    assert get_settings() is get_settings()


def test_use_settings_injects_and_restores():
    """注入的配置在上下文内生效，退出后回落到默认实例"""
    default = get_settings()
    custom = Settings()

    with use_settings(custom):
        assert get_settings() is custom
    assert get_settings() is default


def test_shot_config_checkpoint_dir_follows_runtime_settings():
    """ShotConfig 默认目录在实例化时求值，而不是导入期固化"""
    custom = Settings()
    custom.paths.data.checkpoint = "custom/checkpoints"

    with use_settings(custom):
        checkpoint_dir = ShotConfig().checkpoint_dir

    assert checkpoint_dir is not None
    assert checkpoint_dir.endswith(os.path.join("custom", "checkpoints"))


_HF_ENV_KEYS = ("HF_ENDPOINT", "HF_TOKEN", "TRANSFORMERS_OFFLINE", "HF_HUB_OFFLINE")


def test_config_module_has_no_hf_import_side_effect():
    """配置模块不得在导入期改写 HuggingFace 环境变量"""
    source = (CONFIG_DIR / "config.py").read_text(encoding="utf-8")

    assert all(key not in source for key in _HF_ENV_KEYS)


def _clear_hf_environment(monkeypatch) -> None:
    """清空 HuggingFace 环境并复位生效标记，保证用例互不影响"""
    for key in _HF_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    hf_runtime._applied = None


def test_configure_hf_runtime_without_token_enters_offline(monkeypatch):
    """无 Token 时显式启用离线模式，且同一配置只写入一次"""
    _clear_hf_environment(monkeypatch)
    app_config = AppConfig(hf_endpoint="https://mirror.example", hf_token=None)

    assert hf_runtime.configure_hf_runtime(app_config) is True
    assert os.environ["HF_ENDPOINT"] == "https://mirror.example"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert "HF_TOKEN" not in os.environ

    assert hf_runtime.configure_hf_runtime(app_config) is False


def test_configure_hf_runtime_with_token_skips_offline(monkeypatch):
    """配置 Token 时不写离线开关"""
    _clear_hf_environment(monkeypatch)

    hf_runtime.configure_hf_runtime(AppConfig(hf_token="hf-secret"))

    assert os.environ["HF_TOKEN"] == "hf-secret"
    assert "TRANSFORMERS_OFFLINE" not in os.environ
    assert "HF_HUB_OFFLINE" not in os.environ
