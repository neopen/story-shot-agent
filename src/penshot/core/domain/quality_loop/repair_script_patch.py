"""parse_script 阶段 replace-only patch 模型与应用逻辑。

只允许替换已有元素的文本内容；新文本必须能在原剧本中逐字查证，
不允许增删元素、场景或修改角色设定。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
from penshot.core.domain.quality_loop.models import SemanticFinding
from penshot.core.domain.script_models import ParsedScript

_MAX_ELEMENT_TEXT_CHARS = 4000


class PatchValidationError(ValueError):
    """patch 不符合阶段白名单或确定性约束。"""


class ParseElementPatch(BaseModel):
    """单个已有元素的文本替换；字段缺省表示不修改。"""

    model_config = ConfigDict(extra="forbid")

    element_id: str
    content: str | None = Field(
        default=None,
        validation_alias=AliasChoices("content", "text"),
    )
    description: str | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> ParseElementPatch:
        if not self.element_id.strip():
            raise ValueError("element_id 不能为空")
        if self.content is None and self.description is None:
            raise ValueError("元素 patch 至少需要 content 或 description")
        return self


class ParseScriptPatch(BaseModel):
    """parse_script 阶段 patch 白名单。"""

    model_config = ConfigDict(extra="forbid")

    content: str | None = Field(
        default=None,
        validation_alias=AliasChoices("content", "text"),
    )
    description: str | None = None
    elements: list[ParseElementPatch] | None = None

    @model_validator(mode="after")
    def _validate_patch(self) -> ParseScriptPatch:
        if self.elements is not None:
            if self.content is not None or self.description is not None:
                raise ValueError("elements 与顶层 content/description 只能提供其一")
            if not self.elements:
                raise ValueError("elements 不能为空列表")
            ids = [item.element_id for item in self.elements]
            if len(ids) != len(set(ids)):
                raise ValueError("elements 中存在重复 element_id")
            return self
        if self.content is None and self.description is None:
            raise ValueError("patch 至少需要 content、description 或 elements 中的一项")
        return self


class ParseScriptPatchResponse(BaseModel):
    """LLM 修复执行器的严格响应 schema。"""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    target_id: str
    expected_revision: int
    patch: ParseScriptPatch
    reason: str = ""


@dataclass
class ParseScriptPatchApplyResult:
    parsed_script: ParsedScript
    modified_refs: list[str] = field(default_factory=list)
    changed_fields: list[str] = field(default_factory=list)


def _validate_text(value: str, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise PatchValidationError(f"{label} 不能为空")
    if len(text) > _MAX_ELEMENT_TEXT_CHARS:
        raise PatchValidationError(f"{label} 超过长度上限 {_MAX_ELEMENT_TEXT_CHARS}")
    return text


def _normalize_verbatim(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _is_verbatim_in_raw(text: str, raw_script: str | None) -> bool:
    if not raw_script:
        return True
    normalized_raw = _normalize_verbatim(raw_script)
    normalized_text = _normalize_verbatim(text)
    return bool(normalized_text) and normalized_text in normalized_raw


def apply_parse_script_patch(
    parsed_script: ParsedScript,
    target_id: str,
    patch: ParseScriptPatch,
    *,
    raw_script: str | None = None,
) -> ParseScriptPatchApplyResult:
    """把元素文本 patch 应用到隔离副本；不直接修改传入对象。"""
    copied = parsed_script.model_copy(deep=True)
    elements_by_id = {
        element.id: element for scene in copied.scenes for element in scene.elements
    }
    if patch.elements is not None:
        items = list(patch.elements)
    else:
        items = [
            ParseElementPatch(
                element_id=target_id,
                content=patch.content,
                description=patch.description,
            )
        ]

    changed: list[str] = []
    modified_refs: list[str] = []
    for item in items:
        element = elements_by_id.get(item.element_id)
        if element is None:
            raise PatchValidationError(f"target_not_found:{item.element_id}")
        if (
            item.content is None
            and item.description is not None
            and element.description is None
        ):
            # 元素没有独立 description 时，“描述文本”指向主内容 content。
            item = ParseElementPatch(
                element_id=item.element_id,
                content=item.description,
                description=item.description,
            )
            element = elements_by_id[item.element_id]
        if item.content is not None:
            content = _validate_text(item.content, f"{item.element_id}.content")
            if not _is_verbatim_in_raw(content, raw_script):
                raise PatchValidationError(
                    f"element_text_not_verbatim:{item.element_id}.content"
                )
            if content != element.content:
                element.content = content
                changed.append(f"{item.element_id}.content")
                modified_refs.append(item.element_id)
        if item.description is not None:
            description = _validate_text(
                item.description, f"{item.element_id}.description"
            )
            if not _is_verbatim_in_raw(description, raw_script):
                raise PatchValidationError(
                    f"element_text_not_verbatim:{item.element_id}.description"
                )
            if description != element.description:
                element.description = description
                changed.append(f"{item.element_id}.description")
                modified_refs.append(item.element_id)

    if not changed:
        return ParseScriptPatchApplyResult(
            parsed_script=copied, modified_refs=[], changed_fields=[]
        )
    return ParseScriptPatchApplyResult(
        parsed_script=copied,
        modified_refs=list(dict.fromkeys(modified_refs)),
        changed_fields=changed,
    )


def _structure_signature(script: ParsedScript) -> dict[str, Any]:
    return {
        "scenes": [
            (
                scene.id,
                scene.location,
                [
                    (element.id, str(element.type), element.sequence, element.character)
                    for element in scene.elements
                ],
            )
            for scene in script.scenes
        ],
        "characters": [
            (character.name, character.gender, character.role, character.type)
            for character in script.characters
        ],
    }


def parse_script_deterministic_check_results(
    code: str,
    *,
    parsed_script: ParsedScript,
    finding: SemanticFinding,
    baseline_script: ParsedScript | None = None,
    raw_script: str | None = None,
) -> dict[str, bool]:
    """执行 parse_script 码表声明的确定性检查。"""
    spec = spec_for_code(code)
    baseline = baseline_script or parsed_script
    target_refs = set(finding.target_refs)
    elements_to_check = [
        element
        for scene in parsed_script.scenes
        for element in scene.elements
        if not target_refs or element.id in target_refs
    ]
    results: dict[str, bool] = {}
    for check in spec.deterministic_checks:
        if check == "script_structure_preserved":
            results[check] = _structure_signature(baseline) == _structure_signature(
                parsed_script
            )
        elif check == "script_element_text_verbatim":
            results[check] = all(
                (
                    _is_verbatim_in_raw(element.content, raw_script)
                    if element.content
                    else True
                )
                and (
                    _is_verbatim_in_raw(element.description, raw_script)
                    if element.description
                    else True
                )
                for element in elements_to_check
            )
        else:
            results[check] = True
    return results


def parse_script_patch_summary(patch: ParseScriptPatch) -> dict[str, Any]:
    """生成可写入账本的解析 patch 摘要。"""
    if patch.elements is not None:
        return {
            "elements": [
                {
                    "element_id": item.element_id,
                    "content": str(item.content)[:80]
                    if item.content is not None
                    else None,
                    "description": str(item.description)[:80]
                    if item.description is not None
                    else None,
                }
                for item in patch.elements[:6]
            ]
        }
    summary: dict[str, Any] = {}
    if patch.content is not None:
        summary["content"] = str(patch.content)[:80]
    if patch.description is not None:
        summary["description"] = str(patch.description)[:80]
    return summary


__all__ = [
    "ParseElementPatch",
    "ParseScriptPatch",
    "ParseScriptPatchApplyResult",
    "ParseScriptPatchResponse",
    "PatchValidationError",
    "apply_parse_script_patch",
    "parse_script_deterministic_check_results",
    "parse_script_patch_summary",
]
