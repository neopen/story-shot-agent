"""MCP 工具参数 Schema 快照契约测试。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from penshot.adapters.mcp.server import PenshotMCPServer

SNAPSHOT_PATH = Path(__file__).parents[2] / "docs" / "api" / "mcp-tools.json"

# 1.0 冻结的 MCP 工具名：只能追加，不得移除或改名
FROZEN_TOOL_NAMES = {
    "breakdown_script",
    "get_task_status",
    "get_task_result",
    "cancel_task",
    "list_tasks",
    "get_queue_status",
    "get_stats",
}


def _generated_tools() -> list[dict[str, Any]]:
    """复用真实注册逻辑生成工具清单，避免触发智能体启动副作用。"""
    server = object.__new__(PenshotMCPServer)
    server._register_tools()
    return server.get_tools_list()


def test_mcp_tools_snapshot_matches_generated_contract() -> None:
    """MCP 工具 Schema 变更必须同步更新 docs/api/mcp-tools.json。"""
    actual = _generated_tools()
    if os.environ.get("UPDATE_MCP_TOOLS_SNAPSHOT") == "1":
        SNAPSHOT_PATH.write_text(
            json.dumps(actual, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert actual == snapshot, (
        "MCP 工具参数 Schema 与 docs/api/mcp-tools.json 不一致；"
        "确认变更符合 1.x 兼容规则后，执行 "
        "UPDATE_MCP_TOOLS_SNAPSHOT=1 python -m pytest "
        "tests/api/test_mcp_snapshot.py 更新快照"
    )


def test_mcp_tools_snapshot_keeps_frozen_tool_surface() -> None:
    """1.0 冻结 MCP 工具不得从快照中移除，核心参数结构不得丢失。"""
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    tools = {tool["name"]: tool for tool in snapshot}

    assert set(tools) == FROZEN_TOOL_NAMES
    for tool in snapshot:
        assert tool["description"]
        assert tool["parameters"]["type"] == "object"
        assert isinstance(tool["parameters"]["properties"], dict)

    breakdown = tools["breakdown_script"]["parameters"]
    assert breakdown["required"] == ["script"]
    assert set(breakdown["properties"]) >= {
        "script",
        "language",
        "wait",
        "timeout",
        "asset_manifest",
    }
    assert breakdown["properties"]["language"]["enum"] == ["zh", "en"]
