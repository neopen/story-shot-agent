# PenShot 全局架构设计规范

> 文档编号：PENSHOT-ARCH-001  
> 文档名称：PenShot Global Architecture Specification  
> 文档版本：1.0.0  
> 文档状态：Historical（非 1.0 基线）
> 适用范围：PenShot Community / PenShot Pro  
> 架构模式：One Core, Multiple Editions  
> 主要语言：Python  
> 文档语言：中文

> 说明：本文是拆分前的全局架构草案。Community 1.0 基线以
> [PENSHOT-ARCH-COMMUNITY-001](PENSHOT-ARCH-COMMUNITY-001.md) 为准，
> 专业版文档由专业版仓库维护；本文仅作演进背景参考。

---

## 1. 文档目标

本文定义 PenShot 社区版（Community）和专业版（Pro）的总体技术架构、模块边界、项目结构、依赖关系、执行流程及版本演进原则。

本文是 PenShot 两个版本的全局架构基线，用于：

1. 指导社区版 Core 的开发和重构。
2. 指导专业版在社区版基础上的扩展开发。
3. 明确社区版和专业版的功能边界。
4. 统一两个版本的领域模型、数据结构和输出契约。
5. 约束两个版本之间的代码依赖，避免重复实现和架构分叉。
6. 为 AI 编码代理提供明确的工程边界和实现约束。
7. 确保 PenShot 能够从短剧本规划逐步扩展到长剧本、复杂故事和专业级视频规划。

本文与以下项目规范共同构成 PenShot 的架构约束：

- Agent Harness Architecture Specification
- Step Execution & State Management Specification
- Runtime Adapter Specification
- Plugin Architecture Specification
- Plugin Compatibility Specification
- Enterprise Plugin Integration Specification
- Execution Observability & Evaluation Specification
- License Specification
- Schema Specification

具体文档编号和文件路径以仓库实际治理目录为准。

## 2. 产品定位

### 2.1 PenShot 是什么

PenShot 是一个面向影视和视频制作的智能剧本规划引擎。

它将自然语言剧本转换为结构化、可验证、可执行的镜头规划结果，为后续图像生成、视频生成、音频制作、质量检查和视频剪辑提供标准化输入。

PenShot 的核心职责是：

- 剧本解析与结构化。
- 故事、人物、场景和资产理解。
- 人物、场景、道具及视觉风格一致性管理。
- 故事时间线和状态管理。
- 镜头序列规划。
- 镜头级视觉描述和生成提示词规划。
- 镜头之间的连续性约束。
- 规划结果校验和输出。

PenShot 不负责直接完成整个视频制作过程。

### 2.2 产品链路

```text
                  PenPlot
              故事理解与故事规划
                    |
                    v
                  PenShot
              剧本到镜头规划
                    |
                    v
                  PenGen
              图像与视频生成
                    |
                    v
                  PenDub
              配音与音频制作
                    |
                    v
                  PenFix
              质量检测与修复
                    |
                    v
                  PenClip
              剪辑、合成与导出
```

PenShot 输出标准化 Shot Plan，供后续模块使用。

PenShot 不应直接依赖 PenGen、PenDub、PenFix 或 PenClip 的内部实现。

### 2.3 核心设计原则

| 原则 | 说明 |
|---|---|
| One Core | 两个版本共享同一套核心领域模型 |
| Multiple Editions | 社区版和专业版采用不同的能力组合 |
| Community First | 专业版建立在社区版稳定能力之上 |
| Contract First | 内部模块和外部系统使用明确的数据契约 |
| Deterministic First | 能通过确定性代码完成的工作优先使用确定性代码 |
| Consistency Everywhere | 一致性管理是基础能力，不是专业版专属功能 |
| Progressive Complexity | 根据剧本复杂度逐步启用高级能力 |
| Plugin Extensibility | 高级能力通过扩展接口接入 |
| Dependency Inversion | Core 不依赖具体 Agent 框架或商业实现 |
| Reproducibility | 规划过程应支持版本追踪、状态快照和结果复现 |

## 3. 双版本总体架构

### 3.1 架构模式

PenShot 采用：

**Community Core + Pro Extensions**

社区版提供完整、可独立运行的基础规划引擎。

专业版通过安装私有扩展包，在社区版 Core 的基础上增强规划能力。

```mermaid
flowchart TB
    subgraph Pro["PenShot Pro（私有扩展）"]
        PA["Advanced Agent Harness"]
        PM["Hierarchical Context Manager"]
        PR["Advanced Retrieval / RAG"]
        PP["Professional Planning Strategies"]
        PE["Advanced Evaluation"]
        PD["Dynamic Summary / Reflection"]
        PH["Persistent Story Memory"]
    end

    subgraph Core["PenShot Community Core（公开仓库）"]
        API["Public API / SDK / MCP / REST"]
        RES["Planning Strategy Resolver"]
        PAR["Script Parser"]
        DOM["Core Domain Models"]
        REG["Character / Scene / Asset Registry"]
        STATE["Story State & Timeline"]
        VIS["Visual Bible"]
        REF["Reference Registry"]
        TEMP["Template Registry"]
        IDX["Structured Script Index"]
        CTX["Project Context / Context Builder"]
        PLAN["Sequence & Shot Planner"]
        CON["Continuity Core"]
        VAL["Consistency Validator"]
        OUT["Shot Plan Contract"]
    end

    subgraph External["外部基础设施"]
        LLM["LLM Providers"]
        STORE["Storage Adapter"]
        EMB["Embedding Provider"]
        VDB["Vector Store"]
        TASK["NeoTask Adapter"]
        FLOW["NeoFlow（可选外部编排）"]
    end

    API --> RES
    RES --> PAR
    PAR --> DOM
    DOM --> REG
    DOM --> STATE
    DOM --> VIS
    DOM --> REF
    DOM --> TEMP
    DOM --> IDX
    REG --> CTX
    STATE --> CTX
    VIS --> CTX
    REF --> CTX
    TEMP --> PLAN
    IDX --> CTX
    CTX --> PLAN
    PLAN --> CON
    CON --> VAL
    VAL --> OUT

    PA --> Core
    PM --> Core
    PR --> PM
    PP --> RES
    PE --> VAL
    PD --> PM
    PH --> PM

    Core --> LLM
    Core --> STORE
    Core --> TASK
    PR --> EMB
    PR --> VDB
    TASK -.-> FLOW
```

说明：

1. Pro 通过公开扩展接口调用 Core 能力。
2. Core 不得导入 Pro 的任何模块。
3. Pro 可以增强上下文构建、规划策略、检索和评估。
4. Pro 不得复制一套独立的 Character、Scene、Asset、Story State 等核心领域模型。
5. 外部 LLM、向量数据库和存储系统通过 Adapter 接入。
6. NeoFlow 是外部工作流控制面，不属于 PenShot 的内部依赖。

### 3.2 两个版本的定位

