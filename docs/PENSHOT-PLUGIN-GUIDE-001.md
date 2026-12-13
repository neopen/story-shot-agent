# PenShot 插件开发入门指南

Status: Active
Version: 1.0
Last updated: 2026-12-09

本指南面向第一次开发 PenShot 插件的作者。完整扩展面导航见
[PENSHOT-EXTENSION-INDEX-001.md](PENSHOT-EXTENSION-INDEX-001.md)，
可运行模板见 [examples/plugins/minimal_plugin/](../examples/plugins/minimal_plugin/)。

## 1. 先理解三个扩展点

| 扩展点 | 用途 | 典型场景 |
|---|---|---|
| 能力 Capability | 暴露可调用的业务函数 | 长剧本分析、质量评审、外部工具 |
| 端口 Port | 替换宿主装配的实现 | 知识库、记忆、缓存、模型适配器、Stage 工厂 |
| Stage | 装饰或替换规划流程阶段 | 解析、分镜、片段、提示词、质量审查 |

能力是“调用”，端口和 Stage 是“装配”。插件可以只提供能力，也可以同时
提供端口或 Stage。

## 2. 快速开始

### 2.1 复制模板

```bash
cp -r examples/plugins/minimal_plugin my_plugin
cd my_plugin
pip install -e ".[dev]"
pytest
```

模板已经包含清单、能力、端口、配置、宿主服务与一致性测试。

### 2.2 最小插件

```python
from penshot.plugins import (
    Capability,
    CapabilityRequest,
    Plugin,
    PluginCapabilityDeclaration,
    PluginCompatibility,
    PluginContext,
    PluginManifest,
    PluginMetadata,
)

PLUGIN_ID = "example.hello"


class HelloPlugin(Plugin):
    manifest = PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id=PLUGIN_ID,
            plugin_version="0.1.0",
            edition="third-party",
            capabilities=[
                PluginCapabilityDeclaration(
                    capability_id="example.hello.echo",
                    version="1.0",
                )
            ],
        ),
        entrypoint="my_plugin.plugin:HelloPlugin",
        compatibility=PluginCompatibility(
            api_version="1.0",
            penshot_version=">=1.0.0,<2.0.0",
            python_version=">=3.10",
        ),
        permissions=[],
        configuration={},
    )

    def capabilities(self) -> tuple[Capability, ...]:
        return (
            Capability(
                "example.hello.echo",
                "1.0",
                self._echo,
                display_name="回显",
                category="example",
            ),
        )

    def _echo(
        self, request: CapabilityRequest, context: PluginContext
    ) -> dict[str, object]:
        return {
            "message": request.payload.get("message"),
            "task_id": request.task_id,
        }
```

### 2.3 注册 Entry Point

`pyproject.toml` 中声明：

```toml
[project.entry-points."penshot.plugins"]
hello = "my_plugin.plugin:HelloPlugin"
```

Entry Point 只负责发现。宿主仍须显式注册、配置和授权：

```python
from penshot.plugins import PluginRegistry

registry = PluginRegistry().register(HelloPlugin())
```

批量注册可使用 `register_all()`，单个插件失败会被隔离。

## 3. 清单 Manifest

关键字段：

| 字段 | 要求 |
|---|---|
| `plugin.plugin_id` | 小写标识，发布后保持稳定 |
| `plugin.plugin_version` | 语义版本，如 `0.1.0` |
| `plugin.edition` | 第三方插件使用 `third-party` |
| `plugin.capabilities` | 声明全部能力 ID 与版本 |
| `entrypoint` | `模块:类名` |
| `compatibility.api_version` | 当前为 `1.0` |
| `compatibility.penshot_version` | PEP 440 范围 |
| `compatibility.python_version` | PEP 440 范围 |
| `permissions` | 能力、增强、端口所需权限的并集 |
| `configuration` | 可序列化的默认配置 |

规则：

- 运行时能力、增强和端口权限必须先在清单声明。
- 清单版本与运行时版本不一致会被拒绝注册。
- 不要通过 Entry Point 自动授权；授权始终由宿主显式完成。

## 4. 能力 Capability

同步与异步处理器都支持：

```python
async def _analyze(
    self, request: CapabilityRequest, context: PluginContext
) -> dict[str, object]:
    ...
```

调用方式：

```python
result = await registry.invoke(
    "example.hello.echo",
    {"message": "hi"},
    script_id="script_1",
)
```

注意：

- 能力 ID 与版本必须与清单一致。
- 能力权限必须先在清单声明，并由宿主授权。
- 入参与配置会在每次调用时深拷贝，插件不要依赖跨调用可变状态。
- 能力异常会向上抛出，不会被宿主静默吞掉。

## 5. 配置与宿主服务

### 5.1 配置

```python
def configure(self, config: Mapping[str, Any]) -> None:
    merged = dict(config)
    merged.update(self._config)  # 显式构造参数优先
    self._config = merged
```

优先级固定为：显式构造参数 > 宿主配置 > 清单默认配置。

### 5.2 宿主服务

```python
def configure_services(self, services: PluginServices) -> None:
    self._llm = services.llm
    self._memory = services.memory
    self._planner = services.get("window_planner")
```

`PluginServices` 字段：

- `llm`
- `knowledge`
- `memory`
- `model_adapter`
- `extras`：插件私有服务映射

服务实例不进入清单配置，也不会被深拷贝。注册表在 `ports()` 前调用
`configure_services()`，因此端口工厂可以直接使用宿主服务。

## 6. 端口 Port

端口用于替换宿主装配。示例：提供一个需要存储权限的 cache 端口。

