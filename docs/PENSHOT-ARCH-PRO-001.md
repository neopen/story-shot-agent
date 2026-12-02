# PenShot Pro Edition
# 长时多轮剧本工程与知识增强架构设计规范

> 文档编号：PENSHOT-ARCH-PRO-001  
> 文档版本：1.0.0  
> 文档状态：Architecture Proposal  
> 适用版本：PenShot Pro  
> 目标内容规模：约 2 小时内容，支持多次输入和持续修订  
> 核心定位：基于 Community Core 的长时、多轮、知识增强型剧本规划系统  
> 实现状态：Pro 包为 `penshot_pro`，仅通过 Community 公开包与 SPI 扩展；Community 侧结构迁移见 [PENSHOT-MIGRATION-001](architecture/PENSHOT-MIGRATION-001.md)

---

## 1. 文档目的

本文定义 PenShot Pro 的总体架构、长时任务管理、多轮输入处理、多层记忆、动态摘要、知识库、RAG、上下文管理、分层规划和企业级治理能力。

Pro 是 Community 的专业扩展，而不是另一个独立实现的 PenShot Core。

Pro 必须复用 Community 的：

- Domain Model。
- FilmPlan Contract。
- Script Parser 基础能力。
- Scene / Beat / Shot Planning。
- Character / Scene / Asset Registry。
- Visual Bible。
- Continuity Core。
- Agent SPI。
- Engine。
- Harness 基础生命周期。
- Reflection Loop。
- Human Intervention。
- Runtime Adapter Protocol。

Pro 主要解决 Community 不适合处理的长时间、多轮次和跨章节任务。

Pro 的核心能力包括：

1. 支持约 2 小时长篇内容。
2. 支持多次输入。
3. 支持增量修改。
4. 支持跨章节规划。
5. 支持多层记忆。
6. 支持动态摘要。
7. 支持项目知识库。
8. 支持高级 RAG。
9. 支持 Parent-Child Retrieval。
10. 支持 Hybrid Retrieval。
11. 支持 Reranking。
12. 支持 Evidence Attribution。
13. 支持长期执行状态。
14. 支持跨会话恢复。
15. 支持分层规划和 Replanning。
16. 支持项目级连续性管理。

Pro 的 2 小时容量不代表将完整剧本一次性发送给 LLM。必须通过分层解析、索引、摘要和按需检索管理上下文。

---

## 2. Community 与 Pro 的关系

### 2.1 核心原则

One Core, Multiple Editions。

Community 提供公共领域核心。

Pro 通过扩展 SPI 提供高级能力。

```mermaid
flowchart TB
    CONTRACT[PenShot Shared Contracts]
    COMMUNITY[PenShot Community Core]
    PRO[PenShot Pro Extensions]

    CONTRACT --> COMMUNITY
    COMMUNITY --> PRO

    PRO --> MEMORY[Memory System]
    PRO --> SUMMARY[Dynamic Summary]
    PRO --> RAG[Knowledge / RAG]
    PRO --> PLANNING[Hierarchical Planning]
    PRO --> HARNESS[Long-running Harness]
```

### 2.2 Community 负责

- 短任务。
- 当前任务上下文。
- 基础多 Agent 协作。
- 自检、自纠。
- Reflection Loop。
- 人工介入。
- 基础连续性。
- FilmPlan 输出。

### 2.3 Pro 负责

- Project 生命周期。
- Session 管理。
- 多次输入管理。
- 多版本剧本管理。
- 多层记忆。
- 动态摘要。
- 知识库。
- RAG。
- 长时上下文管理。
- 分层规划。
- 跨章节连续性增强。
- 高级评估。
- 项目级审计和治理。

### 2.4 禁止事项

1. 不复制 Community Core。
2. 不在 Pro 内重新定义 FilmPlan 公共契约。
3. 不让 Community 依赖 Pro。
4. 不让 Pro 私有结构污染公共契约。
5. 不允许 Agent 直接写入长期记忆。
6. 不允许摘要替代原始事实。
7. 不允许向量检索代替结构化状态。
8. 不允许把全部历史无限拼入 Prompt。
9. 不允许把第三方框架 State 暴露为公共 API。

---

## 3. 总体架构

