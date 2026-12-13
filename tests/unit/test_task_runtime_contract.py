"""任务运行时公共契约与 SDK 解耦测试。"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from penshot.engine.ports.task import TaskRuntimePort
from penshot.sdk.client import PenshotFunction, create_penshot_agent

ROOT = Path(__file__).resolve().parents[2]
SDK_ROOT = ROOT / "src" / "penshot" / "sdk"


def _module_level_imports(path: Path) -> list[str]:
    """只收集模块顶层无条件导入，函数内延迟导入不计入。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return imports


def test_sdk_does_not_import_neotask_adapters_at_module_level() -> None:
    """公共 SDK 的模块导入不得硬依赖 NeoTask 或适配器实现。"""
    for path in SDK_ROOT.rglob("*.py"):
        for imported in _module_level_imports(path):
            assert not (imported == "neotask" or imported.startswith("neotask.")), (
                f"{path} imports {imported}"
            )
            assert not (
                imported == "penshot.adapters"
                or imported.startswith("penshot.adapters.")
            ), f"{path} imports {imported}"


class _FakeRuntime:
    """只用于验证注入的最小运行时。"""

    def __init__(self) -> None:
        self.submitted: list[dict[str, Any]] = []
        self.closed = False

    async def shutdown(
        self, wait_for_completion: bool = True, timeout: float = 30
    ) -> None:
        self.closed = True


def test_public_sdk_accepts_injected_task_runtime(monkeypatch) -> None:
    """公开 SDK 可注入任意 TaskRuntimePort，不触发默认适配器装配。"""
    runtime = _FakeRuntime()
    monkeypatch.setattr(PenshotFunction, "_start_background_loop", lambda self: None)

    agent = create_penshot_agent(task_runtime=runtime)

    assert agent.task_factory is runtime


def test_neotask_factory_satisfies_task_runtime_port() -> None:
    """NeoTask 默认实现必须完整满足公共任务运行时契约。"""
    from penshot.adapters.neotask.factory import TaskFactory

    assert issubclass(TaskFactory, TaskRuntimePort)
