"""插件注册与发现。"""

from .registry import (
    PluginRegistrationFailure,
    PluginRegistry,
    discover_plugins,
)

__all__ = [
    "PluginRegistrationFailure",
    "PluginRegistry",
    "discover_plugins",
]
