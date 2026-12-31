# PenShot Community Edition
# 短时剧本多智能体架构设计规范

> 文档编号：PENSHOT-ARCH-COMMUNITY-001  
> 文档版本：1.0.0  
> 文档状态：Approved（1.0.0 冻结基线） · 最后更新：2026-12-10
> 适用版本：PenShot Community  
> 目标内容规模：单次任务、目标不超过 2 分钟  
> 核心定位：轻量、可扩展、以 Sequential Pipeline 为基础的短剧本智能镜头规划引擎
> 实现状态：Community 1.0.0 已按本文实现，实际范围为 Sequential Pipeline；`Supervisor / Workers`、并行专家评审、`Debate / Consensus` 属于 1.x 演进方向，不在 1.0 范围。异步任务由 NeoTask 统一管理，契约基线为 `0.4.0`，目录映射见 [PENSHOT-MIGRATION-001](architecture/PENSHOT-MIGRATION-001.md)

---

## 1. 文档目的

本文定义 PenShot Community 的总体架构、模块职责、Agent 协作机制、执行治理、扩展接口、数据模型、质量控制和工程实现要求。

Community 并非单 Agent 的简单剧本解析器，而是一个完整的短时剧本多智能体执行系统。

系统应能够将用户提供的剧本转换为结构化镜头规划，并通过多个专业 Agent 完成解析、分镜、镜头设计、视觉一致性检查、质量评估和修订。

Community 必须提供以下基础能力：

1. 剧本结构化解析。
2. Scene / Beat / Shot 分层规划。
3. 多 Agent 顺序协作（Sequential Pipeline）。
4. Generator / Critic / Revision 自检自纠模式。
5. Reflection Loop 有界反思循环。
6. Human-in-the-loop 人工介入。
7. 基础角色、场景、道具和视觉设定管理。
8. 基础连续性检查。
9. 结构化输出和质量门禁。
10. 执行状态管理、暂停、恢复、取消和检查点。
11. 可替换 LLM Provider、Agent Runtime 和 Workflow Runtime。

`Supervisor / Workers`、`Parallel Agents`、`Debate / Consensus` 属于 1.x
演进方向，不在 1.0 基础能力清单。

Community 的核心目标是让一个短剧本任务能够在有限上下文、有限预算和有限执行时间内可靠完成。

这里的 2 分钟是产品设计容量目标，不应直接等同于固定字符数。实际限制应由剧本内容长度、Token 预算、镜头数量、模型上下文窗口和执行预算共同决定。

## 2. 核心设计原则

### 2.1 One Core, Multiple Editions

Community 是 PenShot 的公共领域核心。

Pro 必须依赖 Community，通过稳定扩展接口增强能力，而不是复制 Community 内部实现。

Community 不得依赖 Pro，也不得因为 Pro 的存在而引入 Pro 专属数据库、服务或运行框架。

### 2.2 Contract-first

所有公共输入、输出、执行状态和扩展交互都必须遵循版本化契约。

契约由独立的 `penshot-contracts` 维护。

Community 与 Pro 必须使用相同版本的公共 FilmPlan Contract。

JSON Schema 负责数据结构验证，Protocol Specification 负责行为、状态转换、错误语义、幂等性和兼容规则。

### 2.3 Runtime-neutral

业务领域不依赖具体 Agent 框架。

Community 应提供自己的 Native Runtime，并允许通过 Adapter 接入：

- LangGraph
- AutoGen
- CrewAI
- 其他符合 PenShot Runtime Adapter Protocol 的实现

这些框架属于可选执行实现，不属于 PenShot Domain。

### 2.4 Deterministic Core, Probabilistic Agents

确定性逻辑负责：

- 数据结构验证。
- 状态转换。
- 引用完整性。
- 任务预算。
- 权限控制。
- 连续性规则。
- 执行结果合并。
- 质量门禁。

LLM Agent 负责：

- 剧本理解。
- 语义提取。
- 创意判断。
- 镜头候选生成。
- 语义评估。
- 自然语言修订。

不得将所有业务判断都交给 LLM。

### 2.5 Human has highest priority

人工介入是基础执行能力。

任何可中断节点均可请求人工输入、审批、纠正或选择。

人工请求进入等待状态后，普通 Agent 工作不得覆盖人工决策。

优先级建议：

1. 安全停止和取消。
2. 人工介入和人工响应。
3. 超时与恢复策略。
4. 普通 Agent 调度。

### 2.6 Bounded Autonomy

所有 Agent 自主循环都必须有明确上限：

- 最大反思次数。
- 最大模型调用次数。
- 最大 Token。
- 最大执行时间。
- 最大并行 Agent 数量。
- 最大工具调用次数。
- 最大费用。

不允许无限反思、无限辩论和无限再生成。

---

## 3. 产品范围

### 3.1 Community 支持范围

| 能力 | 支持情况 |
|---|---|
| 短剧本解析 | 支持 |
| Scene / Beat 分解 | 支持 |
| Shot Planning | 支持 |
| Prompt 编译 | 支持 |
| 多 Agent 协作 | 基础顺序协作（Sequential Pipeline） |
| Supervisor / Workers | 1.x 演进方向，不在 1.0 范围 |
| 并行专家评审 | 1.x 演进方向，不在 1.0 范围 |
| Generator / Critic | 支持（质量审查与修复循环） |
| Reflection Loop | 支持 |
| 自动自纠 | 支持 |
| 人工介入 | 支持 |
| 基础连续性 | 支持 |
| 当前任务上下文管理 | 支持 |
| 基础项目内实体索引 | 支持 |
| 长期项目记忆 | 不提供 |
| 企业级知识库 | 不提供 |
| 高级 RAG | 不提供 |
| 跨会话动态摘要 | 不提供 |

### 3.2 非目标

Community 不负责：

