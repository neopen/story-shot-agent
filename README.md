<pre align="center">
____  _____ _   _ ____  _  _  ___  _____ 
|  _ \| ____| \ | / ___|| || |/ _ \|_   _|
| |_) |  _| |  \| \___ \| || | | | | | |  
|  __/| |___| |\  |___) | __ | |_| | | |  
|_|   |_____|_| \_|____/|_||_|\___/  |_|  
</pre>


<h1 align="center">🎬 剧本分镜智能体 (PenShot Community)</h1>
  <p align="center">
    <strong>面向短剧本的可验证分镜规划引擎，基于 LangGraph 编排，输出 AI 视频就绪的 FilmPlan 契约，确保叙事连续性。</strong>
  </p>
  <p align="center">
  <!-- 第一行：技术栈与生态依赖 -->
  <a href="https://langchain-ai.github.io/langgraph/"><img src="https://img.shields.io/badge/LangGraph-1C3C3C.svg?style=flat-square&logo=langchain&logoColor=white" alt="LangGraph"></a>
  <a href="https://github.com/neopen/story-shot-agent"><img src="https://img.shields.io/badge/LLMs-DeepSeek%20%7C%20OpenAI%20%7C%20Qwen-4E6BFF.svg?style=flat-square" alt="LLMs"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
</p>
<p align="center">
  <!-- 包版本、社区数据与许可证 -->
  <a href="https://pypi.org/project/penshot/"><img src="https://img.shields.io/pypi/v/penshot.svg?style=flat-square&logo=pypi&logoColor=white" alt="PyPI"></a>
  <a href="https://pepy.tech/project/penshot"><img src="https://img.shields.io/pepy/dt/penshot?style=flat-square&color=blue" alt="PyPI Downloads"></a>
  <a href="https://hub.docker.com/r/neotems/penshot"><img src="https://img.shields.io/docker/pulls/neotems/penshot?style=flat-square&logo=docker&logoColor=white" alt="Docker Pulls"></a>
  <a href="https://github.com/neopen/story-shot-agent"><img src="https://img.shields.io/github/stars/neopen/story-shot-agent?style=flat-square&logo=github" alt="GitHub Stars"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square" alt="License"></a>
</p>
<p align="center">
    <a href="https://github.com/neopen/story-shot-agent/blob/main/README_en.md" target="_blank">English</a> •
    <a href="https://shot.helpenx.com/" target="_blank"><b>官网</b></a> •
    <a href="https://shot.helpenx.com/docs/latest/core-design/architecture" target="_blank">技术架构</a> •
    <a href="https://shot.helpenx.com/docs/latest/getting-started/quick-start" target="_blank">快速开始</a> 
    <a href="https://github.com/neopen/story-shot-agent/issues/" target="_blank">（问题反馈</a> & 
    <a href="https://github.com/neopen/story-shot-agent/discussions/" target="_blank">需求讨论）</a> 
</p>


---

- 🎬 **剧本到分镜**：将短剧本转换为镜头、片段、时间轴、双语提示词与音频意图。
- 🧩 **契约优先**：所有入口返回同一份 `FilmPlan`，并通过 JSON Schema 与生产语义双重校验。
- 🖇️ **双编排模式**：默认 LangGraph 完整编排，Native 快速路径可按需显式选择。
- 🔌 **多端接入**：Python SDK、CLI、REST、MCP 与插件 SPI，一套核心多处复用。
- ⚙️ **异步任务可选**：需要排队、并发、批次与恢复时，由 NeoTask 统一管理任务状态。



------

## 为什么选择 PenShot？

| 痛点 | PenShot 的解决方式 |
| --- | --- |
| 剧本难以直接喂给视频模型 | 解析场景、动作与对白，规划镜头和不超过 5 秒的片段 |
| 分镜结果格式不统一 | 以 `FilmPlan` 作为唯一序列化聚合，所有入口返回同一契约 |
| 角色、场景、道具跨片段不一致 | 基础连续性检查与按镜头持久化的外观锚点 |
| 接入方式分散 | SDK、CLI、REST、MCP 与插件 SPI 共享同一规划用例 |
| 任务治理重复建设 | 异步任务交由 NeoTask 管理队列、状态、批次与恢复 |
| 社区版依赖过重 | 核心安装不包含任务队列与外部存储；默认编排使用 LangGraph |