| 能力 | Community | Pro |
|---|---|---|
| 短剧本规划 | 支持 | 支持 |
| 长剧本规划 | 基础能力受限 | 完整支持 |
| 剧本解析 | 支持 | 增强 |
| 人物/场景/资产注册 | 支持 | 共享 Core |
| Visual Bible | 支持 | 共享 Core |
| Story Timeline | 支持 | 增强 |
| Story State | 轻量状态管理 | 持久化、多层状态管理 |
| Template Retrieval | 本地结构化检索 | 增强模板检索 |
| 当前剧本内部检索 | 结构化索引 | 层级检索 + RAG |
| 项目上下文管理 | 内存/基础持久化 | 动态上下文管理 |
| Context Snapshot | 支持 | 增强 |
| Continuity Validation | 支持 | 增强 |
| Shot Planning | 基础规划策略 | 多层专业规划策略 |
| 多 Agent 协作 | 不要求 | 支持 |
| Agent Harness | 轻量执行框架 | 高级 Harness |
| Reflection | 基础纠错 | 多轮反思和再生成 |
| Dynamic Summary | 不要求 | 支持 |
| Parent-Child Retrieval | 不要求 | 支持 |
| Cross-document Retrieval | 不要求 | 支持 |
| 跨项目知识检索 | 不提供 | 授权后可选 |
| Advanced Evaluation | 基础规则校验 | 高级评估 |
| 插件扩展 | 支持基础接口 | 支持企业插件 |
| 标准 Shot Plan 输出 | 支持 | 完全兼容 |

注意：

社区版并不是只能处理简单剧本。它必须具备完整的基础一致性管理和多阶段规划能力。

专业版主要解决复杂度、上下文容量、规划深度、检索能力和执行质量问题。

## 4. 剧本复杂度与规划策略

### 4.1 不应只根据剧本时长划分版本

剧本时长是规划复杂度的参考指标，但不能作为唯一判断条件。

例如：

- 一个 2 分钟剧本可能包含多个角色、复杂动作和多个场景。
- 一个 20 分钟剧本可能只有一个场景和少量角色。
- 一个 2 小时剧本可能存在多条故事线、大量角色和跨场景依赖。

因此，应根据多维指标决定规划策略。

### 4.2 复杂度指标

建议至少评估：

| 指标 | 说明 |
|---|---|
| Duration | 剧本预计时长 |
| Character Count | 人物数量 |
| Scene Count | 场景数量 |
| Asset Count | 道具和其他视觉资产数量 |
| Storyline Count | 故事线数量 |
| Event Count | 关键剧情事件数量 |
| Temporal Span | 故事时间跨度 |
| Cross-scene Dependencies | 跨场景状态依赖数量 |
| Relationship Complexity | 人物关系复杂度 |
| Context Size | 当前规划需要使用的上下文规模 |
| Planning Depth | 规划层级和细化程度 |

### 4.3 规划策略

统一使用 Planning Strategy 接口。

建议定义三种基础策略：

#### Lightweight Strategy

适用：

- 短剧本。
- 单场景或少量场景。
- 人物和资产数量较少。
- 上下文能够在单次项目会话中管理。

主要特点：

- 结构化剧本解析。
- 基础 Story Bible。
- 轻量 Story State。
- 内存结构化索引。
- 多阶段规划。
- 基础一致性校验。
- 一次输入、一次最终输出。

注意：一次输入一次输出不等于一次 LLM 调用。内部可以包含多个确定性处理阶段和多个 LLM 调用。

#### Extended Strategy

适用：

- 中等时长剧本。
- 多场景、多人物。
- 存在跨场景连续性依赖。
- 上下文规模逐渐增大。

主要特点：

- 分段规划。
- 全局摘要。
- 场景级索引。
- 关键事件状态跟踪。
- 分阶段 Context Snapshot。
- 局部重规划。
- 按需检索。

#### Professional Strategy

适用：

- 长剧本。
- 多故事线。
- 多时间线。
- 大量人物和场景。
- 大规模上下文。
- 复杂人物关系及资产状态依赖。

主要特点：

- Hierarchical Planning。
- Hierarchical Context Management。
- Advanced RAG。
- Parent-Child Retrieval。
- Persistent Story Memory。
- Dynamic Summary。
- Multi-Agent Collaboration。
- Reflection / Regeneration。
- Advanced Evaluation。

### 4.4 策略选择

由 Planning Strategy Resolver 统一选择规划策略。

策略选择输入：

```text
PlanningStrategyRequest
├── script_metadata
├── complexity_metrics
├── context_metrics
├── user_selected_strategy
├── edition_capabilities
└── resource_constraints
```

策略选择结果：

```text
PlanningStrategyDecision
├── strategy_id
├── selected_level
├── enabled_capabilities
├── disabled_capabilities
├── reason
└── constraints
```

必须支持：

1. 自动策略选择。
2. 用户手动指定策略。
3. 根据运行资源降级。
4. 根据复杂度升级。
5. 对不支持的能力给出明确提示。
6. 记录策略选择原因。

社区版只能选择其已实现的策略能力。遇到超出能力范围的任务，应明确告知用户限制，而不是静默伪装成专业版执行。

## 5. Community Core 架构

### 5.1 核心模块

社区版必须提供以下基础模块：

```text
PenShot Core
├── Domain
├── Script Parser
├── Registry
├── Story State
├── Visual Bible
├── Reference Management
├── Template Registry
├── Script Index
├── Project Context
├── Planning Engine
├── Continuity Core
├── Validator
├── Schema
└── Public Interfaces
```

### 5.2 Domain

负责定义所有基础领域模型。

包括：

- Project
- Script
- ScriptDocument
- Character
- CharacterRelationship
- Scene
- Asset
- VisualBible
- StoryTimeline
- StoryEvent
- StoryState
- Reference
- Sequence
- Shot
- ContinuityConstraint
- PlanningSession
- ContextSnapshot

约束：

- 领域模型不得依赖具体 Agent 框架。
- 不得依赖向量数据库。
- 不得直接依赖 LLM SDK。
- 不得包含 Pro 专属业务逻辑。
- 领域模型应具有明确的序列化和版本管理机制。

### 5.3 Script Parser

负责将原始剧本解析为结构化数据。

主要功能：

- 文本规范化。
- 剧本结构识别。
- 场景识别。
- 人物识别。
- 对话识别。
- 动作识别。
- 时间和地点识别。
- 剧情事件识别。
- 解析结果校验。

Parser 不应承担最终镜头规划职责。

### 5.4 Registry

负责维护项目中的统一实体注册表。

包括：

```text
Registry
├── CharacterRegistry
├── SceneRegistry
├── AssetRegistry
└── RelationshipRegistry
```

核心原则：

**每个实体只定义一次，后续所有模块通过稳定 ID 引用。**

例如：

```json
{
  "character_id": "char_001",
  "name": "林晓",
  "appearance": {
    "age_range": "25-30",
    "hair": "black",
    "clothing": "white shirt"
  },
  "version": 1
}
```

后续 Shot Plan 不应重复创建人物定义，而应引用：

```json
{
  "character_refs": [
    "char_001"
  ]
}
```

人物的外观变化应通过明确的状态和版本机制管理，不得随意覆盖基础身份信息。

### 5.5 Story State

负责管理故事中的动态状态。

包括：

- 人物状态。
- 人物位置。
- 人物服装。
- 人物持有物。
- 场景状态。
- 道具状态。
- 关键事件状态。
- 时间线状态。

必须区分：

1. 静态身份信息。
2. 动态剧情状态。
3. 视觉呈现状态。
4. 镜头执行状态。

例如，人物身份不会因为换装而改变，但服装状态会发生变化。

状态更新必须有来源、时间点和版本记录。

### 5.6 Visual Bible

负责维护整个项目的视觉规范。

包括：

- Global Visual Style。
- Color Palette。
- Lighting Style。
- Camera Language。
- Rendering Style。
- Character Visual Rules。
- Scene Visual Rules。
- Motion Style。

