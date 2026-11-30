# AGENTS.md

This file provides guidance for agents working in this repository.

## Project overview

PenShot Community (`penshot`) converts scripts into shot-level, AI-video-ready
prompt fragments. It preserves the LangGraph multi-agent workflow and targets
short dramas, including scripts that produce roughly two minutes of video.

Naming:

- `story-shot-agent` — workspace directory and GitHub repository name
- `penshot` — Python package and PyPI distribution name
- `neopen` — internal domain package under `src/penshot/neopen`

Stack: Python 3.10+, LangChain/LangGraph, NeoTask, Pydantic v2,
`helpenx-shared-contracts`, local JSON/lexical retrieval, and FastAPI/uvicorn
for REST.

## Commands

Install editable with development tooling:

```bash
pip install -e ".[dev]"
```

When the package is not installed, run tests from the source tree:

```bash
PYTHONPATH=src python -m pytest
PYTHONPATH=src python -m pytest tests/unit/test_workflow_plugins.py -q
```

Config: copy `.env.example` to `.env` and fill in LLM/embedding keys. Environment
variables use the `PENSHOT_` prefix and `__` for nesting, for example
`PENSHOT_LLM__DEFAULT__API_KEY`.

### Lint, format and type-check

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy src/
```

Ruff and Ruff format are canonical. `.pre-commit-config.yaml` defines the actual
hooks; Markdown is formatted with mdformat.

### Run the app

```bash
story-shot-agent --help                       # CLI (also aliased as vs-agent)
story-shot-agent breakdown "剧本内容" --sync -o out.json   # one-shot
story-shot-agent serve-rest --port 8000       # REST API server
story-shot-agent serve                        # MCP server
python main.py                                # REST server, auto-creates venv + installs deps
python -m penshot.http_server                 # REST server (module form)
python -m penshot.mcp_server --max-concurrent 5 --queue-size 500
```

Note: `main.py` (repo root) is a launcher that inserts `src/` into `sys.path`, creates/activates a venv, installs deps, then starts uvicorn — the package itself is importable only from `src/penshot` unless installed.

## Architecture

Layered, top-to-bottom. Current task and workflow details are in
`docs/architecture/任务层拆分设计与实现文档.md` and
`docs/architecture/工作流职责拆分设计与实现文档.md`.

**Access layer** (`src/penshot/`)

- `api/function_calls.py` — public SDK: `PenshotFunction` / `create_penshot_agent()`.
- `api/rest_api.py`, `http_server.py`, `app/` — FastAPI REST service.
- `mcp_server.py`, `mcp_http_server.py` — MCP servers.
- `cli.py` — console entry points (`story-shot-agent`, `vs-agent`,
  `story-shot-agent-serve`).

**Shared contracts**

- `third_party/helpenx-shared-contracts` — Git submodule with canonical schemas.
- `src/penshot/contracts/` — public models, generated models, offline schema
  registry and JSON Schema plus production semantic validation.
- `FilmPlan` is the canonical serialized domain aggregate.

**Task layer** (`neopen/task/`)

- `TaskFactory` is the unified submission entry.
- `NeoTaskAdapter` integrates NeoTask `TaskPool` and projects native state and
  progress into the legacy PenShot API.
- `TaskManager` remains a compatibility coordinator over
  `TaskLifecycleService`, `TaskRepository` and `WorkflowRegistry`; native task
  operations require the adapter assembled by `TaskFactory`.
- NeoTask owns queue execution, native task status and recovery. LangGraph
  checkpoints remain the authority for workflow resume.
- Native progress is `0..1`; the legacy projection is `0..100`.
- `AsyncTaskProcessor` is only a compatibility alias for `NeoTaskAdapter`.

**Workflow layer** (`neopen/agent/workflow/`)

- `workflow_pipeline.py` — per-task pipeline and graph invocation.
- `workflow_orchestrator.py` — graph construction.
- `workflow_nodes.py` — node implementations.
- `workflow_decision.py` — conditional routing and loop limits.
- `workflow_state_types.py` — input/config/domain/execution/output/error state.
- `workflow_film_plan.py` — FilmPlan and private Agent DTO compatibility views.
- `workflow_plugin_host.py` — plugin enhancement at invocation and output
  boundaries.

`DomainState.film_plan` is the only serialized domain aggregate. `ParsedScript`,
`ShotSequence`, `FragmentSequence`, `AIVideoInstructions` and
`QualityAuditReport` remain private cached views. In-place mutations are committed
before checkpoint serialization, and legacy checkpoints migrate to FilmPlan when
loaded. The workflow retains conditional routes, stage retries, loop caps, human
intervention, quality audit and deterministic repair, continuity repair rounds,
and Memory/SQLite checkpointer resume.

**Agent layer** (`neopen/agent/`)

1. `script_parser` — script to structured scenes, characters, dialogue and actions.
2. `shot_segmenter` — narrative units to shots with durations.
3. `video_splitter` — shots to video fragments of at most 5 seconds.
4. `prompt_converter` — fragments to visual prompts and audio intent.
5. `quality_auditor` — rule and LLM audit of duration, format and content.
6. `continuity_guardian` — character, scene, style, prop and lighting continuity.

Control nodes include `LOOP_CHECK`, `ERROR_HANDLER`, `HUMAN_INTERVENTION` and
`GENERATE_OUTPUT`.

**Knowledge and memory layer** (`neopen/knowledge/`)

- `MemoryManager` and short/medium/long-term memory support continuity.
- `WorkflowMemory.after_stage_completion()` is the unified stage-memory entry.
- `PromptTemplateManager` and `ScriptKnowledgeBase` use JSON persistence and
  deterministic lexical ranking; no embeddings or vector database are created.
- `LongTermMemory` persists key values and bounded text records as JSON.
- Professional owns LlamaIndex/RAG enhancements and integrates only through the
  public `penshot.plugins` SPI.

**Continuity windows**

Community has no long-script chunker or cross-chunk validator. Above 30 scenes,
continuity checks use ordered sliding windows of at most 30 scenes with 3
overlapping scenes. Only characters appearing in multiple windows participate in
window-boundary disappearance checks.

**Public plugin SPI** (`src/penshot/plugins/`)

- Stable public package for Professional and third-party plugins.
- Plugins may provide capabilities and `before`/`after` FilmPlan enhancers.
- Registration, configuration and permission grants are explicit. Entry Point
  discovery does not register or authorize a plugin.
- Enhancement runs on deep copies. The host validates identity, revision and the
  complete FilmPlan contract, increments revision once, and writes audit history
  under `extensions["penshot.plugins"]`.
- Plugins cannot modify LangGraph nodes, `TaskManager` or the checkpointer.
- Professional may import `penshot`, `penshot.contracts` and `penshot.plugins`,
  but must not import `penshot.core`, `penshot.agents`, `penshot.engine` or
  `penshot.neopen` internals.

Inject a registry with `create_penshot_agent(plugin_registry=registry)` or
`create_task_factory(plugin_registry=registry)`. Custom two-argument
`pipeline_factory(task_id, config)` implementations remain supported.

**Infrastructure** (`neopen/client/`, `neopen/cache/`, `neopen/config/`,
`neopen/tools/`, `utils/`)

- LLM client factories support openai, qwen, deepseek, ollama and huggingface.
- Caching includes `llm_cache` and `adaptive_llm_cache`.

### Config system

Priority: **env vars > YAML > defaults**. Nested keys use `__` and the
`PENSHOT_` prefix. Runtime request settings live in `neopen/shot_config.py`
`ShotConfig` (fragment duration 1–5s, `duration_split_threshold=5.5`, prompt
20–200 words, `max_total_loops=20`, `workflow_timeout=1800s`).

## Conventions

- Code comments and docstrings are written in **Chinese**; follow that convention.
- Preserve the task/workflow/agent/knowledge layering.
- Treat current source and tests as implementation truth; historical design documents are context only.
- Serialize FilmPlan with JSON aliases and validate both its schema and production semantics.
- Every agent follows the same shape: `base_*` → `rule_*`/`llm_*` → `*_factory.py` → `*_agent.py` (the wrapper used by the workflow).
- The workflow routes via `PipelineState` values: `success | valid | needs_repair | needs_retry | needs_human | failed | abort` — a node returning `needs_repair`/`needs_retry` loops back to itself or an earlier stage.
- New pipeline stages require: a `PipelineNode` enum value, a node registration + conditional edge in `workflow_pipeline.py`, and a node method + decision function in `workflow_nodes.py` / `workflow_decision.py`.
- Plugin changes require public-import boundary, permission, contract-validation and workflow-consistency tests.