## 核心功能

| 能力 | 说明 |
| --- | --- |
| 剧本解析 | 识别场景、角色、对白与动作，支持规则路径与可选 LLM 路径 |
| 镜头规划 | 按叙事单元拆分镜头并估算时长 |
| 片段切分 | 将镜头切分为适配 AI 视频模型的短片段 |
| 提示词生成 | 生成画面提示词、负面提示词与音频意图 |
| 质量与连续性 | 规则质量门禁，检查角色、场景、风格、道具与光线连续性 |
| 契约校验 | 内嵌共享契约包、Schema 校验与生产语义校验 |
| 窗口规划 | 按解析后的场景索引规划局部窗口，支持长剧本分段调用 |
| 多端入口 | Python SDK、CLI、REST、MCP、插件 SPI |
| 异步任务 | NeoTask 统一管理任务状态、队列、存储、批次、取消与恢复 |



------

## 系统架构

### 分层架构

```mermaid
flowchart TB
    subgraph ACCESS["接入层 · adapters / sdk"]
        direction LR
        SDK(["Python SDK<br/>penshot.plan() · Client"])
        CLI["CLI<br/>breakdown · serve-rest · serve"]
        REST["REST API<br/>/plan · /result/{task_id}"]
        MCP["MCP Server<br/>工具化调用"]
        SPI[["Plugin SPI<br/>FilmPlan before / after"]]
    end

    subgraph ORCH["编排与运行时 · engine"]
        direction LR
        USE["CreateShotPlan<br/>规划用例 · Policy 映射"]
        RUNTIME["CommunityRuntime<br/>默认装配 · 端口解析"]
        LG["WorkflowOrchestrator<br/>LangGraph 默认编排"]
        NATIVE["NativeCommunityPipeline<br/>窗口规划快速路径"]
        TASK["NeoTask 适配<br/>队列 · 并发 · 重试 · 恢复"]
        STAGE["StageRunner<br/>单阶段执行"]
    end

    subgraph GOV["执行治理 · harness"]
        direction LR
        CTX["Context<br/>结构化索引 · 模板召回"]
        HUMAN["Human Intervention<br/>审批暂停 / 恢复"]
        SEC["Security<br/>SSRF 防护 · 请求级配置"]
    end

    subgraph CAP["可插拔能力 · providers / ports"]
        direction LR
        LLM["LLM 客户端<br/>OpenAI · DeepSeek · 通义 · Ollama"]
        KB["知识检索<br/>本地词法 · 模板召回"]
        MEM["Memory<br/>短期工作层 · 社区 NoOp"]
        CACHE["LLM Cache<br/>自适应缓存 · 内存 / 文件"]
        MODEL["ModelRouter<br/>模型路由 · 资产适配"]
    end

    subgraph PIPE["规划流水线 · agents"]
        direction LR
        P1["script_parser<br/>场景 · 角色 · 对白 · 动作"]
        P2["shot_planner<br/>镜头 · 时长 · 分镜"]
        P3["storyboard_generator<br/>≤5 秒片段 · 对白归属"]
        P4["prompt_generator<br/>画面 · 负面 · 音频"]
        P5["quality_validator<br/>规则门禁 · LLM 审查"]
        P6["continuity<br/>角色 · 场景 · 道具 · 光线"]
    end

    subgraph CONTRACT["契约与领域 · core"]
        direction LR
        SNAP[("共享契约包<br/>构建期内嵌 0.4.0")]
        BIND["Pydantic 绑定<br/>JSON alias 序列化"]
        VALID["Schema + 生产语义校验"]
        DOMAIN["domain<br/>PlanningPolicy · PlanStage"]
        PLAN[["FilmPlan<br/>唯一序列化聚合"]]
    end

    DOWN["资产提示词 · 下游视频 / 音频 / 剪辑"]:::external

    SDK --> USE
    CLI --> USE
    REST --> TASK
    MCP --> TASK
    LG --> P1
    NATIVE -.-> P1
    RUNTIME -.-> CTX
    RUNTIME -.-> LLM
    CTX -.-> P1
    LLM -.-> P1
    P6 --> VALID
    PLAN --> DOWN

    classDef entry fill:#EEF2FF,stroke:#6366F1,color:#1E1B4B,stroke-width:1.4px
    classDef orch fill:#E0F2FE,stroke:#0284C7,color:#0C4A6E,stroke-width:1.4px
    classDef gov fill:#FFF7ED,stroke:#EA580C,color:#7C2D12,stroke-width:1.4px
    classDef cap fill:#FDF2F8,stroke:#DB2777,color:#831843,stroke-width:1.4px
    classDef pipe fill:#ECFDF5,stroke:#059669,color:#064E3B,stroke-width:1.4px
    classDef contract fill:#F5F3FF,stroke:#7C3AED,color:#4C1D95,stroke-width:1.4px
    classDef external fill:#FFFFFF,stroke:#94A3B8,color:#475569,stroke-dasharray:5 3

    class SDK,CLI,REST,MCP,SPI entry
    class USE,RUNTIME,LG,NATIVE,TASK,STAGE orch
    class CTX,HUMAN,SEC gov
    class LLM,KB,MEM,CACHE,MODEL cap
    class P1,P2,P3,P4,P5,P6 pipe
    class SNAP,BIND,VALID,DOMAIN,PLAN contract

    style ACCESS fill:#F8FAFF,stroke:#C7D2FE,stroke-width:1px
    style ORCH fill:#F0F9FF,stroke:#BAE6FD,stroke-width:1px
    style GOV fill:#FFFBF5,stroke:#FED7AA,stroke-width:1px
    style CAP fill:#FDF4FA,stroke:#FBCFE8,stroke-width:1px
    style PIPE fill:#F0FDF4,stroke:#A7F3D0,stroke-width:1px
    style CONTRACT fill:#FAF8FF,stroke:#DDD6FE,stroke-width:1px
```

