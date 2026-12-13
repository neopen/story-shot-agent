"""Pro 核心概念在 FilmPlan.extensions 中的公共字段契约。

Community 不实现 Project / Session / InputRevision 的业务存储，只定义
Pro 可以写入 FilmPlan 的稳定引用契约，避免各插件自定义私有字段或把
这些概念塞进 ``metadata``。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PRO_NAMESPACE = "penshot.pro"
PRO_CONTEXT_VERSION: Literal["1.0"] = "1.0"

ChangeIntent = Literal[
    "ADDITION",
    "REPLACEMENT",
    "CORRECTION",
    "SUPPLEMENT",
    "DEPRECATION",
    "REFERENCE_ONLY",
]


class ProjectRef(BaseModel):
    """Pro 项目引用；完整项目状态仍由 Pro 存储拥有。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    project_id: str = Field(min_length=1, max_length=128)


class SessionRef(BaseModel):
    """Pro 会话引用；一个项目可以拥有多个会话。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    project_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)


class InputRevisionRef(BaseModel):
    """输入版本引用；每次补充或修改形成独立版本。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    revision_id: str = Field(min_length=1, max_length=128)
    project_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    revision_number: int = Field(ge=1)
    input_type: str = Field(min_length=1, max_length=64)
    change_intent: ChangeIntent
    source_id: str | None = Field(default=None, max_length=128)
    content_reference: str | None = Field(default=None, max_length=512)
    parent_revision_id: str | None = Field(default=None, max_length=128)
    created_by: str | None = Field(default=None, max_length=128)
    created_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProPlanContext(BaseModel):
    """写入 ``FilmPlan.extensions['penshot.pro']`` 的唯一载荷。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    contract_version: Literal["1.0"] = PRO_CONTEXT_VERSION
    project: ProjectRef
    session: SessionRef
    input_revision: InputRevisionRef | None = None

    @model_validator(mode="after")
    def _validate_references(self) -> ProPlanContext:
        """保证嵌套引用指向同一项目与会话。"""
        if self.session.project_id != self.project.project_id:
            raise ValueError("session.project_id 必须与 project.project_id 一致")
        revision = self.input_revision
        if revision is not None:
            if revision.project_id != self.project.project_id:
                raise ValueError(
                    "input_revision.project_id 必须与 project.project_id 一致"
                )
            if revision.session_id != self.session.session_id:
                raise ValueError(
                    "input_revision.session_id 必须与 session.session_id 一致"
                )
        return self


def validate_pro_extension(extensions: Mapping[str, Any] | None) -> list[str]:
    """校验 FilmPlan 扩展中的 Pro 命名空间；未携带时通过。"""
    if not isinstance(extensions, Mapping):
        return []
    payload = extensions.get(PRO_NAMESPACE)
    if payload is None:
        return []
    if not isinstance(payload, Mapping):
        return [f"extensions.{PRO_NAMESPACE}: 必须是对象"]
    try:
        ProPlanContext.model_validate(dict(payload))
    except ValidationError as exc:
        errors: list[str] = []
        for item in exc.errors():
            location = ".".join(str(part) for part in item["loc"])
            errors.append(f"extensions.{PRO_NAMESPACE}.{location}: {item['msg']}")
        return errors
    return []


def read_pro_context(plan: Any) -> ProPlanContext | None:
    """读取 FilmPlan 中的 Pro 上下文；未携带时返回 None。"""
    extensions = getattr(plan, "extensions", None)
    if not isinstance(extensions, Mapping):
        return None
    payload = extensions.get(PRO_NAMESPACE)
    if payload is None:
        return None
    return ProPlanContext.model_validate(dict(payload))


def attach_pro_context(plan: Any, context: ProPlanContext) -> Any:
    """把 Pro 上下文写入 FilmPlan 扩展命名空间，返回新计划。"""
    extensions = dict(getattr(plan, "extensions", {}) or {})
    extensions[PRO_NAMESPACE] = context.model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    return plan.model_copy(update={"extensions": extensions})


__all__ = [
    "PRO_CONTEXT_VERSION",
    "PRO_NAMESPACE",
    "ChangeIntent",
    "InputRevisionRef",
    "ProPlanContext",
    "ProjectRef",
    "SessionRef",
    "attach_pro_context",
    "read_pro_context",
    "validate_pro_extension",
]
