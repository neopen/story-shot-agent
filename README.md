# PenShot Community

PenShot 是一个面向短剧本的开源分镜规划引擎。它将自然语言剧本转换为结构化、可验证的 [FilmPlan](docs/PENSHOT-ARCH-COMMUNITY-001.md)，供下游图像、视频、音频和剪辑系统消费。

[![PyPI](https://img.shields.io/pypi/v/penshot.svg?style=flat-square&logo=pypi&logoColor=white)](https://pypi.org/project/penshot/)
[![Python](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square)](./LICENSE)
[![GitHub](https://img.shields.io/github/stars/neopen/story-shot-agent.svg?style=flat-square&logo=github)](https://github.com/neopen/story-shot-agent)

## 产品边界

PenShot 负责剧本理解、镜头规划、片段时间轴、提示词和基础连续性校验。

PenShot **不直接执行**图像、视频、配音或成片合成。下游可自由选择 PenGen、PenDub、PenFix、PenClip 或自己的生成服务。

## 核心能力

- 中文短剧本解析，支持规则与可选 LLM 路径。
- 镜头拆分、片段时长规划和提示词渲染。
- 角色、场景、道具、服装、视觉风格和引用一致性检查。
- 当前剧本结构化索引与本地词法检索。
- `FilmPlan` JSON Schema 与生产语义双重校验。
- Python SDK、CLI、REST、MCP 和插件 SPI。
- 默认同步运行，不依赖任务队列或 Agent 框架。

## 安装

最小安装：

```bash
pip install penshot
```

按需安装可选能力：

```bash
pip install "penshot[llm]"      # LLM Provider
pip install "penshot[rest]"     # REST API
pip install "penshot[task]"     # NeoTask 任务运行时
pip install "penshot[workflow]" # LangGraph 兼容工作流
pip install "penshot[redis]"    # Redis 适配
pip install "penshot[docker]"   # 容器运行所需完整能力
```

社区版最小安装不要求 LangChain、LangGraph、NeoTask、Redis 或 FastAPI。

## 快速开始

### Python SDK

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

`penshot.plan()` 是同步入口，返回经过校验的 `FilmPlan`。需要排队、并发和任务状态时，可继续使用 `penshot.api.create_penshot_agent()`，并安装 `penshot[task]`。

### CLI

```bash
penshot breakdown "早晨，一个女孩在咖啡馆读书。" --sync -o out.json
penshot --help
```

### REST API

```bash
pip install "penshot[rest]"
penshot serve-rest --port 8000
```

### MCP

```bash
penshot serve
```

## 配置

复制环境变量示例并按需填写：

```bash
cp .env.example .env
```

配置优先级为：环境变量 > YAML > 默认值。嵌套键使用 `PENSHOT_` 前缀和 `__` 分隔，例如：

```properties
PENSHOT_LLM__DEFAULT__BASE_URL=https://api.openai.com/v1
PENSHOT_LLM__DEFAULT__API_KEY=your-api-key
PENSHOT_LLM__DEFAULT__MODEL_NAME=gpt-4o
```

规则路径不需要 LLM 密钥。Embedding、Redis 和图像生成配置不属于社区版最小运行配置。

## 架构

```text
SDK / CLI / REST / MCP
          ↓
     Application
          ↓
Domain / Ports / Contracts
          ↑
       Engines
          ↑
LLM / Storage / Execution Adapters
```

- `domain`：不依赖框架的请求、策略和领域类型。
- `ports`：LLM、Planning、Execution、Repository 公共接口。
- `application`：用例和轻量阶段执行器。
- `engines`：解析、镜头规划、片段规划、提示词和质量检查。
- `adapters`：内联执行、LLM、存储、REST、MCP 等适配。
- `community`：社区版默认运行时装配。
- `plugins`：Professional 和第三方插件的稳定 SPI。

完整规范见 [Community 架构规范](docs/PENSHOT-ARCH-COMMUNITY-001.md) 和 [Professional 架构规范](docs/PENSHOT-ARCH-PRO-001.md)。

## 输出与下游接入

PenShot 输出声明式资产提示词、片段提示词、首帧指令和路由建议，默认不调用媒体生成 API。

下游消费与引用回填说明见 [资产提示词与下游接入](docs/api/资产交接与下游接入.md)。

## 插件

社区版通过 `penshot.plugins` 提供稳定 SPI。插件可声明能力和权限，并在深拷贝的 `FilmPlan` 上执行增强。Entry Point 只负责发现，不自动注册或授权。

```python
from penshot.plugins import PluginRegistry, discover_plugins

registry = PluginRegistry(granted_permissions={"workflow.extend"})
for plugin in discover_plugins():
    registry.register(plugin)
```

Professional 不得导入 `penshot.agents.*`、`penshot.engine.community.*`、`penshot.adapters.*`、`penshot.harness.*` 等社区版私有实现。

## 开发

```bash
git clone https://github.com/neopen/story-shot-agent.git
cd story-shot-agent
pip install -e ".[dev]"
PYTHONPATH=src python -m pytest
python -m ruff check .
python -m ruff format --check .
```

贡献要求见 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题请参阅 [SECURITY.md](SECURITY.md)。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，版权归 neopen 所有。再分发时须保留许可证和 [NOTICE](NOTICE)。
