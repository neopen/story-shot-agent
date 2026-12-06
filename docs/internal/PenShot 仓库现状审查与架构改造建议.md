# PenShot 仓库现状审查与 Community / Pro 架构改造建议

> 文档类型：代码库架构审查与迁移建议  
> 审查对象：用户上传的 `story-shot-agent.zip`  
> 审查范围：源码目录、模块结构、核心实现、领域模型、Schema、插件机制、任务适配、测试目录、项目文档  
> 审查日期：2026-11-30  
> 审查方式：静态源码审查、目录与依赖扫描、关键实现阅读  
> 审查结论：**保留现有业务资产，进行边界重构；不建议整体推倒重写**

---

## 1. 执行摘要

### 1.1 总体判断

PenShot 已经不是一个简单的“剧本转 Prompt”脚本。当前仓库积累了较完整的剧本解析、镜头拆分、片段规划、提示词转换、质量检查、连续性治理、任务执行、插件扩展和多协议接入能力。

当前最值得保留的资产包括：

1. 规则解析与 LLM 解析结合的剧本结构化能力。
2. 镜头拆分、动作时长估算、片段切分及时间轴处理。
3. 角色、场景、服装、道具和风格锚点。
4. FilmPlan 作为领域聚合根的方向，以及 JSON Schema / Pydantic 校验机制。
5. 质量审计、连续性检查、确定性修复和人工介入能力。
6. SDK、REST、MCP 等集成入口。
7. NeoTask 适配器与任务状态投影机制。
8. 已经存在的插件 SPI、权限声明、兼容性检查和 FilmPlan 增强机制。

但是，当前工程仍然有一个明显问题：

**业务能力已经积累到较高复杂度，架构边界却没有同步收紧。**

尤其是以下几项：

- `workflow_nodes.py`、`workflow_decision.py`、`workflow_memory.py` 等类和文件过大，工作流层仍然是复杂逻辑的主要聚集地。
- LangGraph、LangChain 类型进入了工作流、客户端、记忆等多个模块，核心能力与 Agent Framework 的绑定较深。
- `penshot.community` 目录没有实际 Python 源码，仓库尚未形成真正的 Community / Pro 代码边界。
- `penshot.neopen` 同时承载领域能力、Agent 实现、工作流、记忆、任务、客户端和工具，包边界不清晰。
- `asset_generator`、`model_adapter` 等模块包含执行倾向，和 PenShot 只输出镜头规划及资产规格的产品边界存在冲突。
- 任务系统已经有拆分，但 NeoTask 适配、任务投影、工作流生命周期仍然需要进一步明确所有权。
- 插件系统已经有不错的基础，但需要进一步固化公共 SPI、兼容策略、权限模型和 Pro 的独立安装边界。
- 现有文档存在旧路线图、历史问题报告、当前实现说明和新 Community / Pro 规范并存的情况，部分文档仍描述旧架构。

### 1.2 最终建议

建议采用以下目标架构：

```text
                         PenShot
                            |
             +--------------+--------------+
             |                             |
       Community Edition              Pro Edition
        公共仓库 / PyPI                 私有仓库 / 私有 Wheel
             |                             |
             +-------------+---------------+
                           |
                    Community Core
                           |
       +-------------------+-------------------+
       |                   |                   |
   Domain Model       Domain Services      Public SPI
   FilmPlan           Parsing              Ports
   Script             Shot Planning        Plugin API
   Scene              Fragment Planning    Extension API
   Character          Continuity Core
   Shot               Quality Rules
   Fragment           Template Retrieval
   Asset Reference    Context Builder
                           |
                 Runtime / Infrastructure Adapters
                           |
        LLM Adapter / Storage Adapter / Task Adapter
        REST / MCP / SDK / CLI / File System
```

Pro 只依赖 Community 发布的稳定公共接口，不依赖 `penshot.neopen.*` 等内部模块，不复制 Community Core 源码。

### 1.3 优先级结论

| 优先级 | 改造事项 | 判断 |
|---|---|---|
| P0 | 建立真正的 Community Core / Pro 边界 | 必须先做 |
| P0 | 确定 FilmPlan 与 Shared Contracts 的唯一事实来源 | 必须先做 |
| P0 | 将 LangGraph 从 Core 的必需依赖中移除 | 必须先做 |
| P0 | 将 NeoTask 改为可选 Runtime Adapter，不作为 Domain 依赖 | 必须先做 |
| P0 | 明确 PenShot 不执行图像、视频、音频生成 | 必须先做 |
| P1 | 拆分超大 Workflow、Decision、Memory 类 | 高优先级 |
| P1 | 重构 Agent 为可替换的领域处理器/策略 | 高优先级 |
| P1 | 固化插件 API 和 Pro 独立 Wheel 集成 | 高优先级 |
| P1 | 建立短剧本 Community 标准处理路径 | 高优先级 |
| P1 | 建立契约测试、Golden Dataset 和回归评估 | 高优先级 |
| P2 | 优化 REST / MCP / A2A 等接入层 | 后续 |
| P2 | 丰富视频模型兼容性描述和模板 | 后续 |
| P2 | 增加可解释性、可观测性和性能优化 | 后续 |

---

## 2. 审查范围、证据与限制

### 2.1 本次检查到的仓库内容

上传包中主要包含：

| 区域 | 检查到的内容 |
|---|---|
| `src/penshot` | Python 源码、配置、Schema、服务入口 |
| `src/penshot/neopen/agent` | Agent、解析、分镜、片段、提示词、连续性、质量审计、工作流 |
| `src/penshot/neopen/task` | TaskManager、TaskFactory、TaskLifecycleService、NeoTaskAdapter |
| `src/penshot/neopen/knowledge` | 本地剧本知识、词法检索、多层记忆 |
| `src/penshot/neopen/client` | LLM 和图像客户端 |
| `src/penshot/plugins` | 插件模型、注册器、能力调用和 FilmPlan 增强 |
| `src/penshot/contracts` | Schema、生成模型、契约注册与校验 |
| `tests` | 单元、任务、工作流和 API 测试 |
| `examples` | SDK、REST、MCP、工作流和 A2A 示例 |
| `docs` | 边界、架构、路线图、测试和历史评估文档 |
| `tools` | Shared Contracts 同步工具 |

静态扫描统计：

- Python 源文件约 238 个。
- Python 源码约 66,516 行。
- JSON Schema 文件约 87 个。
- 测试 Python 文件约 98 个。
- ZIP 中包含大量 `__pycache__` 和 `.pyc` 文件（约 724 个路径项，其中 `.pyc` 约 678 个）。

以上是上传包中的文件统计，不代表已执行全部测试或测得测试覆盖率。

### 2.2 本次没有包含的内容

上传包根目录未发现以下文件或目录：

- `pyproject.toml`
- `setup.py` / `setup.cfg`
- `AGENTS.md`
- `LICENSE`
- `NOTICE`
- `.github/workflows/`
- `third_party/helpenx-shared-contracts/`
- Git 元数据及 commit 信息

因此本次无法核实：