- 视频生成执行。
- 音频生成执行。
- 最终视频剪辑。
- 跨项目长期知识管理。
- 大规模知识库索引。
- 多小时长篇内容的长期上下文管理。
- `Supervisor / Workers`、并行专家评审、`Debate / Consensus` 等高级协作模式
  （列入 1.x 演进方向，1.0 不承诺）。

这些能力应由下游 PenGen、PenDub、PenClip、PenShot Pro 或后续版本负责。

---

## 4. 总体架构

```mermaid
flowchart TB
    USER[User]
    API[CLI / SDK / REST / MCP]

    APP[Application Layer]
    CORE[Domain Core]

    ENGINE[Agent Engine]
    HARNESS[Execution Harness]
    WORKFLOW[Workflow Runtime]

    PARSER[Script Parser Agent]
    SEGMENTER[Story Segmenter Agent]
    PLANNER[Shot Planner Agent]
    VISUAL[Visual Agent]
    CONTINUITY[Continuity Agent]
    CRITIC[Critic Agent]
    SUPERVISOR[Supervisor Agent]

    HUMAN[Human Intervention]
    VALIDATOR[Schema / Domain Validator]

    MODEL[Model Gateway]
    STATE[Execution State Manager]
    CHECKPOINT[Checkpoint Store]
    OBS[Observability / Evaluation]

    CONTRACT[Shared Contracts]

    USER --> API
    API --> APP
    APP --> ENGINE
    APP --> CORE

    ENGINE --> HARNESS
    HARNESS --> WORKFLOW

    WORKFLOW --> PARSER
    WORKFLOW --> SEGMENTER
    WORKFLOW --> PLANNER
    WORKFLOW --> VISUAL
    WORKFLOW --> CONTINUITY
    WORKFLOW --> CRITIC
    WORKFLOW --> SUPERVISOR

    WORKFLOW --> HUMAN

    PARSER --> CORE
    SEGMENTER --> CORE
    PLANNER --> CORE
    VISUAL --> CORE
    CONTINUITY --> CORE
    CRITIC --> CORE

    ENGINE --> MODEL
    HARNESS --> STATE
    STATE --> CHECKPOINT
    HARNESS --> OBS

    CORE --> VALIDATOR
    VALIDATOR --> CONTRACT
```

> 说明：上图为长期目标架构。1.0 实际实现为 Sequential Pipeline（7.2）；
> 图中的 `Supervisor Agent`、并行专家评审与 Debate/Consensus 不在 1.0 范围。

### 4.1 分层职责

#### Interface Layer

负责外部访问：

- CLI。
- Python SDK。
- REST API。
- MCP Server。
- 桌面应用适配器。

接口层只处理请求转换、认证、参数验证和响应序列化，不负责 Agent 编排。

#### Application Layer

负责应用用例：

- 创建规划任务。
- 解析用户请求。
- 加载项目配置。
- 创建执行实例。
- 调用 Agent Engine。
- 管理执行结果。
- 返回 FilmPlan。

#### Domain Layer

负责核心业务模型：

- ScriptDocument。
- Scene。
- Beat。
- Character。
- Location。
- Prop。
- Shot。
- AssetReference。
- VisualBible。
- ContinuityConstraint。
- FilmPlan。

Domain 不依赖 LLM SDK、LangGraph、AutoGen、NeoTask 或 Pro。

#### Agent Engine

负责 Agent 执行驱动：

- Agent 注册与发现。
- Agent 能力匹配。
- Agent 输入输出管理。
- Agent Execution 创建。
- Agent 结果提交。
- Agent 调用策略。

#### Execution Harness

负责一次执行的治理：

- Execution Lifecycle。
- Context Management。
- Tool Permissions。
- Budget Management。
- Timeout。
- Cancellation。
- Retry。
- Error Handling。
- Checkpoint。
- Trace。
- Evaluation。

#### Workflow Runtime

负责：

- 节点依赖。
- 顺序执行。
- 并行执行。
- 条件分支。
- 循环。
- 聚合。
- 人工中断节点。

#### Infrastructure Layer

负责：

- Model Gateway。
- LLM Provider。
- Checkpoint Storage。
- File Storage。
- Logging。
- Metrics。
- Tracing。

---

## 5. Domain Core

### 5.1 核心模型

Community 必须建立统一的领域模型。

| 模型 | 说明 |
|---|---|
| ScriptDocument | 规范化剧本 |
| StoryElement | 角色、地点、道具等叙事元素 |
| Character | 角色信息 |
| Scene | 场景 |
| Beat | 叙事节拍 |
| Shot | 镜头 |
| AssetReference | 资产引用 |
| VisualBible | 视觉设定 |
| ContinuityConstraint | 连续性约束 |
| FilmPlan | 最终镜头规划 |
| EvaluationReport | 质量评估报告 |

### 5.2 FilmPlan

FilmPlan 是 PenShot 的核心输出。

它应包含：

- 项目基础信息。
- 剧本来源信息。
- 角色注册表。
- 场景注册表。
- 资产引用。
- Visual Bible。
- Scene / Beat 结构。
- Shot List。
- 镜头提示词。
- 连续性约束。
- 质量评估结果。
- 扩展信息。

FilmPlan 的正式字段以 `PENSHOT-SCHEMA-001` 和 `penshot-contracts` 为准。

Community 不得单独维护一份与公共契约不兼容的 FilmPlan Schema。

### 5.3 基础连续性

Continuity Core 必须属于 Community。

基础检查至少覆盖：

- 角色是否存在。
- 角色外观是否一致。
- 服饰是否发生无解释变化。
- 道具是否存在。
- 道具状态是否合理。
- 场景空间是否冲突。
- 镜头时间顺序是否合理。
- 视觉风格是否偏离 Visual Bible。

基础连续性不能依赖 RAG。

它应基于当前剧本、结构化实体、镜头引用和规则进行确定性检查。

