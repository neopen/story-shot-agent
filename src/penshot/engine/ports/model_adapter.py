"""视频模型适配器端口：定义 ModelAdapterPort 协议。

社区版默认实现 ``DefaultModelAdapter`` 位于
``providers.model_adapter.default_adapter``；本模块只保留协议，
避免端口层反向依赖 providers 实现。Pro 版插件通过端口/服务注入
实现该协议，以扩展更多视频模型（Sora 2 / Kling 3 / Veo 3 等）。
"""

from __future__ import annotations

from typing import Any, Protocol


class ModelAdapterPort(Protocol):
    """通用 Prompt → 模型专属 PromptPackage 的适配器契约。

    社区版通过 ``providers.model_adapter.DefaultModelAdapter`` 直接路由到
    内置适配器；Pro 版插件可以注册额外适配器支持新视频模型。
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


__all__ = ["ModelAdapterPort"]
