# PenShot 最小插件模板

演示通过公共 `penshot.plugins` SPI 提供能力、端口、配置与宿主服务注入。

## 目录

```text
minimal_plugin/
├── pyproject.toml
├── src/example_plugin/
│   ├── __init__.py
│   └── plugin.py
└── tests/test_plugin.py
```

## 本地验证

```bash
pip install -e ".[dev]"
pytest
```

测试通过 `penshot.plugins.testing.validate_plugin()` 校验清单、能力、
端口、权限与注册流程。

## 接入

```python
from example_plugin.plugin import ExamplePlugin
from penshot.plugins import PluginRegistry, PluginServices

registry = PluginRegistry(
    granted_permissions={"storage.read", "storage.write"},
    services=PluginServices(llm=host_llm),
).register(ExamplePlugin())
report = await registry.invoke("example.echo", {"message": "hi"})
```

## 扩展点

- 修改 `manifest` 中的 `plugin_id`、能力、权限与兼容范围。
- 在 `capabilities()` 中增加能力，并在清单中同步声明。
- 在 `ports()` 中注册端口；端口权限必须先在清单声明，再由宿主授权。
- `configure_services()` 用于接收 LLM、知识/记忆等运行时实例。
