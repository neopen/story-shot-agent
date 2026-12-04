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


def test_film_plan_serialized_output_passes_contract_schema():
    """统一序列化路径（obj_to_dict）必须按契约 JSON 别名与 ISO 时间导出。"""
    from penshot.core.contracts.shared.registry import (
        FILM_PLAN_SCHEMA,
        validator_for,
    )
    from penshot.utils.obj_utils import obj_to_dict

    plan = penshot.plan(SCRIPT, metadata={"script_id": "demo_script"})
    payload = obj_to_dict(plan)

    # 不得使用 Python 字段名 schema_，必须使用契约别名 schema
    assert "schema_" not in payload
    assert payload["schema"] == "penshot.film_plan"
    # 时间必须为 RFC 3339（含 T），不能是空格分隔
    assert "T" in payload["timeline_origin"]
    assert "T" in payload["fragments"][0]["start_time"]

    validator = validator_for(FILM_PLAN_SCHEMA)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
    detail = "\n".join(
        f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}"
        for e in errors
    )
    assert errors == [], f"FilmPlan 序列化输出不符合契约:\n{detail}"


def test_slim_film_plan_payload_drops_stage_dumps_by_default():
    """对外输出默认剔除各阶段全量转储，仅保留轻量元数据。"""
    from penshot.engine.community.workflow.workflow_film_plan import (
        PROMPT_NAMESPACE,
        QUALITY_NAMESPACE,
        WORKFLOW_NAMESPACE,
        slim_film_plan_payload,
    )

    payload = {
        "extensions": {
            PROMPT_NAMESPACE: {"huge": "x" * 1000},
            QUALITY_NAMESPACE: {"report": "y" * 1000},
            WORKFLOW_NAMESPACE: {"version": 1},
        }
    }

    slimmed = slim_film_plan_payload(payload, include_stage_dumps=False)
    assert PROMPT_NAMESPACE not in slimmed["extensions"]
    assert QUALITY_NAMESPACE not in slimmed["extensions"]
    assert WORKFLOW_NAMESPACE in slimmed["extensions"]

    kept = slim_film_plan_payload(payload, include_stage_dumps=True)
    assert PROMPT_NAMESPACE in kept["extensions"]