Visual Bible 是跨阶段一致性的基础约束。

所有镜头规划都必须能够引用适用的 Visual Bible 规则。

### 5.7 Reference Registry

负责统一管理参考素材。

包括：

- 人物参考图。
- 场景参考图。
- 道具参考图。
- 构图参考图。
- 风格参考图。
- 前序镜头参考。
- 用户上传素材。

每个 Reference 必须包含：

- 唯一 ID。
- 类型。
- 所属项目。
- 关联实体。
- 文件或资源定位。
- 版本。
- 来源。
- 使用限制。
- 元数据。

社区版可以使用本地文件、文件路径和基础资源适配器。

专业版可以增加语义检索和高级参考素材匹配。

### 5.8 Template Registry

负责管理规划模板和可复用的结构化模板。

包括：

- Script Parsing Templates。
- Story Analysis Templates。
- Visual Bible Templates。
- Sequence Planning Templates。
- Shot Planning Templates。
- Camera Movement Templates。
- Shot Composition Templates。
- Continuity Templates。

模板检索是两个版本的基础能力。

社区版使用本地结构化模板注册表，支持：

- 标签匹配。
- 类型匹配。
- 条件匹配。
- 优先级匹配。
- 版本匹配。

专业版可以增加语义检索和模板推荐，但不得改变模板的基础数据结构。

### 5.9 Script Index

负责建立当前剧本的结构化索引。

社区版必须支持剧本内部查询，不得将“不使用 RAG”理解为“不需要检索”。

基础索引包括：

- Scene Index。
- Character Index。
- Asset Index。
- Event Index。
- Timeline Index。
- Relationship Index。
- Shot Reference Index。

社区版使用内存结构化索引，必要时可以通过基础存储适配器持久化。

专业版在此基础上增加：

- Hierarchical Index。
- Parent-Child Index。
- Semantic Index。
- Cross-document Index。

### 5.10 Project Context

负责维护规划过程所需的项目上下文。

核心结构：

```text
ProjectContext
├── ProjectMetadata
├── ScriptSnapshot
├── CharacterRegistry
├── SceneRegistry
├── AssetRegistry
├── RelationshipRegistry
├── VisualBible
├── StoryTimeline
├── StoryState
├── ReferenceRegistry
├── TemplateContext
├── ScriptIndex
├── ContinuityConstraints
└── ContextVersion
```

Context Builder 根据当前任务构建所需上下文。

例如，规划某个镜头时，不应将整个剧本和所有人物资料无差别地交给 LLM，而应提取：

- 当前场景。
- 当前人物。
- 当前人物状态。
- 相关道具。
- 前序镜头状态。
- 相关视觉规则。
- 适用的连续性约束。

社区版可以使用确定性规则和结构化查询实现。

专业版可以通过 Context Manager、RAG 和 Dynamic Summary 增强。

### 5.11 Planning Engine

负责将结构化故事信息转化为镜头计划。

主要阶段：

```text
Script Parsing
    |
    v
Story Understanding
    |
    v
Entity Registration
    |
    v
Timeline Construction
    |
    v
Visual Bible Construction
    |
    v
Sequence Planning
    |
    v
Shot Planning
    |
    v
Continuity Validation
    |
    v
Shot Plan Output
```

Planning Engine 应使用统一的阶段执行接口。

每个阶段应明确：

- 输入模型。
- 输出模型。
- 前置条件。
- 依赖上下文。
- 状态变更。
- 校验规则。
- 错误处理策略。

### 5.12 Continuity Core

一致性管理属于 Community Core 的基础能力。

至少包含：

```text
ContinuityCore
├── IdentityManager
├── StateManager
├── ConstraintManager
├── ReferenceManager
├── ContextResolver
└── ContinuityValidator
```

重点检查：

- 人物身份一致性。
- 人物外观一致性。
- 服装状态一致性。
- 道具持有状态一致性。
- 场景空间一致性。
- 人物位置一致性。
- 动作连续性。
- 时间线一致性。
- 镜头之间的视觉连续性。

一致性管理不能仅依赖 Prompt。

必须结合结构化实体、状态、引用、约束和确定性校验。

### 5.13 Consistency Validator

负责对各阶段产物进行校验。

至少包括：

1. Schema Validation。
2. Entity Reference Validation。
3. State Validation。
4. Timeline Validation。
5. Visual Constraint Validation。
6. Continuity Validation。
7. Planning Completeness Validation。

校验结果应包含：

```text
ValidationReport
├── status
├── errors
├── warnings
├── violations
├── affected_entities
├── affected_shots
└── suggested_actions
```

社区版必须能够独立完成基础校验。

专业版可以提供更高级的评估和自动修复策略。

## 6. Pro Extensions 架构

### 6.1 专业版定位

专业版不是另一个 PenShot Core。

它是建立在 Community Core 之上的高级能力扩展层。

Pro 不应复制 Community Core 的领域模型、状态管理和基础规划流程。

### 6.2 Pro 核心模块

```text
PenShot Pro
├── Advanced Harness
├── Context Management
├── Memory Management
├── Advanced Retrieval
├── Hierarchical Planning
├── Agent Collaboration
├── Reflection Engine
├── Dynamic Summary
├── Advanced Evaluation
└── Enterprise Plugins
```

### 6.3 Advanced Harness

负责专业版复杂 Agent 工作流的执行。

包括：

- Agent Lifecycle。
- Step Execution。
- Execution State。
- Context Injection。
- Tool Routing。
- Retry Policy。
- Checkpoint。
- Reflection。
- Evaluation。
- Failure Recovery。

专业版可以使用 LangGraph、AutoGen 或其他框架，但这些框架必须被封装在 Pro 的 Runtime Adapter 中。

不能让 Core 的领域模型直接依赖某个第三方 Agent 框架。

### 6.4 Context Management

专业版上下文管理负责处理长剧本和复杂规划。

建议采用分层结构：

```text
Context Management
├── Global Context
│   ├── Project Metadata
│   ├── Story Bible
│   └── Global Visual Bible
│
├── Structural Context
│   ├── Act
│   ├── Sequence
│   ├── Scene
│   └── Shot
│
├── Entity Context
│   ├── Character
│   ├── Scene
│   ├── Asset
│   └── Relationship
│
├── State Context
│   ├── Current Story State
│   ├── Historical State
│   └── Event History
│
├── Working Context
│   ├── Current Task
│   ├── Retrieved References
│   └── Recent Planning Results
│
└── Summary Context
    ├── Global Summary
    ├── Sequence Summary
    └── Scene Summary
```

不同层次的数据应具有不同的生命周期和更新策略。

不能把所有上下文都存入向量数据库。

### 6.5 Memory Management

专业版记忆系统主要用于管理长时间、多阶段规划所需的信息。

建议区分：

| 类型 | 内容 | 主要存储形式 |
|---|---|---|
| Project Memory | 项目级核心事实 | 结构化数据库 |
| Story Memory | 故事事件和状态历史 | 结构化数据库 |
| Entity Memory | 人物、场景、资产信息 | Registry / Database |
| Episodic Memory | 阶段执行和历史决策 | Execution History |
| Semantic Memory | 可检索的语义知识 | 可选向量索引 |
| Working Memory | 当前阶段工作上下文 | 内存 / Cache |
| Summary Memory | 动态摘要 | 版本化文档 |

记忆系统不能替代 Core 的 Story State。