```mermaid
flowchart TB
    USER[User / Studio]
    API[REST / SDK / MCP]

    APP[Pro Application Layer]
    PROJECT[Project Service]
    SESSION[Session Service]
    INPUT[Input Revision Service]

    COMMUNITY[Community Core]

    ORCH[Long-running Project Orchestrator]
    PLANNER[Hierarchical Planner]
    HARNESS[Pro Harness Extensions]

    AGENTS[Specialist Agents]

    CONTEXT[Context Assembly]
    MEMORY[Hierarchical Memory]
    SUMMARY[Dynamic Summary]
    KNOWLEDGE[Knowledge Base]
    RAG[RAG Retrieval]

    DB[(Project / Entity DB)]
    EVENT[(Event Store)]
    OBJECT[(Object Storage)]
    VECTOR[(Vector Store)]
    FULLTEXT[(Full-text Index)]
    CACHE[(Cache)]

    HUMAN[Human Review]
    OBS[Observability / Audit / Evaluation]

    CONTRACT[Shared Contracts]

    USER --> API
    API --> APP

    APP --> PROJECT
    APP --> SESSION
    APP --> INPUT

    APP --> COMMUNITY
    APP --> ORCH

    ORCH --> PLANNER
    ORCH --> HARNESS
    HARNESS --> AGENTS

    AGENTS --> CONTEXT
    CONTEXT --> MEMORY
    CONTEXT --> SUMMARY
    CONTEXT --> KNOWLEDGE
    CONTEXT --> RAG

    MEMORY --> DB
    MEMORY --> EVENT
    SUMMARY --> OBJECT
    KNOWLEDGE --> OBJECT
    RAG --> VECTOR
    RAG --> FULLTEXT

    PROJECT --> DB
    SESSION --> DB
    INPUT --> OBJECT
    INPUT --> EVENT

    ORCH --> HUMAN
    HARNESS --> OBS

    COMMUNITY --> CONTRACT
```

---

## 4. Project / Session / InputRevision

Pro 必须将项目、会话和输入版本分离。

### 4.1 Project

Project 是长期工作空间。

保存：

- 项目配置。
- 项目成员和权限。
- 全局故事设定。
- 角色注册表。
- 场景注册表。
- Visual Bible。
- 项目知识源。
- 记忆命名空间。
- 项目摘要。
- 规划版本。
- 项目级执行记录。

### 4.2 Session

Session 是一次用户交互或一轮工作。

一个 Project 可以拥有多个 Session。

Session 保存：

- 用户本轮输入。
- 用户指令。
- 当前工作目标。
- 本轮 Agent 执行记录。
- 当前待处理问题。
- 本轮摘要。
- 本轮决策。

### 4.3 InputRevision

每次上传、粘贴、补充和修改内容都必须形成独立输入版本。

建议模型：

```text
InputRevision
├── revision_id
├── project_id
├── session_id
├── source_id
├── revision_number
├── input_type
├── change_intent
├── content_reference
├── created_by
├── created_at
├── parent_revision
└── metadata
```

change_intent 至少区分：

- ADDITION。
- REPLACEMENT。
- CORRECTION。
- SUPPLEMENT。
- DEPRECATION。
- REFERENCE_ONLY。

不能将所有新输入简单追加到一个长期剧本文本中。

### 4.4 多轮输入合并

多轮输入处理流程：

1. Input Classification。
2. Source Version Identification。
3. Entity Resolution。
4. Change Detection。
5. Conflict Detection。
6. Impact Analysis。
7. Plan Update Proposal。
8. Human Approval（必要时）。
9. Commit Revision。
10. Trigger Memory / Summary / Index Updates。

冲突处理原则：

- 最新明确用户指令优先。
- 用户显式纠错优先于模型推断。
- 已确认项目事实优先于未确认候选。
- 相同权威等级的冲突不得静默解决。
- 所有修改必须保留历史版本和来源。

---

## 5. Hierarchical Memory Architecture

Pro 的记忆系统不是单一 Vector Database。

必须采用分层、分类、可追溯和可更新的记忆体系。

### 5.1 记忆层级

| 层级 | 名称 | 主要内容 |
|---|---|---|
| L0 | Working Memory | 当前 Agent 和 Step 的临时状态 |
| L1 | Session Memory | 当前会话输入、决定和待办 |
| L2 | Scene / Chapter Memory | 场景和章节摘要 |
| L3 | Entity Memory | 角色、地点、道具、关系和状态变化 |
| L4 | Project Memory | 故事主线、世界观、Visual Bible、全局约束 |
| L5 | Knowledge Memory | 用户上传文档和外部知识 |
| L6 | Episodic / Event Memory | 用户决策、修改记录和执行历史 |

### 5.2 L0 Working Memory

保存当前 Agent 执行所需的临时状态。

包括：

- 当前目标。
- 当前 Step。
- 当前输入。
- 已获取证据。
- 当前候选结果。
- 临时推理任务。
- 待执行操作。

生命周期通常较短。

不得将临时推理内容自动提升为长期项目事实。