> 实线为主链路，虚线为上下文 / 能力注入与可选路径。同步入口默认经 `WorkflowOrchestrator` 走 LangGraph 完整编排，窗口规划与跨轮连续性上下文走 `NativeCommunityPipeline`；异步入口经 NeoTask 适配调度，最终都通过 Schema 与生产语义校验并返回同一份 `FilmPlan`。

### 默认规划流水线

```mermaid
flowchart LR
    A["规范化剧本"]:::io --> B["script_parser<br/>场景 / 角色 / 对白 / 动作"]:::agent
    B --> C["Context Builder<br/>结构化索引 · 模板召回"]:::gov
    C --> D["shot_planner<br/>镜头与时长"]:::agent
    D --> E["storyboard_generator<br/>≤ 5 秒片段"]:::agent
    E --> F["prompt_generator<br/>画面 / 负面 / 音频"]:::agent
    F --> G["quality_validator<br/>规则门禁<br/>+ 可选 LLM 审查"]:::gate
    G --> H["continuity<br/>角色 / 场景 / 风格<br/>道具 / 光线"]:::gate
    H --> I["FilmPlan 组装"]:::io
    I --> J["Schema + 生产语义校验"]:::contract
    J --> K[["FilmPlan"]]:::out

    classDef io fill:#F8FAFC,stroke:#475569,color:#0F172A,stroke-width:1.4px
    classDef agent fill:#ECFDF5,stroke:#059669,color:#064E3B,stroke-width:1.4px
    classDef gov fill:#FFF7ED,stroke:#EA580C,color:#7C2D12,stroke-width:1.4px
    classDef gate fill:#FEF2F2,stroke:#DC2626,color:#7F1D1D,stroke-width:1.4px
    classDef contract fill:#F5F3FF,stroke:#7C3AED,color:#4C1D95,stroke-width:1.4px
    classDef out fill:#EEF2FF,stroke:#6366F1,color:#1E1B4B,stroke-width:1.4px

    linkStyle default stroke:#94A3B8,stroke-width:1.4px
```