---

## 6. Agent Architecture

### 6.1 Agent 标准结构

每个 Agent 应具有以下组成：

```text
Agent
├── Agent Manifest
├── Input Schema
├── Output Schema
├── System Instructions
├── Model Requirements
├── Tool Permissions
├── Context Requirements
├── Execution Policy
├── Budget Policy
├── Timeout Policy
├── Retry Policy
└── Agent Implementation
```

Agent Manifest 至少声明：

- agent_id
- version
- capabilities
- input_schema
- output_schema
- allowed_tools
- model_requirements
- max_tokens
- timeout
- retry_policy
- parallelizable
- interruptible

### 6.2 基础 Agent

> 1.0 实际 Agent 为 `script_parser`、`shot_planner`、`storyboard_generator`、
> `prompt_generator`、`quality_validator`（含 `continuity`）。本节其余名称
> （`VisualAgent`、`NarrativeCriticAgent`、`SupervisorAgent` 等）为概念角色，
> 其职责由上述 Agent 共同承担；`SupervisorAgent` 不在 1.0 实现。

#### ScriptParserAgent

负责：

- 解析剧本结构。
- 识别角色。
- 识别对白。
- 识别动作。
- 识别场景。
- 识别时间和地点。
- 输出结构化 ScriptDocument。

#### StorySegmenterAgent

负责：

- 将剧本分解为 Scene。
- 识别叙事 Beat。
- 建立场景间关系。
- 标记关键剧情节点。

#### ShotPlannerAgent

负责：

- 根据 Scene 和 Beat 生成镜头。
- 设计景别。
- 设计摄影机运动。
- 设计画面构图。
- 设计镜头时长建议。
- 生成视觉描述。

#### VisualAgent

负责：

- 视觉风格设计。
- 角色外观约束。
- 色彩与摄影风格。
- 画面视觉一致性。

#### ContinuityAgent

负责：

- 检查角色状态。
- 检查服饰。
- 检查道具。
- 检查场景。
- 检查时间与空间关系。

#### NarrativeCriticAgent

负责：

- 检查剧情覆盖。
- 检查叙事完整性。
- 检查镜头重复。
- 检查节奏。
- 检查因果关系。

#### PromptRefinerAgent

负责：

- 优化镜头提示词。
- 统一描述结构。
- 保留必要的视觉约束。
- 适配不同生成模型。

#### SupervisorAgent

负责：

- 分解任务。
- 选择 Agent。
- 分配任务。
- 聚合结果。
- 处理冲突。
- 决定是否进入修订。

Supervisor 不得绕过 Validator 直接提交最终 FilmPlan。

---

## 7. 多 Agent 协作模式

Community 不应该只提供一种 Workflow。

应建立统一 Agent Collaboration Protocol，并通过 Workflow Profile 实现不同协作模式。

> 1.0 范围：只实现 7.2 Sequential Pipeline。7.1 Single Agent、7.3
> Supervisor / Workers、7.4 Parallel Specialists 与 7.6 Debate / Consensus
> 属于 1.x 演进设计，不作为 1.0 验收项。

### 7.1 Single Agent

```mermaid
flowchart TD
    I[Script] --> A[Single Planning Agent]
    A --> V[Validator]
    V --> O[FilmPlan]
```

适用：

- 极短剧本。
- 低成本运行。
- 快速生成。
- 简单场景。

### 7.2 Sequential Pipeline

```mermaid
flowchart LR
    A[Parser] --> B[Segmenter]
    B --> C[Shot Planner]
    C --> D[Continuity]
    D --> E[Critic]
    E --> F[Validator]
```

适用：

- 默认生产流程。
- 对执行顺序有明确要求的任务。
- 可复现的标准规划流程。

### 7.3 Supervisor / Workers

```mermaid
flowchart TD
    S[Supervisor]
    S --> A[Story Worker]
    S --> B[Visual Worker]
    S --> C[Continuity Worker]
    S --> D[Narrative Worker]

    A --> R[Result Aggregator]
    B --> R
    C --> R
    D --> R

    R --> V[Validator]
```

适用：

- 多维度分析。
- 多场景并行处理。
- 需要动态分配任务的剧本。

### 7.4 Parallel Specialists

多个专业 Agent 对同一个候选 FilmPlan 独立评估。

```mermaid
flowchart TD
    P[Candidate FilmPlan]
    P --> A[Visual Review]
    P --> B[Continuity Review]
    P --> C[Narrative Review]
    P --> D[Prompt Review]

    A --> M[Merge Evaluation]
    B --> M
    C --> M
    D --> M

    M --> V[Quality Gate]
```

每个评审 Agent 必须返回结构化 Evaluation Result。

冲突由 Aggregator 处理，不能通过共享可变状态解决。

### 7.5 Generator / Critic / Revision

```mermaid
flowchart TD
    G[Generator]
    G --> C[Critic]
    C --> D{Pass?}
    D -->|Yes| F[Finalize]
    D -->|No| R[Revision]
    R --> V[Validator]
    V --> C
```

适用：

- 质量优化。
- 连续性修复。
- Prompt 优化。
- 结构化输出修订。

### 7.6 Debate / Consensus

多个 Agent 对高歧义问题分别给出候选方案。

例如：

- 某段剧情应该拆分成几个场景。
- 某个镜头应该采用特写还是中景。
- 某个角色的行为是否符合人物设定。

必须设置：

- 最大讨论轮数。
- 候选数量上限。
- 裁决策略。
- 预算限制。
- 无法达成一致时的人工处理策略。

不允许无限辩论。

---

## 8. 自检、自纠与反思循环

### 8.1 多级质量检查

质量检查必须区分不同维度：

