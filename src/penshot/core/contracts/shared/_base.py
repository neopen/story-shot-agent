"""共享契约模型的序列化与可选字段归一化。"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, model_serializer, model_validator

from penshot.core.schema.registry import (
    FILM_PLAN_SCHEMA,
    FRAGMENT_SCHEMA,
    schema_registry,
)

_CONTRACT_SCHEMA_BASE_URL = "https://contracts.helpenx.com/schemas/"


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


class _NodePlan:
    """预编译的归一化节点：对象字段裁剪、数组元素递归与透传规则。"""

    __slots__ = ("additional", "items", "object_props", "required")

    def __init__(self) -> None:
        # None 表示该 Schema 不按对象处理；空字典表示对象类型但无 properties
        self.object_props: dict[str, tuple[_NodePlan, bool]] | None = None
        self.required: frozenset[str] = frozenset()
        self.additional: _NodePlan | None = None
        self.items: _NodePlan | None = None


# 既非对象也非数组的节点直接透传原值
_PASS = _NodePlan()


class _PlanCompiler:
    """把 Schema 编译为一次性归一化计划，避免在每个字段上重复解析 $ref。"""

    def __init__(self, resolver: Any) -> None:
        self._resolver = resolver
        self._memo: dict[tuple[str, object], _NodePlan] = {}
        # 持有 Schema 强引用，保证按 id 索引期间不会因回收导致 id 复用
        self._keepalive: list[Mapping[str, Any]] = []

    @staticmethod
    def _key(schema: Mapping[str, Any]) -> tuple[str, object]:
        ref = schema.get("$ref")
        if isinstance(ref, str):
            return ("ref", ref)
        return ("id", id(schema))

    def compile(self, schema: Mapping[str, Any]) -> _NodePlan:
        """编译单个 Schema 节点；递归引用命中缓存后直接复用节点。"""
        key = self._key(schema)
        cached = self._memo.get(key)
        if cached is not None:
            return cached

        self._keepalive.append(schema)
        current = _resolved(schema, self._resolver)
        node = _NodePlan()
        # 先登记占位节点，使自引用 Schema 在编译期能够安全终止
        self._memo[key] = node

        if current.get("type") == "object":
            raw_properties = current.get("properties", {}) or {}
            properties: dict[str, tuple[_NodePlan, bool]] = {}
            for name, property_schema in raw_properties.items():
                if isinstance(property_schema, Mapping):
                    properties[name] = (
                        self.compile(property_schema),
                        _allows_null(property_schema, self._resolver),
                    )
                else:
                    # 非映射 Schema 不做字段裁剪与递归，保持原字段
                    properties[name] = (_PASS, True)
            node.object_props = properties
            node.required = frozenset(current.get("required", []))

        additional = current.get("additionalProperties")
        if isinstance(additional, Mapping):
            node.additional = self.compile(additional)

        items = current.get("items")
        if isinstance(items, Mapping):
            node.items = self.compile(items)

        return node


def _apply_plan(value: Any, plan: _NodePlan) -> Any:
    """按预编译计划执行归一化，语义与逐节点解析 Schema 保持一致。"""
    if isinstance(value, Mapping) and plan.object_props is not None:
        properties = plan.object_props
        required = plan.required
        additional = plan.additional
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            property_entry = properties.get(key)
            if property_entry is not None:
                property_plan, nullable = property_entry
                if item is None and key not in required and not nullable:
                    continue
                normalized[key] = _apply_plan(item, property_plan)
            elif additional is not None:
                normalized[key] = _apply_plan(item, additional)
            else:
                normalized[key] = item
        return normalized
    if isinstance(value, list) and plan.items is not None:
        return [_apply_plan(item, plan.items) for item in value]
    return value


@cache
def _normalizer_for(schema_path: str) -> _NodePlan:
    """按契约 Schema 路径缓存编译后的归一化计划。"""
    registry = schema_registry()
    contract_id = f"{_CONTRACT_SCHEMA_BASE_URL}{schema_path}"
    schema = registry.contents(contract_id)
    resource = registry.get_or_retrieve(contract_id).value
    resolver = registry.resolver_with_root(resource)
    return _PlanCompiler(resolver).compile(schema)


def normalize_contract_data(value: Any, schema_path: str) -> Any:
    """按官方 Schema 归一化模型输入或序列化结果。"""
    return _apply_plan(value, _normalizer_for(schema_path))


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