Story State 是领域事实和状态管理机制。

Memory Management 是上下文组织、历史查询和信息召回机制。

### 6.6 Advanced Retrieval

专业版支持：

- Semantic Retrieval。
- Hybrid Retrieval。
- Parent-Child Retrieval。
- Hierarchical Retrieval。
- Cross-document Retrieval。
- Context-aware Retrieval。

推荐的检索处理流程：

```text
Retrieval Request
      |
      v
Query Analysis
      |
      v
Retrieval Strategy
      |
      v
Candidate Retrieval
      |
      v
Metadata Filtering
      |
      v
Reranking
      |
      v
Context Assembly
      |
      v
Source Attribution
```

RAG 必须返回来源信息。

检索结果不能直接覆盖原始剧本事实或人工确认的状态。

### 6.7 Hierarchical Planning

专业版支持层级化规划：

```text
Project
  |
  +-- Act
       |
       +-- Sequence
             |
             +-- Scene
                   |
                   +-- Shot
```

各级规划应分别维护：

- 输入上下文。
- 输出结果。
- 状态版本。
- 来源引用。
- 约束。
- 校验报告。

上层规划结果作为下层规划的约束，而不是简单地将全部上层文本复制到下层 Prompt。

### 6.8 Agent Collaboration

专业版允许多个 Agent 协作。

例如：

```text
Planning Supervisor
       |
       +-- Story Analyst
       |
       +-- Continuity Analyst
       |
       +-- Visual Planner
       |
       +-- Shot Planner
       |
       +-- Quality Reviewer
```

Agent 负责分析和规划，不直接拥有领域数据的最终修改权。

关键状态更新必须通过 Core 提供的领域服务完成。

Agent 之间应通过明确的输入输出模型交换信息。

禁止依赖 Agent 内部对话历史作为唯一事实来源。

### 6.9 Reflection & Regeneration

专业版支持：

- Planning Reflection。
- Error Analysis。
- Targeted Regeneration。
- Context Rebuild。
- Constraint Re-evaluation。
- Retry with Feedback。

重生成应尽可能限制在受影响的规划节点。

不能因为一个镜头校验失败就默认重新生成整部剧本的所有镜头。

### 6.10 Advanced Evaluation

专业版可以提供：

- 多维质量评分。
- 语义一致性评估。
- 复杂人物关系评估。
- 长时间线一致性评估。
- 规划质量评估。
- 结果可追溯性评估。
- 多模型交叉评估。

所有高级评估仍需遵循统一的 ValidationReport 数据契约。

## 7. 两个版本的项目结构

### 7.1 仓库组织策略

推荐使用 GitLab 式分离：

```text
GitHub / GitLab
│
├── story-shot-agent       # 公开仓库
│
├── penshot-pro            # 私有仓库
│
└── helptenx-shared-contracts
                          # 共享契约仓库
```

其中：

- `story-shot-agent`：社区版，包含完整 Core。
- `penshot-pro`：专业版私有扩展。
- `helpenx-shared-contracts`：跨语言、跨模块共享契约。

专业版通过依赖已发布的社区版包进行开发和运行。

不要将专业版代码直接复制到社区版仓库。

### 7.2 Community 项目结构

建议公开仓库采用以下结构：

```text
story-shot-agent/
│
├── AGENTS.md
├── README.md
├── LICENSE
├── pyproject.toml
├── CHANGELOG.md
├── CONTRIBUTING.md
├── SECURITY.md
│
├── docs/
│   ├── architecture/
│   │   ├── global-architecture.md
│   │   ├── core-architecture.md
│   │   ├── domain-model.md
│   │   ├── planning-pipeline.md
│   │   └── dependency-rules.md
│   │
│   ├── specifications/
│   │   ├── domain-specification.md
│   │   ├── planning-specification.md
│   │   ├── continuity-specification.md
│   │   ├── context-specification.md
│   │   └── output-specification.md
│   │
│   ├── guides/
│   │   ├── installation.md
│   │   ├── quickstart.md
│   │   ├── sdk.md
│   │   ├── mcp.md
│   │   ├── rest-api.md
│   │   └── plugin-development.md
│   │
│   └── governance/
│       ├── versioning.md
│       ├── compatibility.md
│       └── contribution-policy.md
│
├── src/
│   └── penshot/
│       │
│       ├── __init__.py
│       ├── version.py
│       │
│       ├── core/
│       │   ├── __init__.py
│       │   ├── config.py
│       │   ├── exceptions.py
│       │   └── lifecycle.py
│       │
│       ├── domain/
│       │   ├── project/
│       │   ├── script/
│       │   ├── character/
│       │   ├── scene/
│       │   ├── asset/
│       │   ├── relationship/
│       │   ├── timeline/
│       │   ├── state/
│       │   ├── reference/
│       │   ├── visual/
│       │   ├── sequence/
│       │   ├── shot/
│       │   └── planning/
│       │
│       ├── schemas/
│       │   ├── project.py
│       │   ├── script.py
│       │   ├── character.py
│       │   ├── scene.py
│       │   ├── asset.py
│       │   ├── state.py
│       │   ├── timeline.py
│       │   ├── context.py
│       │   └── shot_plan.py
│       │
│       ├── parser/
│       │   ├── base.py
│       │   ├── script_parser.py
│       │   ├── structure_extractor.py
│       │   └── normalizer.py
│       │
│       ├── registry/
│       │   ├── character_registry.py
│       │   ├── scene_registry.py
│       │   ├── asset_registry.py
│       │   ├── relationship_registry.py
│       │   └── registry_service.py
│       │
│       ├── state/
│       │   ├── story_state.py
│       │   ├── state_manager.py
│       │   ├── state_transition.py
│       │   └── event_history.py
│       │
│       ├── visual/
│       │   ├── visual_bible.py
│       │   ├── style_manager.py
│       │   └── visual_constraints.py
│       │
│       ├── references/
│       │   ├── reference_registry.py
│       │   ├── reference_resolver.py
│       │   └── adapters/
│       │
│       ├── templates/
│       │   ├── template_registry.py
│       │   ├── template_matcher.py
│       │   └── models.py
│       │
│       ├── indexing/
│       │   ├── script_index.py
│       │   ├── scene_index.py
│       │   ├── entity_index.py
│       │   └── query_service.py
│       │
│       ├── context/
│       │   ├── project_context.py
│       │   ├── context_builder.py
│       │   ├── context_resolver.py
│       │   ├── context_snapshot.py
│       │   └── context_version.py
│       │
│       ├── planning/
│       │   ├── engine.py
│       │   ├── pipeline.py
│       │   ├── strategy.py
│       │   ├── strategy_resolver.py
│       │   ├── stages/
│       │   │   ├── story_analysis.py
│       │   │   ├── timeline_planning.py
│       │   │   ├── visual_planning.py
│       │   │   ├── sequence_planning.py
│       │   │   └── shot_planning.py
│       │   └── strategies/
│       │       ├── lightweight.py
│       │       └── extended.py
│       │
│       ├── continuity/
│       │   ├── identity_manager.py
│       │   ├── state_manager.py
│       │   ├── constraint_manager.py
│       │   ├── continuity_engine.py
│       │   └── continuity_checker.py
│       │
│       ├── validation/
│       │   ├── schema_validator.py
│       │   ├── reference_validator.py
│       │   ├── state_validator.py
│       │   ├── timeline_validator.py
│       │   ├── continuity_validator.py
│       │   └── report.py
│       │
│       ├── llm/
│       │   ├── base.py
│       │   ├── provider.py
│       │   ├── model_registry.py
│       │   └── adapters/
│       │
│       ├── execution/
│       │   ├── pipeline_executor.py
│       │   ├── step_executor.py
│       │   ├── execution_context.py
│       │   └── checkpoint.py
│       │
│       ├── runtime/
│       │   ├── interfaces.py
│       │   ├── local_runtime.py
│       │   └── adapters/
│       │
│       ├── storage/
│       │   ├── interfaces.py
│       │   ├── memory/
│       │   └── adapters/
│       │
│       ├── plugins/
│       │   ├── interfaces.py
│       │   ├── registry.py
│       │   └── loader.py
│       │
│       ├── output/
│       │   ├── shot_plan_builder.py
│       │   ├── serializer.py
│       │   └── exporters/
│       │
│       ├── api/
│       │   ├── sdk/
│       │   ├── mcp/
│       │   └── rest/
│       │
│       └── integrations/
│           └── neotask/
│
├── templates/
│   ├── script/
│   ├── story/
│   ├── visual/
│   ├── sequence/
│   └── shot/
│
├── examples/
│   ├── short-script/
│   ├── multi-scene/
│   └── sdk/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── architecture/
│   └── fixtures/
│
└── scripts/
    ├── validate_schemas.py
    ├── validate_contracts.py
    └── check_architecture.py
```