### 5.3 L1 Session Memory

保存一次 Session 内的：

- 用户输入。
- 用户指令。
- Agent 结果。
- 人工修改。
- 本轮决策。
- 当前待办。
- Session Summary。

Session 结束后可以归档，并由 Summary Service 生成摘要。

### 5.4 L2 Scene / Chapter Memory

保存：

- 章节摘要。
- 场景摘要。
- 关键事件。
- 角色状态变化。
- 重要对白。
- 因果关系。
- 未解决问题。
- 对应镜头规划版本。

必须保留原始 Scene / Chapter 的来源引用。

### 5.5 L3 Entity Memory

管理：

- Character。
- Location。
- Prop。
- Relationship。
- Organization。
- Story Event。

每个 Entity 应具备：

- Entity ID。
- 类型。
- 当前状态。
- 历史状态。
- 属性来源。
- 关系。
- 有效时间范围。
- 版本。
- 置信度。
- 确认状态。

例如，角色的服装变化不能只保留最终状态，还应记录在哪个场景发生了变化。

### 5.6 L4 Project Memory

保存项目级长期设定：

- 世界观。
- 故事主线。
- 主题。
- 叙事风格。
- 全局角色关系。
- Visual Bible。
- 项目级连续性约束。
- 已确认的重要决定。
- 未解决的项目问题。

Project Memory 应以结构化数据为主，向量检索为辅助。

### 5.7 L5 Knowledge Memory

保存：

- 用户上传的参考文档。
- 人物小传。
- 世界观设定。
- 参考资料。
- 研究文档。
- 外部授权知识源。
- 制作规范。

通过 Knowledge Base 和 RAG 访问。

### 5.8 L6 Episodic / Event Memory

保存时间序列事件：

- 用户新增输入。
- 用户修改角色设定。
- 用户批准某项方案。
- Agent 产生某项候选。
- 人工拒绝某项建议。
- 某次执行失败。
- 某次 Replanning。
- 某个摘要被更新。

事件记忆用于还原项目演变过程。

### 5.9 Memory Record

建议统一记忆元数据：

```text
MemoryRecord
├── memory_id
├── project_id
├── memory_type
├── scope
├── payload
├── source_refs
├── source_revision
├── created_by
├── confidence
├── status
├── valid_from
├── valid_to
├── importance
├── access_policy
├── retention_policy
├── embedding_ref
├── supersedes
└── created_at
```

记忆状态：

```text
CANDIDATE
CONFIRMED
SUPERSEDED
REJECTED
```

模型抽取的事实默认只能进入 CANDIDATE。

经过人工确认或确定性规则验证后，才允许进入 CONFIRMED。

---

## 6. Memory Write Policy

长期记忆不能由 Agent 直接随意修改。

### 6.1 写入流程

```mermaid
flowchart TD
    INPUT[Input / Agent Result / Human Decision]
    EXTRACT[Fact & Entity Extraction]
    NORMALIZE[Normalize / Deduplicate]
    RESOLVE[Entity Resolution]
    CONFLICT[Conflict Detection]
    POLICY[Memory Write Policy]

    INPUT --> EXTRACT
    EXTRACT --> NORMALIZE
    NORMALIZE --> RESOLVE
    RESOLVE --> CONFLICT
    CONFLICT --> POLICY

    POLICY -->|Safe| COMMIT[Commit Memory]
    POLICY -->|Ambiguous| HUMAN[Human Review]
    POLICY -->|Rejected| REJECT[Reject]

    HUMAN --> COMMIT
    COMMIT --> INDEX[Update Index]
    INDEX --> AUDIT[Audit / Provenance]
```

### 6.2 写入规则

- 记录原始来源。
- 记录输入版本。
- 记录提取方式。
- 记录置信度。
- 记录冲突。
- 记录人工审批。
- 记录修改前后版本。
- 支持幂等。
- 支持撤销。
- 支持重新处理。

向量数据库不能作为唯一记忆存储。

结构化事实必须保存在权威数据存储中。

---

## 7. Dynamic Summary Architecture

动态摘要是 Pro 最重要的能力之一。

它不只是将长文本压缩成一段摘要，而是建立多层摘要及其依赖关系。

### 7.1 摘要类型

| 摘要 | 作用 |
|---|---|
| Session Summary | 当前会话总结 |
| Scene Summary | 场景内容与状态变化 |
| Chapter Summary | 章节结构和剧情 |
| Character Summary | 角色设定、动机和变化 |
| Storyline Summary | 主线和支线进度 |
| Project Summary | 项目整体状态 |
| Execution Summary | 长任务执行进度 |

### 7.2 摘要数据结构