1. 实际发布版本与上传代码的 commit 对应关系。
2. 当前 PyPI 安装依赖、extras、entry points 和 Python 版本约束。
3. CI、Release Please、PyPI、Docker 等发布流水线。
4. 根目录授权文件与发布包授权元数据是否一致。
5. Shared Contracts 子模块是否完整、是否可重复同步。
6. 测试在真实依赖环境中的通过率、覆盖率和运行时表现。

**不要把本报告中的静态结构判断误读为完整的运行时、供应链或安全审计。**

---

## 3. 当前目录结构审查

### 3.1 当前结构的主要特征

当前代码的主要组织方式是：

```text
src/penshot/
├── api/
├── app/
├── community/
├── config/
├── contracts/
├── neopen/
│   ├── agent/
│   ├── cache/
│   ├── client/
│   ├── config/
│   ├── constants/
│   ├── knowledge/
│   ├── prompts/
│   ├── task/
│   └── tools/
├── plugins/
├── security/
├── utils/
├── cli.py
├── http_server.py
├── mcp_server.py
└── mcp_http_server.py
```

这套结构是按历史开发阶段逐步扩展出来的。它能承载现有功能，但不适合直接作为 Community / Pro 长期边界。

### 3.2 关键结构问题

#### 问题 A：`neopen` 成为事实上的第二个根包

当前大量业务实现都在 `penshot.neopen` 下：

- `neopen.agent`
- `neopen.task`
- `neopen.client`
- `neopen.knowledge`
- `neopen.prompts`
- `neopen.tools`
- `neopen.config`

这会带来两个问题：

1. `penshot` 的公共包结构与实际核心实现结构不一致。
2. 外部插件如果开始导入 `penshot.neopen.*`，内部实现就会被事实性地变成公共 API。

**建议：逐步将公共领域能力迁出 `neopen`，而不是把 `neopen` 继续扩展成新的公共命名空间。**

#### 问题 B：`community` 目录没有实际实现

上传包中存在 `src/penshot/community/` 目录，但没有对应的 `.py` 源文件；目录中只看到缓存文件。

这意味着当前仓库虽然有 Community / Professional 的文档设计，但尚未在 Python 包结构中建立真正的 Community 实现边界。

建议不要简单地把现有 `neopen` 整体移动到 `community`。应该先建立公共核心接口，再按职责逐步迁移。

#### 问题 C：领域层、Agent 层、工作流层混合

`neopen/agent` 下面既有业务能力，又有流程编排：

- `script_parser`
- `shot_segmenter`
- `video_splitter`
- `prompt_converter`
- `quality_auditor`
- `continuity_guardian`
- `model_adapter`
- `asset_generator`
- `workflow`

这会让“领域能力”和“如何调用这些能力”绑定在一起。

建议拆为：

- Domain：领域模型、约束、业务规则。
- Application：用例和阶段流程。
- Engine / Processor：解析、拆分、审计等可替换处理器。
- Harness：Agent 生命周期、上下文编排、反思、重试等高级执行机制。
- Adapter：LLM、存储、任务池、REST、MCP 等外部接口。

#### 问题 D：`api`、`app`、根目录 Server 入口职责重叠

当前存在：

- `api/index_api.py`
- `api/rest_api.py`
- `app/application.py`
- `http_server.py`
- `mcp_server.py`
- `mcp_http_server.py`

这些入口可以并存，但需要有清楚的装配关系。业务用例不能依赖 FastAPI 或 MCP；Server 只负责协议转换和依赖注入。

---

## 4. Community / Pro 边界审查

### 4.1 当前最大问题：文档边界尚未落实到代码边界

现有 `docs/PenShot 边界与职责.md` 中明确写到：

- Community 保留 LangGraph 多节点。
- Community 保留多层记忆。
- Community 保留检查点恢复。
- Community 使用 NeoTask。
- Professional 通过 `penshot.plugins` 扩展。

这与后来确定的轻量 Community + Pro 方向存在冲突。

新架构应明确：

**Community 是完整、独立、轻量的短剧本分镜产品；Pro 是建立在 Community Core 之上的增强实现，不是 Community 的运行前提。**

建议以新制定的 PenShot 架构规范为准，修订旧文档，不要让旧文档继续充当实现约束。

### 4.2 建议的 Community 能力范围

Community 目标：单次短剧本输入，完成一次结构化分镜规划，适合约 1–2 分钟短内容。

| 能力 | Community | 说明 |
|---|---|---|
| 剧本输入与标准化 | 保留 | 支持文本和已定义结构化输入 |
| 规则解析 | 保留 | 低成本、可预测的基础解析 |
| LLM 解析 | 保留 | 通过 Provider Port 注入 |
| Script / Scene / Character 模型 | 保留 | 领域模型 |
| Shot Planning | 保留 | 核心业务能力 |
| Fragment Planning | 保留 | 输出视频片段规划 |
| Prompt Rendering | 保留 | 通用提示词和模板 |
| FilmPlan | 保留 | 统一输出聚合根 |
| Schema 校验 | 保留 | 必须是 Core 能力 |
| 规则质量检查 | 保留 | 确定性规则 |
| 基础连续性 | 保留 | 角色、场景、服装、道具、时间等约束 |
| 本地结构化检索 | 保留 | 当前剧本内的 JSON / 索引 / 词法检索 |
| Template Retrieval | 保留 | 轻量模板检索 |
| Context Builder | 保留 | 有界上下文组装 |
| 基础人工反馈 | 保留接口 | 不需要复杂 Agent Harness |
| LangGraph Harness | 不作为必需依赖 | Pro 可选使用 |
| 多 Agent 协作 | 不作为默认路径 | Pro 增强 |
| Reflection / Regeneration | Pro | 高级自我反思和再生成 |
| 多层持久记忆 | Pro | 跨阶段、跨任务长期记忆 |
| Vector DB / 高级 RAG | Pro | 长剧本和多文档检索 |
| Parent-Child Retrieval | Pro | 层级检索 |
| Dynamic Summary / Compression | Pro | 上下文压缩 |
| Hierarchical Planning | Pro | 分层规划 |
| 高级评估与优化 | Pro | 多轮评估、质量优化 |
| 企业插件 | Pro | 企业专属集成 |

### 4.3 一致性必须属于 Community Core

一致性是分镜本身的业务约束，不是高级 Agent 才有的能力。

Community 必须保留：

- 角色身份与外观锚点。
- 角色服装和道具状态。
- 场景位置与时间。
- 镜头之间的动作承接。
- Fragment 时间轴约束。
- 视觉风格基本约束。
- FilmPlan 内部实体引用完整性。
- 确定性连续性检查与修复建议。

Pro 可以增强检索、推理和复杂修复，但不能让 Community 失去基础一致性能力。

### 4.4 Pro 应依赖公共 API，而不是 Community 内部实现

当前插件代码位于 `penshot.plugins`，这是一个正确方向。

但需要进一步保证：

```text
Professional Package
        |
        v
penshot public API
        |
        +-- penshot.contracts
        +-- penshot.domain
        +-- penshot.ports
        +-- penshot.plugins
```