说明：

1. 上述是目标结构，不要求一次性创建全部目录。
2. 现有仓库应优先保留可复用代码，再按模块逐步迁移。
3. `schemas/` 中的模型应与正式输出契约保持一致。
4. `runtime/` 负责本地执行抽象，不应承担专业版 Harness 的职责。
5. `integrations/neotask/` 负责 NeoTask 适配，不应让领域模型依赖 NeoTask。
6. `api/` 只负责对外接口，不应在 API 层实现业务规划逻辑。

### 7.3 Pro 项目结构

专业版独立私有仓库：

```text
penshot-pro/
│
├── AGENTS.md
├── README.md
├── LICENSE
├── pyproject.toml
├── CHANGELOG.md
│
├── docs/
│   ├── architecture/
│   │   ├── pro-architecture.md
│   │   ├── core-integration.md
│   │   ├── context-management.md
│   │   ├── memory-architecture.md
│   │   ├── retrieval-architecture.md
│   │   └── agent-architecture.md
│   │
│   ├── specifications/
│   │   ├── professional-planning.md
│   │   ├── hierarchical-planning.md
│   │   ├── memory-specification.md
│   │   ├── rag-specification.md
│   │   └── evaluation-specification.md
│   │
│   └── integration/
│       ├── community-compatibility.md
│       ├── plugin-development.md
│       └── deployment.md
│
├── src/
│   └── penshot_pro/
│       │
│       ├── __init__.py
│       ├── version.py
│       │
│       ├── bootstrap/
│       │   ├── application.py
│       │   ├── configuration.py
│       │   └── capability_registration.py
│       │
│       ├── harness/
│       │   ├── agent_runtime.py
│       │   ├── agent_registry.py
│       │   ├── workflow_executor.py
│       │   ├── step_executor.py
│       │   ├── state_manager.py
│       │   ├── checkpoint_manager.py
│       │   ├── retry_manager.py
│       │   └── adapters/
│       │
│       ├── context/
│       │   ├── context_manager.py
│       │   ├── context_assembler.py
│       │   ├── context_compressor.py
│       │   ├── context_window_manager.py
│       │   ├── hierarchical_context.py
│       │   └── adapters/
│       │
│       ├── memory/
│       │   ├── memory_manager.py
│       │   ├── project_memory.py
│       │   ├── story_memory.py
│       │   ├── episodic_memory.py
│       │   ├── semantic_memory.py
│       │   ├── working_memory.py
│       │   ├── summary_memory.py
│       │   └── adapters/
│       │
│       ├── retrieval/
│       │   ├── retrieval_engine.py
│       │   ├── query_analyzer.py
│       │   ├── hybrid_retriever.py
│       │   ├── semantic_retriever.py
│       │   ├── parent_child_retriever.py
│       │   ├── hierarchical_retriever.py
│       │   ├── reranker.py
│       │   └── adapters/
│       │
│       ├── planning/
│       │   ├── professional_strategy.py
│       │   ├── hierarchical_planner.py
│       │   ├── act_planner.py
│       │   ├── sequence_planner.py
│       │   ├── scene_planner.py
│       │   └── dependency_resolver.py
│       │
│       ├── agents/
│       │   ├── supervisor/
│       │   ├── story_analyst/
│       │   ├── continuity_analyst/
│       │   ├── visual_planner/
│       │   ├── shot_planner/
│       │   └── quality_reviewer/
│       │
│       ├── reflection/
│       │   ├── reflection_engine.py
│       │   ├── error_analyzer.py
│       │   ├── regeneration_planner.py
│       │   └── feedback_manager.py
│       │
│       ├── summarization/
│       │   ├── dynamic_summarizer.py
│       │   ├── global_summary.py
│       │   ├── sequence_summary.py
│       │   └── scene_summary.py
│       │
│       ├── evaluation/
│       │   ├── evaluation_engine.py
│       │   ├── semantic_evaluator.py
│       │   ├── continuity_evaluator.py
│       │   ├── planning_evaluator.py
│       │   └── scoring.py
│       │
│       ├── persistence/
│       │   ├── repositories/
│       │   ├── migrations/
│       │   └── adapters/
│       │
│       ├── plugins/
│       │   ├── enterprise/
│       │   ├── retrieval/
│       │   ├── evaluation/
│       │   └── integrations/
│       │
│       └── integrations/
│           ├── neotask/
│           └── neoflow/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── compatibility/
│   ├── evaluation/
│   └── fixtures/
│
└── scripts/
    ├── validate_core_compatibility.py
    └── run_evaluation.py
```

说明：

1. Pro 不得包含重复的 Core Domain Models。
2. Pro 的规划结果必须使用社区版标准输出模型。
3. Pro 可以拥有自己的 Agent、Harness、Memory 和 Retrieval 实现。
4. Pro 的所有扩展能力必须能够独立测试。
5. Pro 不得通过修改社区版源码来实现商业功能。
6. Pro 的内部模块不得成为社区版的隐式运行依赖。

### 7.4 共享代码策略

两个版本之间共享代码的优先级：

| 内容 | 共享方式 |
|---|---|
| Core Domain Models | Community 包 |
| Schema / 输出模型 | Community 包及 Shared Contracts |
| Planning 基础接口 | Community 包 |
| Continuity Core | Community 包 |
| Template Registry | Community 包 |
| Script Index 基础接口 | Community 包 |
| Plugin Interfaces | Community 包 |
| Agent Harness | Pro 私有实现 |
| Advanced Retrieval | Pro 私有实现 |
| Advanced Memory | Pro 私有实现 |
| Professional Planning | Pro 私有实现 |
| Enterprise Plugins | Pro 私有实现 |

原则：**共享的是稳定能力和接口，不是通过复制代码来共享实现。**

## 8. 模块依赖关系

### 8.1 Community 依赖方向