```text
SummaryRecord
├── summary_id
├── project_id
├── summary_type
├── scope_id
├── content
├── source_refs
├── source_revisions
├── model_version
├── prompt_version
├── summary_version
├── quality_score
├── status
├── created_at
└── updated_at
```

### 7.3 摘要依赖关系

```mermaid
flowchart BT
    S1[Scene Summary]
    S2[Scene Summary]
    S3[Scene Summary]

    C1[Chapter Summary]
    C2[Chapter Summary]

    L[Storyline Summary]
    P[Project Summary]

    S1 --> C1
    S2 --> C1
    S3 --> C2

    C1 --> L
    C2 --> L

    L --> P
```

下层摘要发生变化时，应判断哪些上层摘要需要重新生成。

不能每次修改一个场景就重建整个项目摘要。

### 7.4 动态更新机制

触发条件：

- 新章节输入。
- 旧章节修改。
- 角色状态改变。
- 角色关系改变。
- 关键剧情事件变化。
- Visual Bible 修改。
- 用户明确要求更新。
- Context Builder 检测到上下文压力。

更新流程：

1. 检测变更。
2. 识别受影响对象。
3. 查找摘要依赖。
4. 生成局部摘要候选。
5. 校验摘要来源。
6. 评估摘要完整性。
7. 更新上层摘要。
8. 生成新版本。
9. 保存旧版本。
10. 更新 Context Index。

### 7.5 摘要质量控制

必须检查：

- 是否遗漏关键事件。
- 是否丢失角色状态变化。
- 是否错误合并时间线。
- 是否产生不存在的事实。
- 是否丢失重要约束。
- 是否与已确认项目事实冲突。

新摘要未通过质量门禁时，不得覆盖当前有效摘要。

---

## 8. Knowledge Base Architecture

### 8.1 知识源类型

支持：

- Markdown。
- TXT。
- PDF。
- DOCX。
- HTML。
- 用户上传的结构化数据。
- 项目资产元数据。
- 外部授权文档源。

每个知识源必须具有：

- Source ID。
- Project ID。
- Source Type。
- Version。
- Access Policy。
- Update Time。
- Content Hash。
- Parser Version。
- Index Status。

### 8.2 文档处理流水线

```mermaid
flowchart TD
    SOURCE[Knowledge Source]
    ACCESS[Access Control]
    PARSER[Document Parser]
    NORMALIZE[Normalize]
    STRUCTURE[Document Structure]
    CHUNK[Parent / Child Chunking]
    ENTITY[Entity Extraction]
    META[Metadata]
    EMBED[Embedding]
    INDEX[Vector / Full-text Index]

    SOURCE --> ACCESS
    ACCESS --> PARSER
    PARSER --> NORMALIZE
    NORMALIZE --> STRUCTURE
    STRUCTURE --> CHUNK
    CHUNK --> ENTITY
    ENTITY --> META
    META --> EMBED
    META --> INDEX
```

### 8.3 Chunking 策略

不能只采用固定字符长度切分。

优先识别文档结构：

- 文档。
- 章节。
- 标题。
- 段落。
- 场景。
- Beat。
- 角色卡片。
- 表格。

Parent Chunk 保留完整上下文。

Child Chunk 用于精确检索。

每个 Chunk 必须保存：

- Chunk ID。
- Parent ID。
- Source ID。
- Source Revision。
- Position。
- Metadata。
- Access Policy。
- Entity References。

剧本优先按 Scene / Beat 切分。

普通文档优先按标题和语义段落切分。

---

## 9. RAG Architecture

### 9.1 检索模式

Pro 应采用 Hybrid Retrieval，而不是只依赖 Vector Search。

包含：

1. Dense Retrieval。
2. Sparse / BM25 Retrieval。
3. Metadata Filtering。
4. Entity Retrieval。
5. Temporal Retrieval。
6. Parent-Child Expansion。
7. Reranking。
8. Deduplication。
9. Evidence Attribution。

### 9.2 RAG Pipeline

```mermaid
flowchart TD
    QUERY[User / Agent Query]

    REWRITE[Query Understanding]
    ACL[ACL Filter]

    VECTOR[Vector Retrieval]
    KEYWORD[Keyword Retrieval]
    ENTITY[Entity Lookup]

    MERGE[Result Fusion]
    RERANK[Reranking]
    EXPAND[Parent Expansion]

    EVIDENCE[Evidence Validation]
    CONTEXT[Context Assembly]
    AGENT[Agent Execution]

    QUERY --> REWRITE
    REWRITE --> ACL

    ACL --> VECTOR
    ACL --> KEYWORD
    ACL --> ENTITY

    VECTOR --> MERGE
    KEYWORD --> MERGE
    ENTITY --> MERGE

    MERGE --> RERANK
    RERANK --> EXPAND
    EXPAND --> EVIDENCE
    EVIDENCE --> CONTEXT
    CONTEXT --> AGENT
```