Pro 不应导入：

```text
penshot.neopen.agent.workflow.*
penshot.neopen.task.*
penshot.neopen.knowledge.memory.*
penshot.neopen.client.*
```

这些都属于内部实现，未来可以调整。

---

## 5. 依赖与框架耦合审查

### 5.1 LangGraph 耦合

静态扫描发现 LangGraph 直接出现在：

- `workflow_checkpointer.py`
- `workflow_decision.py`
- `workflow_orchestrator.py`
- `workflow_pipeline.py`

而 `workflow_pipeline.py` 直接组装 Agent、Decision、Nodes、Checkpointer 和 Plugin Host。

这说明当前工作流运行时与 LangGraph 绑定较深。

**建议：LangGraph 应是 Pro Harness 的一种执行后端，而不是 Community Core 的强制依赖。**

Community 可以使用轻量、确定性的阶段执行器：

```text
Input
  |
  v
Normalize
  |
  v
Parse Script
  |
  v
Build Story Index
  |
  v
Plan Shots
  |
  v
Plan Fragments
  |
  v
Render Prompts
  |
  v
Validate / Continuity
  |
  v
FilmPlan
```

执行器只负责顺序、状态和错误传播，不需要依赖复杂 Agent Graph。

Pro 可以通过 Harness Adapter 将同样的用例包装成 LangGraph、多 Agent 或其他执行框架。

### 5.2 LangChain 耦合

LangChain 类型出现在：

- Client 层。
- LLM Provider 实现。
- Memory 层。
- Chat History 层。

尤其是 `MemoryManager`、`ScriptMemory`、`short_term_memory`、`medium_term_memory` 等模块直接使用 `langchain_core` 类型。

建议将 LangChain 从公共接口中移除：

```python
class LLMPort:
    def generate(self, request: GenerationRequest) -> GenerationResult:
        ...

    async def agenerate(
        self,
        request: GenerationRequest,
    ) -> GenerationResult:
        ...
```

LangChain Provider 只作为 Adapter 实现：

```text
Application
    |
    v
LLMPort
    |
    +-- OpenAICompatibleAdapter
    +-- DashScopeAdapter
    +-- OllamaAdapter
    +-- LangChainAdapter（可选）
```

Core 不应要求用户必须使用 LangChain 的 `BaseLanguageModel`。

### 5.3 Redis 与持久化耦合

Redis 出现在记忆、任务和工具模块中。

建议区分：

- Core：定义需要持久化的对象和 Repository Port。
- Community：提供 JSON / SQLite 等轻量本地实现。
- Pro：提供 Redis、分布式缓存、向量数据库或企业存储 Adapter。
- NeoTask：管理执行队列和运行状态，不承担 FilmPlan 的领域事实存储。

Redis 不应该成为 Community 安装和运行的必要条件。

### 5.4 FastAPI 耦合

FastAPI 出现在 API、App、Proxy 和 `shot_context.py` 等位置。

需要检查 `shot_context.py` 是否将 Web Request Context 引入领域执行链。领域服务应接收明确的上下文对象，而不是直接读取 FastAPI Request、Header 或全局请求状态。

FastAPI 应只出现在 REST Adapter / Server 装配层。

### 5.5 向量数据库和 LlamaIndex

本次上传源码中没有发现 `chromadb` 或 `llama_index` 的直接 Python import 命中。

因此不能仅凭旧文档认定当前代码仍直接依赖 ChromaDB / LlamaIndex。

但仍需检查根目录 `pyproject.toml` 的依赖声明：如果这些依赖仍在基础依赖中，应迁移到 Pro 或对应 Optional Extra。

---

## 6. 核心模块逐项审查与建议

### 6.1 Script Parser：保留，重点稳定领域输出

当前模块：

```text
neopen/agent/script_parser/
neopen/agent/script_parser_agent.py
```

包括规则解析、LLM 解析、人物/场景/道具提取和规则配置。

建议：

1. 保留规则解析器，作为 Community 的确定性基础能力。
2. 将 LLM 解析器改为依赖 `LLMPort`，不直接依赖 LangChain 类型。
3. 解析结果统一映射到 Script / Scene / Character 等领域模型。
4. 解析器不能直接修改工作流执行状态。
5. 增加解析来源、置信度、原文位置和来源片段的追溯信息。
6. 对中英文剧本建立独立 Golden Dataset。
7. 对结构化剧本输入定义明确的版本化输入契约。

建议保留的职责：

```text
Raw Script
   |
   v
Script Normalizer
   |
   v
Script Parser
   |
   v
Parsed Script
   |
   v
Script Index
```

### 6.2 Shot Segmenter：保留，强化可解释性

当前模块：

```text
neopen/agent/shot_segmenter/
neopen/agent/shot_segmenter_agent.py
```

包含 LLM / Rule Segmenter 和时长估算器。

建议：

1. 保留 Rule Segmenter。
2. 将 Shot Density、节奏、目标片长等作为显式 Planning Policy。
3. 把时长估算规则从 Agent 内部抽离为独立服务。
4. 为每个 Shot 输出来源叙事单元、拆分原因、估算依据。
5. 增加 Shot 数量、镜头时长、台词时长、动作时长的确定性约束。
6. 不让 Shot Segmenter 直接依赖 LangGraph State。

建议接口：

```python
class ShotPlanner:
    def plan(
        self,
        script: Script,
        context: ProjectContext,
        policy: ShotPlanningPolicy,
    ) -> ShotPlanningResult:
        ...
```

### 6.3 Video Splitter：保留，但统一术语和时间轴模型

当前模块：

```text
neopen/agent/video_splitter/
neopen/agent/video_splitter_agent.py
```

建议：

1. 明确 Shot 与 Fragment 的领域关系。
2. Fragment 不能只是字符串或 Prompt 的容器。
3. 统一 `start_seconds`、`duration_seconds`、`end_seconds` 的计算规则。
4. 时间轴采用单一权威值，派生字段不得各自独立修改。
5. 明确源 Shot 与 Fragment 的映射关系。
6. 增加边界值、重叠、空片段、重复片段和顺序测试。
7. 将去重算法独立为纯函数或独立服务。

`fragment_dedupe.py` 文件较大，应拆分为：

- 相似度计算。
- 候选片段识别。
- 冲突判定。
- 合并策略。
- 合并后时间轴修复。

### 6.4 Prompt Converter：保留，拆分 Prompt 语义与渲染

当前模块：

```text
neopen/agent/prompt_converter/
neopen/agent/prompt_converter_agent.py
```

建议把 Prompt 处理拆为：

1. Prompt Specification：描述需要表达的语义。
2. Prompt Template：通用模板。
3. Prompt Renderer：将语义渲染为目标格式。
4. Target Compatibility Profile：目标视频模型兼容性配置。
5. Prompt Validator：长度、字段、冲突和完整性检查。

Prompt Converter 不应该直接决定由哪个下游模型执行，也不应该携带 TTS 模型、音色、语速等执行参数。

对于目标视频模型，应输出兼容性建议和能力要求，而不是代替 PenGen 做最终模型选择。