```mermaid
flowchart TD
    API["API / SDK / MCP / REST"]
    APP["Application / Planning Engine"]
    DOMAIN["Domain Models"]
    SERVICE["Domain Services"]
    PORT["Ports / Interfaces"]
    ADAPTER["Adapters"]
    EXT["External Providers"]

    API --> APP
    APP --> SERVICE
    APP --> DOMAIN
    SERVICE --> DOMAIN
    SERVICE --> PORT
    ADAPTER --> PORT
    ADAPTER --> EXT
```

依赖规则：

1. API 依赖 Application。
2. Application 依赖 Domain 和服务接口。
3. Domain 不依赖 API。
4. Domain 不依赖外部 SDK。
5. Adapter 实现接口，不反向侵入领域模型。
6. LLM、Storage、NeoTask 等外部能力通过 Adapter 接入。

### 8.2 Pro 依赖方向

```mermaid
flowchart TD
    PRO["PenShot Pro"]
    EXT["Community Extension Interfaces"]
    CORE["PenShot Community Core"]
    MODEL["Core Domain Models"]
    INFRA["External Infrastructure"]

    PRO --> EXT
    EXT --> CORE
    PRO --> MODEL
    PRO --> INFRA
```

具体要求：

- Pro 可以依赖 Community。
- Community 不得依赖 Pro。
- Pro 不得依赖 Community 的私有实现细节。
- Pro 只能通过稳定公开 API、Service、Port 和 Plugin Interface 扩展。
- Pro 不得直接修改 Core 内部对象绕过领域服务。

### 8.3 禁止的依赖关系

```text
禁止：

Community -> Pro
Core Domain -> LangGraph
Core Domain -> AutoGen
Core Domain -> Vector Database
Core Domain -> NeoTask
Core Domain -> NeoFlow
Core Domain -> PenGen
Core Domain -> PenFix

Pro -> Community Private Internal Module
```

### 8.4 依赖倒置

例如，Core 定义：

```python
class ContextProvider:
    def build_context(self, request):
        raise NotImplementedError
```

社区版提供：

```python
class BasicContextProvider(ContextProvider):
    ...
```

专业版提供：

```python
class AdvancedContextProvider(ContextProvider):
    ...
```

规划引擎只依赖 `ContextProvider` 抽象，不关心具体使用哪个实现。

同样的原则适用于：

- RetrievalProvider。
- MemoryProvider。
- PlanningStrategy。
- EvaluationProvider。
- ExecutionRuntime。
- StorageProvider。

## 9. Pro 与 Community 的集成机制

### 9.1 集成方式

推荐：

**Python Package Dependency + Plugin Registration**

社区版发布标准 Python 包。

专业版依赖社区版已发布版本。

例如：

```toml
[project]
name = "penshot-pro"
dependencies = [
    "penshot>=0.5.0,<0.6.0"
]
```

以上仅为依赖关系示例。正式版本范围必须与实际发布的 Community 版本和兼容性政策一致。

### 9.2 插件注册

Pro 在启动时注册高级实现：

```python
from penshot.interfaces import (
    ContextProvider,
    PlanningStrategy,
    EvaluationProvider,
)

from penshot_pro.context import AdvancedContextProvider
from penshot_pro.planning import ProfessionalStrategy
from penshot_pro.evaluation import AdvancedEvaluationProvider


def register_pro_capabilities(registry):
    registry.register(
        ContextProvider,
        AdvancedContextProvider(),
    )

    registry.register(
        PlanningStrategy,
        ProfessionalStrategy(),
        name="professional",
    )

    registry.register(
        EvaluationProvider,
        AdvancedEvaluationProvider(),
    )
```

实际实现应使用正式定义的 Plugin Registry 和接口，不得为适配此示例而创建重复接口。

### 9.3 能力发现

Pro 启动时应向 Core 注册可用能力。

例如：

```json
{
  "edition": "professional",
  "capabilities": [
    "hierarchical_planning",
    "advanced_context",
    "advanced_retrieval",
    "persistent_memory",
    "agent_collaboration",
    "dynamic_summary",
    "advanced_evaluation"
  ]
}
```

Community 启动时只能报告其实际具备的能力。

能力声明必须与实际实现一致。

### 9.4 统一规划入口

两个版本应共享同一个对外规划入口。

概念示例：

```python
result = penshot.plan(
    script=script,
    strategy="auto",
)
```

Community：

```text
plan()
  -> Planning Strategy Resolver
  -> Lightweight / Extended Strategy
  -> Community Core
  -> Shot Plan
```

Pro：

```text
plan()
  -> Planning Strategy Resolver
  -> Professional Strategy
  -> Pro Harness
  -> Advanced Context / Retrieval
  -> Community Core Services
  -> Shot Plan
```

调用者不需要了解内部使用了多少 Agent 或多少次 LLM 调用。

## 10. 数据与契约设计

### 10.1 统一数据模型

两个版本必须共享：

- Project。
- Script。
- Character。
- Scene。
- Asset。
- Relationship。
- StoryTimeline。
- StoryState。
- VisualBible。
- Reference。
- Sequence。
- Shot。
- ContinuityConstraint。
- ShotPlan。

Pro 可以增加自己的内部模型，但不能破坏社区版模型的语义。

### 10.2 统一输出契约

PenShot 最终输出统一的 Shot Plan Contract。

建议包含：

```text
ShotPlan
├── metadata
│   ├── project_id
│   ├── plan_id
│   ├── schema_version
│   ├── planner_version
│   └── strategy
│
├── story_context
│   ├── story_summary
│   ├── timeline
│   └── visual_bible_ref
│
├── entities
│   ├── characters
│   ├── scenes
│   └── assets
│
├── sequences
│   └── scenes
│       └── shots
│           ├── shot_id
│           ├── duration
│           ├── composition
│           ├── camera
│           ├── action
│           ├── dialogue
│           ├── character_refs
│           ├── scene_ref
│           ├── asset_refs
│           ├── reference_refs
│           ├── visual_prompt
│           └── continuity_constraints
│
├── validation
│   ├── status
│   ├── errors
│   └── warnings
│
└── provenance
    ├── source_references
    ├── context_version
    ├── planning_history
    └── generated_at
```

具体字段及约束由正式 Schema Specification 定义。

### 10.3 来源优先级

一致性管理必须明确数据来源的优先级：

1. 原始剧本明确事实。
2. 用户人工确认的事实或状态。
3. 由已确认事实和确定性规则推导的状态。
4. LLM 推断。
5. 检索系统召回的外部参考信息。

低优先级信息不得静默覆盖高优先级事实。

LLM 推断应保留来源和置信信息。

检索结果只能作为参考，不能直接成为项目事实。

### 10.4 版本与快照

每次重要规划阶段应记录：

- Script Version。
- Project Context Version。
- Registry Version。
- Story State Version。
- Visual Bible Version。
- Planning Strategy Version。
- Output Schema Version。

支持：

- Context Snapshot。
- Planning Checkpoint。
- 局部重规划。
- 变更影响分析。
- 历史结果追溯。

## 11. 一致性与状态管理流程

### 11.1 基础一致性流程

```text
Original Script
      |
      v
Structured Parsing
      |
      v
Entity Registration
      |
      v
Initial Story State
      |
      v
Visual Bible
      |
      v
Context Snapshot
      |
      v
Sequence Planning
      |
      v
Shot Planning
      |
      v
State Transition
      |
      v
Continuity Validation
      |
      v
Updated Context Snapshot
```

每个阶段应明确是否允许修改状态。

### 11.2 状态修改约束

Agent 不得直接修改核心状态存储。

