"""共享契约的离线 Schema 注册表。"""

from __future__ import annotations

import json
from functools import cache, lru_cache
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from ._source import CONTRACT_REPOSITORY_VERSION

SCHEMA_ROOT = (
    Path(__file__).resolve().parents[1]
    / "contracts"
    / "shared"
    / "snapshots"
    / CONTRACT_REPOSITORY_VERSION
)
_FORMAT_CHECKER = FormatChecker()
FILM_PLAN_SCHEMA = "production/film-plan.schema.json"
FRAGMENT_SCHEMA = "production/fragment.schema.json"
SCRIPT_SCHEMA = "production/script.schema.json"
STORYBOARD_SCHEMA = "production/storyboard.schema.json"
CHARACTER_SCHEMA = "production/character.schema.json"
SCENE_SCHEMA = "production/scene.schema.json"
SHOT_SCHEMA = "production/shot.schema.json"
PROMPT_SCHEMA = "production/prompt.schema.json"


@lru_cache(maxsize=1)
def schema_registry() -> Registry:
    """加载包内全部 Schema，禁止运行时联网解析引用。"""
    resources = [
        (
            schema.get("$id", path.resolve().as_uri()),
            Resource.from_contents(
                schema,
                default_specification=DRAFT202012,
            ),
        )
        for path in sorted(SCHEMA_ROOT.rglob("*.json"))
        if (schema := json.loads(path.read_text(encoding="utf-8")))
    ]
    return Registry().with_resources(resources)


def load_schema(relative_path: str) -> dict[str, Any]:
    """读取相对于 Schema 根目录的契约定义。"""
    return cast(
        dict[str, Any],
        json.loads((SCHEMA_ROOT / relative_path).read_text(encoding="utf-8")),
    )


@cache
def validator_for(relative_path: str) -> Draft202012Validator:
    """为指定契约创建带格式检查的本地校验器。

    校验器与引用解析缓存按 Schema 路径进程级复用，避免每次校验都重新读盘、
    重建校验器并重复解析 ``$ref``。
    """
    return Draft202012Validator(
        load_schema(relative_path),
        registry=schema_registry(),
        format_checker=_FORMAT_CHECKER,
    )