### 6.5 Quality Auditor：保留，但明确是分镜指令质量检查

当前模块：

```text
neopen/agent/quality_auditor/
neopen/agent/quality_auditor_agent.py
```

建议保留在 Community Core。

需要拆分：

- Schema Validation：结构校验。
- Domain Validation：领域不变量。
- Quality Rules：规则质量检查。
- LLM Review：可选语义评估。
- Repair Suggestions：修复建议。

质量检查至少应覆盖：

- 缺失字段。
- 无效实体引用。
- Shot / Fragment 时间轴错误。
- Prompt 空值或超长。
- 角色与场景不一致。
- 台词时间与片段时长冲突。
- 资产引用缺失。
- 重复镜头和重复片段。
- 目标模型能力不兼容。

PenShot 的 Quality Auditor 只检查规划产物；视频画面质量、音画同步和最终成片审核应归 PenFix。

### 6.6 Continuity Guardian：核心能力，建议拆成三层

当前模块：

```text
neopen/agent/continuity_guardian/
```

已有：

- Appearance Anchors
- Style Anchors
- Consistency Contract
- Continuity Checker
- Continuity Repair Generator
- Continuity Report
- Contract Validator
- Continuity Windows

这是 PenShot 最值得长期投入的核心资产之一。

建议拆成：

```text
Continuity Core
├── Anchor Model
├── Character State
├── Scene State
├── Prop State
├── Costume State
├── Timeline Constraint
├── Continuity Rules
└── Deterministic Validator

Continuity Pro
├── Advanced Retrieval
├── Cross-Document Recall
├── Long-Range Reasoning
├── Reflection
└── Regeneration
```

Community 应保留确定性锚点、基础状态和规则校验。

Pro 才负责复杂的长距离检索、多文档记忆和高级推理。

特别注意：不要把一致性规则本身迁到 Pro。Pro 可以增强规则发现和修复，但 Core 必须能够独立判断基础一致性。

### 6.7 Asset Generator：需要收缩职责

当前模块：

```text
neopen/agent/asset_generator/
```

包含：

- Asset Generator Agent
- Character Sheet Generator
- Prop / Scene Asset Generator
- Execution Adapter
- Asset Reference Validation

这部分存在产品边界风险。

PenShot 的职责是定义资产规格、角色视觉描述、场景描述和资产引用，不是执行图像生成。

建议：

**保留在 Community：**

- Asset Specification。
- Character Visual Description。
- Scene Visual Description。
- Prop Specification。
- Asset Reference。
- Asset Manifest。
- Asset Reference Validation。

**移出默认 Community 执行路径：**

- 图像生成客户端调用。
- Character Sheet 实际生成。
- Prop / Scene 图像生成。
- 文件生成和图像任务执行。

可以保留 `AssetGenerationPort` 作为扩展接口，但默认 Core 不安装图像生成依赖，也不执行图像生成。

### 6.8 Model Adapter / Model Router：从执行路由收缩为兼容性描述

当前模块：

```text
neopen/agent/model_adapter/
```

包含：

- Model Adapter
- Model Router
- Capability Registry
- First Frame Builder
- Image-to-Video
- Quality Gate
- Route Features

建议按职责拆分：

| 现有能力 | 建议归属 |
|---|---|
| 目标模型能力描述 | Community |
| Prompt 格式适配 | Community |
| 输出兼容性校验 | Community |
| 目标模型最终选择 | PenGen |
| 图像转视频执行 | PenGen |
| 首帧图生成或处理 | PenGen / PenPlot |
| 生成任务质量门 | PenGen / PenFix |
| 路由建议 | Community 可输出建议 |
| 最终执行路由 | 下游执行平台 |

PenShot 可以知道目标模型支持哪些时长、镜头控制和输入类型，但不应承担模型执行调度。

### 6.9 Knowledge / Memory：重新划分 Core Context 与 Pro Memory

当前模块：

```text
neopen/knowledge/
neopen/knowledge/memory/
neopen/agent/workflow/workflow_memory.py
neopen/prompts/
```

目前存在本地剧本知识库、词法检索、短期/中期/长期记忆和工作流记忆等多个概念。

建议明确区分：

**Community Core：**

- 当前剧本结构化索引。
- 角色、场景、道具和风格注册表。
- 当前 FilmPlan 的上下文。
- 本地 JSON / 内存索引。
- 词法检索。
- 模板检索。
- 有界 Context Builder。
- 单次规划期间必要的临时状态。

**Pro：**

- 跨任务长期记忆。
- 跨文档知识库。
- Vector Search。
- Parent-Child Retrieval。
- RAG。
- Dynamic Summary。
- Context Compression。
- 复杂召回策略。
- 长剧本分层上下文。

建议不要继续使用含义容易混淆的“三级记忆”来描述 Core。

Core 的关键对象应是 `ProjectContext`、`ScriptIndex`、`ContextSnapshot` 和 `ContextBuilder`。Pro 的 Memory Engine 可以消费这些公共接口。

### 6.10 Workflow：必须进行架构收束

当前模块：

```text
neopen/agent/workflow/
```

是本次审查中最明显的复杂度集中区域。

扫描发现：

| 文件 / 类 | 规模 |
|---|---:|
| `workflow_nodes.py` / `WorkflowNodes` | 文件约 3,176 行 |
| `workflow_decision.py` / `PipelineDecision` | 文件约 1,239 行 |
| `workflow_memory.py` / `WorkflowMemory` | 文件约 950 行 |
| `workflow_pipeline.py` / `MultiAgentPipeline` | 文件约 925 行 |
| `workflow_output_fixer.py` | 文件约 900 行 |
| `workflow_film_plan.py` | 文件约 967 行 |
| `workflow_state_types.py` | 文件约 650 行 |

这些规模本身并不自动证明代码错误，但它们说明模块承担了大量职责，修改一个节点可能影响状态、序列化、检查点、决策和输出。

建议不要再以 `WorkflowNodes` 为中心持续添加业务功能。

拆分方向：

```text
application/
├── use_cases/
│   └── create_shot_plan.py
├── stages/
│   ├── parse_script.py
│   ├── build_context.py
│   ├── plan_shots.py
│   ├── plan_fragments.py
│   ├── render_prompts.py
│   ├── validate_plan.py
│   └── finalize_plan.py
├── execution/
│   ├── execution_context.py
│   ├── stage_result.py
│   └── execution_error.py
└── ports/
    ├── llm.py
    ├── repository.py
    └── plugin.py
```

Community 使用确定性的阶段执行器。Pro Harness 可以将这些阶段包装为 Agent Node。

### 6.11 Task：保留适配能力，但不要让任务系统成为业务核心

当前模块：

```text
neopen/task/
```

已有：

- TaskFactory
- TaskManager
- TaskLifecycleService
- TaskRepository
- WorkflowRegistry
- NeoTaskAdapter

这比原先所有逻辑集中在 TaskManager 的结构更合理。

但需要明确三个不同的概念：

1. PenShot Use Case：创建分镜规划请求。
2. Execution Runtime：执行一次规划。
3. Task Runtime：排队、并发、取消、状态、重试、通知。