### 9.3 Hybrid Retrieval

Dense Retrieval 用于语义相似度。

Sparse Retrieval 用于：

- 角色名。
- 地点名。
- 道具名。
- 专有名词。
- 精确术语。
- 明确编号。

Metadata Filtering 用于：

- Project ID。
- Source ID。
- Chapter ID。
- Scene ID。
- Entity ID。
- Version。
- Time Range。
- Access Policy。

Entity Retrieval 用于直接读取结构化事实。

### 9.4 Parent-Child Retrieval

检索过程：

1. 使用 Child Chunk 获取精确匹配。
2. 对候选结果进行 Rerank。
3. 根据 Parent ID 读取上层内容。
4. 结合相邻内容补充上下文。
5. 去重。
6. 按 Token Budget 选择。
7. 生成带来源引用的 Evidence。

### 9.5 Evidence Attribution

每个检索结果必须附带：

- Source ID。
- Document ID。
- Revision。
- Chunk ID。
- Parent ID。
- Position。
- Retrieval Score。
- Access Context。

Agent 使用重要设定时，应能引用 Evidence。

没有证据的结论必须明确标记为：

- Inferred。
- Unknown。
- Unverified。

RAG 不能将推测变成事实。

---

## 10. Context Assembly

Pro 不允许将完整项目历史无限拼入 Prompt。

必须建立统一 Context Assembly Service。

### 10.1 三类 Context

#### Governance Context

包括：

- Project ID。
- Execution ID。
- User Permission。
- Tool Permission。
- Budget。
- Deadline。
- Policy。

#### Working Context

包括：

- 当前任务目标。
- 当前章节。
- 当前场景。
- 当前 Agent 工作状态。
- 当前待处理问题。
- 已选定的候选结果。

#### Model Input Context

每次模型调用时构建。

来源包括：

- 当前用户输入。
- 原始剧本片段。
- 结构化实体状态。
- Scene / Chapter Summary。
- Project Summary。
- Memory。
- RAG Evidence。
- 历史决策。

### 10.2 Context Priority

建议优先级：

1. 系统和安全约束。
2. 当前用户明确指令。
3. 当前任务目标。
4. 权威结构化事实。
5. 当前场景原文。
6. 相关 Scene / Chapter Summary。
7. 相关 Entity Memory。
8. RAG Evidence。
9. Project Summary。
10. 历史事件摘要。

不能仅根据向量相似度决定所有内容的优先级。

### 10.3 Token Budget Allocator

必须支持：

- 最大上下文 Token。
- 输出 Token 预留。
- 工具调用预留。
- 系统约束预留。
- 证据预算。
- 摘要预算。
- 动态压缩。
- 低优先级内容淘汰。

每个上下文片段都必须记录：

- Source。
- Revision。
- Authority。
- Relevance。
- Token Cost。
- Selection Reason。

---

## 11. Hierarchical Planning

Pro 必须支持分层规划。

### 11.1 规划层级

| 层级 | 规划对象 |
|---|---|
| L0 | Project Plan |
| L1 | Story Plan |
| L2 | Act / Chapter Plan |
| L3 | Scene Plan |
| L4 | Beat Plan |
| L5 | Shot Plan |

### 11.2 分层规划流程

```mermaid
flowchart TD
    PROJECT[Project Plan]
    STORY[Story Plan]
    CHAPTER[Chapter Plan]
    SCENE[Scene Plan]
    BEAT[Beat Plan]
    SHOT[Shot Plan]

    PROJECT --> STORY
    STORY --> CHAPTER
    CHAPTER --> SCENE
    SCENE --> BEAT
    BEAT --> SHOT
```

上层负责：

- 全局目标。
- 故事约束。
- 结构目标。
- 角色和世界观约束。

下层负责：

- 具体场景。
- 镜头。
- Prompt。
- 资产引用。

### 11.3 Replanning

以下情况触发 Replanning：

- 新输入改变已有章节。
- 人工修改角色设定。
- 项目级事实发生变化。
- RAG 发现关键冲突。
- Continuity Validator 发现跨章节问题。
- 规划任务失败。

Replanning 必须记录：

- 原计划。
- 新计划。
- 修改原因。
- 影响章节。
- 影响场景。
- 影响镜头。
- 回滚点。
- 是否需要人工批准。

不得默默覆盖整个项目计划。

