# PenShot 社区版结构迁移清单

> 文档编号：PENSHOT-MIGRATION-001  
> 文档版本：1.4.0
> 文档状态：Approved（W0–W4 已执行，1.0.0 冻结基线）
> 依据：`PENSHOT-AUDIT-001` §8.1、`PENSHOT-ARCH-COMMUNITY-001`  
> 适用仓库：`neopen/story-shot-agent`（Community）  
> 适用包名：`penshot`  
> 最后更新：2026-12-09

> 说明：第 3 节是 1.0 实际冻结结构；第 2 节评审记录、第 13 节 W3 映射表
> 与第 20 节变更记录保留迁移过程，不再代表当前目标目录。

---

## 1. 目的与范围

本文档把“社区版目录结构优化”从讨论结论固化为可执行的迁移清单，用于指导后续分波次重构。

范围：

- 社区版仓库内的 Python 包、入口模块、测试目录与文档目录。
- 与专业版（`penshot_pro`）之间的公开导入边界。
- 不涉及领域契约字段、Schema 语义和 REST/MCP 接口语义的变更。

不在范围：

- 专业版内部实现。
- 新增业务能力。
- 数据库、Redis、NeoTask 等运行时行为调整。

---

## 2. 已确认决策

| 编号 | 决策 | 结论 |
|---|---|---|
| D1 | 目标结构依据 | 采用 `PENSHOT-AUDIT-001` §8.1 的 Community 目标树 |
| D2 | 入口层命名 | 入站接口统一放 `adapters/`，框架装配放 `app/` |
| D3 | 公开导入路径 | 硬切换，不保留 `penshot.domain` / `penshot.ports` / `penshot.contracts` 旧路径 |
| D4 | 空 `engines/` 处置 | 删除；确定性处理器由 `agents/` 承载，确定性规则由 `core/domain` 与 `core/validation` 承载 |
| D5 | 遗留 `neopen/` | 逐步迁出到目标包，最终删除，不长期保留 |
| D6 | 版本分离 | Pro 是独立私有工程，依赖 Community 发布包，不复制源码 |
| D7 | 空目录 | 不在 Community 预置 Pro 专属空目录，目录按实际实现创建 |
| D8 | 契约权威 | `helpenx-shared-contracts` 是唯一权威契约源，Community 只做绑定 |
| D9 | NeoTask 边界 | NeoTask 是外部任务系统；Harness 只管 Agent Run/Step/Checkpoint/HITL，`adapters/neotask` 做映射 |
| D10 | Agent 定位 | `agents/` 是业务智能体（确定性/LLM 混合）；确定性规则下沉 `core/domain` / `core/validation` |
| D11 | Engine/Harness 分工 | `engine/execution` 决定执行什么；`harness/context`、`harness/human`、`harness/security` 提供上下文、人工介入与安全治理 |

补充约束：

- `penshot.plan()` 是产品公共入口，始终保留。
- 硬切换意味着社区版与专业版必须同一发布窗口更新。
- Pro 只能依赖 Community 的公开包与 SPI，不得导入 `penshot.agents.*`、`penshot.engine.community.*`、`penshot.adapters.*`、`penshot.harness.*` 内部实现。
- Pro 只增强 Community 基础能力，不重新实现基础能力。
- 契约权威仍在 `helpenx-shared-contracts`，`core/contracts/` 只放绑定与校验辅助。
- 通用层与默认实现使用版本中立命名（`assembly`、`default`），版本差异只在装配层体现。

### 2.1 评审修订（2026-12-02）

| 编号 | 评审意见 | 处理结论 |
|---|---|---|
| R-1 | `engine/community/` 命名是否排除 SaaS | 冻结稿保留 `engine/community/`：表示 Community 版默认装配；SaaS 使用独立装配包，不复制社区实现 |
| R-2 | `plugins/builtin/community/` 命名 | 0.x 评审记录；1.0 未创建 `plugins/builtin`，社区内置能力由核心实现提供 |
| R-3 | `api/index_api.py` 是否包含 embedding/向量逻辑 | 已核实：只有 `/`、`/health`、`/config/styles` 三个通用路由，无 Chroma/LlamaIndex；移入 `adapters/rest/health.py`。同时发现 `get_supported_styles()` 自递归与 `neopen.app_fast` 失效引用，W2 一并修复 |
| R-4 | `security/` 是否含 SaaS 专属策略 | 已核实：只有 SSRF 防护、环境变量引用解析、请求配置脱敏，无多租户/计费；保留为 `harness/security/` |
| R-5 | `app/` 与 `engine/execution/` 职责重叠 | 明确：`engine/execution/` 只做用例编排；`app/` 只做进程入口、依赖注入、配置加载。`app/proxy.py` 实为 TensorBoard/TagEditor 开发反代，移入 `adapters/rest/dev_proxy.py` |

> 冻结说明：v0.3.0 起以第 3 节目的录为准。`community` 一律表示“Community 版默认实现”，不代表禁止 SaaS 复用；SaaS 通过独立装配包与插件包扩展。

---

## 3. 目标目录结构

