"""视频模型适配器端口：定义 ModelAdapterPort 协议与社区版默认实现。

Community 默认直接委托 ``providers.model_adapter`` 的工厂路由，
Pro 版可扩展更多视频模型（Sora 2 / Kling 3 / Veo 3 等）。
"""

from __future__ import annotations

from typing import Any, Protocol


class ModelAdapterPort(Protocol):
    """通用 Prompt → 模型专属 PromptPackage 的适配器契约。

    社区版通过 ``DefaultModelAdapter`` 直接路由到内置适配器；
    Pro 版插件可以注册额外适配器支持新视频模型。
    """

    def adapt_prompt(
        self,
        prompt: Any,
        *,
        model_name: str,
        shot_type: str | None = None,
    ) -> Any:
        """将通用 Prompt 适配为指定模型的专属 PromptPackage。

        ``prompt`` 实际类型为 ``AIVideoPrompt``（在 agents 层定义），
        端口协议用 Any 保持边界解耦。返回值实际为 ``AdaptedPromptPackage``。
        """
        ...

    def supports(self, model_name: str) -> bool:
        """判断当前适配器是否支持给定模型。"""
        ...

    def available_models(self) -> tuple[str, ...]:
        """返回支持的全部模型名。"""
        ...


class DefaultModelAdapter:
    """社区版默认实现：直接委托 providers.model_adapter 工厂路由。"""

    def __init__(self) -> None:
        # 延迟导入避免循环依赖
        from penshot.providers.model_adapter.model_adapter_factory import (
            ADAPTER_REGISTRY,
            get_adapter,
        )

        self._get_adapter = get_adapter
        self._available = tuple(ADAPTER_REGISTRY.keys())

    @staticmethod
    def create_community_adapter(model_name: str) -> Any:
        """Pro 版可安全调用的公共入口：返回指定模型的适配器实例。

        本方法封装了对 ``providers.model_adapter`` 内部实现的调用，
        Pro 版只需从 ``penshot.engine.ports`` 导入即可使用，
        避免触发对 ``penshot.providers`` 的直接 import。
        """
        from penshot.providers.model_adapter.model_adapter_factory import get_adapter

        return get_adapter(model_name)

    def adapt_prompt(
        self,
        prompt: Any,
        *,
        model_name: str,
        shot_type: str | None = None,
    ) -> Any:
        del shot_type  # 社区版适配器内部自行探测
        adapter = self._get_adapter(model_name)
        return adapter.adapt(prompt)

    def supports(self, model_name: str) -> bool:
        return model_name in self._available

    def available_models(self) -> tuple[str, ...]:
        return self._available


__all__ = ["DefaultModelAdapter", "ModelAdapterPort"]
