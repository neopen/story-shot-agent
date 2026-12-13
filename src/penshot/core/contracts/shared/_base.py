"""共享契约模型的序列化与可选字段归一化。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, model_serializer, model_validator

from .registry import FILM_PLAN_SCHEMA, FRAGMENT_SCHEMA, schema_registry


def _resolved(schema: Mapping[str, Any], resolver: Any) -> dict[str, Any]:
    """解析当前节点的引用与组合 Schema。"""
    current = dict(schema)
    while "$ref" in current:
        current = dict(resolver.lookup(current["$ref"]).contents)
    for keyword in ("anyOf", "oneOf"):
        branches = current.get(keyword)
        if branches:
            current = dict(
                next(
                    (branch for branch in branches if branch.get("type") != "null"),
                    branches[0],
                )
            )
            return _resolved(current, resolver)
    if "allOf" in current:
        merged: dict[str, Any] = {}
        for branch in current["allOf"]:
            resolved = _resolved(branch, resolver)
            merged.setdefault("properties", {}).update(resolved.get("properties", {}))
            merged.setdefault("required", []).extend(resolved.get("required", []))
        merged.update({key: value for key, value in current.items() if key != "allOf"})
        current = merged
    return current


def _allows_null(schema: Mapping[str, Any], resolver: Any) -> bool:
    """判断 Schema 是否接受显式 null。"""
    current = dict(schema)
    while "$ref" in current:
        current = dict(resolver.lookup(current["$ref"]).contents)
    if current.get("type") == "null":
        return True
    return any(branch.get("type") == "null" for branch in current.get("anyOf", []))


def _normalize(value: Any, schema: Mapping[str, Any], resolver: Any) -> Any:
    """仅移除契约不允许为 null 的可选字段。"""
    current = _resolved(schema, resolver)
    if isinstance(value, Mapping) and current.get("type") == "object":
        properties = current.get("properties", {})
        required = set(current.get("required", []))
        additional = current.get("additionalProperties")
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            property_schema = properties.get(key)
            if (
                item is None
                and property_schema is not None
                and key not in required
                and not _allows_null(property_schema, resolver)
            ):
                continue
            if isinstance(property_schema, Mapping):
                normalized[key] = _normalize(item, property_schema, resolver)
            elif isinstance(additional, Mapping):
                normalized[key] = _normalize(item, additional, resolver)
            else:
                normalized[key] = item
        return normalized
    if isinstance(value, list) and isinstance(current.get("items"), Mapping):
        return [_normalize(item, current["items"], resolver) for item in value]
    return value


def normalize_contract_data(value: Any, schema_path: str) -> Any:
    """按官方 Schema 归一化模型输入或序列化结果。"""
    registry = schema_registry()
    schema = registry.contents(f"https://contracts.helpenx.com/schemas/{schema_path}")
    resource = registry.get_or_retrieve(
        f"https://contracts.helpenx.com/schemas/{schema_path}"
    ).value
    resolver = registry.resolver_with_root(resource)
    return _normalize(value, schema, resolver)


class ContractModel(BaseModel):
    """保持字段别名并忽略非空 Schema 中的可选 null。"""

    model_config = ConfigDict(
        extra="forbid",
        serialize_by_alias=True,
        validate_by_name=True,
    )
    _contract_schema: ClassVar[str]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_nulls(cls, value: Any) -> Any:
        """恢复 checkpoint 时剔除生成模型默认的可选 null。"""
        return normalize_contract_data(value, cls._contract_schema)

    @model_serializer(mode="wrap")
    def serialize_contract(self, handler: Any) -> Any:
        """导出数据时保留契约别名并省略不允许的 null。"""
        return normalize_contract_data(handler(self), self._contract_schema)


class FilmPlanModel(ContractModel):
    """FilmPlan 的契约序列化基类。"""

    _contract_schema = FILM_PLAN_SCHEMA


class FragmentModel(ContractModel):
    """Fragment 的契约序列化基类。"""

    _contract_schema = FRAGMENT_SCHEMA
