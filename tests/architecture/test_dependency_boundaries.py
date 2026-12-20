import ast
from pathlib import Path

import pytest

SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "penshot"
CONTRACT_PACKAGES = ("core/contracts", "core/validation", "plugins")
FORBIDDEN_IMPORTS = {
    "fastapi",
    "langchain",
    "langchain_community",
    "langchain_core",
    "langgraph",
    "neotask",
    "penshot.adapters",
    "penshot.app",
    "penshot.sdk",
    "redis",
}
# 内层包不得依赖外层实现：core 只能向下依赖自身，engine.execution 只能依赖
# core 与 engine.ports。
INNER_LAYER_FORBIDDEN = {
    "core": {
        "penshot.config",
        "penshot.engine",
        "penshot.agents",
        "penshot.logger",
        "penshot.providers",
        "penshot.harness",
        "penshot.plugins",
        "penshot.utils",
    },
    "engine/execution": {
        "penshot.engine.community",
        "penshot.agents",
        "penshot.providers",
        "penshot.harness",
        "penshot.plugins",
    },
}


def _is_type_checking(test: ast.expr) -> bool:
    """识别 ``if TYPE_CHECKING:`` 分支，其中的导入不产生运行期依赖。"""
    return isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"


def _import_roots(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    def walk(node: ast.AST):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If) and _is_type_checking(child.test):
                # 类型注解导入不计入运行期依赖，但仍检查 else 分支
                for statement in child.orelse:
                    yield from walk(statement)
                continue
            if isinstance(child, ast.Import):
                for alias in child.names:
                    yield alias.name
            elif isinstance(child, ast.ImportFrom) and child.module:
                yield child.module
            yield from walk(child)

    yield from walk(tree)


def _is_forbidden(imported: str, forbidden: set[str]) -> bool:
    """按模块前缀判断，覆盖 `penshot.agents` 这类子模块导入。"""
    return any(
        imported == name or imported.startswith(f"{name}.") for name in forbidden
    )


@pytest.mark.parametrize(
    ("package", "forbidden_impl"),
    sorted(INNER_LAYER_FORBIDDEN.items()),
)
def test_inner_layers_do_not_import_outer_implementations(package, forbidden_impl):
    """内层包不得依赖外层实现，也不得依赖可选框架。"""
    forbidden = FORBIDDEN_IMPORTS | forbidden_impl
    for path in (SOURCE_ROOT / package).rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


