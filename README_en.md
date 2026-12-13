<pre align="center">
____  _____ _   _ ____  _  _  ___  _____ 
|  _ \| ____| \ | / ___|| || |/ _ \|_   _|
| |_) |  _| |  \| \___ \| || | | | | | |  
|  __/| |___| |\  |___) | __ | |_| | | |  
|_|   |_____|_| \_|____/|_||_|\___/  |_|  
</pre>


<p align="center">
  <h1 align="center">PenShot Community</h1>
  <p align="center">
    <strong>A contract-validated storyboard planning engine for short screenplays, orchestrated with LangGraph.</strong>
  </p>
<p align="center">
  <!-- 第一行：技术栈与生态依赖 -->
  <a href="https://langchain-ai.github.io/langgraph/"><img src="https://img.shields.io/badge/LangGraph-1C3C3C.svg?style=flat-square&logo=langchain&logoColor=white" alt="LangGraph"></a>
  <a href="https://github.com/neopen/story-shot-agent"><img src="https://img.shields.io/badge/LLMs-DeepSeek%20%7C%20OpenAI%20%7C%20Qwen-4E6BFF.svg?style=flat-square" alt="LLMs"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
</p>
<p align="center">
  <!-- Package, community, and license badges -->
  <a href="https://pypi.org/project/penshot/"><img src="https://img.shields.io/pypi/v/penshot.svg?style=flat-square&logo=pypi&logoColor=white" alt="PyPI"></a>
  <a href="https://pepy.tech/project/penshot"><img src="https://img.shields.io/pepy/dt/penshot?style=flat-square&color=blue" alt="PyPI Downloads"></a>
  <a href="https://hub.docker.com/r/neotems/penshot"><img src="https://img.shields.io/docker/pulls/neotems/penshot?style=flat-square&logo=docker&logoColor=white" alt="Docker Pulls"></a>
  <a href="https://github.com/neopen/story-shot-agent"><img src="https://img.shields.io/github/stars/neopen/story-shot-agent?style=flat-square&logo=github" alt="GitHub Stars"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square" alt="License"></a>
</p>
  <p align="center">
    <a href="https://github.com/neopen/story-shot-agent/blob/main/README.md">中文</a> •
    <a href="https://shot.helpenx.com/">Website</a> •
    <a href="https://shot.helpenx.com/en/docs/" target="_blank">Docs</a> •
    <a href="https://shot.helpenx.com/en/docs/latest/getting-started/quick-start" target="_blank">快速开始</a> 
    <a href="https://shot.helpenx.com/en/docs/latest/core-design/architecture" target="_blank">Architecture</a> •
    <a href="https://github.com/neopen/story-shot-agent/issues/" target="_blank">（Issues</a> & 
    <a href="https://github.com/neopen/story-shot-agent/discussions/" target="_blank">Discussions）</a> 
  </p>






---

- 🎬 **Script to storyboard**: convert short screenplays into shots, fragments, timelines, bilingual prompts, and audio intent.
- 🧩 **Contract first**: every entry point returns the same `FilmPlan`, validated by JSON Schema and production semantics.
- 🪶 **Dual orchestration**: LangGraph is the default full workflow; the Native fast path is available for window planning or explicit opt-in.
- 🔌 **Multiple integrations**: Python SDK, CLI, REST, MCP, and a public plugin SPI.
- ⚙️ **Optional async tasks**: NeoTask owns queueing, concurrency, batching, status, and recovery when needed.



------

## Why PenShot?

| Problem | How PenShot helps |
| --- | --- |
| Screenplays are not directly consumable by video models | Parses scenes, actions, and dialogue into shots and short fragments |
| Storyboard outputs vary between tools | Uses `FilmPlan` as the single serialized aggregate for every entry point |
| Characters and scenes drift across fragments | Baseline continuity checks and per-shot appearance anchors |
| Integration channels multiply | SDK, CLI, REST, MCP, and plugins share one planning use case |
| Task infrastructure is rebuilt repeatedly | Async tasks are delegated to NeoTask |
| Community installs are too heavy | Core install avoids task queues and external stores; orchestration uses LangGraph |

