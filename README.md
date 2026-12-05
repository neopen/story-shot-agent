<p align="center">
<pre align="center">
____  _____ _   _ ____  _  _  ___  _____ 
|  _ \| ____| \ | / ___|| || |/ _ \|_   _|
| |_) |  _| |  \| \___ \| || | | | | | |  
|  __/| |___| |\  |___) | __ | |_| | | |  
|_|   |_____|_| \_|____/|_||_|\___/  |_|  
</pre>

  <h1 align="center">PenShot Community</h1>
  <p align="center">
    <strong>轻量、可验证的短剧本分镜规划引擎，输出 AI 视频就绪的 FilmPlan 契约。</strong>
  </p>
  <p align="center">
    <a href="https://pypi.org/project/penshot/"><img src="https://img.shields.io/pypi/v/penshot.svg?style=flat-square&logo=pypi&logoColor=white" alt="PyPI"></a>
    <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square" alt="License"></a>
    <a href="https://github.com/neopen/story-shot-agent"><img src="https://img.shields.io/github/stars/neopen/story-shot-agent.svg?style=flat-square&logo=github" alt="GitHub Stars"></a>
  </p>
  <p align="center">
    <a href="https://github.com/neopen/story-shot-agent/blob/main/README_en.md">English</a> •
    <a href="https://shot.helpenx.com/">官网</a> •
    <a href="docs/README.md">文档</a> •
    <a href="docs/PENSHOT-ARCH-COMMUNITY-001.md">架构</a> •
    <a href="https://github.com/neopen/story-shot-agent/issues">问题反馈</a>
  </p>
</p>

---

- 🎬 **剧本到分镜**：将短剧本转换为镜头、片段、时间轴、双语提示词与音频意图。
- 🧩 **契约优先**：所有入口返回同一份 `FilmPlan`，并通过 JSON Schema 与生产语义双重校验。
- 🪶 **轻量可独立运行**：同步路径不依赖 LangGraph、NeoTask、Redis 或 FastAPI。
- 🔌 **多端接入**：Python SDK、CLI、REST、MCP 与插件 SPI，一套核心多处复用。
- ⚙️ **异步任务可选**：需要排队、并发、批次与恢复时，由 NeoTask 统一管理任务状态。

## 为什么选择 PenShot？

| 痛点 | PenShot 的解决方式 |
| --- | --- |
| 剧本难以直接喂给视频模型 | 解析场景、动作与对白，规划镜头和不超过 5 秒的片段 |
| 分镜结果格式不统一 | 以 `FilmPlan` 作为唯一序列化聚合，所有入口返回同一契约 |
| 角色、场景、道具跨片段不一致 | 基础连续性检查与按镜头持久化的外观锚点 |
| 接入方式分散 | SDK、CLI、REST、MCP 与插件 SPI 共享同一规划用例 |
| 任务治理重复建设 | 异步任务交由 NeoTask 管理队列、状态、批次与恢复 |
| 社区版依赖过重 | 核心安装不要求 Agent 框架、任务队列或外部存储 |

## 核心功能

| 能力 | 说明 |
| --- | --- |
| 剧本解析 | 识别场景、角色、对白与动作，支持规则路径与可选 LLM 路径 |
| 镜头规划 | 按叙事单元拆分镜头并估算时长 |
| 片段切分 | 将镜头切分为适配 AI 视频模型的短片段 |
| 提示词生成 | 生成画面提示词、负面提示词与音频意图 |
| 质量与连续性 | 规则质量门禁，检查角色、场景、风格、道具与光线连续性 |
| 契约校验 | 共享契约快照、Schema 校验与生产语义校验 |
| 窗口规划 | 按解析后的场景索引规划局部窗口，支持长剧本分段调用 |
| 多端入口 | Python SDK、CLI、REST、MCP、插件 SPI |
| 异步任务 | NeoTask 统一管理任务状态、队列、存储、批次、取消与恢复 |