PenShot Domain 不应该依赖 NeoTask 的 TaskPool、TaskStatus 或 StorageType。

建议：

```text
PenShot Application
      |
      v
ExecutionPort
      |
      +-- InlineExecutionAdapter
      +-- LocalTaskAdapter
      +-- NeoTaskAdapter
      +-- ExternalRuntimeAdapter
```

NeoTask Adapter 应是可选集成包或 Optional Extra。

NeoTask 负责任务执行和队列；PenShot 只维护必要的业务请求与结果映射。不要让两边同时成为同一状态的权威来源。

需要定义清楚：

- 哪个系统拥有任务状态。
- 哪个系统拥有 FilmPlan。
- 任务取消如何传递。
- 重试是否创建新 execution。
- 任务恢复是否重新执行业务阶段。
- 进度如何从阶段状态映射。
- NeoTask 不可用时是否支持同步执行。

### 6.12 Client：改为 Provider Port + Adapter

当前模块：

```text
neopen/client/
```

包含 OpenAI、DeepSeek、Qwen、Ollama、HuggingFace 等 Provider。

建议：

- Core 只依赖统一 LLM Port。
- Provider 通过配置显式选择。
- 不要仅依赖 URL 推断 Provider。
- 声明 structured output、tool calling、vision、embedding 等能力。
- 统一超时、重试、限流、错误分类和成本信息。
- 统一脱敏日志。
- 让 LLM 和 Embedding 使用不同 Port。
- 不要为了支持某个 Provider 将其 SDK 放进 Core 基础依赖。

### 6.13 Plugins：保留并升级为正式公共扩展体系

当前 `penshot.plugins` 已有：

- Plugin Manifest。
- Plugin Registry。
- Capability。
- Permission。
- Compatibility。
- FilmPlan Enhancer。
- Before / After 阶段增强。

这是现有结构中比较接近新架构目标的一部分。

建议继续完善：

1. Plugin API Version 与 PenShot Package Version 分离。
2. 定义稳定的 Public SPI，不允许插件依赖内部模块。
3. 插件清单声明依赖版本、能力、权限和兼容范围。
4. 插件加载与激活必须显式配置。
5. 权限采用最小授权原则。
6. 插件执行设置超时和资源限制。
7. 插件失败策略必须明确，不能静默吞错。
8. 插件对 FilmPlan 的修改必须经过 Schema 和语义校验。
9. Pro 插件升级必须有兼容性测试。
10. 插件 API 应有独立的版本策略和弃用策略。

还应进一步明确：Community 提供 SPI 和默认实现；Pro 实现高级能力，不直接修改 Community 工作流内部节点。

---

## 7. FilmPlan、Schema 与 Shared Contracts 审查

### 7.1 FilmPlan 是正确方向，应继续作为唯一领域聚合根

当前 `workflow_state_types.py` 和 `workflow_film_plan.py` 已经围绕 FilmPlan 组织状态。

文档说明：

- `DomainState.film_plan` 是唯一序列化领域聚合根。
- 旧 DTO 作为内部兼容视图。
- 旧检查点加载时迁移到 FilmPlan。
- 插件修改后校验身份、revision 和完整契约。

这是正确的方向，建议继续坚持。

不建议重新引入多套平行的最终输出模型。

### 7.2 Shared Contracts 快照机制

当前代码存在：

- `tools/sync_contracts.py`
- `src/penshot/contracts/schemas`
- `src/penshot/contracts/generated.py`
- `src/penshot/contracts/registry.py`
- `src/penshot/contracts/validation.py`
- `src/penshot/contracts/_source.py`

`_source.py` 记录的契约来源版本为 `0.6.0`，并记录了来源 commit。

这说明当前仓库采用了从 `helpenx-shared-contracts` 同步 Schema 快照的机制。

该方向可以保留，但要明确：

- Shared Contracts 仓库是契约源头。
- PenShot 不在本仓库私自修改共享 Schema。
- PenShot 专属领域语义可以通过独立扩展规范补充。
- 同步必须记录版本和 commit。
- 生成模型必须可重复生成。
- 发布包中的 Schema 必须与同步源一致。

### 7.3 当前需要进一步审查的风险

1. `src/penshot/contracts/schemas` 中包含大量跨领域 Schema，不只是 FilmPlan 相关生产契约。
2. `schemas/index.json` 需要确认是否覆盖所有实际打包 Schema。
3. `generated.py` 是生成文件，不能手工维护。
4. `_base.py` 与 `generated.py` 的生成关系需要固定。
5. Schema 结构校验与生产语义校验要分层。
6. `FilmPlan` 中的扩展字段必须使用受控命名空间。
7. 需要保证 Pro 插件不会绕过 `require_valid_film_plan()`。
8. 需要建立契约兼容性检查，避免小版本更新破坏下游。

### 7.4 建议的契约分层

```text
helpenx-shared-contracts
        |
        +-- Common Contracts
        +-- Task / Execution Contracts
        +-- Event / Resource Contracts
        +-- Production Contracts
                  |
                  v
              PenShot
                  |
                  +-- FilmPlan
                  +-- PenShot Domain Rules
                  +-- PenShot Extensions
                  +-- Plugin Manifest / SPI
```

**原则：不要让 PenShot 再维护一套与 Shared Contracts 平行、字段相近但语义不同的通用任务和事件协议。**

---

## 8. 接入层与对外 API 审查

### 8.1 SDK

SDK 是最重要的集成入口之一，建议作为稳定公共接口维护。

SDK 只负责：

- 参数校验。
- Use Case 调用。
- 同步 / 异步接口。
- 结果对象转换。
- 错误类型映射。
- 版本兼容。

SDK 不应该暴露内部 Agent、LangGraph State 或 WorkflowNodes。

### 8.2 REST API

建议 REST API 作为独立 Optional Extra。

重点检查：

- 请求体大小限制。
- 超时和并发限制。
- 任务身份校验。
- 回调 URL SSRF。
- 文件路径与文件名校验。
- 配置覆盖权限。
- API Key 和敏感配置脱敏。
- 错误码与内部异常映射。
- 任务状态与 FilmPlan 结果分离。

### 8.3 MCP

MCP Server 应是协议适配器，不是核心业务入口。

建议工具粒度围绕稳定用例设计，例如：

- `create_shot_plan`
- `validate_film_plan`
- `get_plan_result`
- `revise_shot_plan`

不要把内部每个 Agent 方法都暴露成 MCP Tool。

### 8.4 A2A

A2A 是否继续维护，应根据真实集成需求决定。

建议把 A2A 放在可选适配层，不让它影响 Community Core 的依赖树。

### 8.5 CLI

CLI 适合本地 Community 用户，应支持：

- 单次剧本输入。
- 配置文件。
- 输出目录。
- JSON / Markdown 输出。
- Schema 校验。
- 明确的退出码。
- 不启动 Server 的纯本地运行模式。

---

## 9. 安全性与可靠性建议

本次只进行了结构与关键代码静态检查，不是完整安全审计。以下是建议纳入专项审查的项目。