```python
from penshot.engine.ports import InMemoryCache
from penshot.plugins import PortProvider


def ports(self) -> tuple[PortProvider, ...]:
    return (
        PortProvider(
            "cache",
            lambda: InMemoryCache(default_ttl=60),
            permissions=frozenset({"storage.read", "storage.write"}),
        ),
    )
```

清单必须声明：

```python
permissions=["storage.read", "storage.write"]
```

宿主必须授权：

```python
registry = PluginRegistry(
    granted_permissions={"storage.read", "storage.write"},
).register(MyPlugin())
```

规则：

- 端口名必须在冻结清单内，未登记名称会被拒绝。
- 端口权限必须先在清单声明。
- 解析端口前校验宿主授权，未授权抛出 `PluginPermissionError`。
- 端口工厂由宿主在装配期调用，不要在 `ports()` 内做重资源初始化。
- 知识类端口请使用 `script_namespace(script_id, kind)` 统一命名空间。

## 7. Stage 扩展

通过 `stage_factory` 端口装饰或替换流程阶段：

```python
from penshot.engine.ports import StageName
from penshot.plugins import PortProvider


class MyStageFactory:
    def create(self, stage: StageName, default: object) -> object:
        if stage is StageName.QUALITY_AUDITOR:
            return MyQualityAuditor(default)
        return default


def ports(self) -> tuple[PortProvider, ...]:
    return (PortProvider("stage_factory", lambda: MyStageFactory()),)
```

包装对象必须保留该 Stage 的全部必需方法，例如 `qa_process`。Native 与
LangGraph 共用 `CommunityEngine`，因此两条路径行为一致。

## 8. FilmPlan 增强

```python
from penshot.plugins import FilmPlanEnhancer


def enhancers(self) -> tuple[FilmPlanEnhancer, ...]:
    return (FilmPlanEnhancer("after", self._enhance),)


def _enhance(self, plan, context):
    plan.story_analysis.logline = "增强后的日志线"
    return plan
```

清单需要声明 `workflow.extend`，宿主需要授权。增强在深拷贝上执行，
插件不得修改：

- `plan_id`
- `script.script_id`
- `revision`
- `extensions["penshot.plugins"]`

返回的 FilmPlan 必须通过完整契约与生产语义校验。

## 9. 生命周期

插件可选实现：

```python
def startup(self) -> None:
    """激活成功后建立连接或加载资源。"""


def shutdown(self) -> None:
    """注销或宿主关闭时释放资源。"""
```

- `startup()` 失败会自动回滚能力与端口，并抛出 `PluginLifecycleError`。
- `unregister(plugin_id)` 移除能力/端口后调用 `shutdown()`。
- `close()` 按注册逆序关闭全部插件。
- `with PluginRegistry(...) as registry:` 可自动关闭。

## 10. 一致性测试

在自己的测试中调用：

```python
from penshot.plugins import validate_plugin


def test_plugin_conformance() -> None:
    validate_plugin(
        HelloPlugin(),
        expected_plugin_id="example.hello",
        granted_permissions={"storage.read", "storage.write"},
        resolve_ports=True,
    )
```

`validate_plugin()` 会检查清单、能力、增强、端口、权限与注册流程；
失败抛出 `PluginConformanceError`。需要聚合报告时使用
`conformance_errors()`。

## 11. 版本与弃用

- `compatibility.api_version` 表示插件支持的 SPI 版本。
- `penshot_version` 与 `python_version` 使用 PEP 440 范围。
- 端口实现版本通过 `PortProvider.version` 声明。
- 不使用未登记端口名；新增扩展点必须先进入冻结清单。
- 弃用项会登记在 `SPI_DEPRECATIONS`，宿主进程内告警一次。

## 12. 常见错误

| 现象 | 原因 | 处理 |
|---|---|---|
| `能力未在清单声明` | 运行时能力未写入 manifest | 同步 `plugin.capabilities` |
| `能力版本与清单不一致` | ID 或版本不一致 | 对齐声明与运行时版本 |
| `端口权限未在清单声明` | PortProvider 权限缺失 | 在 manifest 的 `permissions` 中声明 |
| `端口 X 缺少宿主授权` | 宿主未授权 | `granted_permissions` 补齐 |
| `未知端口` | 使用了未登记端口名 | 改用冻结端口或先扩展 SPI |
| `插件启动失败` | `startup()` 抛异常 | 检查资源初始化，注册已自动回滚 |
| Entry Point 未发现 | 包装未安装或组名错误 | 检查 `penshot.plugins` 配置 |
| 插件导入宿主内部模块 | 越过公共边界 | 只依赖 `penshot`、`core.*`、`engine.ports`、`plugins` |

## 13. 发布检查清单

- [ ] `plugin_id` 与版本稳定
- [ ] 清单能力、版本、权限与运行时一致
- [ ] 端口使用冻结名称并声明权限
- [ ] 配置与服务优先级正确
- [ ] `validate_plugin(..., resolve_ports=True)` 通过
- [ ] 导入边界测试通过
- [ ] 生命周期资源可释放
- [ ] Entry Point 安装后可被发现

## 14. 参考

- 扩展面单一索引：[PENSHOT-EXTENSION-INDEX-001.md](PENSHOT-EXTENSION-INDEX-001.md)
- 可运行模板：[examples/plugins/minimal_plugin/](../examples/plugins/minimal_plugin/)
- 架构基线：[PENSHOT-ARCH-COMMUNITY-001.md](PENSHOT-ARCH-COMMUNITY-001.md)
- 插件契约：`src/penshot/plugins/api/models.py`
- 插件注册表：`src/penshot/plugins/registry/registry.py`
- 一致性测试：`src/penshot/plugins/testing.py`
