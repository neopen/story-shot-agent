import ast
from pathlib import Path

import pytest

SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "penshot"
CLEAN_PACKAGES = ("core", "engine/ports", "engine/execution")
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


@pytest.mark.parametrize("package", CLEAN_PACKAGES)
def test_core_packages_do_not_import_frameworks_or_legacy_internals(package):
    for path in (SOURCE_ROOT / package).rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, FORBIDDEN_IMPORTS), (
                f"{path} imports {imported}"
            )


@pytest.mark.parametrize("package", CONTRACT_PACKAGES)
def test_contract_packages_do_not_import_frameworks_or_internal_layers(package):
    """契约与插件是公开扩展面，不得依赖遗留实现或入口装配层。"""
    forbidden = FORBIDDEN_IMPORTS | {"penshot.engine.community"}
    for path in (SOURCE_ROOT / package).rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_engine_ports_do_not_import_runtime_implementations():
    """端口层不导入 Harness、适配器或引擎装配。

    ``ports/model_adapter`` 的 ``DefaultModelAdapter`` 是既有的默认适配器，
    通过延迟导入委托 ``providers.model_adapter`` 工厂；该例外不扩展到其他
    运行时实现。
    """
    forbidden = {
        "penshot.adapters",
        "penshot.agents",
        "penshot.harness",
        "penshot.engine.community",
        "penshot.plugins",
    }
    for path in (SOURCE_ROOT / "engine" / "ports").rglob("*.py"):
        for imported in _import_roots(path):
            assert not _is_forbidden(imported, forbidden), f"{path} imports {imported}"


def test_harness_lifecycle_only_depends_on_core_ports_and_harness():
    """Harness 生命周期不得反向依赖引擎、智能体、提供者或可选适配器。"""
    forbidden = {
        "penshot.engine.community",
        "penshot.agents",
        "penshot.providers",
        "penshot.adapters",
        "penshot.app",
        "penshot.sdk",
        "fastapi",
        "langchain",
        "langchain_community",
        "langchain_core",
        "langgraph",
        "neotask",
        "redis",
    }
    for path in (SOURCE_ROOT / "harness" / "lifecycle").rglob("*.py"):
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