### 9.1 外部输入

- 剧本文本大小上限。
- JSON 深度和数组数量限制。
- Prompt 注入防护边界。
- 用户配置白名单。
- 文件路径穿越防护。
- 外部 URL 和回调 URL SSRF。
- 远程资源下载限制。

### 9.2 LLM 调用

- 超时。
- 最大重试次数。
- 指数退避。
- Token / 成本限制。
- 请求取消。
- 敏感信息脱敏。
- 模型输出结构校验。
- 失败时明确降级策略。

### 9.3 插件

- 插件权限声明。
- 插件启用白名单。
- 执行超时。
- 异常隔离。
- 输入输出 Schema 校验。
- 不允许未经授权访问文件、网络和环境变量。
- 插件升级兼容性测试。

### 9.4 本地数据

- SQLite 文件权限。
- 用户数据目录隔离。
- 临时文件清理。
- 数据保留策略。
- 敏感配置与普通配置分离。
- 日志中不输出完整剧本和 API Key。

### 9.5 任务和恢复

- 任务状态幂等更新。
- 同一阶段重复执行保护。
- 取消与完成竞态。
- 进程重启后的状态恢复。
- 检查点版本迁移。
- 不可恢复错误与可重试错误分类。

---

## 10. 测试体系审查与改造

### 10.1 当前情况

上传包中有约 98 个测试 Python 文件，覆盖：

- API。
- Task。
- Workflow。
- Parser。
- Shot Segmenter。
- Continuity。
- Asset。
- Prompt。
- Contract。
- Plugin 等。

这说明测试资产并不薄弱。

但文件数量不等于质量，也不能直接推导覆盖率。本次没有在完整依赖环境中执行测试。

### 10.2 必须建立的测试层次

#### A. Domain Unit Tests

不依赖 LangGraph、FastAPI、NeoTask 和真实 LLM。

覆盖：

- FilmPlan 不变量。
- Script / Scene / Character 引用。
- Shot / Fragment 时间轴。
- Prompt 字段。
- Continuity Rules。
- Asset Reference。
- Revision 规则。

#### B. Application Tests

使用 Fake Port 测试：

- 单次短剧本规划。
- 各阶段输入输出。
- 失败传播。
- 重试策略。
- 取消。
- 人工反馈。
- 结果持久化。

#### C. Adapter Contract Tests

分别测试：

- OpenAI-Compatible Adapter。
- Ollama Adapter。
- SQLite Repository。
- NeoTask Adapter。
- REST Adapter。
- MCP Adapter。

#### D. Golden Dataset

建立固定剧本集，至少覆盖：

- 中文标准剧本。
- 中文自然语言剧本。
- 英文剧本。
- 多角色对话。
- 多场景切换。
- 动作密集场景。
- 角色服装变化。
- 道具状态变化。
- 非线性时间叙事。
- 歧义和缺失信息。

每次修改解析器、镜头规划器和 Prompt Renderer，都必须运行回归集。

#### E. Community / Pro Compatibility Tests

必须覆盖：

1. 仅安装 Community 可以完整执行一次规划。
2. 不安装 LangGraph 仍然可以运行 Community 主流程。
3. 不安装 Redis 仍然可以运行 Community。
4. 不安装 NeoTask 仍然可以运行同步规划。
5. Pro 可以独立安装并发现 Community SPI。
6. Pro 不导入 Community 私有模块。
7. Pro 增强后的 FilmPlan 仍通过公共契约校验。

### 10.3 质量指标建议

建议逐步建立：

| 指标 | 说明 |
|---|---|
| Parse Accuracy | 角色、场景、台词等解析准确率 |
| Shot Boundary Accuracy | 镜头切分边界准确率 |
| Duration Error | 估算时长与人工标注差异 |
| Fragment Constraint Pass Rate | 片段时长和时间轴合规率 |
| Continuity Violation Rate | 连续性违规率 |
| Prompt Completeness | Prompt 完整率 |
| Schema Pass Rate | FilmPlan Schema 通过率 |
| Repair Success Rate | 修复后问题消除比例 |
| Runtime Cost | 单次规划耗时和 Token 成本 |
| Determinism | 规则路径的重复运行稳定性 |

---

## 11. 推荐目标目录结构

以下是建议的目标形态，不要求一次性迁移所有文件。

```text
story-shot-agent/
├── AGENTS.md
├── README.md
├── LICENSE
├── NOTICE
├── pyproject.toml
├── docs/
│   ├── architecture/
│   ├── specifications/
│   ├── governance/
│   ├── migration/
│   └── testing/
├── src/
│   └── penshot/
│       ├── domain/
│       │   ├── models/
│       │   ├── services/
│       │   ├── rules/
│       │   └── events/
│       ├── contracts/
│       │   ├── schemas/
│       │   ├── generated/
│       │   ├── registry.py
│       │   └── validation.py
│       ├── application/
│       │   ├── use_cases/
│       │   ├── stages/
│       │   ├── context/
│       │   └── execution/
│       ├── engines/
│       │   ├── parser/
│       │   ├── shot_planner/
│       │   ├── fragment_planner/
│       │   ├── prompt_renderer/
│       │   ├── quality/
│       │   └── continuity/
│       ├── ports/
│       │   ├── llm.py
│       │   ├── repository.py
│       │   ├── execution.py
│       │   ├── storage.py
│       │   └── plugin.py
│       ├── adapters/
│       │   ├── llm/
│       │   ├── storage/
│       │   ├── execution/
│       │   ├── rest/
│       │   ├── mcp/
│       │   └── filesystem/
│       ├── plugins/
│       │   ├── models.py
│       │   ├── registry.py
│       │   └── spi.py
│       ├── community/
│       │   └── runtime.py
│       ├── cli/
│       └── __init__.py
├── tests/
│   ├── unit/
│   ├── application/
│   ├── adapters/
│   ├── contracts/
│   ├── integration/
│   ├── golden/
│   └── compatibility/
└── tools/
    └── sync_contracts.py
```

Pro 使用独立私有仓库：

```text
penshot-pro/
├── AGENTS.md
├── pyproject.toml
├── src/
│   └── penshot_pro/
│       ├── harness/
│       ├── agents/
│       ├── context/
│       ├── retrieval/
│       ├── memory/
│       ├── planning/
│       ├── reflection/
│       ├── evaluation/
│       ├── plugins/
│       └── runtime/
└── tests/
    ├── unit/
    ├── integration/
    └── compatibility/
```

说明：

- 目录只是目标建议，不能为了符合目录而制造空模块。
- 不建议现在就把所有代码移动到上述结构。
- 首先建立公共接口和依赖规则，再逐模块迁移。
- Community 目录不能只是一个空壳或重新导出所有内部实现。
- Pro 必须通过已发布的 Community 版本依赖运行。

---

## 12. 现有模块迁移归属表

