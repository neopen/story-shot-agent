# AGENTS.md

This file provides guidance for agents working in this repository.

## Project overview

PenShot Community (`penshot`) converts short screenplays into validated,
AI-video-ready `FilmPlan` shot and prompt fragments. LangGraph is the core
orchestration engine and provides node rollback, audit loops, human
intervention and checkpoints. A Native fast path remains for window planning
and explicit opt-in. Async tasks use NeoTask and are installed through the
`task` extra.

Naming:

- `story-shot-agent` — workspace directory and GitHub repository name
- `penshot` — Python package and PyPI distribution name
- `neopen` — legacy internal namespace removed in W3; not a public API

Stack: Python 3.10+, Pydantic v2, build-time embedded `helpenx-shared-contracts`
contract bundle (current `0.4.0`, source commit recorded in `core/schema/_source.py`),
local JSON/lexical retrieval, and optional provider/runtime adapters.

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

Config: copy `.env.example` to `.env` and fill in optional LLM settings.
Environment variables use the `PENSHOT_` prefix and `__` for nesting, for
example `PENSHOT_LLM__DEFAULT__API_KEY`.

### Lint, format and type-check

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy src/penshot/core src/penshot/engine/ports src/penshot/plugins
```

Ruff and Ruff format are canonical; CI pins `ruff==0.9.10`. Mypy gates the
public core only; full `mypy src/` still has legacy type debt.
`.pre-commit-config.yaml` defines the actual hooks; Markdown is formatted with
mdformat.

### Run the app

```bash
penshot --help
penshot breakdown "剧本内容" --sync -o out.json
penshot serve-rest --port 8000
penshot serve
python -m penshot.adapters.rest.server
python -m penshot.adapters.mcp.server --max-concurrent 5 --queue-size 500
```

`main.py` is a convenience launcher that starts the REST server. The package
itself is importable from `src/penshot` unless installed.

## Architecture

The current architecture baseline is
`docs/PENSHOT-ARCH-COMMUNITY-001.md`. Historical documents under `docs/` are
context only.

The 1.0 frozen structure is defined in
`docs/architecture/PENSHOT-MIGRATION-001.md` (Approved; W0–W4 applied). New
code should follow the package boundaries described there. The empty
`engines/` placeholder has been removed, and deterministic processors live in
`agents/`.

**Public core**

- `core/domain/` — framework-independent planning requests, policies, and the
  `PlanStage` business-stage vocabulary.
- `core/contracts/` — Shared Contracts bindings and generated models;
  validation lives in `core/validation/`. `core/schema/` owns the offline schema
  registry and contract bundle loader (`PENSHOT_CONTRACTS_*`).
- `engine/ports/` — stable `LLMPort`, `PlanningEngine`, `ExecutionPort`,
  `FilmPlanRepository`, and `WorkflowFactoryPort` protocols.
- `adapters/neotask/` — async task service. NeoTask owns task state, queue,
  storage, batching and recovery; PenShot only supplies the workflow factory,
  business stages and result contract.
- `harness/` — context, human intervention and security. It no longer owns task
  state machines or task repositories.
- `engine/execution/` — use cases, execution adapters and the lightweight stage
  runner.
- `engine/community/` — default Community runtime assembly.
- `adapters/` — REST, MCP, CLI, NeoTask, and other inbound integrations.
- `plugins/` — stable public plugin SPI.
- `agents/` — business agents for parsing, shot planning, fragment splitting,
  prompt generation and quality validation.
- `providers/` — LLM, image, cache, asset and model-adapter providers.
- `config/` — runtime settings plus agent locale configs.

`FilmPlan` is the only serialized domain aggregate. Every public planning entry
must return the same contract and pass schema plus production semantic
validation.

**Default execution path**

```text
Normalize → Parse → Build Context → Plan Shots → Plan Fragments
→ Render Prompts → Validate / Continuity → FilmPlan
```

The Native fast path must run without LangGraph, LangChain, NeoTask, Redis, or
FastAPI. The default path uses LangGraph. `penshot.plan()` is the unified
synchronous entry point and accepts `pipeline="native"|"langgraph"`.

**Legacy internals**

`neopen/` has been removed. Its capabilities now live in the target packages:
`agents/` (business agents), `providers/` (LLM, image, cache, assets, model
adapter), `harness/` (lifecycle, context, human intervention, security),
`engine/community/` (default wiring, LangGraph workflow and optional retrieval), and
`adapters/neotask/` (external task-system mapping). New code must not re-introduce `penshot.neopen.*` imports.

Async tasks run `MultiAgentPipeline`, so `penshot[task]` installs both NeoTask
and LangGraph. The `workflow` extra remains available for installing only the
LangGraph workflow. Task state and `FilmPlan` domain state have different owners
and must not be conflated.

**Agent layer**

The existing agent implementations follow:

1. `agents/script_parser` — script to structured scenes, characters, dialogue and actions.
2. `agents/shot_planner` — narrative units to shots with durations.
3. `agents/storyboard_generator` — shots to video fragments of at most 5 seconds.
4. `agents/prompt_generator` — fragments to visual prompts and audio intent.
5. `agents/quality_validator` — rule and optional LLM audit of planning output.
6. `agents/quality_validator/continuity` — character, scene, style, prop and lighting continuity.

**Knowledge and context**

Community keeps current-script structured indexes, local lexical retrieval,
template retrieval, bounded context, and temporary planning state. Long-term
memory, vector search, RAG, hierarchical retrieval, and dynamic summary belong
to Professional.

`MemoryManager` therefore keeps only the short-term working layer. Medium-term
dynamic summary and long-term persistence have moved to Professional/Enterprise
behind `MemoryPort`; the community default is `NoOpMemory`.

**Continuity windows**

Community has no long-script chunker or cross-chunk validator. Above 30 scenes,
continuity checks use ordered sliding windows of at most 30 scenes with 3
overlapping scenes. Only characters appearing in multiple windows participate
in window-boundary disappearance checks.

**Public plugin SPI**

Plugins may provide capabilities and `before`/`after` `FilmPlan` enhancers.
Registration, configuration, and permission grants are explicit. Entry Point
discovery does not register or authorize a plugin. Enhancement runs on deep
copies; the host validates identity, revision, and the complete `FilmPlan`
contract.

The single navigation index for ports, stages, capabilities, permissions,
host services, lifecycle and conformance testing is
`docs/PENSHOT-EXTENSION-INDEX-001.md`.

Professional may import `penshot`, `penshot.core.contracts`,
`penshot.core.domain`, `penshot.engine.ports`, and `penshot.plugins`, but must
not import `penshot.app.*`, `penshot.engine.community.*`, `penshot.agents.*`,
`penshot.providers.*`, `penshot.harness.*`, `penshot.adapters.*`, or other
private implementation modules.

### Config system

Priority: **env vars > YAML > defaults**. Nested keys use `__` and the
`PENSHOT_` prefix. Runtime request settings are represented by
`core.domain.planning.PlanningPolicy` and mapped to legacy `ShotConfig` only at
the engine boundary.

## Conventions

- Code comments and docstrings are written in **Chinese**; follow that convention.
- Preserve `core → engine.ports → engine.execution → adapters` dependency
  direction.
- Treat current source and tests as implementation truth; historical design
  documents are context only.
- Serialize `FilmPlan` with JSON aliases and validate both schema and production
  semantics.
- Keep Agent Framework, Server, task queue, Redis, and media execution code out
  of `domain`, `ports`, and `application`.
- Do not execute image, video, or audio generation in the default Community
  path.
- Do not add parallel output models; `FilmPlan` remains canonical.
- Plugin changes require public-import boundary, permission, contract-validation
  and workflow-consistency tests.
