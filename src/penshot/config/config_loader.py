"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: config_loader.py
@Description: YAML 配置源 - settings.yaml 与按环境覆盖的 env/{environment}.yaml 深度合并
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/31 12:35
"""

import copy
import os
from typing import Any

import yaml
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from penshot.logger import debug, error, warning
from penshot.utils.file_utils import get_env_path, get_settings_path

# 环境选择与 Settings 使用同一命名：PENSHOT_APP__ENVIRONMENT
# 未设置时回退到 development，只影响 env/{environment}.yaml 的覆盖文件选择
ENVIRONMENT_ENV_VAR = "PENSHOT_APP__ENVIRONMENT"
DEFAULT_ENVIRONMENT = "development"


def resolve_environment() -> str:
    """解析当前环境名，用于选择 env/{environment}.yaml。"""
    raw = os.environ.get(ENVIRONMENT_ENV_VAR, "")
    return raw.strip().lower() or DEFAULT_ENVIRONMENT


class ConfigLoader(PydanticBaseSettingsSource):
    """YAML 配置源

    只负责 YAML：``settings.yaml`` 作为基础配置，``env/{environment}.yaml``
    做环境覆盖。环境变量与初始化参数交给 pydantic-settings 内建源处理，
    最终优先级为：初始化参数 > 环境变量 > YAML > 模型默认值。

    这样列表、JSON、带前导零的字符串等类型都由 pydantic 原生解析，
    不在这里做任何启发式类型推断。
    """

    def __init__(self, settings_cls: type[BaseSettings]):
        super().__init__(settings_cls)
        self.environment = resolve_environment()
        self.yaml_config = self._load_yaml_config()

    def get_field_value(
        self, field: FieldInfo, field_name: str
    ) -> tuple[Any, str, bool]:
        """字段取值统一由 :meth:`__call__` 提供，此处不返回任何值。"""
        return None, "", False

    def __call__(self) -> dict[str, Any]:
        """返回合并后的 YAML 配置；深拷贝避免下游修改污染缓存。"""
        return copy.deepcopy(self.yaml_config)

    def _load_yaml_config(self) -> dict[str, Any]:
        """加载基础配置与环境覆盖配置"""
        config = self._load_yaml_file(get_settings_path(), required=True)
        env_file = get_env_path(f"{self.environment}.yaml")
        env_config = self._load_yaml_file(env_file, required=False)
        if env_config:
            config = self._deep_merge(config, env_config)
        return config

    def _load_yaml_file(self, path, required: bool) -> dict[str, Any]:
        """读取单个 YAML 文件；文件缺失或解析失败时返回空字典"""
        if not path.exists():
            if required:
                warning(f"配置文件不存在: {path}")
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            debug(
                f"加载配置文件: {path.name}，{len(self._flatten_dict(data))} 个配置项"
            )
            return data
        except Exception as e:
            error(f"加载配置文件失败: {path}，{e}")
            return {}

    def _deep_merge(
        self, base: dict[str, Any], override: dict[str, Any]
    ) -> dict[str, Any]:
        """深度合并配置：override 覆盖 base 的同名叶子节点"""
        result = dict(base)
        for key, value in override.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    def _flatten_dict(self, d: dict[str, Any]) -> dict[str, Any]:
        """展平字典用于统计配置项数量"""
        items = {}
        for k, v in d.items():
            if isinstance(v, dict):
                items.update(
                    {
                        f"{k}.{subk}": subv
                        for subk, subv in self._flatten_dict(v).items()
                    }
                )
            else:
                items[k] = v
        return items