| 检查层 | 检查方式 | 示例 |
|---|---|---|
| Schema Validation | 确定性 | 字段、类型、枚举 |
| Domain Validation | 确定性 | Scene 引用是否存在 |
| Reference Validation | 确定性 | Character ID 是否有效 |
| Coverage Validation | 规则 + LLM | 关键动作是否遗漏 |
| Continuity Validation | 规则 + LLM | 服饰、道具和空间是否冲突 |
| Prompt Validation | 规则 + LLM | 提示词是否完整 |
| Quality Evaluation | LLM Judge + 规则 | 叙事和镜头质量 |

### 8.2 Reflection Loop

反思循环必须包含：

1. Candidate Generation。
2. Validation。
3. Critique Generation。
4. Issue Classification。
5. Targeted Revision。
6. Re-validation。
7. Finalization。

反思 Agent 不直接修改最终状态。

它只能产生结构化问题和修订建议。

修订 Agent 产生新候选后，必须重新通过 Validator。

### 8.3 反思终止条件

建议默认：

- 最大自动修订轮数：2。
- 最大总模型调用次数：可配置。
- 最大 Token：可配置。
- 最大费用：可配置。
- 最大执行时间：可配置。

终止情况：

- 质量门禁通过。
- 达到最大反思轮数。
- 达到 Token 预算。
- 达到执行时间。
- 出现不可恢复错误。
- 等待人工处理。

达到限制后必须返回未解决问题，不得假装质量通过。

---

## 9. Human-in-the-loop

### 9.1 人工介入类型

| 类型 | 说明 |
|---|---|
| APPROVAL | 人工批准或拒绝 |
| INPUT_REQUIRED | 请求补充信息 |
| CORRECTION | 人工修改 |
| CHOICE_REQUIRED | 多候选方案选择 |
| POLICY_REVIEW | 策略审查 |

### 9.2 任意节点中断

任何可中断 Agent Node 都可以产生 Human Intervention Request。

```mermaid
sequenceDiagram
    participant E as Engine
    participant A as Agent
    participant H as Human
    participant S as State Manager

    E->>A: Execute Step
    A->>E: Human Intervention Request
    E->>S: Persist Checkpoint
    S-->>E: WAITING_HUMAN
    E->>H: Notify
    H->>E: Human Response
    E->>S: Validate & Commit Response
    S-->>E: Resume
    E->>A: Resume Original Execution
```

### 9.3 人工响应要求

通用契约要求人工响应包含：

- execution_id
- step_id
- intervention_id
- response_type
- response_payload
- actor
- timestamp
- idempotency_key
- expected_revision

必须验证权限和版本。

旧版本的人工响应不能覆盖新状态。

社区版采用简化协议：

- 请求侧通过 `GET /api/v1/task/{task_id}/approval` 获取 `intervention_id`、`execution_id`、`step_id` 与审批上下文。
- 响应侧至少提交 `intervention_id`、`response_type`、`response_payload`；同时兼容 `decision`、`asset_edits`、`raw_input` 历史别名。
- `actor`、`timestamp`、`idempotency_key`、`expected_revision` 由宿主生成或暂不启用；多角色、多版本并发审批由专业版扩展。
- 任务状态中的 `waiting` 即状态机中的 `WAITING_HUMAN`。

---

## 10. Engine、Workflow、Harness 与 State

这几个概念必须严格分离。

| 组件 | 职责 |
|---|---|
| Plan / Task | 用户请求的业务目标 |
| Workflow | 节点、依赖、分支、并行和循环 |
| Step | 一个可调度执行单元 |
| Engine | 驱动 Workflow 和 Agent |
| Harness | 执行治理和运行时约束 |
| State Manager | 状态转换和并发控制 |
| Checkpoint Store | 保存恢复所需状态 |
| Runtime Adapter | 对接第三方运行框架 |

### 10.1 Execution 状态

建议：

```text
CREATED
  ↓
VALIDATING
  ↓
READY
  ↓
RUNNING
  ↔ WAITING_HUMAN
  ↓
SUCCEEDED / FAILED / CANCELLED / TIMED_OUT
```

### 10.2 Step 状态

```text
PENDING
READY
RUNNING
WAITING_HUMAN
SUCCEEDED
FAILED
SKIPPED
CANCELLED
TIMED_OUT
```

所有状态转换由 State Manager 执行。

状态转换必须具备：

- Revision。
- Idempotency。
- Atomic Transition。
- Event Record。
- Concurrency Control。

### 10.3 Checkpoint

Checkpoint 必须保存：

- Execution ID。
- Workflow ID 和版本。
- 当前 Step。
- 已完成 Step 引用。
- 待执行 Step。
- 必要的 Working State。
- 人工等待信息。
- Budget Usage。
- Runtime Adapter 恢复信息。
- 状态 Revision。

不能盲目序列化整个 Agent Framework Runtime 对象。

### 10.4 异步任务与 NeoTask

Community 的异步任务能力以 NeoTask 为底座，同步入口默认使用 LangGraph 完整编排：

- LangGraph 负责节点编排、回滚、质量审计循环、人工介入与检查点。
- `NativeCommunityPipeline` 保留为显式快速路径，用于窗口规划、跨轮连续性上下文或不需要完整编排的场景。
- `penshot.plan()` 接受 `pipeline="auto" | "langgraph" | "native"`；默认 `auto` 在无窗口参数时使用 LangGraph。


- NeoTask 统一管理任务状态、优先级、队列、存储（memory/sqlite/redis）、批次、取消、重试、恢复与进度上报。
- PenShot 不再维护独立的任务状态机、任务仓储或工作流实例缓存。
- `core/domain/tasks.py` 只保留对外任务状态、优先级与响应模型；`core/domain/plan_stages.py` 保留业务阶段词表。
- `adapters/neotask/` 直接使用 `TaskPool` 提交与执行任务，并负责：
  - 根据业务参数构造任务输入；
  - 通过 `WorkflowFactoryPort` 创建 PenShot 工作流；
  - 把业务阶段映射为 NeoTask 进度消息；
  - 校验回调 URL 的 SSRF 风险；
  - 把工作流结果转换为对外 `TaskResponse`。
