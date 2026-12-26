"""共享契约的离线 Schema 注册表。"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache, lru_cache
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from ._source import CONTRACT_COMMIT, CONTRACT_REPOSITORY_VERSION
from .bundle import ContractBundle, ContractBundleError, load_contract_bundle

#: 构建期生成的包内契约包 Schema 目录（仅作兼容标识，运行期按加载器解析）
SCHEMA_ROOT = Path(__file__).resolve().parent / "bundle" / "schemas"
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
def contract_bundle() -> ContractBundle:
    """加载并校验当前固定的共享契约包。

    优先使用显式目录或包内构建产物；源码运行缺少构建产物时从版本化
    契约站点拉取到用户缓存。契约版本与来源 commit 必须与 ``_source.py``
    中固定的基线一致。
    """
    bundle = load_contract_bundle(version=CONTRACT_REPOSITORY_VERSION)
    if bundle.version != CONTRACT_REPOSITORY_VERSION:
        raise ContractBundleError(
            f"契约包版本 {bundle.version} 与固定基线 {CONTRACT_REPOSITORY_VERSION} 不一致"
        )
    if "publication-community.json" in bundle.files:
        manifest = bundle.get_json("publication-community.json")
        if not isinstance(manifest, Mapping):
            raise ContractBundleError("publication-community.json 必须是 JSON 对象")
        commit = str(manifest.get("commit") or "")
        if commit and commit != CONTRACT_COMMIT:
            raise ContractBundleError(
                f"契约包提交 {commit} 与固定基线 {CONTRACT_COMMIT} 不一致"
            )
    return bundle


@lru_cache(maxsize=1)
def schema_registry() -> Registry:
    """加载包内全部 Schema，禁止运行时联网解析引用。"""
    bundle = contract_bundle()
    resources = []
    for relative in bundle.schema_files():
        schema = bundle.get_json(relative)
        if not isinstance(schema, Mapping):
            raise ContractBundleError(f"契约 Schema 必须是 JSON 对象: {relative}")
        resource_id = schema.get("$id")
        if not isinstance(resource_id, str) or not resource_id:
            resource_id = f"https://contracts.helpenx.com/{relative}"
        resources.append(
            (
                resource_id,
                Resource.from_contents(
                    schema,
                    default_specification=DRAFT202012,
                ),
            )
        )
    return Registry().with_resources(resources)


def load_schema(relative_path: str) -> dict[str, Any]:
    """读取相对于 Schema 根目录的契约定义。"""
    return cast(dict[str, Any], contract_bundle().get_schema(relative_path))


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