| 当前模块 | 建议目标 | 处理方式 | 优先级 |
|---|---|---|---|
| `contracts` | `contracts` | 保留；统一 Shared Contracts 同步源 | P0 |
| `base_models.py` | `domain/models` | 拆分领域模型与 Agent DTO | P0 |
| `script_parser` | `engines/parser` | 保留并解耦 LLM | P1 |
| `shot_segmenter` | `engines/shot_planner` | 保留并提取策略 | P1 |
| `video_splitter` | `engines/fragment_planner` | 保留并统一时间轴 | P1 |
| `prompt_converter` | `engines/prompt_renderer` | 拆分语义、模板、渲染 | P1 |
| `quality_auditor` | `engines/quality` | 保留基础规则，拆分 LLM Review | P1 |
| `continuity_guardian` | `engines/continuity` | Core 保留规则，Pro 增强推理 | P0 |
| `asset_generator` | `domain/assets` + 下游执行 | 迁出图像生成执行器 | P0 |
| `model_adapter` | `adapters/model_profiles` | 保留兼容性，不负责最终执行路由 | P0 |
| `workflow` | `application` + Pro Harness | 拆分阶段与执行框架 | P0 |
| `workflow_memory` | `application/context` | 只保留本次执行所需上下文 | P1 |
| `knowledge/script_knowledge` | `application/context` | 保留本地 Script Index | P1 |
| `knowledge/memory` | Pro Memory / Core Context | 分离短期状态与长期记忆 | P0 |
| `client` | `adapters/llm` | Provider Adapter 化 | P1 |
| `task` | `adapters/execution` | NeoTask 可选化 | P0 |
| `plugins` | `plugins` / Public SPI | 保留并稳定版本 | P0 |
| `api` | `adapters/rest` | 只负责协议转换 | P2 |
| `mcp_server` | `adapters/mcp` | 独立可选安装 | P2 |
| `security` | `adapters/security` | 保留并做专项审查 | P1 |
| `utils` | 按领域拆分 | 禁止继续成为杂项中心 | P2 |
| `config` | `application/config` | 区分用户配置和内部运行配置 | P1 |

---

## 13. 分阶段迁移计划

### Phase 0：冻结边界和建立基线

目标：先确定什么是 Core，什么是 Pro，避免一边迁移一边改变产品定义。

任务：

1. 将最新 Community / Pro 架构规范作为最高优先级依据。
2. 修订 `docs/PenShot 边界与职责.md` 中旧 Community 定义。
3. 确定 FilmPlan 与 Shared Contracts 的关系。
4. 确定 Core 公共 API 清单。
5. 确定允许的基础依赖清单。
6. 记录当前公开 API 和弃用策略。
7. 建立现有 Golden Dataset。
8. 补齐根目录项目元数据后执行完整测试。

验收：

- Community / Pro 职责没有冲突。
- 领域模型和插件 SPI 有明确公共边界。
- 形成当前版本测试基线。
- 形成依赖白名单。

### Phase 1：建立 Core，不急于搬迁所有业务模块

目标：形成独立于 LangGraph、NeoTask、FastAPI 的核心业务执行路径。

任务：

1. 定义 Domain Models。
2. 定义 FilmPlan 聚合根。
3. 定义 LLM Port。
4. 定义 Repository / Storage Port。
5. 定义 Execution Port。
6. 定义 Plugin SPI。
7. 定义 Context Builder。
8. 定义 Continuity Core。
9. 建立轻量 Pipeline Runner。
10. 实现一次短剧本完整规划。

验收：

- 不安装 LangGraph 可以执行。
- 不安装 NeoTask 可以执行。
- 不安装 Redis 可以执行。
- 不启动 REST / MCP Server 可以执行。
- 输入一次短剧本，输出有效 FilmPlan。

### Phase 2：迁移基础业务能力

目标：把成熟业务能力迁入 Core，而不是重新实现。

建议顺序：

1. Script Normalizer。
2. Rule Parser。
3. LLM Parser Adapter。
4. Script Index。
5. Shot Planner。
6. Fragment Planner。
7. Prompt Renderer。
8. Quality Rules。
9. Continuity Core。
10. FilmPlan Finalizer。

验收：

- 原有功能通过新接口调用。
- Golden Dataset 不出现不可接受的回归。
- 旧接口仍可通过兼容层调用。
- 核心模块不依赖 Agent Framework。

### Phase 3：迁移执行与外部适配器

目标：把框架和外部系统从 Core 中隔离。

任务：

1. NeoTask Adapter 独立化。
2. SQLite / File Repository。
3. LLM Provider Adapters。
4. REST Adapter。
5. MCP Adapter。
6. CLI。
7. 可选异步执行。
8. 任务状态与 FilmPlan 状态分离。

验收：

- Community 最小安装不包含服务端和分布式依赖。
- NeoTask 是可选集成。
- 同步模式可以独立运行。
- REST / MCP 只是对同一 Use Case 的不同封装。

### Phase 4：建立 Pro 私有包

目标：Pro 作为独立包扩展 Community，不复制 Core。

建议实现顺序：

1. Pro Package Bootstrap。
2. Community API Compatibility。
3. Advanced Harness。
4. Multi-Agent Collaboration。
5. Hierarchical Context。
6. Advanced Retrieval / RAG。
7. Persistent Memory。
8. Reflection / Regeneration。
9. Hierarchical Planning。
10. Advanced Evaluation。
11. Enterprise Plugins。

验收：

- Pro 安装时依赖明确版本的 Community。
- Pro 不复制 Community 源码。
- Pro 不导入 Community 内部模块。
- Pro 插件输出通过 FilmPlan 校验。
- Pro 卸载后 Community 仍能独立工作。

### Phase 5：兼容、性能和产品化

任务：

- 性能基准。
- 并发和取消测试。
- 大文本输入限制。
- 模型成本控制。
- 日志脱敏。
- 结果可解释性。
- API 版本策略。
- 文档与示例更新。
- PyPI / 私有包发布验证。

---

## 14. 必须新增或修订的工程约束

建议在 `AGENTS.md` 中明确以下约束：

### 14.1 依赖方向

```text
Domain
  ↑
Application
  ↑
Adapters / Runtime
```

更准确地说，Application 通过 Ports 定义抽象，Adapters 实现 Ports；Domain 不依赖 Application 或 Adapters。

### 14.2 禁止项

1. Domain 不得导入 LangChain、LangGraph、FastAPI、NeoTask。
2. Domain 不得直接调用网络、数据库或文件系统。
3. Core 不得默认安装 Pro 专属依赖。
4. Pro 不得导入 `penshot.neopen.*` 私有模块。
5. Agent Framework 不得成为 Core 的必需依赖。
6. PenShot 默认路径不得执行图像、视频、音频生成。
7. 任务状态不得替代 FilmPlan 领域状态。
8. 插件不得绕过 FilmPlan Schema 和语义校验。
9. 共享 Schema 不得在 PenShot 仓库单方面修改。
10. 新增输出字段必须明确 Owner、消费者、版本兼容和迁移策略。

### 14.3 兼容策略

- 公共 API 必须有版本策略。
- Schema 版本与 Python 包版本分离。
- Pro 插件 API 版本与 Community 发布版本分离。
- 内部模块允许重构，但公共 SPI 变更必须有弃用周期。
- 旧 DTO 通过兼容层逐步退出，不允许无限期双写。