```text
src/penshot/
├── __init__.py                # penshot.plan() 公共入口
├── version.py
│
├── core/
│   ├── constants/             # 跨层常量
│   ├── contracts/             # 共享契约绑定
│   │   └── shared/            # generated 模型、schema registry 与离线快照
│   ├── domain/                # 领域对象、策略与 PlanStage
│   └── validation/            # 契约与领域校验
│
├── engine/
│   ├── ports/                 # 出站端口协议与冻结端口清单
│   ├── execution/             # 执行用例与轻量 Stage Runner
│   └── community/             # Community 默认装配、工作流与本地检索
│       ├── retrieval/
│       └── workflow/
│
├── harness/
│   ├── context/               # 上下文构建
│   ├── human/                 # 人工介入
│   └── security/              # 通用安全
│
├── agents/
│   ├── base/                  # Agent 基类
│   ├── common/                # 公共 Prompt 与工具
│   ├── script_parser/         # 剧本、角色、场景解析
│   ├── shot_planner/          # 镜头规划
│   ├── storyboard_generator/  # 片段切分
│   ├── prompt_generator/      # Prompt 生成
│   └── quality_validator/     # 质量与基础连续性
│
├── plugins/
│   ├── api/                   # 插件公共 API
│   ├── registry/              # 注册、生命周期与故障隔离
│   └── testing.py             # 一致性测试套件
│
├── providers/
│   ├── assets/
│   ├── cache/
│   ├── image/
│   ├── llm/
│   └── model_adapter/
│
├── adapters/
│   ├── cli/
│   ├── mcp/
│   ├── neotask/               # NeoTask 生命周期映射（外部任务系统）
│   └── rest/
│
├── config/
├── app/                       # application / bootstrap
├── sdk/                       # 公共 Python SDK
└── utils/
```

说明：

- 以上是 1.0.0 实际冻结结构；目录只有在存在实际内容时才创建，禁止提交空目录。
- `core/contracts/` 只放共享契约绑定与快照，不设第二份权威 Schema；
  快照位于 `core/contracts/shared/snapshots/<source_version>/`，必须注明来源版本。
- Community 不提供 embedding Provider，也不登记 embedding 端口；嵌入与向量检索
  属于 Pro 内部实现。
- `plugins/lifecycle`、`plugins/builtin`、`plugins/manifest.py`、`agents/collaboration`、
  `adapters/python` 在 1.0 中不存在；插件生命周期由 `plugins/registry` 承担，
  公共清单模型位于 `plugins/api`。
- `adapters/neotask/` 直接使用 NeoTask 的队列、Worker、调度、存储与恢复能力；
  PenShot 不维护第二套任务生命周期。
- 后续迭代可以在上述包内新增内部模块或文件，但不得改变公共导入面、依赖方向与
  冻结端口清单；确需改变时必须按 SPI 弃用策略和主版本升级处理。

---

## 4. 包职责与依赖方向

依赖方向必须保持：

```text
core.domain
        ↑
core.contracts / core.validation
        ↑
engine.ports (ports)
        ↑
engine.execution (use cases)
        ↑
engine.community (default wiring)
        ↑
adapters / app
```

规则：

1. `core/` 不得导入 `engine/`、`agents/`、`providers/`、`adapters/`、`app/`、`neopen/`。
2. `engine/ports/` 只放协议与数据形状，不得导入具体实现。
3. `engine/execution/` 只依赖 `core/` 与 `engine/ports/`。
4. `engine/community/` 是唯一允许装配 `agents/`、`providers/`、`harness/` 的位置。
5. `plugins/` 只能依赖 `core/` 与 `engine/ports/`，不得导入 `neopen/`。
6. `adapters/`、`app/` 负责外部协议转换，不得承载业务规则。

### 4.1 最终职责边界（冻结）

#### 4.1.1 `core/contracts` 不是第二份共享契约仓库

| 目录 | 职责 |
|---|---|
| `shared/` | 加载、访问和适配 `helpenx-shared-contracts`，包含 generated 模型、schema registry 与离线快照 |

- Shared Contracts 仓库是跨系统协议的唯一权威来源。
- `core/contracts/shared/` 不复制、不维护另一份共享协议定义。
- 1.0 不设独立的 `core/contracts/schemas/` 与 `mappings/` 子包；PenShot 领域模型
  由 `shared/generated.py` 绑定并从 `penshot.core.contracts` 导出，校验位于
  `core/validation/`。
- 本地 Schema 快照必须注明版本、来源和同步机制，只用于离线分发或兼容性测试。

#### 4.1.2 `engine/execution` 与 `harness/*` 单向职责

| 模块 | 负责 | 不负责 |
|---|---|---|
| `engine/execution` | 用例编排、Stage 执行、Agent 分派、结果组装 | 上下文存储、人工介入、安全策略 |
| `harness/context` | 请求上下文与任务上下文 | 业务规划流程 |
| `harness/human` | 人工审批、恢复与编辑记录 | 业务规则判断 |
| `harness/security` | SSRF、环境变量引用解析与请求配置脱敏 | 模型调用与编排 |

```text
PlanUseCase
    │
    ▼
CommunityEngine / Stage Runner
    │
    ├── ScriptParserAgent
    ├── ShotPlannerAgent
    └── ...
    │
    ▼
Harness
    ├── context
    ├── human
    └── security
```

Engine 决定业务上执行什么，Harness 提供上下文、人工介入与安全治理。
1.0 不设独立的 `harness/execution` 模块。

#### 4.1.3 异步任务由 NeoTask 统一管理

- NeoTask 是异步任务底座（必需），统一管理任务状态、优先级、队列、存储、批次、取消、重试、恢复与进度。
- PenShot 只保留业务执行适配：工作流工厂、`PlanStage` 词表、对外 `TaskResponse` 与 FilmPlan 契约校验。
- `harness/lifecycle/` 不再承担任务状态机、任务仓储或工作流缓存职责，已于 1.2.0 移除。
- 同步入口 `penshot.plan()` 不依赖 NeoTask；异步入口通过 `adapters/neotask/` 使用 NeoTask。