> 任一阶段失败都会进入节点级回滚与重试；质量门禁与连续性问题按严重度决定放行、自动修复或转人工审批。

### 分层职责

| 层 | 目录 | 职责 |
| --- | --- | --- |
| 领域与契约 | `core/` | 规划请求与策略、业务阶段、共享契约绑定、Schema 与生产语义校验 |
| 端口与用例 | `engine/` | 稳定端口、规划用例、Community 默认装配 |
| 业务智能体 | `agents/` | 剧本解析、镜头规划、片段切分、Prompt 生成、质量与连续性 |
| 可插拔能力 | `providers/` | LLM、知识、记忆、缓存、资产与模型适配 |
| 执行治理 | `harness/` | 上下文、人工介入、安全策略 |
| 接入适配 | `adapters/`、`sdk/` | Python SDK、CLI、REST、MCP、NeoTask 任务执行 |
| 扩展 SPI | `plugins/` | FilmPlan `before` / `after` 增强与能力声明 |

- **同步路径**：`penshot.plan()` 默认使用 LangGraph 完整编排；窗口规划或跨轮连续性上下文自动使用 Native 快速路径，也可显式传 `pipeline="native"`。
- **异步路径**：REST、MCP 与任务式 SDK → `TaskFactory` → NeoTask `TaskPool` → 工作流，执行完成后返回同一份 `FilmPlan`。
- **契约优先**：共享契约包生成 Pydantic 绑定，输出前执行 Schema 与生产语义双重校验。
- **可插拔**：LLM、知识、记忆、缓存与模型适配均通过端口注入，社区版提供默认空实现。



------

## 快速开始

### 1. 安装

最小安装：

```bash
pip install penshot
```

按需安装可选能力：

| 安装方式 | 能力 | 主要依赖 |
| --- | --- | --- |
| `pip install penshot` | 同步规划 + 窗口规划 | LangGraph、Pydantic、Pydantic Settings |
| `pip install "penshot[llm]"` | OpenAI / DeepSeek / 通义千问 / Ollama 模型接入 | langchain-openai、langchain-ollama、dashscope |
| `pip install "penshot[task]"` | 异步任务：队列、并发、批次、重试、检查点恢复 | NeoTask + LangGraph |
| `pip install "penshot[rest]"` | REST API 服务（含剧本文件导入） | FastAPI、uvicorn、NeoTask、pypdf、python-docx |
| `pip install "penshot[redis]"` | NeoTask Redis 任务存储 | redis |
| `pip install "penshot[full]"` | 上述运行时合集，适合部署 | — |
| `pip install "penshot[dev]"` | 测试与静态检查 | pytest、ruff、mypy |
| `pip install "penshot[workflow]"` | 兼容别名（LangGraph 已在核心依赖中） | — |

最小安装不要求 LangChain、NeoTask、Redis 或 FastAPI；LangGraph 已包含在核心依赖中。

LangGraph 是核心编排依赖。同步默认使用 LangGraph；窗口规划或跨轮连续性上下文使用 Native 快速路径，也可显式传 `pipeline="native"`。异步任务由 NeoTask 调度。

### 2. 配置

```bash
cp .env.example .env
```

配置优先级为：环境变量 > YAML > 默认值。嵌套键使用 `PENSHOT_` 前缀和 `__` 分隔：

```properties
PENSHOT_LLM__DEFAULT__BASE_URL=https://api.openai.com/v1
PENSHOT_LLM__DEFAULT__API_KEY=your-api-key
PENSHOT_LLM__DEFAULT__MODEL_NAME=gpt-4o
```

规则路径不需要 LLM 密钥。Redis 仅在选择 NeoTask Redis 任务存储时需要配置。

### 3. 使用方式

