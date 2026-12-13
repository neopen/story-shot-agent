"""公开 SDK 层边界测试。"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SDK_ROOT = ROOT / "src" / "penshot" / "sdk"


def _module_level_imports(path: Path) -> list[str]:
    """只收集模块顶层无条件导入。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return imports


def test_sdk_does_not_import_agents_at_module_level() -> None:
    """公开 SDK 的模块导入不得依赖 agents 实现层。"""
    for path in SDK_ROOT.rglob("*.py"):
        for imported in _module_level_imports(path):
            assert not (
                imported == "penshot.agents" or imported.startswith("penshot.agents.")
            ), f"{path} imports {imported}"


def test_importing_sdk_does_not_require_agents() -> None:
    """即使屏蔽 agents 层，``import penshot.sdk`` 仍必须成功。"""
    code = "\n".join(
        [
            "import sys",
            "class Blocker:",
            "    def find_spec(self, fullname, path=None, target=None):",
            "        if fullname == 'penshot.agents' or "
            "fullname.startswith('penshot.agents.'):",
            "            raise ImportError('blocked: ' + fullname)",
            "        return None",
            "sys.meta_path.insert(0, Blocker())",
            "import penshot.sdk",
            "print('sdk-ok')",
        ]
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT / "src"), env.get("PYTHONPATH", "")])
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "sdk-ok" in result.stdout