#### 4.1.4 `agents/` 只放业务智能体

- Agent 负责业务任务、LLM 推理、工具使用和协作。
- 确定性领域规则放在 `core/domain`、`core/validation`；确定性处理器保留在
  `agents/*` 内部。
- Agent 不直接依赖 REST、MCP 或 NeoTask 的具体实现。
- Agent 通过 Ports 与 Harness 使用外部能力。
- 例如 `quality_validator` 调用领域校验服务，不重复实现 `core/validation` 的规则。

#### 4.1.5 Community 不提供 embedding 抽象

- Community 不设 `providers/embedding/`，也不登记 `EmbeddingPort`。
- 嵌入模型、向量索引与混合检索属于 Pro 内部实现；Pro 通过 `knowledge`
  端口向社区提供检索结果，不要求 Community 引入向量数据库依赖。
- Community 不因预留 RAG 能力增加默认依赖或镜像体积。

#### 4.1.6 `sdk/` 与 `adapters/` 的边界

- `sdk/`：面向外部开发者的公共 Python 调用接口，保证 API 稳定性。
- `adapters/rest/`：REST API 接入。
- `adapters/mcp/`：MCP 接入。
- `adapters/cli/`：命令行接入。
- `adapters/neotask/`：外部任务系统映射，不是第二套任务生命周期。
- `penshot.plan()` 仅作为顶层简洁入口，委托给 SDK Facade 或 Application Facade，`__init__.py` 不承载完整业务逻辑。
- 1.0 不设 `adapters/python/`；非公共 Python 集成不构成稳定 SDK。

---

## 5. 社区版与专业版功能划分

| 能力 | 目标归属 | 版本 |
|---|---|---|
| 领域模型、策略、窗口范围 | `core/domain` | Community |
| 契约绑定、校验 | `core/contracts`、`core/validation` | Community |
| 剧本解析、角色/场景提取 | `agents/script_parser`（含 `rule_parser`） | Community |
| 分镜、切片、镜头规划 | `agents/storyboard_generator`、`agents/shot_planner` | Community |
| Prompt 生成 | `agents/prompt_generator` | Community |
| 质量门禁、基础连续性 | `agents/quality_validator` | Community |
| 默认装配、同步流水线 | `engine/community` | Community（默认）；SaaS 可替换装配 |
| 插件 SPI | `plugins` | Community（公开） |
| LLM / 图像 Provider | `providers` | Community（可选） |
| CLI / REST / MCP / SDK | `adapters`、`app`、`sdk` | Community |
| 长剧本分块、RAG、多层记忆 | 专业版 | Professional |
| 高级连续性、高级评估、批量队列 | 专业版（通过 SPI） | Professional |
| LangGraph / NeoTask / Redis | `engine/community/workflow`、`adapters/neotask`、`providers/cache` | Community 可选 |

专业版只允许依赖：

- `penshot.plan()`
- `penshot.core.contracts`
- `penshot.core.domain`
- `penshot.engine.ports`
- `penshot.plugins`

不得依赖 `penshot.agents.*`、`penshot.engine.community.*`、`penshot.adapters.*` 等实现细节。

### 5.1 Community / Pro 能力分层

| 能力 | Community（基础） | Pro（增强） |
|---|---|---|
| Agent 协作 | 基础协作模式 | 动态多 Agent 编排 |
| Reflection | 基础反思循环 | 多轮反思与自适应修复 |
| Human Intervention | 基础人工审批与恢复 | 多角色审批、复杂人工工作流 |
| Context | 当前任务上下文 | 分层上下文与动态压缩 |
| Memory | 当前任务状态与基础记忆接口 | 多层持久记忆 |
| Retrieval | 当前剧本结构化检索 | 多源知识库、Hybrid RAG |
| Planning | 基础规划 | 分层规划、长期规划 |
| Evaluation | 基础规则校验 | 多维质量评估与优化 |

原则：

1. Pro 不重新实现 Community 基础能力，只通过 SPI 增强。
2. Pro 是独立私有工程，依赖 Community 发布包，不复制源码。
3. Shared Contracts 是唯一权威契约源。
4. Community 不预置 Pro 专属空目录。

---

## 6. 扩展预留

### 6.1 端口协议（`engine/ports`）

保留并补充。冻结端口清单以 `engine/ports/registry.py` 的 `PortName`
为准，本表只描述协议族：

内部协议（不提供插件注入点）：

| 协议 | 用途 |
|---|---|
| `LLMPort` | 模型调用 |
| `ExecutionPort` | 媒体/执行适配 |
| `FilmPlanRepository` | FilmPlan 存储 |

插件端口（`PortName` 冻结清单）：

| 端口名 | 协议 | 用途 |
|---|---|---|
| `planning_engine` | `PlanningEngine` | 规划引擎 |
| `workflow_factory` | `WorkflowFactoryPort` | 按任务创建工作流 |
| `human_decision` | `HumanDecisionPort` | 人工介入 |
| `stage_factory` | `StageFactoryPort` | Stage 装饰 |
| `checkpoint_store` | `CheckpointStorePort` | 检查点 |
| `observability_exporter` | `ObservabilityExporterPort` | 观测导出 |
| `memory` | `MemoryPort` | 记忆扩展 |
| `knowledge` | `KnowledgePort` | 知识与检索扩展 |
| `cache` | `CachePort` | LLM 缓存 |
| `model_adapter` | `ModelAdapterPort` | 模型兼容性适配 |

