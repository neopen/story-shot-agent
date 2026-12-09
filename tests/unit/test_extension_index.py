"""扩展面单一索引与冻结清单的一致性测试。"""

from __future__ import annotations

from pathlib import Path
from typing import get_args

from penshot.engine.ports.capabilities import COMMUNITY_CAPABILITIES
from penshot.engine.ports.registry import KNOWN_PORT_NAMES
from penshot.engine.ports.stage import STAGE_SPECS
from penshot.plugins import PluginPermission

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "PENSHOT-EXTENSION-INDEX-001.md"


def _section(heading: str) -> str:
    """截取指定二级标题下的内容。"""
    text = DOC.read_text(encoding="utf-8")
    start = text.index(heading) + len(heading)
    rest = text[start:]
    end = rest.find("\n## ")
    return rest if end == -1 else rest[:end]


def _first_column(section: str) -> set[str]:
    """提取 Markdown 表格首列的反引号标识。"""
    names: set[str] = set()
    for line in section.splitlines():
        if line.startswith("| `"):
            names.add(line.split("|")[1].strip().strip("`"))
    return names


def test_plugin_guide_is_linked_from_index() -> None:
    """索引必须链接到插件开发入门指南。"""
    text = DOC.read_text(encoding="utf-8")
    assert "PENSHOT-PLUGIN-GUIDE-001.md" in text
    assert (ROOT / "docs" / "PENSHOT-PLUGIN-GUIDE-001.md").is_file()


def test_index_lists_all_frozen_ports() -> None:
    """端口表必须与冻结端口清单完全一致。"""
    assert _first_column(_section("## 3. 端口清单")) == set(KNOWN_PORT_NAMES)


def test_index_lists_all_stage_names() -> None:
    """Stage 表必须覆盖全部 StageName。"""
    assert _first_column(_section("## 4. Stage 契约")) == {
        stage.value for stage in STAGE_SPECS
    }


def test_index_lists_all_capabilities() -> None:
    """能力表必须覆盖社区能力矩阵。"""
    assert _first_column(_section("## 5. 能力矩阵")) == {
        spec.capability_id for spec in COMMUNITY_CAPABILITIES
    }


def test_index_lists_all_permissions() -> None:
    """权限表必须覆盖全部公共权限。"""
    assert _first_column(_section("## 6. 权限模型")) == set(get_args(PluginPermission))
