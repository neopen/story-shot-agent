"""REST OpenAPI 快照契约测试。"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from penshot.adapters.rest.application import create_app

SNAPSHOT_PATH = Path(__file__).parents[2] / "docs" / "api" / "openapi.json"

# 1.0 冻结的 REST 端点面：只能追加，不得移除或改名
FROZEN_OPERATIONS = {
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/config/styles"),
    ("POST", "/api/v1/storyboard"),
    ("POST", "/api/v1/storyboard/sync"),
    ("POST", "/api/v1/scripts/upload"),
    ("POST", "/api/v1/scripts/load-directory"),
    ("POST", "/api/v1/storyboard/batch"),
    ("POST", "/api/v1/storyboard/batch/sync"),
    ("GET", "/api/v1/status/{task_id}"),
    ("GET", "/api/v1/result/{task_id}"),
    ("GET", "/api/v1/batch/status/{batch_id}"),
    ("GET", "/api/v1/batch/result/{batch_id}"),
    ("DELETE", "/api/v1/task/{task_id}"),
    ("GET", "/api/v1/task/{task_id}/approval"),
    ("POST", "/api/v1/task/{task_id}/approve"),
    ("GET", "/api/v1/tasks"),
    ("GET", "/api/v1/queue/status"),
    ("GET", "/api/v1/stats"),
    ("GET", "/api/v1/pending-tasks"),
    ("POST", "/api/v1/recover-tasks"),
    ("GET", "/api/v1/config"),
    ("GET", "/api/v1/languages"),
    ("GET", "/api/v1/health"),
}


def _normalize(schema: dict[str, Any]) -> dict[str, Any]:
    """替换随发行版变化的运行时字段，保证快照可稳定比对。"""
    normalized = deepcopy(schema)
    normalized.setdefault("info", {})["version"] = "<penshot_version>"
    return normalized


def _operations(schema: dict[str, Any]) -> set[tuple[str, str]]:
    """提取快照中的 方法 + 路径 集合。"""
    methods = {"get", "post", "put", "patch", "delete"}
    return {
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method in operations
        if method.lower() in methods
    }


def test_openapi_snapshot_matches_generated_contract() -> None:
    """REST 契约变更必须同步更新 OpenAPI 快照。"""
    actual = _normalize(create_app().openapi())
    if os.environ.get("UPDATE_OPENAPI_SNAPSHOT") == "1":
        SNAPSHOT_PATH.write_text(
            json.dumps(actual, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert actual == snapshot, (
        "REST OpenAPI 契约与 docs/api/openapi.json 不一致；"
        "确认变更符合 1.x 兼容规则后，执行 "
        "UPDATE_OPENAPI_SNAPSHOT=1 python -m pytest "
        "tests/api/test_openapi_snapshot.py 更新快照"
    )


def test_openapi_snapshot_keeps_frozen_endpoint_surface() -> None:
    """1.0 冻结端点不得从快照中移除。"""
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert snapshot["info"]["title"] == "剧本分镜智能体服务"
    assert snapshot["info"]["version"] == "<penshot_version>"
    assert FROZEN_OPERATIONS <= _operations(snapshot)