Community 不提供 `embedding`、`retrieval`、`summary`、`evaluation` 端口；
这些能力由 Pro 在其内部实现，通过既有能力或 `knowledge`/`memory` 端口消费。

### 6.2 插件 SPI（`penshot.plugins`）

1.0 公共插件 SPI：

- `Plugin`：`manifest`、`configure()`、`configure_services()`、
  `capabilities()`、`enhancers()`、`ports()`、`startup()`、`shutdown()`。
- `Capability` / `CapabilityRequest` / `CapabilityHandler`。
- `FilmPlanEnhancer` / `FilmPlanEnhancerHandler` / `FilmPlanPhase`。
- `PortProvider`。
- `PluginManifest` / `PluginMetadata` / `PluginCompatibility`。
- `PluginRegistry` / `PluginServices` / `PluginContext`。
- `validate_plugin()` / `conformance_errors()` / `discover_plugins()`。

要求：

- Entry Point 只用于发现，宿主必须显式注册、配置并授权。
- 插件只能产生结构化增强，不得直接修改 Engine State；增强在深拷贝上执行，
  返回后必须通过完整 FilmPlan 契约校验。
- 插件的端口解析前必须通过清单声明、SPI 版本、权限与重复注册检查。
- 生命周期顺序固定为：校验 → `configure()` → `configure_services()` →
  收集能力/增强/端口 → `startup()`；`startup()` 失败必须回滚。

### 6.3 SPI 稳定性要求

Pro 能独立增强的前提是 Community 提供稳定、可版本化的扩展面：

1. 公开包：`penshot`、`penshot.sdk`、`penshot.core.contracts`、`penshot.core.domain`、`penshot.engine.ports`、`penshot.plugins`。
2. 禁止 Pro 导入：`penshot.agents.*`、`penshot.engine.community.*`、`penshot.providers.*`、`penshot.harness.*`、`penshot.adapters.*`、`penshot.app.*`。
3. SPI 版本：插件清单通过 `compatibility.api_version` 声明；`penshot_version`
   与 `python_version` 使用 PEP 440 范围，宿主在注册时校验。
4. 能力协商：插件在清单中声明能力，运行时通过 `capabilities()` 提供；
   调用方可以通过 `required_capabilities` 做能力协商。
5. 兼容策略：SPI 变更遵循语义化版本；破坏性变更需跨大版本并提供迁移说明；
   弃用项至少保留一个次版本迁移窗口。
6. 禁止源码复制：Pro 通过已发布包与 entry points 接入，不 vendor Community 源码。

---

## 7. 命名规范

1. 包、目录、模块：小写 `snake_case`，单词优先。
2. 禁止目录名包含点号、空格、全角符号；`v1.x` 改为 `v1`。
3. 类型命名：
   - 端口：`*Port`
   - 适配器：`*Adapter`
   - 插件：`*Plugin`
   - Provider：`*Provider`
   - 用例：动词短语，如 `create_shot_plan`
4. 测试目录统一为：`tests/api`、`tests/architecture`、`tests/community`、`tests/planner`、`tests/spi`、`tests/task`、`tests/unit`、`tests/workflow`。
5. 不提交空目录；不使用 `.gitkeep` 长期占位。
6. 文档文件名使用大写编号或小写 `snake_case`，不使用空格与全角括号。
7. 社区默认实现使用 `community`（如 `engine/community`）；SaaS/Pro 使用独立装配与插件包，不复制社区实现。

---

## 8. 兼容策略（硬切换）

| 旧路径 | 新路径 | 影响 |
|---|---|---|
| `penshot.domain` | `penshot.core.domain` | 社区内部 |
| `penshot.ports` | `penshot.engine.ports` | 社区内部、文档 |
| `penshot.application` | `penshot.engine.execution` | 社区内部 |
| `penshot.community` | `penshot.engine.community` | 社区内部、SaaS 装配 |
| `penshot.contracts` | `penshot.core.contracts` + `penshot.core.validation` | 专业版必须同步修改 |
| `penshot.plugins` | `penshot.plugins`（路径不变） | 专业版无需改 |

迁移期曾需同步修改的 Pro 文件（历史记录）：

- `penshot_pro/evaluation/quality.py`
- `penshot_pro/contracts.py`
- `penshot_pro/continuity/analyzer.py`
- `penshot_pro/plugin.py`（确认 `penshot.plugins` 不变）

硬切换要求：

1. 不保留旧路径 re-export shim。
2. 社区版与专业版同一发布窗口。
3. 发布说明必须列出破坏性变更。
4. `penshot.plan()` 不变。

---

## 9. 迁移波次总览

| 波次 | 主题 | 行为变化 | 可否独立回滚 |
|---|---|---|---|
| W0 | 清理与基线 | 无 | 是 |
| W1 | 纯净核心搬迁（硬切换） | 仅导入路径 | 是 |
| W2 | 入口层收敛 | 仅导入路径与入口模块 | 是 |
| W3 | 遗留引擎迁出 | 仅导入路径 | 是（按 Agent 分批） |
| W4 | 清理与文档收口 | 删除旧模块 | 是 |

每个波次独立提交；上一波测试全绿后才进入下一波。

---

## 10. W0：清理与基线（无行为变更）

