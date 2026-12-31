# PenShot 扩展面单一索引

Status: Active
Version: 1.0
Last updated: 2026-12-09

本索引是插件作者的唯一入口：端口、Stage、能力、权限、宿主服务、
生命周期与一致性测试全部从这里导航。冻结清单以源码为准；本文件只做
索引与规则汇总，不复制实现。

第一次开发插件请先阅读
[PENSHOT-PLUGIN-GUIDE-001.md](PENSHOT-PLUGIN-GUIDE-001.md)。

## 1. 扩展面总览

| 扩展面 | 插件入口 | 宿主校验 | 源码 |
|---|---|---|---|
| 端口 | `Plugin.ports()` → `PortProvider` | 清单声明、版本、权限、重复检查 | `src/penshot/plugins/api/models.py` |
| Stage | `stage_factory` 端口 | `STAGE_SPECS` 必需方法 | `src/penshot/engine/ports/stage.py` |
| 能力 | `Plugin.capabilities()` → `Capability` | 清单声明、版本、权限 | `src/penshot/plugins/api/models.py` |
| FilmPlan 增强 | `Plugin.enhancers()` → `FilmPlanEnhancer` | 阶段、权限、深拷贝、契约校验 | `src/penshot/plugins/registry/registry.py` |
| 宿主服务 | `Plugin.configure_services()` | 实例身份，不做深拷贝 | `src/penshot/plugins/api/models.py` |
| 生命周期 | `startup()` / `shutdown()` | 激活回滚、关闭告警 | `src/penshot/plugins/registry/registry.py` |
| 一致性测试 | `penshot.plugins.testing` | 注册与可选端口解析 | `src/penshot/plugins/testing.py` |

## 2. 公开导入边界

插件只能依赖：

- `penshot`
- `penshot.core.contracts`
- `penshot.core.domain`
- `penshot.engine.ports`
- `penshot.plugins`

不得导入 `penshot.agents.*`、`penshot.providers.*`、`penshot.harness.*`、
`penshot.adapters.*`、`penshot.app.*`、`penshot.engine.community.*`。

## 3. 端口清单

| 端口 | 协议 | 消费者 |
|---|---|---|
| `knowledge` | `KnowledgePort` | `CommunityRuntime` / `NativeCommunityPipeline` / `WorkflowNodes` |
| `memory` | `MemoryPort` | `CommunityRuntime` / `WorkflowNodes` |
| `cache` | `CachePort` | `CommunityRuntime` / `MultiAgentPipeline` / LLM cache |
| `model_adapter` | `ModelAdapterPort` | `CommunityRuntime` / LangGraph `WorkflowNodes` |
| `planning_engine` | `PlanningEngine` | `sdk.facade.plan` |
| `workflow_factory` | `WorkflowFactoryPort` | `adapters.neotask.TaskFactory` |
| `human_decision` | `HumanDecisionPort` | `adapters.neotask.TaskFactory` |
| `stage_factory` | `StageFactoryPort` | `engine.community.CommunityEngine` |
| `checkpoint_store` | `CheckpointStorePort` | `engine.community.workflow.MultiAgentPipeline` |
| `observability_exporter` | `ObservabilityExporterPort` | `engine.community.workflow.MultiAgentPipeline` |

规则：

- `PortProvider(port_name, factory, version, permissions)`。
- 端口名必须在冻结清单内；未登记端口名直接拒绝。
- 端口权限必须先在清单声明；解析端口前校验宿主授权。
- `version` 按 SPI 兼容规则校验：同主版本，次版本不高于宿主。
- 端口工厂由宿主在装配期调用；知识命名空间统一使用
  `script_namespace(script_id, kind)`。

源码：`src/penshot/engine/ports/registry.py`

## 4. Stage 契约

| Stage | 必需方法 | 说明 |
|---|---|---|
| `script_parser` | `process` | 剧本解析 |
| `shot_segmenter` | `process` | 分镜规划 |
| `video_splitter` | `process` | 视频片段分割 |
| `prompt_converter` | `process` | 提示词转换 |
| `quality_auditor` | `qa_process` | 规则质量审查 |
| `continuity_checker` | `check_with_contract` / `check_all_continuity` / `take_snapshot` / `check_style_drift_with_guardian` | 连续性检查 |
| `continuity_repair_generator` | `generate_repair_params` | 连续性修复参数生成 |
| `style_guardian` | `initialize_style` | 风格一致性守护 |
| `asset_generator` | `plan_assets` / `generate_assets` | 资产锚点计划与生成 |

规则：

- 宿主先构造社区内置 Stage，再交给 `stage_factory` 装饰。
- 插件可包装或替换 Stage，但必须保留同名 Stage 的全部必需方法。
- Native 与 LangGraph 路径共用 `CommunityEngine`，装配行为一致。

源码：`src/penshot/engine/ports/stage.py`

## 5. 能力矩阵

