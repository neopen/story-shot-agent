"""社区版默认模型适配器实现。

``DefaultModelAdapter`` 是 ``ModelAdapterPort`` 的社区默认实现，直接委托
``providers.model_adapter`` 的工厂路由。它属于 providers 层（会依赖
agents 的 ``AIVideoInstructions`` 与适配器工厂），因此不在 ``engine.ports``；
引擎装配与 Pro 版插件通过端口/服务注入使用它，而不是直接 import。
"""

from __future__ import annotations

from typing import Any

from penshot.providers.model_adapter.model_adapter_factory import (
    ADAPTER_REGISTRY,
    get_adapter,
)


class DefaultModelAdapter:
    """社区版默认实现：直接委托 providers.model_adapter 工厂路由。"""

    def __init__(self) -> None:
        self._get_adapter = get_adapter
        self._available = tuple(ADAPTER_REGISTRY.keys())

    @staticmethod
    def create_community_adapter(model_name: str) -> Any:
        """返回指定模型的社区适配器实例。

        供需要在社区默认适配器之上叠加额外模型的调用方（如 Pro 版插件）
        获取社区原生适配器。
        """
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


__all__ = ["DefaultModelAdapter"]