#### 同步 Python SDK

```python
import penshot

film_plan = penshot.plan(
    "早晨，一个女孩在咖啡馆读书，阳光透过窗户。",
    policy={
        "max_fragment_duration": 5.0,
        "prompt_length_max": 200,
    },
)

print(film_plan.model_dump_json(by_alias=True, indent=2))
```

`penshot.plan()` 是同步入口，返回经过契约校验的 `FilmPlan`。

#### 异步任务 SDK

需要排队、并发、批次与任务状态时，安装 `penshot[task]`（包含 NeoTask 与 LangGraph 工作流）：

```python
from penshot.sdk import create_penshot_agent

agent = create_penshot_agent(max_concurrent=5)

task_id = agent.breakdown_script_async(
    "早晨，一个女孩在咖啡馆读书，阳光透过窗户。",
    callback=lambda result: print(f"任务 {result.task_id} 已完成"),
)

status = agent.get_task_status(task_id)
result = agent.wait_for_result(task_id, timeout=300)
```

#### CLI

```bash
penshot breakdown "早晨，一个女孩在咖啡馆读书。" --sync -o out.json
penshot --help
```

| 命令 | 用途 |
| --- | --- |
| `penshot breakdown <剧本> --sync -o out.json` | 同步规划，直接输出 `FilmPlan` |
| `penshot breakdown <剧本>` | 异步提交任务，返回任务 ID |
| `penshot breakdown -f script.txt --sync` | 从文件读取剧本 |
| `penshot status <task_id>` / `penshot result <task_id>` | 查询任务状态与结果 |
| `penshot cancel <task_id>` | 取消运行中的任务 |
| `penshot batch -f scripts.txt --wait` | 批量提交（每行一个剧本） |
| `penshot queue-status` | 查看队列与并发占用 |

`--language zh|en` 控制输出语言，`--timeout` 控制异步等待上限。

#### REST API

```bash
pip install "penshot[rest]"
penshot serve-rest --port 8000
```

健康检查位于 `/health`，规划与任务接口统一在 `/api/v1` 前缀下：

| 方法与路径 | 用途 |
| --- | --- |
| `POST /api/v1/storyboard` | 提交异步任务 |
| `POST /api/v1/storyboard/sync` | 同步规划并直接返回结果 |
| `POST /api/v1/storyboard/batch` | 批量提交 |
| `POST /api/v1/scripts/upload` | 上传剧本文件并提取文本（txt/md/pdf/docx） |
| `POST /api/v1/scripts/load-directory` | 按服务器本机目录批量加载剧本 |
| `GET /api/v1/status/{task_id}` / `GET /api/v1/result/{task_id}` | 查询状态与结果 |
| `GET /api/v1/tasks` | 任务列表 |
| `GET /api/v1/queue/status` / `GET /api/v1/stats` | 队列与统计信息 |
| `DELETE /api/v1/task/{task_id}` | 取消任务 |
| `GET /api/v1/task/{task_id}/approval` | 查看待审批内容 |
| `POST /api/v1/task/{task_id}/approve` | 提交人工决策 |
| `GET /api/v1/config` / `GET /api/v1/languages` | 运行时配置与语言能力 |

目录加载接口会读取服务端本机路径，仅应部署在本机或可信内网；旧版 `.doc` 二进制格式需先转换为 `.docx` 或 PDF。

#### MCP

```bash
penshot serve
```

内置工具：`breakdown_script`、`get_task_status`、`get_task_result`、`cancel_task`、`list_tasks`、`get_queue_status`、`get_stats`。

#### 下游资产交接

PenShot 只产出声明式指令，默认不调用任何生图、生视频或配音 API。下游可从结果中读取资产提示词与片段引用，生成资产后通过 `asset_manifest` 回填：

```python
result = agent.wait_for_result(task_id)
data = result.data

asset_plan = data["asset_plan"]
packages = data["instructions"]["route_plan"]["adapted_packages"]
```