| 序号 | 文件/目录 | 动作 |
|---|---|---|
| W0-1 | `src/penshot/adapters/__init__.py` | 新建，补齐包声明 |
| W0-2 | `src/penshot/engines/` | 删除空目录 |
| W0-3 | `build/bdist.win-amd64/` | 删除本地构建残留（已 gitignore） |
| W0-4 | `src/penshot/neopen/prompts/v1.x/` | 重命名为 `v1/` |
| W0-5 | `src/penshot/neopen/prompts/__init__.py` | `__version__` 由 `v1.x` 改为 `v1` |
| W0-6 | `src/penshot/neopen/prompts/prompt_load_manager.py` | 默认版本与目录常量改为 `v1`（3 处） |
| W0-7 | `tests/unit/test_prompt_template_metadata.py` | 路径改为 `v1` |
| W0-8 | `tests/architecture/test_dependency_boundaries.py` | 增加 `contracts`、`plugins` 的禁入依赖断言 |
| W0-9 | `AGENTS.md` | 更新目标结构说明（需正式评审后改） |

验收：

- `pytest tests/unit tests/architecture` 全绿。
- `git grep "v1.x"` 无残留。

---

## 11. W1：纯净核心搬迁（文件级）

### 11.1 `core/domain`

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/domain/__init__.py` | `src/penshot/core/domain/__init__.py` |
| `src/penshot/domain/planning.py` | `src/penshot/core/domain/planning.py` |

### 11.2 `engine/ports`

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/ports/__init__.py` | `src/penshot/engine/ports/__init__.py` |
| `src/penshot/ports/execution.py` | `src/penshot/engine/ports/execution.py` |
| `src/penshot/ports/llm.py` | `src/penshot/engine/ports/llm.py` |
| `src/penshot/ports/planning.py` | `src/penshot/engine/ports/planning.py` |
| `src/penshot/ports/repository.py` | `src/penshot/engine/ports/repository.py` |

### 11.3 `engine/execution`

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/application/__init__.py` | `src/penshot/engine/execution/__init__.py`（合并导出） |
| `src/penshot/application/create_shot_plan.py` | `src/penshot/engine/execution/create_shot_plan.py` |
| `src/penshot/application/stage_runner.py` | `src/penshot/engine/execution/stage_runner.py` |
| `src/penshot/adapters/execution/__init__.py` | 合并进 `src/penshot/engine/execution/__init__.py` |
| `src/penshot/adapters/execution/inline.py` | `src/penshot/engine/execution/inline.py` |

### 11.4 `engine/community`

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/community/__init__.py` | `src/penshot/engine/community/__init__.py` |
| `src/penshot/community/continuity.py` | `src/penshot/engine/community/continuity.py` |
| `src/penshot/community/engine.py` | `src/penshot/engine/community/engine.py` |
| `src/penshot/community/pipeline.py` | `src/penshot/engine/community/pipeline.py` |
| `src/penshot/community/response.py` | `src/penshot/engine/community/response.py` |
| `src/penshot/community/runtime.py` | `src/penshot/engine/community/runtime.py` |