---

## 12. Pro Multi-Agent Architecture

Pro 继承 Community 的所有 Agent 协作能力。

在此基础上增加长时项目 Agent。

### 12.1 Pro Agent

| Agent | 职责 |
|---|---|
| ProjectCoordinatorAgent | 项目级任务协调 |
| StoryArchitectAgent | 长篇故事结构分析 |
| KnowledgeResearchAgent | 知识库检索 |
| MemoryCuratorAgent | 记忆整理 |
| SummaryMaintainerAgent | 动态摘要更新 |
| ContinuityArchivistAgent | 跨章节连续性 |
| PlanReconcilerAgent | 多次输入合并 |
| EvaluationAgent | 项目级质量评估 |

### 12.2 Agent 协作原则

- 每个 Agent 拥有独立 Execution。
- Agent 之间通过结构化结果协作。
- 不共享可变全局状态。
- 不直接写长期记忆。
- 不绕过 Memory Write Policy。
- 不绕过 Validator。
- 不绕过 Human Approval。
- 每个结果必须可追溯。

### 12.3 长时协作流程

```mermaid
flowchart TD
    INPUT[New Project Input]
    CLASSIFY[Input Classifier]
    RECONCILE[Plan Reconciler]

    PROJECT[Project Coordinator]
    MEMORY[Memory Curator]
    KNOWLEDGE[Knowledge Research]
    SUMMARY[Summary Maintainer]

    PLANNER[Hierarchical Planner]
    WORKERS[Specialist Agents]
    CRITIC[Evaluation / Critic]

    HUMAN[Human Review]
    VALIDATOR[Contract / Domain Validator]

    INPUT --> CLASSIFY
    CLASSIFY --> RECONCILE

    RECONCILE --> PROJECT
    PROJECT --> MEMORY
    PROJECT --> KNOWLEDGE
    PROJECT --> SUMMARY

    MEMORY --> PLANNER
    KNOWLEDGE --> PLANNER
    SUMMARY --> PLANNER

    PLANNER --> WORKERS
    WORKERS --> CRITIC
    CRITIC --> HUMAN
    HUMAN --> VALIDATOR
```

---

## 13. Long-running Harness

Pro 需要继承 Community Harness，并增加长时任务治理能力。

### 13.1 扩展能力

- Project Execution。
- Long-running Execution。
- Multi-stage Checkpoint。
- Persistent State。
- Context Recovery。
- Memory Recovery。
- Replanning。
- Stage-level Budget。
- Project-level Budget。
- Long-running Timeout。
- Worker Recovery。
- Task Resumption。

### 13.2 状态持久化

长时任务必须先持久化关键状态，再触发下一步执行。

建议使用：

- Execution Record。
- Step Record。
- Event History。
- Checkpoint。
- Outbox Event。
- Recovery Metadata。

### 13.3 恢复原则

进程重启后：

1. 加载 Execution 状态。
2. 读取最近有效 Checkpoint。
3. 恢复 Workflow 版本。
4. 检查未完成 Step。
5. 检查外部副作用是否已提交。
6. 检查人工等待状态。
7. 恢复可恢复任务。
8. 对不可恢复任务产生明确失败原因。

不能通过简单重跑整个 Workflow 恢复长时任务。

---

## 14. Storage Architecture

Pro 应采用逻辑存储抽象。

具体技术可以替换，不应将存储产品直接写入 Domain。

| 存储能力 | 主要职责 | 可选实现 |
|---|---|---|
| Project Store | 项目和配置 | PostgreSQL |
| Entity Store | 角色、场景、道具、关系 | PostgreSQL |
| Event Store | 输入、决策、执行事件 | PostgreSQL / Event Log |
| Object Store | 原始文档和大对象 | S3 Compatible |
| Vector Store | Embedding | pgvector / Qdrant / Milvus |
| Full-text Index | BM25 和全文搜索 | PostgreSQL FTS / OpenSearch |
| Cache | 热点数据 | Redis |
| Message Bus | 异步任务和事件 | Redis Streams / RabbitMQ / Kafka |
| Model Gateway | 模型访问 | PenShot Provider Layer |

### 14.1 初始推荐

第一阶段不建议引入过多基础设施。

可以采用：

- PostgreSQL：Project、Entity、Event、Memory Metadata。
- pgvector：初始向量检索。
- Redis：缓存和异步任务。
- 本地或 S3-compatible Object Storage：原始文档和大文件。
- Model Gateway：统一模型调用。

当检索规模、并发或查询复杂度明显增长时，再将 Vector Store 和 Full-text Search 独立拆分。

---

## 15. Incremental Ingestion