- 同步入口 `penshot.plan()` 不依赖 NeoTask；异步入口需要安装 `task` extra。

---

## 11. Context Management

Community 不提供跨项目长期记忆，但必须具备结构化短期上下文管理。

### 11.1 三类 Context

#### Governance Context

包括：

- Execution ID。
- User / Project 权限。
- Tool Permission。
- Budget。
- Deadline。
- Execution Policy。

#### Working Context

包括：

- 当前剧本。
- Scene / Beat。
- Character Registry。
- Asset Registry。
- Visual Bible。
- 当前 Agent 工作结果。
- 待处理问题。

#### Model Input Context

每次 LLM 调用前，由 Context Builder 选择和组装。

不得把 Governance Context、Working Context 和 Model Input Context 混成一个全局 Prompt。

### 11.2 Context Builder

负责：

- 选择必要内容。
- 估算 Token。
- 保留关键约束。
- 删除无关内容。
- 限制上下文长度。
- 记录来源。
- 记录内容版本。

短剧本通常可以使用完整规范化剧本，但必须预留输出和工具调用空间。

---

## 12. Extension SPI

Community 必须向 Pro 提供稳定的扩展接口。

### 12.1 核心 SPI

| SPI | 职责 |
|---|---|
| AgentProvider | Agent 注册 |
| WorkflowProvider | Workflow 注册 |
| ModelProvider | LLM Provider |
| ToolProvider | 工具注册 |
| ValidatorProvider | 校验器扩展 |
| PromptCompilerProvider | Prompt 编译器 |
| RuntimeAdapter | Agent Runtime 适配 |
| CheckpointStore | 状态存储 |
| WorkflowFactoryPort | 按任务创建工作流的工厂 |
| HumanInteractionProvider | 人工交互 |
| ObservabilityExporter | Trace / Metrics 导出 |

本节描述能力族；当前已实现并冻结的端口名、装配优先级与 Stage 契约
以 12.4 与 `engine/ports/registry.py` 为准。`AgentProvider` 等尚未作为
独立端口接线。

### 12.2 扩展原则

- 使用稳定接口。
- 显式声明版本。
- 显式声明能力。
- 显式声明依赖。
- 显式声明权限。
- 显式声明资源预算。
- 不允许插件直接修改 Engine State。
- 不允许插件绕过 Validator。
- 不允许插件破坏公共契约。

### 12.3 Pro 扩展要求

Pro 可以通过这些 SPI 注册：

- Memory Provider。
- Retrieval Provider。
- Summary Provider。
- Knowledge Base Provider。
- Hierarchical Planner。
- Advanced Evaluation Provider。

Community 不需要知道这些 Provider 的内部实现。

### 12.4 端口注册表与 Stage SPI

Community 对 Pro 的扩展面按冻结端口清单管理，不提供任意名字的注入点。
端口声明集中在 `engine/ports/registry.py`，只登记已有真实消费者的端口：

| 端口 | 公共协议 | 消费者 |
|---|---|---|
| `knowledge` | `KnowledgePort` | `CommunityRuntime` / `NativeCommunityPipeline` / LangGraph `WorkflowNodes` |
| `memory` | `MemoryPort` | `CommunityRuntime` / `WorkflowNodes` |
| `cache` | `CachePort` | `CommunityRuntime` / `MultiAgentPipeline` / LLM cache |
| `model_adapter` | `ModelAdapterPort` | `CommunityRuntime` / LangGraph `WorkflowNodes` |
| `planning_engine` | `PlanningEngine` | `sdk.facade.plan` |
| `workflow_factory` | `WorkflowFactoryPort` | `adapters.neotask.TaskFactory` |
| `human_decision` | `HumanDecisionPort` | `adapters.neotask.TaskFactory` |
| `stage_factory` | `StageFactoryPort` | `engine.community.CommunityEngine` |
| `checkpoint_store` | `CheckpointStorePort` | `engine.community.workflow.MultiAgentPipeline` |
| `observability_exporter` | `ObservabilityExporterPort` | `engine.community.workflow.MultiAgentPipeline` |

装配优先级固定为：显式参数 > 插件提供 > 社区默认实现。
插件在 `PluginRegistry.register()` 阶段声明端口，未登记端口名会被直接拒绝，
避免依赖宿主未承诺的内部扩展点。注册表在调用 `ports()` 前先合并清单默认
配置与宿主配置，并通过 `Plugin.configure(config)` 注入，插件可据此决定
提供哪些端口实现。

宿主运行时服务（LLM、知识/记忆实例、模型适配器等）通过
`PluginRegistry(services=PluginServices(...))` 注入。注册顺序固定为
`configure()` → `configure_services()` → `capabilities()` / `ports()`；
服务实例不进入清单配置、不做深拷贝。公共字段只覆盖通用服务，插件私有
服务放在 `PluginServices.extras`，避免公共 SPI 绑定具体版本概念。
`llm`、`execution`、`film_plan_repository` 当前没有插件消费者，因此不登记。
Community 不做向量检索，`embedding` 属于 Pro 内部实现，也不登记为公共端口。

Stage SPI 采用装饰器式契约。宿主先构造社区内置 Stage，再调用
`StageFactoryPort.create(stage, default)`；插件可以包装或替换，但必须保持
同名 Stage 的调用契约：

| StageName | 调用契约 |
|---|---|
| `script_parser` | `process(script)` |
| `shot_segmenter` | `process(parsed)` |
| `video_splitter` | `process(shots, parsed)` |
| `prompt_converter` | `process(fragments, parsed)` |
| `quality_auditor` | `qa_process(instructions)` |
| `continuity_checker` | `check_with_contract` / `check_all_continuity` / `take_snapshot` / `check_style_drift_with_guardian` |
| `continuity_repair_generator` | `generate_repair_params` |
| `style_guardian` | `initialize_style` |
| `asset_generator` | `plan_assets` / `generate_assets` |

