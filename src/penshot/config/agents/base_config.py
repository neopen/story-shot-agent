"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: base_config.py
@Description:
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/13 16:36
"""

from abc import abstractmethod
from pathlib import Path
from threading import RLock
from typing import Any, TypeVar, cast

import yaml

from penshot.core.domain.shot_language import ShotLanguage, get_language
from penshot.logger import debug, error, warning

TConfig = TypeVar("TConfig", bound="BaseConfig")

# 按 (配置类, 语言) 缓存的实例表：取代模块级单例，避免一次语言切换污染其他请求
_config_registry: dict[tuple[type, ShotLanguage], "BaseConfig"] = {}
_registry_lock = RLock()


class BaseConfig:
    """基础配置类"""

    def __init__(self, language: ShotLanguage | None = None):
        """初始化基础配置

        Args:
            language: 显式语言；未指定时取当前上下文语言
        """
        # 处理语言参数
        self._language = language or get_language()

        # 先让子类按语言初始化状态，再据此确定配置文件路径
        self._config_data = {}
        self._initialize_config(self._language)
        self._set_config_path()
        # 加载配置
        self.load_configuration()

    def _set_config_path(self):
        """设置配置文件路径"""
        # 根据语言选择配置文件路径
        if self._language == ShotLanguage.EN:
            self.config_path = Path(__file__).parent / "en" / self._config_file_name()
        else:
            self.config_path = Path(__file__).parent / "zh" / self._config_file_name()

    @abstractmethod
    def _config_file_name(self) -> str:
        """配置文件名（子类必须实现）"""

    @abstractmethod
    def _initialize_config(self, language: ShotLanguage = ShotLanguage.ZH):
        """初始化配置（子类必须实现）"""

    # @abstractmethod
    def _load_config(self):
        """加载配置（子类如果有初始化需求）"""

    def load_configuration(self):
        """
        加载配置文件
        """
        if not self.config_path.exists():
            warning(f"配置文件不存在: {self.config_path}，使用默认配置")
            return

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                self._config_data = yaml.safe_load(f) or {}
                # import copy
                # _current_config = copy.deepcopy(yaml.safe_load(f))

            self._load_config()

            debug(f"成功加载配置文件: {self.config_path}")
        except FileNotFoundError:
            error(f"配置文件不存在: {self.config_path}")
            self._config_data = {}
        except Exception as e:
            error(f"加载配置文件时发生错误: {e!s}")
            self._config_data = {}

    def set_language(self, language: ShotLanguage):
        """
        设置语言

        Args:
            language: 语言，使用Language枚举
        """
        if language != self._language:
            self._language = language

            # 更新配置文件路径
            self._set_config_path()

            # 重新加载配置
            self.load_configuration()

    def get_value(self, key_path: str, default: Any = None) -> Any:
        """
        通过点分路径（如 'a.b.c'）获取嵌套配置值。
        如果路径不存在，返回 default（默认为 None）。
        """
        keys = key_path.split(".")
        value = self._config_data

        try:
            for key in keys:
                if isinstance(value, dict) and key in value:
                    value = value[key]
                else:
                    return default
            return value
        except (TypeError, AttributeError):
            # 如果中间某层不是 dict（比如是字符串、列表等），无法继续索引
            return default


def get_shared_config(
    config_cls: type[TConfig], language: ShotLanguage | None = None
) -> TConfig:
    """按语言获取配置实例，同一语言只构建一次。

    用按语言缓存的工厂替代模块级单例：单例在语言切换时会被就地改写，
    并发请求会互相污染，工厂则让不同语言各自持有独立实例。
    """
    effective = language or get_language()
    key = (config_cls, effective)
    cached = _config_registry.get(key)
    if cached is not None:
        return cast(TConfig, cached)

    with _registry_lock:
        cached = _config_registry.get(key)
        if cached is None:
            cached = config_cls(language=effective)
            _config_registry[key] = cached
    return cast(TConfig, cached)


def reload_shared_configs(config_cls: type[BaseConfig]) -> None:
    """重新加载该配置类已缓存的所有语言实例。"""
    for (cached_cls, _), instance in list(_config_registry.items()):
        if cached_cls is config_cls:
            instance.load_configuration()
