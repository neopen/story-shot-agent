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
    "penshot.neopen",
    "redis",
}


def _import_roots(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def _is_forbidden(imported: str, forbidden: set[str]) -> bool:
    """按模块前缀判断，覆盖 `penshot.agents` 这类子模块导入。"""
    return any(
        imported == name or imported.startswith(f"{name}.")
        for name in forbidden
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
            assert not _is_forbidden(imported, forbidden), (
                f"{path} imports {imported}"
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
            assert not _is_forbidden(imported, forbidden), (
                f"{path} imports {imported}"
            )