调用契约集中声明在 `STAGE_SPECS`，装配时逐项校验。连续性、风格与资产
组件不再由工作流直接硬编码构造，而是和五个核心 Agent 一样经
`CommunityEngine` 交给 `stage_factory` 装饰。

Native 快速路径与 LangGraph 路径都经 `CommunityEngine` 构造 Stage，
因此 `stage_factory` 端口在两条路径上行为一致。插件只依赖
`penshot.engine.ports`，不需要 import `penshot.agents.*` 私有实现。

知识命名空间统一由 `script_namespace(script_id, kind)` 生成，格式为
`script:<script_id>:<kind>`。Community 写入与 Pro 召回必须共用该函数，
避免跨项目命名空间漂移导致知识不可见。

端口、Stage、能力、权限、服务注入与生命周期的完整导航见
[PENSHOT-EXTENSION-INDEX-001.md](PENSHOT-EXTENSION-INDEX-001.md)。

`PortProvider` 同时声明端口实现版本与所需宿主权限。注册时校验版本兼容性，
并检查权限是否已在清单声明；解析端口前校验宿主是否已授权，未授权时抛出
`PluginPermissionError`。版本规则为主版本必须一致、插件次版本不得高于
宿主次版本，否则拒绝激活。

### 12.5 能力声明与协商

社区基础能力以能力矩阵声明，包含稳定 ID、版本、说明与对应 Stage：

| 能力 ID | 版本 | Stage |
|---|---|---|
| `analyzer.script` | 1.0.0 | `script_parser` |
| `analyzer.shot` | 1.0.0 | `shot_segmenter` |
| `converter.fragment` | 1.0.0 | `video_splitter` |
| `prompt.generate` | 1.0.0 | `prompt_converter` |
| `evaluator.quality` | 1.0.0 | `quality_auditor` |
| `evaluator.continuity` | 1.0.0 | `continuity_checker` |

以上为内部分类命名空间的阶段能力，仅用于社区工作流与插件协商。对外宣告使用共享契约业务能力：`script.analysis`、`storyboard.generation`、`video.prompt`。

插件在清单中声明能力与版本。调用方可以通过 `required_capabilities`
提出必需能力，协商规则固定为：

- 插件提供优先于社区基础实现。
- 未指定版本时匹配任意版本；指定版本时按精确版本匹配。
- 插件版本不匹配时回退社区基础实现。
- 仍无法满足时抛出 `CapabilityNegotiationError`，不得静默降级。

协商入口：

- `PluginRegistry.negotiate_capabilities(...)`：面向插件与宿主装配。
- `CommunityRuntime(required_capabilities=...)`：运行时启动时校验。
- `penshot.plan(..., required_capabilities=[...])`：公开同步入口。
- `TaskFactory.submit(required_capabilities=...)` 或
  `ShotConfig.required_capabilities`：异步任务入口，元素为 `id` 或
  `id@version`。提交时立即协商，任务恢复重建工作流时再次协商，
  避免插件能力缺失后静默执行。

能力 ID 属于稳定契约。新增能力视为兼容变更；重命名或移除能力必须
走版本升级与弃用流程。

### 12.6 Pro 核心概念字段契约

Pro 的 Project / Session / InputRevision 只以引用形式进入 `FilmPlan`，
唯一合法位置是 `extensions["penshot.pro"]`，不得写入 `metadata` 或
其他社区命名空间。

| 字段 | 必填 | 说明 |
|---|---|---|
| `contract_version` | 是 | 固定为 `1.0` |
| `project.project_id` | 是 | 项目引用 |
| `session.project_id` | 是 | 必须与项目一致 |
| `session.session_id` | 是 | 会话引用 |
| `input_revision` | 否 | 输入版本引用 |
| `input_revision.revision_id` | 是 | 版本 ID |
| `input_revision.revision_number` | 是 | 从 1 开始递增 |
| `input_revision.input_type` | 是 | 输入类型 |
| `input_revision.change_intent` | 是 | `ADDITION` / `REPLACEMENT` / `CORRECTION` / `SUPPLEMENT` / `DEPRECATION` / `REFERENCE_ONLY` |
| `input_revision.parent_revision_id` | 否 | 父版本 |
| `input_revision.metadata` | 否 | 附加追溯信息 |

社区只拥有线缆契约与引用一致性校验，完整 Project / Session /
InputRevision 状态由 Pro 存储拥有。公共辅助函数
`attach_pro_context()` / `read_pro_context()` 负责写入与读取。

`require_valid_film_plan()` 会校验该命名空间：缺少必填字段、跨项目
引用或携带契约外字段都会被拒绝。插件增强返回的 FilmPlan 同样经过
这一校验，因此 Pro 不能通过增强钩子写入无效字段。

### 12.7 SPI 版本与弃用策略

SPI 版本由 `engine/ports/registry.py` 的 `SPI_VERSION` 统一声明，
每个 `PortSpec` 都携带该版本，插件清单中的 `compatibility.api_version`
表示插件声明支持的 SPI 版本。`PLUGIN_API_VERSION` 必须与 `SPI_VERSION`
保持一致，由契约测试守护。

兼容规则：

- 未声明版本视为不约束。
- 主版本必须一致，跨主版本直接拒绝。
- 插件次版本不得高于宿主次版本；宿主升级次版本后旧插件继续可用。
- 无法解析的版本号视为不兼容，不得静默接受。
- `compatibility.penshot_version` 与 `compatibility.python_version` 使用
  PEP 440 范围声明，在注册期校验；不匹配或无法解析时拒绝激活。
