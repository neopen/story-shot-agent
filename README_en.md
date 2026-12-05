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
    <strong>A lightweight, contract-validated storyboard planning engine for short screenplays.</strong>
  </p>
  <p align="center">
    <a href="https://pypi.org/project/penshot/"><img src="https://img.shields.io/pypi/v/penshot.svg?style=flat-square&logo=pypi&logoColor=white" alt="PyPI"></a>
    <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square" alt="License"></a>
    <a href="https://github.com/neopen/story-shot-agent"><img src="https://img.shields.io/github/stars/neopen/story-shot-agent.svg?style=flat-square&logo=github" alt="GitHub Stars"></a>
  </p>
  <p align="center">
    <a href="README.md">中文</a> •
    <a href="https://shot.helpenx.com/">Website</a> •
    <a href="docs/README.md">Docs</a> •
    <a href="docs/PENSHOT-ARCH-COMMUNITY-001.md">Architecture</a> •
    <a href="https://github.com/neopen/story-shot-agent/issues">Issues</a>
  </p>
</p>

---

- 🎬 **Script to storyboard**: convert short screenplays into shots, fragments, timelines, bilingual prompts, and audio intent.
- 🧩 **Contract first**: every entry point returns the same `FilmPlan`, validated by JSON Schema and production semantics.
- 🪶 **Lightweight by default**: the synchronous path does not require LangGraph, NeoTask, Redis, or FastAPI.
- 🔌 **Multiple integrations**: Python SDK, CLI, REST, MCP, and a public plugin SPI.
- ⚙️ **Optional async tasks**: NeoTask owns queueing, concurrency, batching, status, and recovery when needed.

## Why PenShot?

| Problem | How PenShot helps |
| --- | --- |
| Screenplays are not directly consumable by video models | Parses scenes, actions, and dialogue into shots and short fragments |
| Storyboard outputs vary between tools | Uses `FilmPlan` as the single serialized aggregate for every entry point |
| Characters and scenes drift across fragments | Baseline continuity checks and per-shot appearance anchors |
| Integration channels multiply | SDK, CLI, REST, MCP, and plugins share one planning use case |
| Task infrastructure is rebuilt repeatedly | Async tasks are delegated to NeoTask |
| Community installs are too heavy | Core install avoids agent frameworks, task queues, and external stores |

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

## Architecture

```mermaid
flowchart TD
    subgraph Access[Access layer]
        A1[Python SDK]
        A2[CLI]
        A3[REST API]
        A4[MCP]
    end

    subgraph Sync[Synchronous path]
        S1[penshot.plan]
        S2[Community Runtime]
    end

    subgraph Async[Async tasks]
        T1[TaskFactory]
        T2[NeoTask TaskPool]
    end

    subgraph Core[Planning core]
        C1[Script parsing]
        C2[Shot planning]
        C3[Fragment splitting]
        C4[Prompt generation]
        C5[Quality and continuity]
    end

    subgraph Contract[Contracts]
        K1[core/contracts]
        K2[core/validation]
    end

    A1 --> S1
    A2 --> S1
    A3 --> T1
    A4 --> T1
    S1 --> S2 --> C1
    T1 --> T2 --> C1
    C1 --> C2 --> C3 --> C4 --> C5
    C5 --> K2 --> O1[FilmPlan]
```

- **Synchronous path**: `penshot.plan()` runs the Community use case without loading a task queue.
- **Async path**: REST, MCP, and task-based SDKs submit through `TaskFactory` to NeoTask and return the same `FilmPlan`.
- **Contract layer**: shared contract snapshots and validation are independent of runtime frameworks.
- **Ports**: LLM, knowledge, memory, and model adapters are injected; Community provides safe defaults.

## Quick start

### 1. Install

```bash
pip install penshot
```

Optional capabilities:

```bash
pip install "penshot[llm]"       # LLM provider
pip install "penshot[task]"      # NeoTask async task runtime
pip install "penshot[rest]"      # REST API
pip install "penshot[workflow]"  # Optional LangGraph-compatible workflow
pip install "penshot[redis]"     # NeoTask Redis task storage
```

The minimal Community install does not require LangChain, LangGraph, NeoTask, Redis, or FastAPI.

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

Install `penshot[task]` when queueing, concurrency, batching, or task status is required:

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

#### REST

```bash
pip install "penshot[rest]"
penshot serve-rest --port 8000
```

#### MCP

```bash
penshot serve
```

#### Downstream asset handoff

PenShot emits declarative instructions and does not call image, video, or audio generation APIs by default. Downstream systems can consume asset prompts and fragment references, then return real asset references through `asset_manifest`.

See [Asset handoff and downstream integration](docs/api/资产交接与下游接入.md).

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
- Email: helpenx@gmail.com
- Docs: <https://shot.helpenx.com/docs/>
- Website: <https://helpenx.com/>
