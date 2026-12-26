"""共享契约模型与离线校验测试。"""

from __future__ import annotations

import json
from pathlib import Path

from penshot.core.contracts import (
    FilmPlan,
    Fragment,
    validate_film_plan,
    validate_fragment,
)
from penshot.core.schema._source import (
    CONTRACT_COMMIT,
    CONTRACT_REPOSITORY_VERSION,
)
from penshot.core.schema.bundle import load_contract_bundle

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "contracts"


def _load_example(name: str) -> dict:
    """读取仓库内固定保存的契约示例夹具。"""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_contract_bundle_matches_source_metadata() -> None:
    """契约包版本与来源提交必须与固定基线一致。"""
    bundle = load_contract_bundle()
    manifest = bundle.get_json("publication-community.json")
    assert bundle.version == CONTRACT_REPOSITORY_VERSION
    assert manifest["version"] == CONTRACT_REPOSITORY_VERSION
    assert manifest["commit"] == CONTRACT_COMMIT
    assert bundle.get_schema("production/film-plan.schema.json")["$id"].endswith(
        "production/film-plan.schema.json"
    )
    assert len(CONTRACT_COMMIT) == 40
    assert all(char in "0123456789abcdef" for char in CONTRACT_COMMIT)


def test_official_film_plan_example_passes_offline_validation() -> None:
    """官方 FilmPlan 示例必须通过结构和生产语义校验。"""
    assert validate_film_plan(_load_example("film-plan.json")) == []


def test_official_fragment_example_passes_offline_validation() -> None:
    """官方 Fragment 示例必须通过结构校验。"""
    assert validate_fragment(_load_example("fragment.json")) == []


def test_generated_models_roundtrip_official_examples() -> None:
    """生成模型必须保留官方示例的契约字段和序列化别名。"""
    plan_data = _load_example("film-plan.json")
    fragment_data = _load_example("fragment.json")

    plan = FilmPlan.model_validate(plan_data)
    fragment = Fragment.model_validate(fragment_data)

    assert plan.script.script_id == plan_data["script"]["script_id"]
    assert FilmPlan.model_validate(plan.model_dump(mode="json", by_alias=True)) == plan
    assert (
        Fragment.model_validate(fragment.model_dump(mode="json", by_alias=True))
        == fragment
    )


def test_generated_model_distinguishes_optional_and_required_nulls() -> None:
    """可选 null 被省略，契约明确允许的必填 null 被保留。"""
    plan_data = _load_example("film-plan.json")
    plan_data["script"]["target_duration_seconds"] = None
    plan_data["audio_plan"]["tracks"][0]["asset_id"] = None
    plan = FilmPlan.model_validate(plan_data)

    payload = plan.model_dump(mode="json", by_alias=True)

    assert "target_duration_seconds" not in payload["script"]
    assert payload["project_id"] is None
    assert payload["audio_plan"]["tracks"][0]["asset_id"] is None
    assert validate_film_plan(payload) == []


def test_fragment_required_null_main_character_roundtrips() -> None:
    """Fragment.main_character 必填但允许 null，不得被归一化删除。"""
    fragment_data = _load_example("fragment.json")
    fragment_data["main_character"] = None
    fragment = Fragment.model_validate(fragment_data)

    payload = fragment.model_dump(mode="json", by_alias=True)

    assert "main_character" in payload
    assert payload["main_character"] is None
    assert validate_fragment(payload) == []


def test_fragment_rejects_zero_duration() -> None:
    """片段时长必须大于零。"""
    fragment = _load_example("fragment.json")
    fragment["duration_seconds"] = 0
    assert any("duration_seconds" in error for error in validate_fragment(fragment))


def test_film_plan_rejects_missing_source_shot_reference() -> None:
    """聚合语义必须拒绝不存在的源镜头引用。"""
    plan = _load_example("film-plan.json")
    plan["fragments"][0]["source_shot_id"] = "shot_missing"
    assert any("source_shot_id" in error for error in validate_film_plan(plan))