详见 [资产交接与下游接入](https://shot.helpenx.com/docs/latest/advanced/asset-handoff)。

## 质量门禁与人工介入

规划结果必须同时通过契约校验、生产语义校验和连续性检查。质量审计不通过时不会直接失败，而是进入受控的修复与升级流程：

1. **规则审计默认开启**，可选叠加 LLM 审计；问题按片段与镜头定位。
2. **自动修复优先**：可定位到提示词或片段的问题会走自动修复循环，逐轮重试。
3. **升级为人工审批**：修复策略不可用、连续多轮无进展或超出重试上限时，工作流暂停，任务转为 `waiting`，不会静默放行带问题的结果。

人工介入有两条通道：

- **REST**：`GET /api/v1/task/{task_id}/approval` 查看待审批内容，`POST /api/v1/task/{task_id}/approve` 提交决策。
- **控制台**：以前台方式运行 `penshot serve-rest` 时，任务暂停会在终端打印任务信息与选项。

可选决策：`CONTINUE`、`APPROVE`、`RETRY`、`REPAIR`、`ESCALATE`、`ABORT`、`EDIT_ASSET`（控制台支持输入编号或名称）。

## 输出结构

所有入口输出同一份 `FilmPlan`。以下为精简示例：

```json
{
  "schema": "penshot.film_plan",
  "schema_version": "1.0",
  "plan_id": "film_plan_001",
  "revision": 1,
  "timeline_origin": "2026-12-05T12:00:00Z",
  "status": "READY",
  "script": {
    "script_id": "script_001",
    "title": "雨夜来电",
    "content": "深夜，林然裹着毯子蜷在沙发上，手机屏幕亮起。",
    "language": "zh-CN"
  },
  "storyboard": {
    "storyboard_id": "storyboard_001",
    "script_id": "script_001",
    "sequence_ids": ["sequence_001"]
  },
  "shots": [],
  "fragments": [],
  "prompts": [],
  "continuity": {
    "score": 100.0,
    "character_states": [],
    "scene_states": [],
    "issues": []
  },
  "quality_report": {
    "report_id": "quality_001",
    "script_id": "script_001",
    "overall_score": 100.0,
    "verdict": "PASS"
  }
}
```

完整字段以 [FilmPlan 契约](https://shot.helpenx.com/docs/latest/core-design/contracts) 与共享契约包为准。

## Docker 快速部署

### 1. 准备配置

```bash
wget https://raw.githubusercontent.com/neopen/story-shot-agent/main/docker-compose.yml
wget https://raw.githubusercontent.com/neopen/story-shot-agent/main/.env.example -O .env
```

编辑 `.env`，填入 LLM 配置。

### 2. 启动服务

```bash
docker compose up -d
```

也可以直接使用 `docker run`：

```bash
docker run -d \
  --name penshot \
  -p 8000:8000 \
  -e PENSHOT_LLM__DEFAULT__BASE_URL="https://api.deepseek.com" \
  -e PENSHOT_LLM__DEFAULT__API_KEY="sk-xxxxxxxxxxxxxxxxxxxxxxxxxxx" \
  -e PENSHOT_LLM__DEFAULT__MODEL_NAME="deepseek-v4-flash" \
  neotems/penshot:latest
```

## 系统说明与注意事项

| 类别 | 说明 |
| --- | --- |
| 网络依赖 | 使用 LLM 路径时需要稳定访问所选模型服务；规则路径可离线运行 |
| 长剧本处理 | 社区版提供按场景索引的窗口规划；超长剧本的分块、合并与跨块增强属于专业版 |
| 生成时长 | AI 视频模型的实际输出时长可能存在偏差，片段时长用于约束上游规划 |
| 多语言支持 | 当前针对中文剧本深度优化，其他语言持续迭代 |
| 声音同步 | 仅提供音频意图与提示词，口型同步与环境音融合由下游工具负责 |
| 任务存储 | 异步任务默认使用 NeoTask 内存存储，可按需切换 SQLite 或 Redis |
| 错误处理 | 质量门禁与连续性检查会给出可诊断问题；极端异常可能需要人工介入 |

### 社区版与专业版能力边界

| 能力 | 社区版 | 专业版 |
| --- | --- | --- |
| `FilmPlan` 契约与语义校验 | 支持 | 复用社区契约 |
| Native / LangGraph 双编排 | 支持 | 复用 |
| REST / MCP / CLI 接入 | 支持 | 复用 |
| 异步任务（NeoTask） | 支持，含重试、检查点、取消 | 复用并扩展调度 |
| 人工审批 | 暂停/恢复（`waiting` + 信号与 REST 审批接口） | 多角色、版本校验与并发审批 |
| 插件增强（before/after `FilmPlan`） | 支持 | 通过私有扩展包增强 |
| 短期工作记忆与当前剧本本地检索 | 支持 | 复用并扩展 |
| 长期记忆 / RAG / 分层检索 | 不支持 | 支持 |
| 长剧本分块与跨块连续性 | 不支持（30 场景滑动窗口） | 支持 |
| 沙箱执行 | 不支持，不声明 `sandbox-support` 能力 | 由部署环境提供 |

能力缺失以共享契约中缺少对应声明为准；社区版不会声明沙箱执行能力。

## 开发路线图

- **1.x**：稳定 `FilmPlan` 契约、插件 SPI、NeoTask 任务后端与多端接口。
- **文档与示例**：持续补充下游接入示例、任务治理实践与插件模板。
- **专业版**：分层记忆、RAG 检索、长剧本分块与高级连续性/评估能力。

## 常见问题

**没有 LLM 密钥能跑吗？**
可以。规则路径可完全离线运行，`penshot.plan()` 仍会返回通过契约校验的 `FilmPlan`；接入 LLM 后镜头规划与提示词的细节更充分。

**会生成图片或视频吗？**
不会。社区版只产出声明式提示词与资产清单，图像生成默认关闭（`PENSHOT_IMAGE__DEFAULT__ENABLED=false`），实际生成由下游流水线或专业版负责。

**任务一直停在 `waiting` 是什么原因？**
说明质量审计未收敛，正在等待人工决策。用 `GET /api/v1/task/{task_id}/approval` 查看待审内容，再 `POST /api/v1/task/{task_id}/approve` 提交决策；前台运行 `serve-rest` 时终端也会给出选项。

**如何跳过 LangGraph 走快速路径？**
`penshot.plan(script, pipeline="native")`。Native 路径用于窗口规划与显式快速执行，不依赖 LangGraph 运行时。

**支持多长的剧本？**
30 个场景以内整体检查；超过 30 个场景按 30 场景窗口、3 场景重叠做连续性检查。超长剧本的分块、合并与跨块增强属于专业版。

## 贡献指南

欢迎通过 Issue 或 Pull Request 参与共建：

- 报告问题：提供复现步骤、环境信息与错误日志。
- 功能建议：使用 `Enhancement` 标签。
- 代码优化：性能、架构、契约测试与文档修正。

本地开发：

```bash
git clone https://github.com/neopen/story-shot-agent.git
cd story-shot-agent
pip install -e ".[dev]"
pytest
```

提交前请运行：

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest
```

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，版权归 neopen 所有。随附的 [NOTICE](NOTICE) 文件包含归属声明，再分发时须与许可证文本一并保留。

- 允许商业使用、修改与再分发，并包含明确的专利授权。
- 再分发时需保留版权声明、许可证文本与 NOTICE 文件。
- 许可证不授予商标使用权。

[Apache-2.0](LICENSE) © 2025-2026 neopen (余一叶知秋尽)

## 联系方式

- GitHub：<https://github.com/neopen/story-shot-agent>
- 官网：https://shot.helpenx.com/
- 文档：<https://shot.helpenx.com/docs/latest/>
- 邮箱：neopen.dev@gmail.com
- 博客：<https://pengline.cn/>
- 星阵万象：<https://helpenx.com/>

感谢开源社区的技术支持。如果本项目对您有帮助，欢迎 Star 与反馈。