推荐：

```text
Agent Analysis
     |
     v
Proposed State Change
     |
     v
Domain Service
     |
     v
Rule Validation
     |
     v
State Commit
     |
     v
New Context Version
```

所有关键状态变更必须经过领域服务和校验机制。

### 11.3 变更影响分析

当剧本或人物信息发生变化时，应能够判断：

- 哪些场景受影响。
- 哪些人物状态受影响。
- 哪些镜头需要重新规划。
- 哪些引用需要更新。
- 哪些校验结果已经失效。

社区版提供基础影响分析。

专业版可以利用依赖图、层级索引和高级检索增强分析能力。

## 12. LLM 与外部基础设施

### 12.1 LLM Provider

两个版本都必须支持用户自行配置 LLM Provider。

Core 通过统一接口调用模型。

```text
LLM Provider Interface
       |
       +-- OpenAI Compatible
       |
       +-- Anthropic
       |
       +-- Gemini
       |
       +-- Local Model
       |
       +-- Other Providers
```

具体 Provider 根据实际维护情况逐步接入。

要求：

- 不将某个 LLM 供应商写死在领域模型中。
- 支持模型能力声明。
- 支持结构化输出。
- 支持超时和重试。
- 支持 Token 使用统计。
- 支持模型调用追踪。
- 支持用户配置和密钥保护。

### 12.2 存储

社区版：

- 内存存储。
- 本地文件存储。
- 基础存储 Adapter。

专业版：

- 持久化项目存储。
- 结构化状态历史。
- 检索索引。
- 任务执行历史。
- 可选向量数据库。

向量数据库不是 Core 的强制依赖。

### 12.3 NeoTask

NeoTask 是 PenShot 的任务执行适配层。

主要负责：

- 任务提交。
- 任务排队。
- 任务状态。
- 进度报告。
- 取消。
- 重试。
- 执行记录。
- 通知。

PenShot 不应重复实现完整任务队列系统。

NeoTask 可以被嵌入 PenShot 执行环境，但其接口应通过 Adapter 隔离。

### 12.4 NeoFlow

NeoFlow 是外部工作流控制面。

它可以负责：

- 多服务任务编排。
- 跨 Agent 工作流。
- 长时间任务协调。
- 服务健康监控。
- 故障恢复。
- 人工介入流程。

PenShot 不直接依赖 NeoFlow 才能完成本地规划。

当部署在 HelpenX 平台中时，可以由 NeoFlow 通过消息总线调度 PenShot 相关任务。

PenShot 与 NeoFlow 的通信应遵循 HelpenX Shared Contracts，不应形成内部直接调用依赖。

## 13. 部署与安装模式

### 13.1 Community 安装

```bash
pip install penshot
```

用户可以独立使用：

- Python SDK。
- MCP。
- REST API。
- 本地执行环境。

具体安装方式以正式发布配置为准。

### 13.2 Pro 安装

专业版使用私有 Python Wheel。

```bash
pip install penshot-pro \
  --extra-index-url <AUTHORIZED_PACKAGE_INDEX>
```

专业版依赖兼容版本的 Community 包。

商业授权验证应由独立授权模块负责，不能将授权逻辑散布在 Core 领域代码中。

### 13.3 运行模式

| 模式 | Community | Pro |
|---|---|---|
| 本地 Python SDK | 支持 | 支持 |
| 本地 CLI | 可选 | 可选 |
| MCP Server | 支持 | 支持 |
| REST API | 支持 | 支持 |
| 桌面端集成 | 支持 | 支持 |
| 私有化部署 | 视发行方式 | 支持 |
| 长任务执行 | NeoTask Adapter | NeoTask + Pro Harness |
| 外部工作流 | 可选 NeoFlow | 可选 NeoFlow |

## 14. 依赖管理与第三方框架

### 14.1 Community 最小依赖原则

社区版应保持轻量。

基础依赖主要包括：

- Pydantic：结构化数据模型。
- JSON Schema Validator：Schema 校验。
- HTTP Client：外部服务通信。
- LLM SDK 或兼容接口：按需安装。
- NeoTask：根据集成方式和安装模式决定是否作为依赖。

具体依赖应以 `pyproject.toml` 为准。

不应默认安装：

- sentence-transformers。
- 大型向量数据库客户端。
- LangGraph。
- AutoGen。
- 大型机器学习框架。
- 与基础规划无关的模型权重。

可选能力应通过 Optional Dependencies 或插件安装。

### 14.2 Pro 依赖策略

专业版可以引入：

| 依赖类型 | 用途 |
|---|---|
| Agent Framework | Agent 编排 |
| Graph Workflow | 复杂工作流 |
| Embedding SDK | 向量化 |
| Vector Database Client | 语义检索 |
| Reranker | 检索结果重排 |
| Persistent Storage | 长期状态存储 |
| Evaluation Framework | 高级质量评估 |

LangGraph、AutoGen 等属于可替换的技术实现，不应成为 Pro 的领域模型。

### 14.3 技术框架选择原则

专业版引入第三方框架时必须满足：

1. 有明确的业务价值。
2. 不直接侵入 Core。
3. 有稳定 Adapter。
4. 可以独立测试。
5. 可以替换。
6. 不影响标准输出契约。
7. 不得将第三方框架对象作为公共 API 返回值。

## 15. 社区版与专业版兼容性

### 15.1 版本兼容

Pro 必须声明兼容的 Community 版本范围。

例如：

```toml
[project]
dependencies = [
    "penshot>=0.5.0,<0.6.0"
]
```

正式发布时应根据实际 API 兼容情况确定版本范围。

### 15.2 兼容性要求

| 项目 | 要求 |
|---|---|
| Domain Models | 保持兼容 |
| Public Interfaces | 遵循版本化兼容策略 |
| Plugin Interfaces | 明确接口版本 |
| Output Schema | 统一版本 |
| Context API | 明确扩展兼容范围 |
| Planning API | 保持统一入口 |
| Internal Pro Modules | 可独立演进 |

### 15.3 兼容性测试

Pro 发布前必须执行：

- Community Version Compatibility Test。
- Public API Compatibility Test。
- Schema Compatibility Test。
- Plugin Registration Test。
- Planning Integration Test。
- Shot Plan Contract Test。
- Dependency Conflict Test。

### 15.4 社区版升级约束

社区版发布新版本时：

1. 不得随意删除已公开的扩展接口。
2. 不得无版本管理地改变领域模型。
3. 不得无版本管理地改变输出 Schema。
4. 破坏性变更必须明确标记。
5. Pro 应在社区版候选版本阶段进行兼容性验证。

## 16. 安全、授权与商业边界

### 16.1 代码隔离

- Community 使用公开仓库。
- Pro 使用私有仓库。
- Pro 发布私有 Wheel。
- Pro 不应将商业代码提交到公开仓库。
- Community 不应包含 Pro 的实现代码。

### 16.2 接口公开原则

社区版应公开必要的扩展接口，但不需要公开专业版的实现细节。

例如：

公开：

- ContextProvider。
- RetrievalProvider。
- PlanningStrategy。
- EvaluationProvider。
- Plugin Interface。

私有：

- Pro Harness 实现。
- Advanced Memory。
- Advanced Retrieval。
- 企业级规划策略。
- 高级评估实现。

### 16.3 授权机制

Pro 授权模块负责：

- License Verification。
- Edition Verification。
- Feature Entitlement。
- Expiration Validation。
- Deployment Authorization。