### 11.5 `core/contracts` 与 `core/validation`

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/contracts/__init__.py` | `src/penshot/core/contracts/__init__.py` |
| `src/penshot/contracts/generated.py` | `src/penshot/core/contracts/shared/generated.py` |
| `src/penshot/contracts/registry.py` | `src/penshot/core/schema/registry.py` |
| `src/penshot/contracts/_base.py` | `src/penshot/core/contracts/shared/_base.py` |
| `src/penshot/contracts/_source.py` | `src/penshot/core/schema/_source.py` |
| `src/penshot/contracts/validation.py` | `src/penshot/core/validation/validation.py` |
| `src/penshot/contracts/schemas/**` | `src/penshot/core/contracts/shared/snapshots/<source_version>/**`（仅离线/兼容测试） |

说明：

- `core/contracts/shared/` 放 Shared Contracts 的模型适配、generated 绑定，
  以及带来源版本的快照。
- `core/schema/` 放与契约模型解耦的离线 Schema 注册表（`registry.py`）与
  来源元数据（`_source.py`），供契约层与校验层单向复用。
- 1.0 不创建 `core/contracts/schemas/` 与 `core/contracts/mappings/`；领域模型
  通过 shared 绑定导出，校验位于 `core/validation/`；依赖方向为
  `core/contracts → core/validation → core/schema`，校验层不反向依赖契约绑定层。
- 共享契约快照只允许放在 `core/contracts/shared/snapshots/<source_version>/`，用于离线分发或兼容性测试，必须注明来源版本、来源仓库与同步机制且不得独立修改。

### 11.6 `plugins`

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/plugins/__init__.py` | `src/penshot/plugins/__init__.py`（保持导入面） |
| `src/penshot/plugins/models.py` | `src/penshot/plugins/api/models.py` |
| `src/penshot/plugins/registry.py` | `src/penshot/plugins/registry/registry.py` |

### 11.7 同步修改

- `src/penshot/__init__.py`：更新导入，保留 `penshot.plan()`。
- 所有 `neopen/`、`api/`、`app/`、`tests/` 中的旧路径导入。
- `tests/architecture/test_dependency_boundaries.py`：核心包改为 `core/domain`、`engine/ports`、`engine/execution`。
- 专业版 3 处 `penshot.contracts` 导入。

验收：

- `pytest tests/unit tests/architecture` 全绿。
- `python -c "import penshot; penshot.plan('测试剧本')"` 通过。
- `git grep "penshot.domain\|penshot.ports\|penshot.application\|penshot.community"` 仅剩新路径或测试断言。

---

## 12. W2：入口层收敛

| 现路径 | 目标路径 |
|---|---|
| `src/penshot/api/__init__.py` | `src/penshot/sdk/__init__.py` |
| `src/penshot/api/function_calls.py` | `src/penshot/sdk/client.py`（`PenshotFunction`）/ `sdk/facade.py`（`create_penshot_agent`）/ `sdk/types.py`（`PenshotResult`） |
| `src/penshot/__init__.py` 的 `plan()` 实现 | `src/penshot/sdk/facade.py` | `__init__.py` 只保留转发/导出，不承载业务逻辑 |
| `src/penshot/api/index_api.py` | `src/penshot/adapters/rest/health.py` |
| `src/penshot/api/rest_api.py` | `src/penshot/adapters/rest/routes.py` |
| `src/penshot/http_server.py` | `src/penshot/adapters/rest/server.py` |
| `src/penshot/mcp_server.py` | `src/penshot/adapters/mcp/server.py` |
| `src/penshot/mcp_http_server.py` | `src/penshot/adapters/mcp/http_server.py` |
| `src/penshot/cli.py` | `src/penshot/adapters/cli/main.py` |
| `src/penshot/app/__init__.py` | `src/penshot/app/__init__.py`（兼容惰性转发） |
| `src/penshot/app/application.py` | `src/penshot/adapters/rest/application.py`；原路径保留兼容转发 |
| `src/penshot/app/proxy.py` | `src/penshot/adapters/rest/dev_proxy.py`（或删除） |
| `src/penshot/app/setup_env.py` | `src/penshot/adapters/rest/bootstrap.py`；`app/bootstrap.py` 保留兼容转发 |

补充说明：

- `index_api.py` 经核实只包含根路由、健康检查与样式列表，不含 embedding/向量逻辑；同时存在 `get_supported_styles()` 自递归调用和 `neopen.app_fast` 失效引用，W2 迁移时一并修复。
- `app/proxy.py` 是 TensorBoard/TagEditor 的开发环境反向代理，不是模型调用代理，归入 `adapters/rest/dev_proxy.py`；确认无使用方后可直接删除。
- `sdk/` 是面向外部开发者的公共 Python 接口（稳定）；1.0 不设 `adapters/python/`。`penshot.plan()` 仅作顶层入口，委托 SDK Facade / Application Facade，`__init__.py` 不写业务逻辑。

同步修改：

- `pyproject.toml`：`[project.scripts] penshot = "penshot.adapters.cli.main:main"`。
- 根目录 `main.py` 的导入。
- REST/MCP 文档与示例中的启动命令。
- 删除旧模块，不留 shim（硬切换）。

验收：

- `penshot breakdown "剧本" --sync` 正常。
- `pytest tests/unit tests/architecture` 全绿。
- REST 同步接口与 MCP `wait=true` 冒烟通过。

---

## 13. W3：遗留引擎迁出

按 Agent 逐个迁移，每个 Agent 一个提交，迁移后补契约测试。

| 现目录 | 目标归属 | 说明 |
|---|---|---|
| `neopen/agent/script_parser/` | `agents/script_parser/` | 解析与结构 |
| `neopen/agent/script_parser/rule_parser/character_rule.py` | `agents/script_parser/rule_parser/` | 角色提取保留在解析器内部 |
| `neopen/agent/script_parser/rule_parser/location_rule.py` | `agents/script_parser/rule_parser/` | 场景提取保留在解析器内部 |
| `neopen/agent/shot_segmenter/` | `agents/shot_planner/` | 镜头规划 |
| `neopen/agent/video_splitter/` | `agents/storyboard_generator/` | 片段切分 |
| `neopen/agent/prompt_converter/` | `agents/prompt_generator/` | Prompt 生成 |
| `neopen/agent/quality_auditor/` | `agents/quality_validator/` | 质量门禁 |
| `neopen/agent/continuity_guardian/`（基础部分） | `agents/quality_validator/continuity/` | 基础连续性 |
| `neopen/agent/continuity_guardian/`（高级部分） | 专业版 | 高级连续性 |
| `neopen/agent/asset_generator/` | `providers/assets/` 或专业版 | 审计后决定 |
| `neopen/agent/model_adapter/` | `providers/model_adapter/` | 模型网关 |
| `neopen/agent/human_decision/` | `harness/human/` 或专业版 | 审计后决定 |
| `neopen/agent/workflow/` | `engine/community/workflow/` | 固定流程；LangGraph 归专业版 |
| `neopen/agent/base_*.py` | `agents/base/` | Agent 基类 |
| `neopen/agent/*_agent.py` | `agents/*/` | 迁移后按能力拆分 |
| `neopen/client/llm/` | `providers/llm/` | LLM Provider |
| `neopen/client/image_generation/` | `providers/image/` | 图像 Provider |
| `neopen/client/{base_client,client_config,client_factory,embedding_compat}.py` | `providers/` | Provider 基础设施 |
| `neopen/task/` 的 Agent Run/Step/Checkpoint/人工介入 | `adapters/neotask/` + `harness/human/` | 任务生命周期归 NeoTask；人工介入归 Harness |
| `neopen/task/` 的队列/Worker/客户端/状态映射 | `adapters/neotask/` | 映射到外部 NeoTask，不迁入其调度实现 |
| `neopen/knowledge/` | `engine/community/retrieval/` | 本地词法检索 |
| `neopen/prompts/` | `agents/*/prompts/` + `common/prompts/` | `v1` 版本目录随之迁移 |
| `neopen/config/` | `config/agents/` | 按语言放 `locales/` |
| `neopen/cache/` | `providers/cache/` | 缓存实现 |
| `neopen/tools/` | `agents/*/tools/` 或 `core/validation/` | 确定性函数保留在业务侧或校验层 |
| `neopen/{shot_config,shot_context,shot_language}.py` | `core/domain/` 或 `config/` | 运行时配置与语言 |

验收：

- 每个 Agent 迁移后，对应测试与 `tests/contracts` 全绿。
- `engine/community` 不再依赖已迁出的旧路径。

---

## 14. W4：清理与文档收口

| 序号 | 动作 |
|---|---|
| W4-1 | 删除 `src/penshot/neopen/` 剩余内容 |
| W4-2 | 删除旧 `api/`、`app/` 空目录与 `__pycache__` |
| W4-3 | 更新 `pyproject.toml` 的 `package-data` 与入口点 |
| W4-4 | 检查 `MANIFEST.in` 中的路径 |
| W4-5 | 更新 `AGENTS.md`、`docs/README.md` 索引 |
| W4-6 | 更新 `PENSHOT-ARCH-COMMUNITY-001.md` 的状态与路径；专业版架构规范由专业版仓库维护 |
| W4-7 | 更新 `helpenx-docs` 中 `repository-audit-migration-spec.md` 状态与映射 |
| W4-8 | 全量测试 + 干净环境 `pip install -e ".[dev]"` 验证 |

验收：

- `pytest` 全绿。
- 全新虚拟环境安装后 `penshot --help` 与 `penshot.plan()` 可用。
- 仓库中不存在 `penshot.neopen` 导入。

---

## 15. 影响面

### 15.1 代码

- 社区版全部内部导入路径。
- 专业版：
  - `penshot_pro/evaluation/quality.py`
  - `penshot_pro/contracts.py`
  - `penshot_pro/continuity/analyzer.py`
  - `penshot_pro/plugin.py`（确认）
- 示例与脚本：`examples/**`、`scripts/**`、`main.py`。

### 15.2 配置与打包

- `pyproject.toml`：
  - `[project.scripts]`
  - `[tool.setuptools.package-data]` 中的 `contracts/schemas/**`、`neopen/prompts/**`、`config/**`
- `MANIFEST.in`。
- Docker 与部署脚本中的启动模块路径。

### 15.3 文档

- `AGENTS.md`（结构基线）
- `docs/PENSHOT-ARCH-COMMUNITY-001.md`
- 专业版仓库 `agents/penshot/docs/PENSHOT-ARCH-PRO-001.md`
- `docs/README.md`
- `docs/architecture/PENSHOT-MIGRATION-001.md`（本文）
- `helpenx-docs/docs/projects/penshot/repository-audit-migration-spec.md`
- `helpenx-docs/docs/projects/penshot/edition-boundary-spec.md`
- `helpenx-docs/docs/projects/penshot/plugin-architecture-spec.md`

### 15.4 契约

- 不修改 FilmPlan 字段与语义。
- 修改公开导入路径属于兼容性破坏，需在发布说明中标注。

---

## 16. 验收与测试矩阵

| 波次 | 单元测试 | 架构测试 | 入口冒烟 | 专业版 |
|---|---|---|---|---|
| W0 | 必跑 | 必跑 | 不必 | 不必 |
| W1 | 必跑 | 必跑 | `penshot.plan` | 必跑（改 import 后） |
| W2 | 必跑 | 必跑 | CLI/REST/MCP | 必跑 |
| W3 | 必跑 | 必跑 | CLI/REST/MCP | 必跑 |
| W4 | 必跑 | 必跑 | 干净安装 | 必跑 |

建议新增：

- `tests/contracts/`：契约绑定与校验测试。
- `tests/architecture/test_public_imports.py`：断言 `penshot.plan`、`penshot.core.contracts`、`penshot.plugins`、`penshot.engine.ports` 可导入。

---

## 17. 回滚策略

1. 每个波次一个独立提交，提交信息标注波次编号。
2. 回滚以单个提交为单位，不跨波次回滚。
3. 硬切换波次（W1、W2）回滚时，专业版需同步回滚。
4. 迁移前打 tag 或记录基线 commit，便于整体恢复。

---

## 18. 风险登记

| 编号 | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | 硬切换导致专业版不可用 | 高 | 同发布窗口更新 Pro，CI 同时跑两仓库 |
| R2 | `core/contracts` 形成第二份权威 Schema | 高 | 只放绑定与快照，权威仍在 `helpenx-shared-contracts` |
| R3 | 动态导入/字符串导入漏改 | 中 | `git grep` 旧路径；增加导入冒烟测试 |
| R4 | 搬迁过程循环依赖 | 中 | 按波次迁移，每步跑架构测试 |
| R5 | `package-data` 路径失效 | 中 | 同步更新 `pyproject.toml` 与 `MANIFEST.in`，干净安装验证 |
| R6 | 文档与代码再次漂移 | 中 | W4 统一更新 AGENTS 与三份架构文档 |
| R7 | `neopen/task` 与 `harness` 职责混淆 | 中 | 已明确：Harness 只管 Agent Run/Step/Checkpoint/介入；NeoTask 调度留在外部，通过 `adapters/neotask` 映射 |

---

## 19. 1.0 收口结论与已确认事项

### 19.1 1.0 收口结论

1. `asset_generator` 归 `providers/assets/`；`human_decision` 归 `harness/human/`。
2. 文档目录采用 `docs/architecture/`、`docs/plans/`、`docs/internal/`、`docs/api/`；
   专业版文档在专业版仓库维护。
3. 契约测试分布在 `tests/unit` 与 `tests/workflow`；1.0 不新增独立 `tests/contracts/`。
4. Community 与 Pro 为独立仓库；Pro 通过已发布 wheel 与公共 SPI 接入。
5. `app/proxy.py` 已移除；开发反代保留在 `adapters/rest/dev_proxy.py`。

### 19.2 已确认

- `sdk/` 放公共 Client/Facade/Types；`penshot.plan()` 委托 SDK Facade，不在 `__init__.py` 写业务逻辑；1.0 不设 `adapters/python/`。
- `core/domain` 承载领域对象与策略，`core/validation` 承载校验；1.0 不设 `core/models`、`core/services`、`core/exceptions`、`core/events`。
- Community 不设 `providers/embedding/`；嵌入与向量检索属于 Pro 内部实现。
- 1.0 不设 `agents/collaboration/`；基础协作由 `engine/community/workflow` 与 Agent 组合承担。
- §4.1 的最终边界（contracts、engine/harness、NeoTask、agents、embedding、sdk/adapters）已冻结。

---

## 20. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| 0.1.0 | 2026-12-02 | 初版；固化 D1–D5 决策与 W0–W4 迁移清单 |
| 0.2.0 | 2026-12-02 | 处理评审 R-1–R-5：`engine/community`、`plugins/builtin/community`、`index_api`→`adapters/rest/health`、明确 `app/` 职责、`proxy` 归 `adapters/rest` |
| 0.3.0 | 2026-12-02 | 冻结 Community 目标目录：`engine/ports`、`core/contracts/{shared,schemas,mappings}`、`plugins/builtin/community`、新增 `sdk/`、`adapters/neotask/`、`agents/collaboration/`、`app/{bootstrap,container,factory,application}` |
| 0.4.0 | 2026-12-02 | 明确 Community/Pro 分离：Pro 独立私有工程依赖发布包、不预置 Pro 空目录、新增能力分层与 SPI 稳定性要求、移除 `providers/embedding` |
| 0.5.0 | 2026-12-02 | 确认 embedding 仅保留 `EmbeddingProvider` 接口；固化 `sdk/` 与 `adapters/python/`、实体与 `models` 的边界 |
| 0.6.0 | 2026-12-02 | 修正 5 处边界：NeoTask 留在外部、`agents/` 定位为业务智能体、`core/contracts/schemas` 只放自有 Schema、恢复 `providers/embedding/base.py`、明确 Engine/Harness 执行分工 |
| 0.7.0 | 2026-12-02 | 冻结 6 项最终边界：contracts 唯一权威、engine/harness 单向职责、lifecycle≠NeoTask、agents 只放业务智能体、embedding 仅抽象、sdk 与 adapters 分离 |
| 0.8.0 | 2026-12-02 | W1 执行完成：`core/domain`、`engine/ports`、`engine/execution`、`engine/community`、`core/contracts/shared`、`core/validation`、`plugins/{api,registry}` 迁移；共享契约快照按 `0.6.0` 存放；986 unit + 7 architecture + 48 Pro tests 通过 |
| 0.9.0 | 2026-12-02 | W2 执行完成：`api/function_calls` → `sdk/{client,types,facade}`，REST/MCP/CLI 入口迁入 `adapters/`，`app/setup_env` → `bootstrap`，`app/proxy` → `adapters/rest/dev_proxy`，`penshot.plan()` 下沉 `sdk/facade`；修复 `/config/styles` 自递归与失效 `app_fast` 引用；986 unit 通过 |
| 1.0.0 | 2026-12-02 | W3/W4 执行完成：`neopen/` 全部迁出并删除，Agent → `agents/`、LLM/图像/缓存/资产 → `providers/`、运行生命周期 → `harness/`、队列映射 → `adapters/neotask/`、知识检索 → `engine/community/retrieval/`；入口点、`package-data` 与 `AGENTS.md` 收口；1082 tests 通过 |
| 1.1.0 | 2026-12-05 | 共享契约快照同步至 `0.2.0`；`core/validation` 增加通用契约与实体校验，`core/contracts` 公开 Schema 入口，可选 workflow 输出补 `require_valid_film_plan`；新增 `WorkflowFactoryPort`，业务阶段 `PlanStage` 下沉 `core/domain` |
| 1.2.0 | 2026-12-05 | 异步任务收敛到 NeoTask：删除 `harness/lifecycle` 的任务状态机、仓储、工作流缓存与 `TaskManager`；任务模型迁入 `core/domain/tasks.py`，业务阶段统一 `PlanStage`；`adapters/neotask` 直接使用 `TaskPool` 管理状态、队列、存储、批次、恢复与进度；同步入口保持不依赖 NeoTask |
| 1.3.0 | 2026-12-06 | LangGraph 提升为核心编排依赖：同步入口默认使用 `MultiAgentPipeline`，`NativeCommunityPipeline` 保留为窗口规划与显式快速路径；`penshot.plan()` 新增 `pipeline` 参数；修复 dataclass `ShotConfig` 使用 Pydantic `Field` 默认值导致检查点序列化失败的问题 |
| 1.4.0 | 2026-12-09 | 对齐 1.0 实际冻结结构：移除 `providers/embedding`、`plugins/lifecycle`/`builtin`、`agents/character_extractor` 等历史目标；冻结端口与插件 SPI 表述；文档状态改为 Approved |
