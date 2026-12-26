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
    <a href="https://shot.helpenx.com/en/docs/latest/getting-started/quick-start" target="_blank">Quick-Start</a> 
    <a href="https://github.com/neopen/story-shot-agent/issues/" target="_blank">（Issues</a> & 
    <a href="https://github.com/neopen/story-shot-agent/discussions/" target="_blank">Discussions）</a> 
  </p>



---

- 🎬 **Script to storyboard**: convert short screenplays into shots, fragments, timelines, bilingual prompts, and audio intent.
- 🧩 **Contract first**: every entry point returns the same `FilmPlan`, validated by JSON Schema and production semantics.
- 🖇️ **Dual orchestration**: LangGraph is the default full workflow; the Native fast path is available for window planning or explicit opt-in.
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
| Contract validation | Embedded shared contracts bundle, schema validation, and production semantics |
| Window planning | Plans a scene-indexed window for long scripts |
| Multiple entry points | Python SDK, CLI, REST, MCP, and plugin SPI |
| Async tasks | NeoTask manages status, queue, storage, batching, cancellation, and recovery |



## Architecture

### Layered architecture

```mermaid
flowchart TB
    subgraph ACCESS["Access layer · adapters / sdk"]
        direction LR
        SDK(["Python SDK<br/>penshot.plan() · Client"])
        CLI["CLI<br/>breakdown · serve-rest · serve"]
        REST["REST API<br/>/plan · /result/{task_id}"]
        MCP["MCP Server<br/>tool-style invocation"]
        SPI[["Plugin SPI<br/>FilmPlan before / after"]]
    end

    subgraph ORCH["Orchestration & runtime · engine"]
        direction LR
        USE["CreateShotPlan<br/>planning use case · Policy mapping"]
        RUNTIME["CommunityRuntime<br/>default wiring · port resolution"]
        LG["WorkflowOrchestrator<br/>LangGraph default orchestration"]
        NATIVE["NativeCommunityPipeline<br/>window-planning fast path"]
        TASK["NeoTask 适配<br/>queue · concurrency · retry · recovery"]
        STAGE["StageRunner<br/>single-stage execution"]
    end

    subgraph GOV["Execution governance · harness"]
        direction LR
        CTX["Context<br/>structured index · template recall"]
        HUMAN["Human Intervention<br/>pause / resume approval"]
        SEC["Security<br/>SSRF guard · request-scoped config"]
    end

    subgraph CAP["Pluggable capabilities · providers / ports"]
        direction LR
        LLM["LLM 客户端<br/>OpenAI · DeepSeek · Qwen · Ollama"]
        KB["知识检索<br/>local lexical · template recall"]
        MEM["Memory<br/>short-term working layer · Community NoOp"]
        CACHE["LLM Cache<br/>adaptive cache · memory / file"]
        MODEL["ModelRouter<br/>model routing · asset adapter"]
    end

    subgraph PIPE["Planning pipeline · agents"]
        direction LR
        P1["script_parser<br/>scenes · characters · dialogue · actions"]
        P2["shot_planner<br/>shots · durations · breakdown"]
        P3["storyboard_generator<br/>≤5s fragments · dialogue attribution"]
        P4["prompt_generator<br/>visual · negative · audio"]
        P5["quality_validator<br/>rule gate · LLM audit"]
        P6["continuity<br/>character · scene · prop · lighting"]
    end

    subgraph CONTRACT["Contracts & domain · core"]
        direction LR
        SNAP[("Shared contract bundle<br/>embedded at build time 0.4.0")]
        BIND["Pydantic 绑定<br/>JSON alias serialization"]
        VALID["Schema + production semantics"]
        DOMAIN["domain<br/>PlanningPolicy · PlanStage"]
        PLAN[["FilmPlan<br/>single serialized aggregate"]]
    end

    DOWN["Asset prompts · downstream video / audio / editing"]:::external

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

> Solid edges mark the main path; dashed edges mark context/capability injection and optional routes. The synchronous entry runs the full LangGraph workflow via `WorkflowOrchestrator`; window planning and cross-run continuity use `NativeCommunityPipeline`. Async entries are scheduled by the NeoTask adapter. Every path passes schema and production semantic validation and returns the same `FilmPlan`.

### Default planning pipeline

```mermaid
flowchart LR
    A["Normalized script"]:::io --> B["script_parser<br/>scenes / characters / dialogue / actions"]:::agent
    B --> C["Context Builder<br/>structured index · template recall"]:::gov
    C --> D["shot_planner<br/>shots & durations"]:::agent
    D --> E["storyboard_generator<br/>fragments ≤ 5s"]:::agent
    E --> F["prompt_generator<br/>visual / negative / audio"]:::agent
    F --> G["quality_validator<br/>rule gate<br/>+ optional LLM audit"]:::gate
    G --> H["continuity<br/>character / scene / style<br/>prop / lighting"]:::gate
    H --> I["FilmPlan assembly"]:::io
    I --> J["Schema + production semantic validation"]:::contract
    J --> K[["FilmPlan"]]:::out

    classDef io fill:#F8FAFC,stroke:#475569,color:#0F172A,stroke-width:1.4px
    classDef agent fill:#ECFDF5,stroke:#059669,color:#064E3B,stroke-width:1.4px
    classDef gov fill:#FFF7ED,stroke:#EA580C,color:#7C2D12,stroke-width:1.4px
    classDef gate fill:#FEF2F2,stroke:#DC2626,color:#7F1D1D,stroke-width:1.4px
    classDef contract fill:#F5F3FF,stroke:#7C3AED,color:#4C1D95,stroke-width:1.4px
    classDef out fill:#EEF2FF,stroke:#6366F1,color:#1E1B4B,stroke-width:1.4px

    linkStyle default stroke:#94A3B8,stroke-width:1.4px
```

> A failed stage triggers node-level rollback and retry; quality and continuity issues are released, auto-repaired, or escalated to human approval depending on severity.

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
- **Contract first**: the shared contract bundle generates Pydantic bindings; outputs pass schema and production semantic validation.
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

See [Asset handoff and downstream integration](https://shot.helpenx.com/en/docs/v1.0/advanced/asset-handoff/).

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

[Apache License 2.0](LICENSE). Copyright neopen (余一叶知秋尽). Preserve the license and [NOTICE](NOTICE) when redistributing.

## Contact

- GitHub: <https://github.com/neopen/story-shot-agent>
- Email: neopen.dev@gmail.com
- Docs: <https://shot.helpenx.com/en/docs/latest/>
- Website: <https://shot.helpenx.com/en/>