## 系统架构

```mermaid
flowchart TD
    subgraph Access[接入层]
        A1[Python SDK]
        A2[CLI]
        A3[REST API]
        A4[MCP]
    end

    subgraph Sync[同步路径]
        S1[penshot.plan]
        S2[Community Runtime]
    end

    subgraph Async[异步任务]
        T1[TaskFactory]
        T2[NeoTask TaskPool]
    end

    subgraph Core[规划核心]
        C1[剧本解析]
        C2[镜头规划]
        C3[片段切分]
        C4[提示词生成]
        C5[质量与连续性]
    end

    subgraph Contract[契约层]
        K1[core/contracts]
        K2[core/validation]
    end

    subgraph Providers[可插拔能力]
        P1[LLM Provider]
        P2[Knowledge Port]
        P3[Memory Port]
        P4[Model Adapter]
    end

    A1 --> S1
    A2 --> S1
    A3 --> T1
    A4 --> T1
    S1 --> S2 --> C1
    T1 --> T2 --> C1
    C1 --> C2 --> C3 --> C4 --> C5
    C5 --> K2 --> O1[FilmPlan]
    P1 -.-> C1
    P2 -.-> C2
    P3 -.-> C4
    P4 -.-> C5
```

- **同步路径**：`penshot.plan()` 直接执行社区版规划用例，不加载任务队列。
- **异步路径**：REST、MCP 与任务式 SDK 通过 `TaskFactory` 提交到 NeoTask，执行完成后返回同一份 `FilmPlan`。
- **契约层**：共享契约快照与校验逻辑独立于运行框架，专业版可复用。
- **可插拔能力**：LLM、知识、记忆与模型适配通过端口注入，社区版提供默认空实现。

## 快速开始

### 1. 安装

最小安装：

```bash
pip install penshot
```

按需安装可选能力：

```bash
pip install "penshot[llm]"       # LLM Provider
pip install "penshot[task]"      # NeoTask 异步任务运行时
pip install "penshot[rest]"      # REST API
pip install "penshot[workflow]"  # 可选 LangGraph 兼容工作流
pip install "penshot[redis]"     # NeoTask Redis 任务存储
```

社区版最小安装不要求 LangChain、LangGraph、NeoTask、Redis 或 FastAPI。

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

需要排队、并发、批次与任务状态时，安装 `penshot[task]`：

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

#### REST API

```bash
pip install "penshot[rest]"
penshot serve-rest --port 8000
```

#### MCP

```bash
penshot serve
```

#### 下游资产交接

PenShot 只产出声明式指令，默认不调用任何生图、生视频或配音 API。下游可从结果中读取资产提示词与片段引用，生成资产后通过 `asset_manifest` 回填：

```python
result = agent.wait_for_result(task_id)
data = result.data

asset_plan = data["asset_plan"]
packages = data["instructions"]["route_plan"]["adapted_packages"]
```

详见 [资产交接与下游接入](docs/api/资产交接与下游接入.md)。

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

完整字段以 [FilmPlan 契约](docs/PENSHOT-ARCH-COMMUNITY-001.md) 与共享契约快照为准。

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

## 开发路线图

- **1.x**：稳定 `FilmPlan` 契约、插件 SPI、NeoTask 任务后端与多端接口。
- **文档与示例**：补齐下游接入、任务治理与插件开发示例。
- **专业版**：分层记忆、RAG 检索、长剧本分块与高级连续性/评估能力。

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

[Apache-2.0](LICENSE) © 2025 neopen

## 联系方式

- GitHub：<https://github.com/neopen/story-shot-agent>
- 邮箱：helpenx@gmail.com
- 文档：<https://shot.helpenx.com/docs/>
- 博客：<https://pengline.cn/>
- 星阵万象：<https://helpenx.com/>

感谢开源社区的技术支持。如果本项目对您有帮助，欢迎 Star 与反馈。