授权验证不应影响社区版正常运行。

授权失败时应按照明确的授权策略处理，不得破坏用户已有项目数据。

## 17. 测试策略

### 17.1 Community 测试

```text
tests/
├── unit/
│   ├── domain/
│   ├── registry/
│   ├── context/
│   ├── planning/
│   └── continuity/
│
├── integration/
│   ├── parser/
│   ├── llm/
│   ├── storage/
│   └── execution/
│
├── contract/
│   ├── schema/
│   ├── shot_plan/
│   └── plugin/
│
├── architecture/
│   ├── dependency_rules/
│   └── import_boundaries/
│
└── fixtures/
```

重点：

- 实体引用正确性。
- 状态变更正确性。
- 时间线一致性。
- 镜头连续性。
- Schema 正确性。
- 多阶段上下文一致性。

### 17.2 Pro 测试

专业版重点测试：

- 长剧本层级解析。
- 多层上下文构建。
- Parent-Child Retrieval。
- RAG 召回质量。
- Dynamic Summary。
- Agent 协作。
- Checkpoint 恢复。
- Reflection。
- 局部重规划。
- 高级质量评估。

### 17.3 跨版本测试

必须建立相同剧本的双版本对照测试。

比较：

- 实体定义一致性。
- Story State 语义一致性。
- Visual Bible 兼容性。
- Shot Plan Schema 合规性。
- 角色引用一致性。
- 连续性约束完整性。

Pro 可以生成更丰富的规划结果，但不能改变标准输出的基本语义。

## 18. 版本演进路线

### Phase 1：Community Core 稳定

目标：

建立可靠、轻量、可独立运行的基础规划引擎。

重点：

1. 统一领域模型。
2. 完善 Registry。
3. 完善 Story State。
4. 建立 Visual Bible。
5. 建立 Reference Registry。
6. 建立 Template Registry。
7. 建立 Script Index。
8. 建立 Project Context。
9. 建立 Continuity Core。
10. 统一 Shot Plan Contract。
11. 完成多阶段规划流程。

### Phase 2：Community Extended Planning

目标：

增强中等复杂度剧本的规划能力。

重点：

- 分段规划。
- 基础持久化。
- Context Snapshot。
- 局部重规划。
- 基础复杂度评估。
- Extended Strategy。

### Phase 3：Pro 基础框架

目标：

建立专业版私有扩展工程。

重点：

- Pro Package。
- Community Compatibility。
- Plugin Registration。
- Advanced Harness。
- Professional Strategy。
- Advanced Context Manager。

### Phase 4：Pro Advanced Retrieval & Memory

目标：

支持长剧本和复杂故事。

重点：

- Hierarchical Memory。
- Advanced RAG。
- Parent-Child Retrieval。
- Dynamic Summary。
- Persistent Story State。
- Event History。
- Context Compression。

### Phase 5：Pro Agent Collaboration

目标：

增强复杂规划和质量控制能力。

重点：

- Multi-Agent Collaboration。
- Reflection。
- Targeted Regeneration。
- Advanced Evaluation。
- Long-running Planning。
- Checkpoint Recovery。

### Phase 6：企业级集成

目标：

融入 HelpenX 产品体系。

重点：

- NeoTask。
- NeoFlow。
- HelpenX Shared Contracts。
- Enterprise Plugins。
- 企业级存储。
- 可观测性。
- 权限与授权。
- 私有化部署。

## 19. AI 开发约束

所有 AI 编码代理必须遵循以下要求。

### 19.1 核心原则

1. 优先完善 Community Core。
2. Pro 必须建立在已发布的 Community 包之上。
3. 禁止在 Pro 中复制 Core 领域模型。
4. 禁止 Community 引入 Pro 的任何依赖。
5. 禁止领域模型直接依赖第三方 Agent 框架。
6. 禁止将 RAG 作为基础一致性机制。
7. 禁止将向量数据库作为 Core 强制依赖。
8. 禁止通过 Prompt 代替结构化状态管理。
9. 禁止让 Agent 绕过领域服务修改核心状态。
10. 禁止破坏统一 Shot Plan Contract。
11. 禁止未经授权将不同项目的数据混入当前项目上下文。
12. 所有扩展能力必须通过明确的接口注册。

### 19.2 新增功能时的判断

实现新功能前必须判断：

```text
是否属于基础领域能力？
       |
       +-- 是 --> Community Core
       |
       +-- 否
             |
             v
是否属于通用扩展接口？
       |
       +-- 是 --> Community Interface
       |
       +-- 否
             |
             v
是否属于高级规划、检索、
记忆或 Agent 能力？
       |
       +-- 是 --> Pro Extension
       |
       +-- 否
             |
             v
是否属于外部基础设施？
       |
       +-- 是 --> Adapter / Integration
       |
       +-- 否 --> 重新评估模块边界
```

### 19.3 开发完成标准

任何模块完成时至少应提供：

- 模块职责说明。
- 输入输出模型。
- 依赖关系说明。
- 单元测试。
- 集成测试（适用时）。
- Schema 校验（适用时）。
- 错误处理。
- 日志和追踪。
- 兼容性说明。

## 20. 最终架构决策

本规范确立以下长期架构决策：

**决策一：一个 Core，两个版本。**

社区版和专业版不维护两套领域模型和基础规划流程。

**决策二：专业版建立在社区版之上。**

专业版通过依赖社区版 Python 包实现，不复制社区版源代码。

**决策三：一致性是 Core 的基础能力。**

人物、场景、资产、视觉规范、Story State、Reference 和 Continuity Validation 必须在社区版中完整存在。

**决策四：检索能力分层。**

Template Retrieval 和当前剧本内部结构化检索属于 Core。

高级语义检索、RAG、Parent-Child Retrieval 和跨文档检索属于 Pro 扩展。

**决策五：记忆与状态分离。**

Story State 是领域事实管理。

Memory Management 是专业版上下文和历史信息管理。

两者不能混为一谈。

**决策六：规划策略可替换。**

Lightweight、Extended 和 Professional 共享统一 Planning Interface。

**决策七：输出契约统一。**

无论使用哪个版本、多少 Agent 或哪种规划策略，最终都输出兼容的 Shot Plan Contract。

**决策八：Agent 不拥有最终事实。**

Agent 负责分析、建议和规划，关键事实及状态变更必须通过领域服务提交。

**决策九：第三方框架可替换。**

LangGraph、AutoGen、向量数据库和模型供应商都必须通过 Adapter 隔离。

**决策十：渐进式演进。**

先完成社区版 Core 的标准化和稳定，再逐步构建专业版扩展。不得为了提前实现 Pro 而破坏社区版的轻量性和独立运行能力。

---

## 21. 架构结论

PenShot 的长期架构应当是：

```text
                 PenShot
                    |
          One Core, Multiple Editions
                    |
           +--------+--------+
           |                 |
      Community             Pro
           |                 |
      Shared Core      Community Core
           |                 +
           |            Pro Extensions
           |                 |
           +--------+--------+
                    |
            Unified Shot Plan
                    |
          +---------+---------+
          |         |         |
        PenGen    PenFix    PenClip
```

**Community 是完整的基础产品，不是 Pro 的功能演示版。Pro 是在 Community Core 之上的专业能力扩展，不是另一套独立产品实现。**

这一结构应成为 PenShot 后续架构设计、代码实现、版本发布和 AI 开发任务的统一依据。