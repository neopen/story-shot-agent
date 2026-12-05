"""核心契约校验入口测试。"""

from __future__ import annotations

import json
from pathlib import Path

from penshot.core.contracts import (
    SCRIPT_SCHEMA,
    load_schema,
    validate_contract,
    validate_film_plan,
    validate_prompt,
    validate_script,
    validate_shot,
    validate_storyboard,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "contracts"


def _load_plan() -> dict:
    return json.loads((FIXTURES / "film-plan.json").read_text(encoding="utf-8"))


def test_entity_validators_accept_official_examples() -> None:
    """剧本、分镜板、镜头与提示词应通过各自的契约校验。"""
    plan = _load_plan()

    assert validate_script(plan["script"]) == []
    assert validate_storyboard(plan["storyboard"]) == []
    assert validate_shot(plan["shots"][0]) == []
    assert validate_prompt(plan["prompts"][0]) == []


def test_generic_validator_reports_schema_version_mismatch() -> None:
    """schema_version 必须与契约常量一致。"""
    plan = _load_plan()
    plan["schema_version"] = "2.0"

    errors = validate_contract(plan, "production/film-plan.schema.json")

    assert any("schema_version" in error for error in errors)
    assert validate_film_plan(plan)


def test_film_plan_rejects_broken_timeline() -> None:
    """片段开始时间必须按时间轴连续排列。"""
    plan = _load_plan()
    plan["fragments"][0]["start_seconds"] = 99.0

    errors = validate_film_plan(plan)

    assert any("start_seconds" in error for error in errors)


def test_film_plan_rejects_inconsistent_total_segments() -> None:
    """total_segments 必须等于源镜头的实际片段数。"""
    plan = _load_plan()
    plan["fragments"][0]["total_segments"] = 99

    errors = validate_film_plan(plan)

    assert any("total_segments" in error for error in errors)


def test_schema_registry_is_publicly_accessible() -> None:
    """专业版可通过公开入口读取离线 Schema。"""
    schema = load_schema(SCRIPT_SCHEMA)

    assert schema["$id"].endswith("script.schema.json")