- 运行时版本以安装元数据为准；源码树没有发行元数据时跳过
  `penshot_version` 校验，SPI 版本校验仍然生效。

弃用规则：

- 任何端口、能力或 Stage 在移除前必须先登记 `SpiDeprecation`，
  包含弃用起始版本、计划移除版本与替代项。
- 弃用项至少保留一个次版本的迁移窗口，只在下一个主版本移除。
- 插件注册或解析已弃用端口、或 `CommunityEngine` 构造已弃用 Stage 时，
  宿主输出统一告警（同一进程内只告警一次），不阻断执行。
- 破坏性变更必须提升主版本，并在发布说明中给出迁移指引。

当前 `SPI_DEPRECATIONS` 为空；新增弃用项必须同时补充测试与迁移文档。

#### 12.7.1 1.0 公共 API 冻结面

1.0.0 起，以下导入面视为稳定公共 API。破坏性变更必须提升主版本，
并按 12.7 的弃用策略提供迁移窗口：

- `penshot`：`plan`、`PenshotFunction`、`HttpServer`、`PenshotMCPServer`、
  `ShotConfig`、`ShotLanguage`、`__version__`。
- `penshot.sdk`
- `penshot.core.contracts`
- `penshot.core.domain`
- `penshot.engine.ports`
- `penshot.plugins`

以下包属于实现细节，不属于 1.0 公共契约：`penshot.agents.*`、
`penshot.engine.community.*`、`penshot.providers.*`、`penshot.harness.*`、
`penshot.adapters.*`、`penshot.app.*`。

### 12.8 插件一致性测试与模板

第三方插件使用 `penshot.plugins.testing` 做自检，不依赖 pytest：

- `validate_plugin(plugin, ...)`：失败时抛出 `PluginConformanceError`；
- `conformance_errors(plugin, ...)`：返回全部错误文本；
- `resolve_ports=True` 时额外解析端口，验证工厂与宿主授权。

可运行模板位于 `examples/plugins/minimal_plugin/`，包含最小清单、能力、
受权限约束的端口、`configure` 配置注入与 `configure_services` 宿主服务
注入，并自带 pytest 一致性用例。

### 12.9 插件生命周期与故障隔离

插件激活顺序为：校验 → 配置注入 → 服务注入 → 能力/端口收集 →
`startup()`。任一阶段失败时不得留下部分注册状态。

- 显式 `register()` 保持严格模式：失败回滚并抛出异常；`startup()` 失败
  抛出 `PluginLifecycleError`。
- `register_all(plugins, continue_on_error=True)` 隔离单个插件失败，
  返回 `PluginRegistrationFailure`，其他插件继续注册。
- `unregister(plugin_id)` 移除能力与端口后调用 `shutdown()`；
  `shutdown()` 失败只告警，不破坏注册表一致性。
- `close()` 按注册逆序关闭全部插件，注册表支持上下文管理器。
- 能力、增强钩子与端口工厂的运行期异常仍按契约向上抛出，不静默吞掉；
  故障隔离只作用于批量注册与关闭阶段。

---

## 13. Runtime Adapter

Community 必须提供 Native Runtime 作为基准实现。

第三方框架通过 Adapter 接入。

### 13.1 适配能力

Adapter 至少需要映射：

- Run。
- Resume。
- Cancel。
- Interrupt。
- Checkpoint。
- Execution State。
- Step State。
- Structured Input。
- Structured Output。
- Error。
- Retry。
- Timeout。
- Trace。

### 13.2 框架定位

| 框架 | 建议用途 |
|---|---|
| Native Runtime | Community 默认运行时 |
| LangGraph | 图状态工作流、Checkpoint 和中断 |
| AutoGen | 多 Agent 消息协作 |
| CrewAI | 角色型 Agent 协作 |

这些只是可选实现建议。

最终是否采用某个框架，应由能力匹配、维护成本、许可证、性能和 Adapter Conformance 测试决定。

不得让 Domain 层依赖任何具体框架。

### 13.3 任务运行时契约

任务运行时与执行运行时分离：

- Task Runtime 负责排队、并发、取消、状态、重试、通知与关闭。
- Execution Runtime 负责执行一次规划（`ExecutionPort`）。
- Workflow 负责业务阶段与修复循环。
- FilmPlan 是唯一领域结果，任务状态与领域状态不得混用。

公共 SDK 只依赖 `engine/ports/task.py` 中的 `TaskRuntimePort`，覆盖提交、
状态、结果、等待、取消、批量、队列统计、并发调整与关闭。NeoTask 适配器
是社区默认实现，由 SDK 在未注入运行时时才延迟导入；调用方可以通过
`PenshotFunction(task_runtime=...)` 替换为其他实现。

因此 `import penshot.sdk` 不要求安装 NeoTask，同步 `penshot.plan()` 路径也
不依赖任务运行时。任务状态由运行时拥有，FilmPlan 由规划用例拥有，
两者不得互相写入对方的权威状态。

### 13.4 Harness 扩展点

Community Harness 暴露两个可替换端口，Pro 无需修改工作流实现：

| 端口 | 默认实现 | 职责 |
|---|---|---|
| `checkpoint_store` | `CommunityCheckpointStore` | 创建/释放任务检查点，默认使用内存或 SQLite |
| `observability_exporter` | `NoOpObservabilityExporter` | 导出节点进入/退出与审计指标事件 |

`CheckpointStorePort.create()` 返回满足 `CheckpointPort` 的对象，提供
`get_saver()`、`get_config()` 与 `cleanup_old_checkpoints()`；这样检查点
后端与 LangGraph 具体 saver 解耦。`ObservabilityExporterPort.emit()`
接收带 `task_id`、`script_id` 的结构化事件，导出器异常不得阻断规划。