Pro 必须支持增量索引。

### 15.1 更新流程

```mermaid
flowchart TD
    INPUT[New Document Revision]
    HASH[Content Hash]
    DIFF[Change Detection]
    PARSE[Parse Changed Sections]
    CHUNK[Rebuild Affected Chunks]
    EMBED[Generate Embeddings]
    INDEX[Update Index]
    INVALIDATE[Invalidate Dependent Summaries]
    AUDIT[Record Revision]

    INPUT --> HASH
    HASH --> DIFF
    DIFF --> PARSE
    PARSE --> CHUNK
    CHUNK --> EMBED
    EMBED --> INDEX
    DIFF --> INVALIDATE
    INVALIDATE --> AUDIT
    INDEX --> AUDIT
```

### 15.2 索引一致性

原始文档和结构化项目数据是权威来源。

向量索引和全文索引是可重建的派生数据。

索引失败不得导致项目事实丢失。

应具备：

- Retry。
- Idempotency。
- Index Version。
- Rebuild。
- Delete Propagation。
- Source Revision Tracking。

---

## 16. Security & Governance

Pro 必须增加项目级安全治理。

### 16.1 数据隔离

- Project Namespace。
- User Permission。
- Knowledge Source ACL。
- Memory Access Policy。
- Tenant Isolation（如启用多租户）。
- Secret Isolation。

### 16.2 RAG 安全

- ACL 在检索前执行。
- 不允许检索其他项目数据。
- 不允许检索结果改变 Agent 权限。
- 外部文档作为不可信内容。
- 关键结论保留 Evidence。
- 检索失败时明确标记。

### 16.3 Memory Security

- 记忆读取和写入分离授权。
- 高影响事实写入需审批。
- 支持记忆纠正和撤销。
- 支持数据导出和删除。
- 记录记忆变更历史。

### 16.4 Resource Governance

限制：

- 项目总 Token。
- 单次任务 Token。
- 项目总费用。
- 单次执行费用。
- 并发 Agent 数。
- 检索次数。
- 索引任务数量。
- 存储空间。
- 长时执行期限。

---

## 17. Observability / Audit / Evaluation

Pro 继承 Community 的基础观测体系，并增加长期项目指标。

### 17.1 Memory Metrics

- Memory Write Acceptance Rate。
- Memory Conflict Rate。
- Entity Resolution Accuracy。
- Memory Retrieval Hit Rate。
- Memory Staleness。

### 17.2 Summary Metrics

- Summary Fidelity。
- Summary Coverage。
- Summary Update Latency。
- Summary Staleness。
- Summary Conflict Rate。

### 17.3 RAG Metrics

- Recall@K。
- Precision@K。
- MRR。
- NDCG。
- Reranking Improvement。
- Evidence Attribution Rate。
- Groundedness。

### 17.4 Long-running Metrics

- Project Execution Recovery Rate。
- Replanning Success Rate。
- Cross-chapter Continuity Violation。
- Context Token Utilization。
- Long-running Execution Cost。
- Input Revision Merge Accuracy。

必须分别评估：

1. Retrieval Quality。
2. Context Assembly Quality。
3. Generation Quality。
4. Final FilmPlan Quality。

不能仅凭最终生成文本的主观评价判断 RAG 是否有效。

---

## 18. Testing Strategy

### Contract Tests

- Community FilmPlan Contract。
- Pro Public Output Compatibility。
- Extension SPI Compatibility。

### Memory Tests

- Memory Lifecycle。
- Memory Write Policy。
- Entity Resolution。
- Conflict Detection。
- Memory Provenance。
- Memory Rollback。

### Summary Tests

- Incremental Summary。
- Summary Dependency。
- Summary Versioning。
- Summary Fidelity。
- Summary Conflict。

### RAG Tests

- Document Parsing。
- Chunking。
- Parent-Child Retrieval。
- Hybrid Retrieval。
- Reranking。
- ACL Filtering。
- Evidence Attribution。

### Long-running Tests

- Checkpoint。
- Resume。
- Process Restart。
- Retry。
- Duplicate Event。
- Replanning。
- Human Intervention。

### Project Regression Tests

使用多轮输入测试：

1. 首次提交完整剧本。
2. 补充角色设定。
3. 修改某一场景。
4. 修改角色服饰。
5. 增加世界观文档。
6. 修改项目视觉风格。
7. 要求重新规划某个章节。
8. 检查未修改章节是否受到意外影响。
9. 检查摘要是否正确更新。
10. 检查最终 FilmPlan 是否符合契约。

---

## 19. Pro MVP 验收标准

