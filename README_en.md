# PenShot Community

PenShot is an open-source storyboard planning engine for short screenplays. It converts natural-language scripts into validated, AI-video-ready [FilmPlan](docs/PENSHOT-ARCH-COMMUNITY-001.md) documents for downstream image, video, audio, and editing systems.

[![PyPI](https://img.shields.io/pypi/v/penshot.svg?style=flat-square&logo=pypi&logoColor=white)](https://pypi.org/project/penshot/)
[![Python](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square)](./LICENSE)
[![GitHub](https://img.shields.io/github/stars/neopen/story-shot-agent.svg?style=flat-square&logo=github)](https://github.com/neopen/story-shot-agent)

## Product boundary

PenShot handles script understanding, shot planning, fragment timing, prompt rendering, and baseline continuity validation.

PenShot does **not** execute image, video, voice, or final video generation. Downstream systems may use PenGen, PenDub, PenFix, PenClip, or their own providers.

## Features

- Rule-based and optional LLM script parsing.
- Shot segmentation, fragment duration planning, and prompt rendering.
- Character, scene, prop, costume, visual-style, and reference consistency checks.
- Current-script structured indexing and local lexical retrieval.
- `FilmPlan` JSON Schema and production semantic validation.
- Python SDK, CLI, REST, MCP, and plugin SPI.
- Synchronous execution by default, without a task queue or agent framework.

## Installation

Minimal install:

```bash
pip install penshot
```

Optional capabilities:

```bash
pip install "penshot[llm]"
pip install "penshot[rest]"
pip install "penshot[task]"
pip install "penshot[workflow]"
pip install "penshot[redis]"
pip install "penshot[docker]"
```

The minimal Community install does not require LangChain, LangGraph, NeoTask, Redis, or FastAPI.

## Quick start

```python
import penshot

film_plan = penshot.plan(
    "In the morning, a girl reads in a cafe while sunlight falls through the window.",
    policy={"max_fragment_duration": 5.0},
)

print(film_plan.model_dump_json(by_alias=True, indent=2))
```

`penshot.plan()` is the synchronous Community entry point. Use `penshot.api.create_penshot_agent()` with `penshot[task]` when queueing, concurrency control, and task status are required.

### CLI

```bash
penshot breakdown "A short screenplay" --sync -o out.json
penshot --help
```

### REST

```bash
pip install "penshot[rest]"
penshot serve-rest --port 8000
```

### MCP

```bash
penshot serve
```

## Configuration

```bash
cp .env.example .env
```

Configuration priority is environment variables > YAML > defaults. Nested keys use the `PENSHOT_` prefix and `__` separator:

```properties
PENSHOT_LLM__DEFAULT__BASE_URL=https://api.openai.com/v1
PENSHOT_LLM__DEFAULT__API_KEY=your-api-key
PENSHOT_LLM__DEFAULT__MODEL_NAME=gpt-4o
```

The rule-based path does not require an LLM key. Embedding, Redis, and image-generation settings are not part of the minimal Community runtime.

## Architecture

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

See the [Community architecture specification](docs/PENSHOT-ARCH-COMMUNITY-001.md) and [Professional architecture specification](docs/PENSHOT-ARCH-PRO-001.md) for module boundaries and compatibility rules.

## Downstream integration

PenShot emits declarative asset prompts, fragment prompts, first-frame instructions, and routing recommendations. It does not call media-generation APIs by default.

See [Asset handoff and downstream integration](docs/api/资产交接与下游接入.md).

## Plugins

Community exposes a stable SPI through `penshot.plugins`. Plugins declare capabilities and permissions explicitly and enhance deep copies of `FilmPlan`. Entry Point discovery does not register or authorize a plugin.

Professional must not import private Community modules such as `penshot.agents.*`, `penshot.engine.community.*`, `penshot.adapters.*`, or `penshot.harness.*`.

## Development

```bash
git clone https://github.com/neopen/story-shot-agent.git
cd story-shot-agent
pip install -e ".[dev]"
PYTHONPATH=src python -m pytest
python -m ruff check .
python -m ruff format --check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE). Copyright neopen. Preserve the license and [NOTICE](NOTICE) when redistributing.