装配优先级同样是显式参数 > 插件端口 > 社区默认。工作流通过统一日志
通道导出 workflow start/end、节点进入/退出、性能、重试、决策、人工
干预与审计指标事件；Pro 可以据此接入 Trace、Metrics 或外部审计系统。

### 13.5 REST 组合根

REST 应用支持在组合根注入任务运行时：

- `create_app(task_factory=...)` 把实例写入 `app.state.task_factory`；
- 路由通过 `resolve_task_factory` 依赖解析，优先使用注入实例；
- 未注入时回退 `get_task_factory()` 的进程级默认工厂，保持模块级启动入口兼容；
- `init_task_factory(factory=...)` 与 `startup_with_recovery(factory=...)`
  同样接受显式实例，便于测试或嵌入其他宿主。

---

## 14. Model Gateway

所有模型调用应通过统一 Model Gateway。

职责：

- Provider 注册。
- 模型能力发现。
- 模型路由。
- API Key 管理。
- 超时。
- 限流。
- 重试。
- Token 计量。
- 费用估算。
- 请求追踪。
- 结构化输出支持。

Agent 不应直接持有模型供应商密钥。

模型调用应区分：

- Chat Completion。
- Structured Output。
- Embedding（如需要）。
- Tool Calling。
- Model Capability。

Community 默认不要求 Embedding 或 Vector Database。

---

## 15. Observability / Audit / Evaluation

三者必须分开。

### Observability

记录：

- Execution Trace。
- Step Trace。
- Agent Call。
- Tool Call。
- Token。
- Cost。
- Latency。
- Retry。
- Error。

### Audit

记录：

- 谁发起任务。
- 谁修改输入。
- 谁批准人工请求。
- Agent 调用了什么工具。
- 执行基于什么权限。
- 最终结果由谁确认。

### Evaluation

评价：

- Script Coverage。
- Shot Coverage。
- Continuity。
- Prompt Quality。
- Narrative Coherence。
- FilmPlan Completeness。
- Output Contract Compliance。

核心指标：

- Parse Success Rate。
- Schema Pass Rate。
- Continuity Violation Rate。
- Human Intervention Rate。
- Reflection Iterations。
- Regeneration Success Rate。
- Token / Cost per FilmPlan。
- End-to-end Latency。
- Agent Failure Rate。

---

## 16. Security & Resource Governance

必须实现：

1. Tool Allowlist。
2. Least Privilege。
3. Secret Isolation。
4. Prompt Injection 防护。
5. SSRF 防护。
6. 文件路径安全。
7. 最大并行 Agent 数。
8. 最大 Tool Call 次数。
9. 最大 Token。
10. 最大费用。
11. 最大执行时间。
12. 输出安全验证。

外部输入、剧本和检索材料均应作为不可信数据处理。

Agent 不得通过 Prompt 或工具返回值修改自身权限。

---

## 17. 测试策略

### Unit Test

- Domain Model。
- Parser。
- Segmenter。
- Continuity。
- Validator。
- State Transition。
- Budget。

### Integration Test

- Agent Engine。
- Workflow。
- Model Gateway。
- Checkpoint。
- Human Intervention。
- Runtime Adapter。

### Contract Test

- 输入 Schema。
- 输出 Schema。
- Event Contract。
- Execution Contract。
- FilmPlan Contract。

### Agent Evaluation

- 中文剧本。
- 英文剧本。
- 中英混合剧本。
- 多角色剧本。
- 多场景剧本。
- 多动作剧本。
- 高歧义剧本。

### Security Test

- Prompt Injection。
- Tool Permission。
- Secret Leakage。
- SSRF。
- Path Traversal。
- Malformed Output。

---

## 18. Community MVP 验收标准

1.0 验收标准：

1. 可完成目标不超过 2 分钟剧本的端到端镜头规划。
2. 支持 Sequential Pipeline。
3. 支持 Generator / Critic / Revision。
4. 支持有界 Reflection Loop。
5. 支持可中断节点的人工介入。
6. 支持人工响应后恢复原执行实例。
7. 支持 Execution / Step 状态管理。
8. 支持 Checkpoint / Resume / Cancel。
9. 支持统一 Schema / Domain Validator。
10. 支持基础连续性检查。
11. 支持 Model Gateway。
12. 支持 Native Runtime。
13. 支持至少一种外部 Runtime Adapter。
14. 不安装 Pro 时 Community 可以独立运行。
15. Community 不得导入 `penshot_pro`。
16. 所有输出符合 Shared Contracts。

1.x 演进目标，不作为 1.0 验收项：

- Supervisor / Workers。
- Parallel Specialists / 并行专业 Agent 评审。
- Debate / Consensus。

---

## 19. 实施路线

| 阶段 | 工作内容 |
|---|---|
| C0 | 锁定 Shared Contracts 和 FilmPlan Schema |
| C1 | Domain Models 和 Validator |
| C2 | Native Runtime、Engine、State Manager |
| C3 | Parser、Segmenter、Shot Planner |
| C4 | Agent SPI 和 Workflow Runtime |
| C5 | Supervisor / Workers、Parallel Agents（1.x 演进） |
| C6 | Reflection、Self-Correction |
| C7 | Human Intervention、Checkpoint |
| C8 | Continuity Core、Quality Gate |
| C9 | Runtime Adapter 和 Model Gateway |
| C10 | Observability、Evaluation 和发布 |

---

## 20. 最终架构原则

Community 是一个完整的短任务多智能体执行产品。

它解决：

- 如何理解短剧本。
- 如何拆分镜头。
- 如何让多个 Agent 协作。
- 如何自动检查和修复结果。
- 如何通过反思循环提升质量。
- 如何在任意节点进行人工干预。
- 如何确保执行可恢复、可观察、可验证。

Community 不应因为没有长期记忆和高级 RAG 而缺少基础 Agent 治理能力。

**Community 的边界是任务规模和知识管理能力，而不是 Agent 智能水平。**