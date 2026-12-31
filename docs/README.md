# PenShot 文档

本文档站面向 PenShot Community 用户、插件开发者和贡献者。当前实现以源码、测试和 `pyproject.toml` 为准；历史分析资料只用于背景参考。

## 架构与规范

- [Community 架构规范（1.0 冻结基线）](PENSHOT-ARCH-COMMUNITY-001.md)
- [社区版结构迁移清单（1.0 实际结构）](architecture/PENSHOT-MIGRATION-001.md)
- [扩展面单一索引](PENSHOT-EXTENSION-INDEX-001.md)
- [插件开发入门指南](PENSHOT-PLUGIN-GUIDE-001.md)
- [仓库现状审查与架构改造建议（内部）](internal/PenShot%20仓库现状审查与架构改造建议.md)

专业版的架构、环境、配置与模型文档统一在专业版仓库
`helpenx-agents/agents/penshot/docs/` 维护，不在本文档站重复。

## 目录结构现状

Community 已完成 `PENSHOT-MIGRATION-001` 的 W0–W4 波次，当前包结构为：

```text
src/penshot/
├── adapters/     # REST、MCP、CLI、NeoTask 映射
├── agents/       # 解析、镜头规划、片段切分、Prompt、质量校验
├── app/          # 应用装配与进程引导
├── config/       # 运行时配置与 Agent 语言资源
├── core/         # 常量、领域模型与阶段词表、契约绑定与校验
├── engine/       # ports、execution 与 Community 默认装配
├── harness/      # 上下文、人工介入与安全
├── plugins/      # 插件 SPI
├── providers/    # LLM、图像、缓存、资产与模型适配
├── sdk/          # 公共 SDK 与 `penshot.plan()`
└── utils/
```

`neopen/` 命名空间已移除；历史文档中的旧路径仅用于说明演进背景。

## 使用指南

- [快速开始](../README.md#快速开始)
- [English README](../README_en.md)
- [资产提示词与下游接入](api/资产交接与下游接入.md)
- [Community 架构规范](PENSHOT-ARCH-COMMUNITY-001.md)
- [插件开发入门指南](PENSHOT-PLUGIN-GUIDE-001.md)
- [发布与版本流程](../.github/RELEASE.md)
- [贡献指南](../CONTRIBUTING.md)
- [安全策略](../SECURITY.md)

## 安装方式

```bash
pip install penshot
```

可选能力：

```bash
pip install "penshot[llm]"
pip install "penshot[rest]"
pip install "penshot[task]"
pip install "penshot[workflow]"
pip install "penshot[redis]"
```

## 公共入口

```python
import penshot

film_plan = penshot.plan("一段短剧本")
```

`penshot.plan()` 是社区版同步规划入口。REST、MCP、CLI 和任务式 SDK 复用同一个 Application Use Case。

同步入口默认使用 LangGraph 完整编排，可通过 `pipeline="native"` 选择窗口规划用的快速路径。

异步任务通过 `penshot[task]` 安装 NeoTask 运行时：

```python
from penshot.sdk import create_penshot_agent

agent = create_penshot_agent(max_concurrent=5)
task_id = agent.breakdown_script_async("一段短剧本")
result = agent.wait_for_result(task_id, timeout=300)
```

## 任务与契约

- 任务状态、队列、存储、批次、取消、重试、恢复与进度由 NeoTask 统一管理。
- `core/domain/tasks.py` 只保留对外任务状态与响应模型；`core/domain/plan_stages.py` 保留业务阶段词表。
- `adapters/neotask/` 直接使用 `TaskPool`，并负责工作流创建、进度映射、回调 SSRF 校验与结果转换。
- LangGraph 是核心编排依赖；同步默认使用 LangGraph，Native 快速路径通过 `pipeline="native"` 显式选择。
- 异步任务由 NeoTask 调度，需要安装 `penshot[task]`。
- 共享契约包加载、模型绑定与校验位于 `core/schema/`、`core/contracts/` 与 `core/validation/`，所有入口返回同一份 `FilmPlan`。

## 版本与兼容性

- Python 包版本遵循语义化版本。
- `FilmPlan` Schema 版本与 Python 包版本分离。
- 共享契约以构建期内嵌契约包形式携带（`core/schema/bundle/`，不入库），当前基线为 `0.4.0`；来源版本与 commit 记录在 `core/schema/_source.py`。源码运行缺失时从版本化站点拉取到缓存，可用 `PENSHOT_CONTRACTS_DIR` 覆盖。
- 异步任务由 NeoTask 统一管理；同步入口 `penshot.plan()` 不依赖 NeoTask。
- Plugin SPI 单独维护兼容范围。
- Community 公共 API 的破坏性变更必须有明确版本号和弃用周期。

1.0.0 冻结的公共导入面：

- `penshot` 顶层导出：`plan`、`PenshotFunction`、`HttpServer`、
  `PenshotMCPServer`、`ShotConfig`、`ShotLanguage`、`__version__`
- `penshot.sdk`
- `penshot.core.contracts`
- `penshot.core.domain`
- `penshot.engine.ports`
- `penshot.plugins`

其余 `penshot.agents.*`、`penshot.engine.community.*`、
`penshot.providers.*`、`penshot.harness.*`、`penshot.adapters.*`、
`penshot.app.*` 属于实现细节，不属于 1.0 公共契约。

## 历史资料

`docs/internal/` 中的历史评审报告与
[全局架构设计规范](PenShot%20全局架构设计规范.md) 仅用于说明演进背景，
不代表社区版当前能力或测试结果。专业版文档统一维护在专业版仓库。
