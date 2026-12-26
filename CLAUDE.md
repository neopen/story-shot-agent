# CLAUDE.md

本文件面向 Claude Code。仓库的权威代理指南是 [AGENTS.md](AGENTS.md)；
如本文件与 AGENTS、源码或测试冲突，以 AGENTS、源码和测试为准。

## 项目

PenShot Community（包名 `penshot`，仓库 `story-shot-agent`）把短剧本转换为
经过校验的 `FilmPlan` 镜头与 Prompt 片段。LangGraph 是默认编排引擎，
Native 快速路径用于窗口规划与显式快速执行。

- Python `>=3.10`，Pydantic v2，LangGraph 核心依赖。
- NeoTask 只在 `penshot[task]` 中安装，异步任务由 NeoTask 管理。
- `helpenx-shared-contracts` 契约包在构建期从 `https://contracts.helpenx.com`
  同步到 `core/schema/bundle/`（不入库），当前基线 `0.4.0`；源码运行缺失时
  自动拉取到用户缓存，可用 `PENSHOT_CONTRACTS_*` 环境变量覆盖。
- 专业版 `penshot_pro` 在独立仓库，只依赖社区公共包与 SPI。

## 命令

```bash
pip install -e ".[dev]"
PYTHONPATH=src python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy src/penshot/core src/penshot/engine/ports src/penshot/plugins
```

CI 使用 `ruff==0.9.10`。全量 `mypy src/` 仍有存量类型债务，发布门禁只要求
公共核心通过。

运行入口：

```bash
penshot --help
penshot breakdown "剧本内容" --sync -o out.json
penshot serve-rest --port 8000
penshot serve
python -m penshot.adapters.rest.server
python -m penshot.adapters.mcp.server --max-concurrent 5 --queue-size 500
```

## 架构

```text
src/penshot/
├── core/          # constants、contracts/shared、schema、domain、validation
├── engine/        # ports、execution、community（retrieval/workflow）
├── harness/       # context、human、security
├── agents/        # script_parser、shot_planner、storyboard_generator、
│                  # prompt_generator、quality_validator（含 continuity）
├── plugins/       # api、registry、testing.py
├── providers/     # llm、image、cache、assets、model_adapter
├── adapters/      # cli、mcp、rest、neotask
├── app/           # application、bootstrap
├── sdk/           # 公共 Python SDK
├── config/        # Settings、YAML 与 Agent 语言资源
└── utils/
```

- 依赖方向：`core → engine.ports → engine.execution → engine.community →
  adapters/app`，不得反向依赖。
- `penshot.plan()` 是公共同步入口，委托 `penshot.sdk.facade`。
- `FilmPlan` 是唯一序列化领域聚合；所有入口必须通过 Schema 与生产语义校验。
- 1.0 已冻结公共 API：`penshot` 顶层导出、`penshot.sdk`、
  `penshot.core.contracts`、`penshot.core.domain`、`penshot.engine.ports`、
  `penshot.plugins`。其余 `agents`、`engine.community`、`providers`、
  `harness`、`adapters`、`app` 为实现细节。
- 插件只能通过 `penshot.plugins` 扩展；Entry Point 只发现，注册、配置与
  权限授权必须显式完成。
- 1.0 只实现 Sequential Pipeline；Supervisor / Workers、Parallel Specialists、
  Debate / Consensus 是 1.x 演进方向，不在 1.0 范围。
- 社区不提供 embedding Provider、长期记忆或 RAG；这些能力由 Pro 通过
  `knowledge` / `memory` 端口提供。

## 约定

- 代码注释与 docstring 使用中文。
- 不从 `core`、`ports`、`plugins` 导入 Agent、Provider、Adapter 或工作流实现。
- 不新增与 `FilmPlan` 平行的输出模型。
- 社区默认路径不执行图像、视频或音频生成。
- 修改插件相关代码时，同时补公共导入边界、权限、契约校验与工作流一致性测试。