| 能力 ID | 版本 | 对应 Stage |
|---|---|---|
| `analyzer.script` | 1.0.0 | `script_parser` |
| `analyzer.shot` | 1.0.0 | `shot_segmenter` |
| `converter.fragment` | 1.0.0 | `video_splitter` |
| `prompt.generate` | 1.0.0 | `prompt_converter` |
| `evaluator.quality` | 1.0.0 | `quality_auditor` |
| `evaluator.continuity` | 1.0.0 | `continuity_checker` |

对外平台调度只宣告业务能力（`script.analysis`、`storyboard.generation`、`video.prompt`），由共享契约 `capability-advertisement` 校验；以上阶段能力属于内部分类命名空间，不直接宣告或参与平台调度。

规则：

- 插件能力必须在清单中声明，运行时 `Capability` 的 ID 与版本必须一致。
- 能力可声明所需权限；权限必须先在清单声明并由宿主授权。
- 协商优先级：插件提供 > 社区基础实现；缺失必需能力时显式失败。

源码：`src/penshot/engine/ports/capabilities.py`

## 6. 权限模型

| 权限 | 说明 |
|---|---|
| `model.invoke` | 调用模型 |
| `tool.execute` | 执行工具 |
| `filesystem.read` | 读取本地文件 |
| `filesystem.write` | 写入本地文件 |
| `network.connect` | 建立网络连接 |
| `storage.read` | 读取存储后端 |
| `storage.write` | 写入存储后端 |
| `memory.read` | 读取记忆 |
| `memory.write` | 写入记忆 |
| `event.subscribe` | 订阅事件 |
| `workflow.extend` | 扩展 FilmPlan 工作流 |
| `secret.read` | 读取密钥 |

规则：

- 能力、增强钩子、端口提供者的权限都必须先在插件清单中声明。
- 宿主通过 `PluginRegistry(granted_permissions=...)` 显式授权。
- 未授权调用抛出 `PluginPermissionError`，不得静默降级。

源码：`src/penshot/plugins/api/models.py`

## 7. 注册与生命周期

注册顺序固定为：

```text
discover_plugins()
  → register() / register_all()
  → configure()
  → configure_services()
  → capabilities() / enhancers() / ports()
  → startup()
```

规则：

- 显式 `register()` 严格失败：任一步失败回滚并抛异常。
- `startup()` 失败抛出 `PluginLifecycleError`，能力与端口全部回滚。
- `register_all(plugins)` 默认隔离单个插件失败，返回
  `PluginRegistrationFailure`；`continue_on_error=False` 恢复严格语义。
- `unregister(plugin_id)` 移除能力/端口后调用 `shutdown()`；关闭失败只告警。
- `close()` 按注册逆序关闭全部插件；`with PluginRegistry(...)` 可用。

源码：`src/penshot/plugins/registry/registry.py`

## 8. 宿主服务注入

`PluginServices` 携带宿主运行时实例，不进入清单配置、不做深拷贝：

| 字段 | 说明 |
|---|---|
| `llm` | 宿主 LLM 实例 |
| `knowledge` | 知识实例 |
| `memory` | 记忆实例 |
| `model_adapter` | 模型适配器实例 |
| `extras` | 插件私有服务映射 |

规则：

- 注册表在 `ports()` 前调用 `configure_services()`。
- 显式构造参数优先于宿主服务。
- 专业版窗口规划器通过 `extras["window_planner"]` 注入。

源码：`src/penshot/plugins/api/models.py`

## 9. 版本与弃用

- `PLUGIN_API_VERSION` 与 `SPI_VERSION` 必须一致。
- 清单 `compatibility.api_version` 表示插件支持的 SPI 版本。
- `penshot_version` / `python_version` 使用 PEP 440 范围，注册期校验。
- `PortProvider.version` 表示端口实现版本，注册期校验。
- 端口、能力、Stage 的弃用必须登记 `SpiDeprecation`，进程内 warn-once。

源码：`src/penshot/engine/ports/registry.py`

## 10. 一致性测试与模板

第三方插件使用：

```python
from penshot.plugins import validate_plugin

validate_plugin(
    MyPlugin(),
    expected_plugin_id="example.plugin",
    granted_permissions={"storage.read"},
    resolve_ports=True,
)
```

- `validate_plugin()`：失败抛出 `PluginConformanceError`。
- `conformance_errors()`：返回全部错误文本。
- 可运行模板：`examples/plugins/minimal_plugin/`。

源码：`src/penshot/plugins/testing.py`

## 11. 源码索引

| 内容 | 路径 |
|---|---|
| 端口注册表与 SPI 版本 | `src/penshot/engine/ports/registry.py` |
| Stage 契约 | `src/penshot/engine/ports/stage.py` |
| 能力矩阵 | `src/penshot/engine/ports/capabilities.py` |
| 插件数据契约 | `src/penshot/plugins/api/models.py` |
| 插件注册表 | `src/penshot/plugins/registry/registry.py` |
| 一致性测试 | `src/penshot/plugins/testing.py` |
| 插件模板 | `examples/plugins/minimal_plugin/` |
| 架构基线 | `docs/PENSHOT-ARCH-COMMUNITY-001.md` |
