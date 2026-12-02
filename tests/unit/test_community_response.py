"""社区版原生 breakdown 响应映射测试。"""

from __future__ import annotations

import penshot
from penshot.adapters.cli.main import _extract_summary
from penshot.engine.community.response import (
    film_plan_to_breakdown_data,
    plan_to_breakdown,
)

SCRIPT = "早晨，一个女孩在咖啡馆读书，阳光透过窗户。她抬头看向窗外，轻轻合上书。"


def test_film_plan_to_breakdown_data_maps_core_sections():
    plan = penshot.plan(SCRIPT, metadata={"script_id": "demo_script"})

    data = film_plan_to_breakdown_data(plan, task_id="task_demo")

    assert data["task_id"] == "task_demo"
    assert data["script_id"] == "demo_script"
    assert len(data["shot_sequence"]["shots"]) == len(plan.shots)
    assert len(data["fragment_sequence"]["fragments"]) == len(plan.fragments)
    assert len(data["instructions"]["fragments"]) == len(plan.prompts)
    assert data["film_plan"]["plan_id"] == plan.plan_id
    assert data["status"] == "completed"


def test_plan_to_breakdown_honours_language_and_asset_manifest():
    outcome = plan_to_breakdown(
        SCRIPT,
        language="en",
        asset_manifest={"hero": "asset://hero"},
    )

    assert outcome.task_id
    assert outcome.processing_time_ms >= 0
    assert outcome.data["film_plan"]["script"]["language"] == "en"
    # 下游回填清单透传到指令集与顶层响应
    assert outcome.data["asset_manifest"] == {"hero": "asset://hero"}
    assert outcome.data["instructions"]["asset_manifest"] == {"hero": "asset://hero"}


def test_breakdown_data_is_consumable_by_cli_summary():
    outcome = plan_to_breakdown(SCRIPT)

    shots, stats = _extract_summary(outcome.data)

    assert shots == outcome.data["shot_sequence"]["shots"]
    assert stats["shot_count"] == len(shots)
    assert stats["total_duration"] > 0