## Features

| Capability | Description |
| --- | --- |
| Script parsing | Extracts scenes, characters, dialogue, and actions; rule-based and optional LLM paths |
| Shot planning | Splits narrative units into shots and estimates durations |
| Fragment splitting | Produces short fragments suitable for AI video models |
| Prompt generation | Renders visual prompts, negative prompts, and audio intent |
| Quality and continuity | Rule-based quality gate plus character, scene, style, prop, and lighting continuity |
| Contract validation | Vendored shared contracts, schema validation, and production semantics |
| Window planning | Plans a scene-indexed window for long scripts |
| Multiple entry points | Python SDK, CLI, REST, MCP, and plugin SPI |
| Async tasks | NeoTask manages status, queue, storage, batching, cancellation, and recovery |

### Documentation map

| Document | Audience | Contents |
| --- | --- | --- |
| [Quick start](#quick-start) | First-time users | Install, configure, and call via SDK / CLI / REST / MCP |
| [Asset handoff and downstream integration](docs/api/资产交接与下游接入.md) | Video and asset pipeline developers | Declarative asset prompts, fragment references, `asset_manifest` round-trip |
| [Community architecture specification](docs/PENSHOT-ARCH-COMMUNITY-001.md) | Architecture reviewers and integrators | Layer boundaries, default orchestration, contract validation, capability limits |
| [Plugin developer guide](docs/PENSHOT-PLUGIN-GUIDE-001.md) | Plugin authors | Manifest, capabilities, ports, Stage SPI, and lifecycle |
| [Extension surface index](docs/PENSHOT-EXTENSION-INDEX-001.md) | Plugin authors | Single navigation for ports, capabilities, permissions, and host services |
| [Release and versioning process](.github/RELEASE.md) | Maintainers | release-please, version computation rules, and pre-release checks |

## Architecture

### Layered architecture

```mermaid
flowchart TB
    subgraph Entry[Access layer]
        direction LR
        E1[Python SDK]
        E2[CLI]
        E3[REST API]
        E4[MCP]
        E5[Plugin SPI]
    end

    subgraph App[Application use cases]
        direction LR
        U1[penshot.plan]
        U2[TaskFactory]
        U3[CreateShotPlan]
        U4[ExecutionPort]
    end

    subgraph Runtime[Runtime]
        direction LR
        R1[CommunityRuntime]
        R2[NativeCommunityPipeline]
        R3[NeoTask TaskPool]
        R4[LangGraph Workflow]
    end

    subgraph Pipeline[Planning pipeline]
        direction LR
        P1[Normalize] --> P2[Parse] --> P3[Context] --> P4[Shots] --> P5[Fragments] --> P6[Prompt] --> P7[Quality / Continuity]
    end

    subgraph Contract[Contract layer]
        direction LR
        K1[Shared contract snapshot] --> K2[Pydantic bindings] --> K3[Schema validation] --> K4[Production semantics]
    end

    subgraph Capability[Pluggable capabilities]
        direction LR
        C1[LLM]
        C2[Knowledge]
        C3[Memory]
        C4[Cache]
        C5[Model Adapter]
    end

    subgraph Harness[Execution governance]
        direction LR
        H1[Context]
        H2[Human Intervention]
        H3[Security / SSRF]
    end

    subgraph Output[Output and downstream]
        direction LR
        O1[FilmPlan]
        O1 --> O2[Asset prompts]
        O1 --> O3[Video / Audio / Editing]
    end

    E1 --> U1
    E2 --> U1
    E3 --> U2
    E4 --> U2
    E5 -.-> O1
    U1 --> U3
    U2 --> U4
    U3 --> R1 --> R2 --> P1
    U4 --> R3 --> R4 --> P1
    P7 --> K3 --> K4 --> O1
    C1 -.-> P2
    C2 -.-> P3
    C3 -.-> P6
    C4 -.-> C1
    C5 -.-> P6
    H1 -.-> P3
    H2 -.-> P7
    H3 -.-> E3
```

### Default planning pipeline

```mermaid
flowchart LR
    A[Normalized script] --> B[script_parser<br/>scenes / characters / dialogue / actions]
    B --> C[Context Builder<br/>structured index and template recall]
    C --> D[shot_planner<br/>shots and durations]
    D --> E[storyboard_generator<br/>fragments up to 5 seconds]
    E --> F[prompt_generator<br/>visual / negative / audio prompts]
    F --> G[quality_validator<br/>rule-based and optional LLM gate]
    G --> H[continuity<br/>character / scene / style / prop / lighting]
    H --> I[FilmPlan assembly]
    I --> J[Contract validation]
    J --> K[FilmPlan]
```

### Layer responsibilities

| Layer | Directory | Responsibility |
| --- | --- | --- |
| Domain and contracts | `core/` | Planning requests and policies, business stages, shared contract bindings, schema and production validation |
| Ports and use cases | `engine/` | Stable ports, planning use cases, Community assembly |
| Business agents | `agents/` | Script parsing, shot planning, fragment splitting, prompt generation, quality and continuity |
| Pluggable capabilities | `providers/` | LLM, knowledge, memory, cache, assets, and model adapters |
| Execution governance | `harness/` | Context, human intervention, and security policies |
| Inbound adapters | `adapters/` | SDK, CLI, REST, MCP, and NeoTask task execution |
| Extension SPI | `plugins/` | FilmPlan `before` / `after` enhancements and capability declarations |

- **Synchronous path**: `penshot.plan()` uses the full LangGraph workflow by default. Window planning or cross-run continuity context uses the Native fast path, or pass `pipeline="native"` explicitly.
- **Async path**: REST, MCP, and task-based SDKs → `TaskFactory` → NeoTask `TaskPool` → workflow, returning the same `FilmPlan`.
- **Contract first**: shared contract snapshots generate Pydantic bindings; outputs pass schema and production semantic validation.
- **Pluggable**: LLM, knowledge, memory, cache, and model adapters are injected through ports; Community provides safe defaults.

## Quick start

### 1. Install

```bash
pip install penshot
```

Optional capabilities:

| Install | Capability | Main dependencies |
| --- | --- | --- |
| `pip install penshot` | Synchronous planning + window planning | LangGraph, Pydantic, Pydantic Settings |
| `pip install "penshot[llm]"` | OpenAI / DeepSeek / Qwen / Ollama model access | langchain-openai, langchain-ollama, dashscope |
| `pip install "penshot[task]"` | Async tasks: queue, concurrency, batching, retries, checkpoint recovery | NeoTask + LangGraph |
| `pip install "penshot[rest]"` | REST API server | FastAPI, uvicorn, NeoTask |
| `pip install "penshot[redis]"` | NeoTask Redis task storage | redis |
| `pip install "penshot[full]"` | All runtime extras, suited for deployment | — |
| `pip install "penshot[dev]"` | Tests and static checks | pytest, ruff, mypy |
| `pip install "penshot[workflow]"` | Compatibility alias (LangGraph is already a core dependency) | — |

The minimal Community install does not require LangChain, NeoTask, Redis, or FastAPI; LangGraph is included in the core dependencies.

LangGraph is the core orchestration dependency. The synchronous path uses it by default; window planning or cross-run continuity context uses the Native fast path, or pass `pipeline="native"`. Async tasks are scheduled by NeoTask.

### 2. Configure

```bash
cp .env.example .env
```

Configuration priority is environment variables > YAML > defaults. Nested keys use the `PENSHOT_` prefix and `__` separator:

```properties
PENSHOT_LLM__DEFAULT__BASE_URL=https://api.openai.com/v1
PENSHOT_LLM__DEFAULT__API_KEY=your-api-key
PENSHOT_LLM__DEFAULT__MODEL_NAME=gpt-4o
```

The rule-based path does not require an LLM key. Redis is only needed for NeoTask Redis task storage.

### 3. Usage

#### Synchronous Python SDK

```python
import penshot

film_plan = penshot.plan(
    "In the morning, a girl reads in a cafe while sunlight falls through the window.",
    policy={"max_fragment_duration": 5.0},
)

print(film_plan.model_dump_json(by_alias=True, indent=2))
```

#### Async task SDK

Install `penshot[task]` (NeoTask with the LangGraph workflow) when queueing, concurrency, batching, or task status is required:

```python
from penshot.sdk import create_penshot_agent

agent = create_penshot_agent(max_concurrent=5)

task_id = agent.breakdown_script_async(
    "In the morning, a girl reads in a cafe.",
    callback=lambda result: print(f"Task {result.task_id} completed"),
)

status = agent.get_task_status(task_id)
result = agent.wait_for_result(task_id, timeout=300)
```

#### CLI

```bash
penshot breakdown "A short screenplay" --sync -o out.json
penshot --help
```

| Command | Purpose |
| --- | --- |
| `penshot breakdown <script> --sync -o out.json` | Plan synchronously and write `FilmPlan` |
| `penshot breakdown <script>` | Submit an async task and print the task ID |
| `penshot breakdown -f script.txt --sync` | Read the screenplay from a file |
| `penshot status <task_id>` / `penshot result <task_id>` | Query status and result |
| `penshot cancel <task_id>` | Cancel a running task |
| `penshot batch -f scripts.txt --wait` | Batch submit (one screenplay per line) |
| `penshot queue-status` | Inspect queue and concurrency usage |

`--language zh|en` selects the output language and `--timeout` bounds async waiting.

#### REST

```bash
pip install "penshot[rest]"
penshot serve-rest --port 8000
```

Health checks live at `/health`; planning and task routes share the `/api/v1` prefix:

| Method and path | Purpose |
| --- | --- |
| `POST /api/v1/storyboard` | Submit an async task |
| `POST /api/v1/storyboard/sync` | Plan synchronously and return the result |
| `POST /api/v1/storyboard/batch` | Batch submit |
| `GET /api/v1/status/{task_id}` / `GET /api/v1/result/{task_id}` | Status and result |
| `GET /api/v1/tasks` | Task list |
| `GET /api/v1/queue/status` / `GET /api/v1/stats` | Queue and statistics |
| `DELETE /api/v1/task/{task_id}` | Cancel a task |
| `GET /api/v1/task/{task_id}/approval` | Inspect pending approval |
| `POST /api/v1/task/{task_id}/approve` | Submit a human decision |
| `GET /api/v1/config` / `GET /api/v1/languages` | Runtime config and language support |

#### MCP

```bash
penshot serve
```

Built-in tools: `breakdown_script`, `get_task_status`, `get_task_result`, `cancel_task`, `list_tasks`, `get_queue_status`, `get_stats`.

#### Downstream asset handoff

PenShot emits declarative instructions and does not call image, video, or audio generation APIs by default. Downstream systems can consume asset prompts and fragment references, then return real asset references through `asset_manifest`.

See [Asset handoff and downstream integration](docs/api/资产交接与下游接入.md).

## Quality gate and human approval

Planning output must pass contract validation, production semantics, and continuity checks. A failed audit does not fail the run outright; it enters a controlled repair and escalation flow:

1. **Rule-based audit is on by default**, optionally combined with LLM audit. Issues are located per fragment and shot.
2. **Automatic repair first**: issues that map to prompts or fragments go through a bounded repair loop.
3. **Escalation to human approval**: when no repair strategy applies, rounds make no progress, or the retry budget is exhausted, the workflow pauses and the task moves to `waiting` instead of silently returning disputed output.

Two approval channels are available:

- **REST**: `GET /api/v1/task/{task_id}/approval` to inspect, `POST /api/v1/task/{task_id}/approve` to decide.
- **Console**: when `penshot serve-rest` runs in the foreground, a paused task prints its details and options in the terminal.

Available decisions: `CONTINUE`, `APPROVE`, `RETRY`, `REPAIR`, `ESCALATE`, `ABORT`, `EDIT_ASSET`.

## Output contract

Every entry point returns the same `FilmPlan`. A minimal example:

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
    "title": "Late Night Call",
    "content": "Late at night, Lin Ran curls up on the sofa as the phone screen lights up.",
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

## Docker

```bash
wget https://raw.githubusercontent.com/neopen/story-shot-agent/main/docker-compose.yml
wget https://raw.githubusercontent.com/neopen/story-shot-agent/main/.env.example -O .env
docker compose up -d
```

Or run the container directly:

```bash
docker run -d \
  --name penshot \
  -p 8000:8000 \
  -e PENSHOT_LLM__DEFAULT__BASE_URL="https://api.deepseek.com" \
  -e PENSHOT_LLM__DEFAULT__API_KEY="sk-xxxxxxxxxxxxxxxxxxxxxxxxxxx" \
  -e PENSHOT_LLM__DEFAULT__MODEL_NAME="deepseek-v4-flash" \
  neotems/penshot:latest
```

## Notes

| Topic | Description |
| --- | --- |
| Network | The LLM path needs access to the configured model service; the rule path can run offline |
| Long scripts | Community provides scene-indexed window planning; chunking, merging, and cross-chunk enhancement belong to Professional |
| Duration | Actual AI video output duration may vary; planned fragment duration constrains upstream planning |
| Language | Chinese screenplays are the primary focus; other languages continue to improve |
| Audio | Audio intent and prompts are provided; lip sync and mixing are downstream responsibilities |
| Task storage | NeoTask uses in-memory storage by default; SQLite and Redis are optional |
| Errors | Quality and continuity checks surface actionable issues; extreme failures may require human intervention |

## FAQ

**Can it run without an LLM key?**
Yes. The rule-based path runs fully offline and `penshot.plan()` still returns a contract-validated `FilmPlan`; wiring an LLM only improves shot planning and prompt detail.

**Does it generate images or videos?**
No. Community emits declarative prompts and asset manifests only. Image generation is disabled by default (`PENSHOT_IMAGE__DEFAULT__ENABLED=false`); rendering happens downstream or in Professional.

**Why is a task stuck in `waiting`?**
The quality audit did not converge and is awaiting a human decision. Inspect with `GET /api/v1/task/{task_id}/approval` and respond via `POST /api/v1/task/{task_id}/approve`, or answer the prompt when `serve-rest` runs in the foreground.

**How do I skip LangGraph?**
Call `penshot.plan(script, pipeline="native")`. The Native path covers window planning and explicit fast execution without the LangGraph runtime.

**How long a screenplay is supported?**
Up to 30 scenes are checked as a whole; beyond that, continuity uses 30-scene windows with 3-scene overlap. Chunking, merging, and cross-chunk enhancement belong to Professional.

## Development

```bash
git clone https://github.com/neopen/story-shot-agent.git
cd story-shot-agent
pip install -e ".[dev]"
pytest
python -m ruff check .
python -m ruff format --check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE). Copyright neopen. Preserve the license and [NOTICE](NOTICE) when redistributing.

## Contact

- GitHub: <https://github.com/neopen/story-shot-agent>
- Email: neopen.dev@gmail.com
- Docs: <https://shot.helpenx.com/en/docs/latest/>
- Website: <https://shot.helpenx.com/en/>
