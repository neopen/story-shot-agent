"""segment_shot 阶段 replace-only patch 模型与应用逻辑。

只允许替换镜头描述文本或向 element_ids 追加源剧本元素，
不允许增删镜头或修改镜头结构字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
from penshot.core.domain.quality_loop.models import SemanticFinding
from penshot.core.domain.shot_models import ShotSequence, ShotType

_MAX_SHOT_DESCRIPTION_CHARS = 2000


class PatchValidationError(ValueError):
    """patch 不符合阶段白名单或确定性约束。"""


class ShotPatch(BaseModel):
    """segment_shot 阶段 patch 白名单。"""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    element_ids: list[str] | None = None

    @model_validator(mode="after")
    def _validate_patch(self) -> ShotPatch:
        if self.description is None and self.element_ids is None:
            raise ValueError("patch 至少需要修改 description 或 element_ids 中的一项")
        return self


class ShotPatchResponse(BaseModel):
    """LLM 修复执行器的严格响应 schema。"""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    target_id: str
    expected_revision: int
    patch: ShotPatch
    reason: str = ""


@dataclass
class ShotPatchApplyResult:
    sequence: ShotSequence
    modified_refs: list[str] = field(default_factory=list)
    changed_fields: list[str] = field(default_factory=list)


def _validate_description(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise PatchValidationError("description 不能为空")
    if len(text) > _MAX_SHOT_DESCRIPTION_CHARS:
        raise PatchValidationError(
            f"description 超过长度上限 {_MAX_SHOT_DESCRIPTION_CHARS}"
        )
    return text


def _recalculate_stats(sequence: ShotSequence) -> None:
    durations = [float(shot.duration) for shot in sequence.shots]
    sequence.stats = {
        **(sequence.stats or {}),
        "shot_count": len(sequence.shots),
        "total_duration": round(sum(durations), 3),
        "avg_shot_duration": round(sum(durations) / len(durations), 3)
        if durations
        else 0.0,
        "close_up_count": sum(
            shot.shot_type == ShotType.CLOSE_UP for shot in sequence.shots
        ),
        "wide_shot_count": sum(
            shot.shot_type in (ShotType.WIDE_SHOT, ShotType.LONG_SHOT)
            for shot in sequence.shots
        ),
    }


def apply_shot_patch(
    sequence: ShotSequence,
    target_id: str,
    patch: ShotPatch,
    *,
    source_element_ids: set[str] | None = None,
) -> ShotPatchApplyResult:
    """把镜头 patch 应用到隔离副本；不直接修改传入对象。"""
    copied = sequence.model_copy(deep=True)
    shot = next((item for item in copied.shots if item.id == target_id), None)
    if shot is None:
        raise PatchValidationError(f"target_not_found:{target_id}")

    changed: list[str] = []
    if patch.description is not None:
        description = _validate_description(patch.description)
        if description != shot.description:
            shot.description = description
            changed.append(f"{target_id}.description")

    if patch.element_ids is not None:
        original_ids = list(shot.element_ids)
        new_ids = [str(item).strip() for item in patch.element_ids]
        if any(not item for item in new_ids):
            raise PatchValidationError("element_ids 不能包含空值")
        if len(new_ids) != len(set(new_ids)):
            raise PatchValidationError("element_ids 存在重复元素")
        new_set = set(new_ids)
        original_set = set(original_ids)
        if not original_set.issubset(new_set):
            raise PatchValidationError("element_ids_removal_forbidden")
        if new_ids[: len(original_ids)] != original_ids:
            raise PatchValidationError("element_ids_append_only")
        added = [item for item in new_ids if item not in original_set]
        if source_element_ids is not None:
            invalid = [item for item in added if item not in source_element_ids]
            if invalid:
                raise PatchValidationError(
                    f"unknown_source_element_ids:{','.join(invalid)}"
                )
        if new_ids != original_ids:
            shot.element_ids = new_ids
            changed.append(f"{target_id}.element_ids")

    if not changed:
        return ShotPatchApplyResult(
            sequence=copied, modified_refs=[], changed_fields=[]
        )
    _recalculate_stats(copied)
    return ShotPatchApplyResult(
        sequence=copied,
        modified_refs=[target_id],
        changed_fields=changed,
    )


def shot_patch_summary(patch: ShotPatch) -> dict[str, Any]:
    """生成可写入账本的镜头 patch 摘要。"""
    summary: dict[str, Any] = {}
    if patch.description is not None:
        summary["description"] = str(patch.description)[:80]
    if patch.element_ids is not None:
        summary["element_ids"] = list(patch.element_ids)[:12]
    return summary


def shot_deterministic_check_results(
    code: str,
    *,
    sequence: ShotSequence,
    finding: SemanticFinding,
    baseline_sequence: ShotSequence | None = None,
    source_element_ids: set[str] | None = None,
) -> dict[str, bool]:
    """执行 segment_shot 码表声明的确定性检查。"""
    del finding
    spec = spec_for_code(code)
    baseline = baseline_sequence or sequence
    baseline_by_id = {shot.id: shot for shot in baseline.shots}
    current_by_id = {shot.id: shot for shot in sequence.shots}
    results: dict[str, bool] = {}
    for check in spec.deterministic_checks:
        if check == "shot_count_preserved":
            results[check] = [shot.id for shot in baseline.shots] == [
                shot.id for shot in sequence.shots
            ]
        elif check == "shot_element_ids_preserved":
            results[check] = set(baseline_by_id) == set(current_by_id) and all(
                set(baseline_by_id[shot_id].element_ids).issubset(
                    set(current_by_id[shot_id].element_ids)
                )
                for shot_id in baseline_by_id
            )
        elif check == "shot_element_ids_valid":
            if source_element_ids is None:
                results[check] = True
            else:
                results[check] = all(
                    set(shot.element_ids).issubset(source_element_ids)
                    for shot in sequence.shots
                )
        else:
            results[check] = True
    return results


__all__ = [
    "PatchValidationError",
    "ShotPatch",
    "ShotPatchApplyResult",
    "ShotPatchResponse",
    "apply_shot_patch",
    "shot_deterministic_check_results",
    "shot_patch_summary",
]
