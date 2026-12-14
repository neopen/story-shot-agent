"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: config.py
@Description: 配置管理模块 - 严格遵循 env > yaml > default 优先级
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/01
"""

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from penshot.config.config_loader import ConfigLoader
from penshot.config.config_models import (
    APIConfig,
    AppConfig,
    EmbeddingBaseConfig,
    EmbeddingConfig,
    ImageBaseConfig,
    ImageConfig,
    LLMBaseConfig,
    LLMConfig,
    PathsConfig,
    PromptTemplatesConfig,
    RoutingConfig,
    StoryboardConfig,
)
from penshot.harness.security.env_refs import trusted_env_expansion
from penshot.utils.dotenv_loader import DotEnvLoader
from penshot.utils.path_utils import PathResolver


# ==================== 主配置类 ====================
class Settings(BaseSettings):
    """主配置 - 优先级: 环境变量 > YAML > 模型默认值"""

    def __init__(self, **values: Any):
        # .env 必须在读取环境变量之前加载，否则 env 源看不到 .env 中的值
        _ensure_dotenv_loaded()
        with trusted_env_expansion():
            super().__init__(**values)

    # 基础配置
    app: AppConfig = Field(default_factory=AppConfig)
    api: APIConfig = Field(default_factory=APIConfig)

    # AI 模型配置
    llm: LLMConfig = Field(default_factory=LLMConfig)
    embed: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    # 文生图配置（M0.4.2 角色资产锚点）
    image: ImageConfig = Field(default_factory=ImageConfig)
    # 提示词模板召回配置（0.4.4）
    prompt_templates: PromptTemplatesConfig = Field(
        default_factory=PromptTemplatesConfig
    )

    # 业务配置
    storyboard: StoryboardConfig = Field(default_factory=StoryboardConfig)
    # 模型路由配置（M0.4.3）
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)

    model_config = SettingsConfigDict(
        case_sensitive=False,  # 大小写不敏感
        env_file_encoding="utf-8",
        # env_file=str(ENV_FILE),  # 明确指定.env文件路径
        extra="ignore",
        env_prefix="PENSHOT_",  # 清除前缀
        env_ignore_empty=True,
        env_nested_delimiter="__",  # 使用双下划线表示嵌套
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """
        自定义配置源加载顺序: 初始化参数 > 环境变量 > YAML > 模型默认值

        1. 初始化参数（代码中传入的 kwargs，最高优先级）
        2. 环境变量（系统环境变量 + .env，使用 PENSHOT_ 前缀与 __ 嵌套分隔）
        3. YAML（settings.yaml 与按环境覆盖的 env/{environment}.yaml）

        环境的选择只看 ``PENSHOT_APP__ENVIRONMENT``，与 ``app.environment``
        字段同一来源，避免两套环境变量名各说各话。
        """
        return (
            init_settings,  # 1. 最高优先级
            env_settings,  # 2. 中优先级
            ConfigLoader(settings_cls),  # 3. 最低优先级
        )

    def get_app_config(self) -> AppConfig:
        """获取应用配置"""
        return self.app

    def get_llm_config(self, provider: str = "default") -> LLMBaseConfig:
        """获取LLM配置（安全返回，不暴露 SecretStr 原始值）"""
        return self.llm.fallback if provider == "fallback" else self.llm.default

    def get_embedding_config(self, provider: str = "default") -> EmbeddingBaseConfig:
        """获取嵌入模型配置"""
        return self.embed.fallback if provider == "fallback" else self.embed.default

    def get_image_config(self, provider: str = "default") -> ImageBaseConfig:
        """获取文生图配置（default/fallback）"""
        if provider == "fallback":
            return self.image.fallback or self.image.default
        return self.image.default

    def get_config_summary(self) -> dict[str, Any]:
        """获取当前配置摘要（用于日志/调试）"""
        return {
            "environment": self.app.environment,
            "language": self.app.language,
            "api": {
                "host": self.api.host,
                "port": self.api.port,
                "reload": self.api.reload,
            },
            "llm": {
                "default_model": self.llm.default.model_name,
                "fallback_model": self.llm.fallback.model_name
                if self.llm.fallback
                else None,
            },
            "embedding": {
                "default_model": self.embed.default.model_name,
                "fallback_model": self.embed.fallback.model_name
                if self.embed.fallback
                else None,
            },
            "storyboard": {
                "max_shots": self.storyboard.structure.max_shots,
                "default_style": self.storyboard.generation.default_style,
            },
        }

    def get_supported_styles(self) -> list:
        """
        获取支持的风格列表
        """
        return self.storyboard.generation.supported_styles

    def _resolve_path_group(self, model, prefix: str) -> dict[str, str]:
        """
        将嵌套路径模型展平为 {prefix}_{name} 键，并把相对路径转为项目根目录下的绝对路径。
        """
        app_root = PathResolver.get_project_root()

        resolved = {}
        for name, path in model.model_dump().items():
            key = f"{prefix}_{name}"
            if path and not os.path.isabs(path):
                resolved[key] = os.path.normpath(os.path.join(app_root, path))
            else:
                resolved[key] = path

        return resolved

    def get_data_paths(self) -> dict[str, str]:
        """
        获取数据路径配置

        将嵌套的 paths.data 展平为原有的 data_* 键，保持调用方兼容；
        相对路径统一转为项目根目录下的绝对路径。
        """
        return self._resolve_path_group(self.paths.data, "data")

    def get_log_paths(self) -> dict[str, str]:
        """
        获取日志路径配置

        将嵌套的 paths.logs 展平为 log_* 键（log_base/log_app/log_api/log_errors），
        相对路径统一转为项目根目录下的绝对路径。
        """
        return self._resolve_path_group(self.paths.logs, "log")

    def get_temp_paths(self) -> dict[str, str]:
        """
        获取临时路径配置

        将嵌套的 paths.temp 展平为 temp_* 键（temp_base/temp_uploads/temp_processed），
        相对路径统一转为项目根目录下的绝对路径。
        """
        return self._resolve_path_group(self.paths.temp, "temp")


# ==================== 运行时配置访问 ====================
# 导入本模块不构造配置、不加载 .env、不改写进程环境；
# 只有第一次 get_settings() 或组合根显式 use_settings() 才产生副作用。
_settings_var: ContextVar[Settings | None] = ContextVar(
    "penshot_settings", default=None
)
_default_settings: Settings | None = None
# 可重入锁：Settings 构造内部会再次进入 .env 加载，避免同一线程自锁
_lifecycle_lock = threading.RLock()
_dotenv_loaded = False


def _ensure_dotenv_loaded() -> None:
    """进程内只加载一次 .env，避免重复扫描文件系统"""
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    with _lifecycle_lock:
        if _dotenv_loaded:
            return
        DotEnvLoader().load()
        _dotenv_loaded = True


def _default_settings_instance() -> Settings:
    """构建进程默认配置实例（线程安全）"""
    global _default_settings
    if _default_settings is not None:
        return _default_settings
    with _lifecycle_lock:
        if _default_settings is None:
            _default_settings = Settings()
    return _default_settings


def get_settings() -> Settings:
    """获取当前运行时配置。

    优先返回 ``use_settings`` 注入的实例，未注入时回落到进程默认实例，
    因此调用方无需在导入期绑定配置，也不会持有过期快照。
    """
    injected = _settings_var.get()
    if injected is not None:
        return injected
    return _default_settings_instance()


@contextmanager
def use_settings(settings: Settings) -> Iterator[Settings]:
    """在上下文内显式注入配置。

    供测试与多环境组合根使用：注入期间所有 ``get_settings()`` 调用都返回
    该实例；退出上下文后自动恢复为进程默认实例。
    """
    token = _settings_var.set(settings)
    try:
        yield settings
    finally:
        _settings_var.reset(token)


# ==================== 调试辅助 ====================

if __name__ == "__main__":
    # 打印配置摘要（调试用）
    settings = get_settings()

    print("✅ 配置加载成功")
    print(f"🌍 环境: {settings.app.environment}")
    print(
        f"🌐 API: http://{settings.api.host}:{settings.api.port}{settings.api.docs_url}"
    )
    print(f"🤖 LLM: {settings.llm.default.model_name}")
    print(f"🤖 LLM fallback: {settings.llm.fallback.model_name}")
    print(f"🧠 Embedding: {settings.embed.default.model_name}")
    print(f"🧠 Embedding fallback: {settings.embed.fallback.device}")
    # print("\n📋 完整配置摘要:")
    # print(json.dumps(settings.get_config_summary(), indent=2, ensure_ascii=False))