---

## 15. 近期最值得执行的任务清单

建议不要同时开启所有改造。先做以下任务。

### P0：架构边界

- [ ] 更新 Community / Pro 架构总规范。
- [ ] 修订旧 `PenShot 边界与职责.md`。
- [ ] 明确 Core 的公共 API。
- [ ] 明确 LangGraph 只属于可选 Harness / Pro。
- [ ] 明确 NeoTask 只属于可选 Runtime Adapter。
- [ ] 明确图像生成执行器移出默认路径。
- [ ] 明确 FilmPlan 是唯一领域聚合根。
- [ ] 明确 Shared Contracts 同步和版本策略。

### P0：Core 可独立运行

- [ ] 建立无 LangGraph 的轻量 Pipeline Runner。
- [ ] 建立 LLM Port。
- [ ] 建立 Execution Port。
- [ ] 建立本地 Context Builder。
- [ ] 建立基础 Continuity Core。
- [ ] 完成单次短剧本端到端测试。

### P1：模块收敛

- [ ] 拆分 WorkflowNodes。
- [ ] 拆分 PipelineDecision。
- [ ] 拆分 WorkflowMemory。
- [ ] 拆分 WorkflowOutputFixer。
- [ ] 抽离 Script Index。
- [ ] 抽离 Prompt Renderer。
- [ ] 拆分 Asset Specification 和 Asset Execution。
- [ ] 拆分 Model Compatibility 和 Model Execution Routing。

### P1：工程质量

- [ ] 增加 Domain Unit Tests。
- [ ] 增加 Application Tests。
- [ ] 增加 Adapter Contract Tests。
- [ ] 建立 Golden Dataset。
- [ ] 建立 Community / Pro Compatibility Tests。
- [ ] 增加依赖边界自动化检查。
- [ ] 增加 Schema 兼容性检查。

---

## 16. 不建议做的事情

### 16.1 不建议推倒重写

当前 Parser、Shot Planner、Fragment Planner、Continuity 和 FilmPlan 已经有大量业务积累。重写会损失已有规则和边界处理经验。

建议采用“先抽接口，再迁实现”的方式。

### 16.2 不建议一次性移动所有目录

先建立接口，再迁移一个模块并跑回归测试。不要只做文件搬迁而不处理 import 和依赖方向。

### 16.3 不建议继续扩展 WorkflowNodes

在其职责拆分完成前，不应继续把新的业务规则堆入 `workflow_nodes.py`。

### 16.4 不建议把全部现有 Agent 都迁入 Pro

Parser、Shot Planner、Fragment Planner、Prompt Renderer、Quality Rules、基础 Continuity 都是 Community 的核心价值。

Pro 应增强这些能力，而不是让 Community 只剩接口。

### 16.5 不建议将 NeoTask 变成 PenShot 的硬依赖

PenShot 应能够同步执行；需要排队、并发、通知和任务记录时，再接入 NeoTask。

### 16.6 不建议继续在 Core 中堆叠 Agent Framework

Community 的基本工作流不需要依赖复杂 Agent Harness。框架应是可替换的执行方式。

---

## 17. 最终结论

当前 PenShot 的主要问题不是功能不足，而是**功能增长速度已经超过架构边界收敛速度**。

项目最值得保留的资产是：

1. 剧本结构化解析。
2. 镜头与片段规划。
3. FilmPlan 与共享契约。
4. 连续性锚点与确定性校验。
5. 质量检查与修复。
6. SDK / REST / MCP 等集成能力。
7. 插件 SPI 和 NeoTask Adapter 的初步设计。

项目最需要改造的部分是：

1. Community / Pro 还没有真正落实为代码边界。
2. LangGraph / LangChain 与基础执行逻辑耦合较深。
3. Workflow 复杂度集中，超大类需要拆分。
4. Memory / Context / RAG 的边界不清晰。
5. 资产生成和模型路由部分越过 PenShot 的产品职责。
6. NeoTask 任务运行时需要进一步 Adapter 化。
7. 文档和规范需要统一到最新架构决策。

**我的最终建议：先建立一个真正轻量、独立、无 Agent Framework 强制依赖的 Community Core，再将现有成熟业务能力逐项迁入；随后让 Pro 通过稳定 SPI 扩展 Harness、RAG、Memory、多 Agent 和高级规划。**

不要把当前 `neopen` 目录整体改名为 `community`，也不要直接复制一份代码到 Pro。正确路线是先确定公共领域模型、Ports、FilmPlan 和插件 SPI，再逐个迁移成熟实现。

这会比大规模重写更稳，也更符合你已经确定的 Community + Pro 商业分发模式。

---

## 附录 A：本次审查中观察到的关键代码位置

| 关注点 | 代码位置 |
|---|---|
| 工作流节点集中 | `src/penshot/neopen/agent/workflow/workflow_nodes.py` |
| 工作流决策 | `src/penshot/neopen/agent/workflow/workflow_decision.py` |
| 工作流编排 | `src/penshot/neopen/agent/workflow/workflow_pipeline.py` |
| 工作流状态 | `src/penshot/neopen/agent/workflow/workflow_state_types.py` |
| FilmPlan 映射 | `src/penshot/neopen/agent/workflow/workflow_film_plan.py` |
| 检查点 | `src/penshot/neopen/agent/workflow/workflow_checkpointer.py` |
| 工作流记忆 | `src/penshot/neopen/agent/workflow/workflow_memory.py` |
| 任务适配 | `src/penshot/neopen/task/neotask_adapter.py` |
| 任务工厂 | `src/penshot/neopen/task/task_factory.py` |
| 任务生命周期 | `src/penshot/neopen/task/task_lifecycle_service.py` |
| 本地剧本知识 | `src/penshot/neopen/knowledge/script_knowledge.py` |
| 多层记忆 | `src/penshot/neopen/knowledge/memory/` |
| 插件模型 | `src/penshot/plugins/models.py` |
| 插件注册 | `src/penshot/plugins/registry.py` |
| Schema 注册 | `src/penshot/contracts/registry.py` |
| FilmPlan 校验 | `src/penshot/contracts/validation.py` |
| Shared Contracts 同步 | `tools/sync_contracts.py` |
| 产品边界 | `docs/PenShot 边界与职责.md` |
| 工作流架构文档 | `docs/architecture/工作流职责拆分设计与实现文档.md` |
| 任务层架构文档 | `docs/architecture/任务层拆分设计与实现文档.md` |

## 附录 B：审查结论的可信范围

- **源码事实**：目录、文件、类规模、直接 import、Schema 数量、插件实现和当前代码位置，来自上传包静态检查。
- **架构判断**：模块是否应属于 Community / Pro、依赖是否应解耦、目标目录如何设计，是基于当前产品定位和目标架构作出的建议。
- **未验证事项**：运行时行为、测试通过率、实际依赖安装、CI、发布配置、性能、安全漏洞和指定 Git commit，均需要完整仓库元数据和运行环境进一步验证。