1. 能创建和管理长期 Project。
2. 支持多个 Session。
3. 支持多次输入。
4. 支持输入版本管理。
5. 支持新增、替换、纠错和补充。
6. 支持约 2 小时内容的分层处理。
7. 不将全部内容一次性发送给 LLM。
8. 支持 L0-L6 多层记忆。
9. 支持记忆来源和版本追踪。
10. 支持 Memory Write Policy。
11. 支持 Session / Scene / Chapter / Project Summary。
12. 支持摘要增量更新。
13. 支持摘要版本和回滚。
14. 支持知识库文档接入。
15. 支持 Parent-Child Chunking。
16. 支持 Hybrid Retrieval。
17. 支持 Reranking。
18. 支持 ACL Filtering。
19. 支持 Evidence Attribution。
20. 支持 Token Budget Allocation。
21. 支持 Hierarchical Planning。
22. 支持 Replanning。
23. 支持长时任务 Checkpoint。
24. 支持进程重启恢复。
25. 支持跨章节连续性检查。
26. 支持人工审批。
27. 最终 FilmPlan 符合 Community Shared Contracts。
28. Pro 依赖 Community，不复制 Community Core。

---

## 20. Community 到 Pro 的实施路线

### P0：扩展接口冻结

- 锁定 Community Domain。
- 锁定 FilmPlan Contract。
- 锁定 Agent SPI。
- 锁定 Runtime Adapter。
- 锁定 Harness 扩展点。

### P1：项目数据模型

- Project。
- Session。
- InputRevision。
- SourceDocument。
- PlanRevision。

### P2：实体和事件管理

- Entity Resolution。
- Entity Memory。
- Story State。
- Event History。

### P3：多层记忆

- L0-L6 Memory。
- Memory Service。
- Memory Write Policy。
- Provenance。

### P4：动态摘要

- Summary Service。
- Summary Dependency Graph。
- Incremental Update。
- Summary Evaluation。

### P5：知识库

- Document Ingestion。
- Parser。
- Chunking。
- Metadata。
- ACL。

### P6：RAG

- Embedding。
- Vector Retrieval。
- Full-text Retrieval。
- Hybrid Retrieval。
- Reranking。
- Parent-Child Expansion。
- Evidence Attribution。

### P7：上下文管理

- Context Assembly。
- Context Priority。
- Token Budget Allocator。
- Context Compression。

### P8：长时运行时

- Persistent Checkpoint。
- Resume。
- Recovery。
- Replanning。
- Long-running Harness。

### P9：高级 Agent

- Project Coordinator。
- Knowledge Researcher。
- Memory Curator。
- Summary Maintainer。
- Continuity Archivist。
- Plan Reconciler。

### P10：专业发布

- Private Wheel。
- Dependency Validation。
- Contract Compatibility。
- Security Audit。
- Performance Evaluation。

---

## 21. 部署模式

### 21.1 第一阶段：Pro Private Wheel

推荐采用：

```text
penshot-contracts
       ▲
       │
penshot-community
       ▲
       │
penshot-pro
```

Community 通过公开仓库发布。

Pro 通过私有仓库开发和发布授权 Wheel。

Pro 依赖 Community 的稳定版本，不复制其源码。

### 21.2 本地部署

Pro 可以在用户本地运行：

- Community Core。
- Pro Extensions。
- PostgreSQL。
- pgvector。
- Redis。
- Object Storage。
- Model Gateway。

LLM 推理可以由用户选择远程 API 或本地模型 Provider。

### 21.3 后续企业部署

未来可以拆分：

- Project Service。
- Knowledge Ingestion Worker。
- Retrieval Service。
- Memory Service。
- Summary Service。
- Agent Runtime。
- API Gateway。
- Studio。

但第一阶段不应过度微服务化。

---

## 22. 最终架构原则

PenShot Pro 的核心价值不是简单地增加 Agent 数量，也不是单纯增加向量数据库。

它要解决的是长时项目中的持续一致性：

- 用户多次输入后，系统是否知道哪些内容发生了变化。
- 角色和世界观是否能够保持一致。
- 旧设定是否能正确更新。
- 摘要是否能够增量维护。
- 相关知识是否能准确检索。
- Agent 是否能够获得正确的上下文。
- 长时任务是否能够恢复。
- 重新规划是否会破坏未修改的内容。
- 最终镜头规划是否仍然符合统一契约。

**Community 解决短任务的多智能体规划和执行治理；Pro 解决长项目的上下文、记忆、知识、状态和持续规划治理。**

两者共享同一个 Domain Core 和公共契约，Pro 通过扩展能力形成专业产品，而不是重新建立一个独立的 PenShot 实现。