@pytest.mark.parametrize("package", CONTRACT_PACKAGES)
def test_contract_packages_do_not_import_frameworks_or_internal_layers(package):
    """契约与插件是公开扩展面，不得依赖遗留实现或入口装配层。"""
    forbidden = FORBIDDEN_IMPORTS | {"penshot.engine.community"}
    for path in (SOURCE_ROOT / package).rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_engine_ports_do_not_import_runtime_implementations():
    """端口层不导入任何运行时实现（Harness、适配器、providers、引擎装配）。

    端口层只能依赖 core 与自身；社区默认实现（如
    ``providers.model_adapter.DefaultModelAdapter``）必须留在实现层，
    通过端口/服务注入使用。
    """
    forbidden = {
        "penshot.adapters",
        "penshot.agents",
        "penshot.harness",
        "penshot.engine.community",
        "penshot.plugins",
        "penshot.providers",
    }
    for path in (SOURCE_ROOT / "engine" / "ports").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_harness_does_not_import_task_runtime():
    """任务生命周期归 NeoTask；harness 不得重新引入任务运行时依赖。"""
    forbidden = {"neotask", "penshot.adapters.neotask"}
    for path in (SOURCE_ROOT / "harness").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_harness_does_not_import_engine_assembly():
    """harness（上下文/人工干预/安全）不得反向依赖引擎装配层。

    人工干预的工作流节点（HumanIntervention）归属 ``engine.community.workflow``，
    harness 只保留决策转换等不依赖工作流状态的领域逻辑。
    """
    forbidden = {"penshot.engine.community"}
    for path in (SOURCE_ROOT / "harness").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_providers_do_not_import_agents():
    """providers 只能依赖 core 与端口抽象，不得反向依赖业务智能体。

    领域规则与共享模型（角色名、道具状态、外观/风格锚点、一致性契约、
    提示词模型、对白结构化）统一下沉到 ``core.domain``，消除 providers 与
    agents 之间的包级循环依赖。
    """
    forbidden = {"penshot.agents"}
    for path in (SOURCE_ROOT / "providers").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_agents_do_not_import_engine_assembly():
    """业务智能体（agents）不得反向依赖引擎装配层。

    模板召回/检索能力（PromptTemplateManager 等）归属
    ``engine.community.retrieval``，agents 只保留 script_parser、shot_planner、
    storyboard_generator、prompt_generator、quality_validator 等业务智能体，
    通过 engine.ports 访问外部能力。
    """
    forbidden = {"penshot.engine.community"}
    for path in (SOURCE_ROOT / "agents").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_harness_context_does_not_import_web_frameworks_or_adapters():
    """请求上下文只保存 contextvars，Web 中间件属于 adapters.rest。"""
    forbidden = {
        "fastapi",
        "starlette",
        "penshot.adapters",
        "penshot.app",
    }
    for path in (SOURCE_ROOT / "harness" / "context").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_config_does_not_import_runtime_implementations():
    """配置属于高层模块，不得反向依赖 providers、agents、engine 等实现层。"""
    forbidden = {
        "penshot.providers",
        "penshot.agents",
        "penshot.engine",
        "penshot.adapters",
        "penshot.harness",
        "penshot.sdk",
        "penshot.plugins",
    }
    for path in (SOURCE_ROOT / "config").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_validation_does_not_depend_on_contract_bindings():
    """校验层只依赖中立的 schema 注册表与领域层，不得反向依赖契约绑定/构建层。"""
    forbidden = {"penshot.core.contracts"}
    for path in (SOURCE_ROOT / "core" / "validation").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_schema_layer_is_independent_of_contracts_and_validation():
    """Schema 注册表与来源元数据位于最底层，不得反向依赖契约层或校验层。"""
    forbidden = {"penshot.core.contracts", "penshot.core.validation"}
    for path in (SOURCE_ROOT / "core" / "schema").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


AGENT_LAYERS = (
    "common",
    "base",
    "script_parser",
    "shot_planner",
    "storyboard_generator",
    "prompt_generator",
    "quality_validator",
)


def test_agents_cross_package_dependencies_follow_layered_order():
    """agents 子包按流水线分层，只允许依赖更低层子包，禁止反向依赖或循环。"""
    ranks = {name: index for index, name in enumerate(AGENT_LAYERS)}
    agents_root = SOURCE_ROOT / "agents"
    for path in agents_root.rglob("*.py"):
        relative = path.relative_to(agents_root)
        if len(relative.parts) < 2:
            continue
        source_pkg = relative.parts[0]
        assert source_pkg in ranks, f"未登记的 agents 子包: {source_pkg}"
        for imported in _import_roots(path):
            if not imported.startswith("penshot.agents."):
                continue
            destination_pkg = imported.removeprefix("penshot.agents.").split(".")[0]
            if destination_pkg == source_pkg:
                continue
            assert destination_pkg in ranks, f"未登记的 agents 子包: {destination_pkg}"
            assert ranks[destination_pkg] < ranks[source_pkg], (
                f"{path} 违反阶段依赖顺序: "
                f"agents.{source_pkg} -> agents.{destination_pkg}"
            )


def test_community_runtime_does_not_import_agent_frameworks_or_entry_layers():
    """社区版默认运行时不得依赖 LangGraph、任务队列或 API 装配层。

    ``engine/community/workflow`` 是可选的固定流程实现（LangGraph 适配），
    ``engine/community/retrieval/memory`` 是可选的记忆适配；两者都不属于
    默认同步路径，因此单独排除。
    """
    forbidden = FORBIDDEN_IMPORTS - {"penshot.neopen"}
    community_root = SOURCE_ROOT / "engine" / "community"
    optional_prefixes = {("workflow",), ("retrieval", "memory")}
    for path in community_root.rglob("*.py"):
        relative_parts = path.relative_to(community_root).parts
        if any(relative_parts[: len(p)] == p for p in optional_prefixes):
            continue
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"
