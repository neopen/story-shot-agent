"""split_video 阶段的受约束边界 patch 与应用逻辑。

只允许替换目标片段时长以及相邻片段的边界字段（duration / start_time），
不允许增删片段或修改元素归属、镜头引用与顺序。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
from penshot.core.domain.quality_loop.models import SemanticFinding

FRAGMENT_MIN_DURATION = 1.0
FRAGMENT_MAX_DURATION = 5.0
_TIMELINE_TOLERANCE = 0.05


class PatchValidationError(ValueError):
    """patch 不符合阶段白名单或确定性约束。"""


class SplitAdjacentPatch(BaseModel):
    """相邻片段边界替换；只允许 duration / start_time。"""

    model_config = ConfigDict(extra="forbid")

    fragment_id: str
    duration: float | None = None
    start_time: float | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> SplitAdjacentPatch:
        if not self.fragment_id.strip():
            raise ValueError("fragment_id 不能为空")
        if self.duration is None and self.start_time is None:
            raise ValueError("相邻片段 patch 至少需要 duration 或 start_time")
        return self


class SplitVideoPatch(BaseModel):
    """split_video 阶段 patch 白名单。"""

    model_config = ConfigDict(extra="forbid")

    duration: float | None = None
    adjacent: list[SplitAdjacentPatch] | None = Field(
        default=None,
        validation_alias=AliasChoices("adjacent", "neighbors", "adjacent_fragments"),
    )

    @model_validator(mode="after")
    def _validate_patch(self) -> SplitVideoPatch:
        if self.duration is None and not self.adjacent:
            raise ValueError("patch 至少需要修改 duration 或 adjacent 中的一项")
        if self.adjacent:
            ids = [item.fragment_id for item in self.adjacent]
            if len(ids) != len(set(ids)):
                raise ValueError("adjacent 中存在重复 fragment_id")
        return self


class SplitVideoPatchResponse(BaseModel):
    """LLM 修复执行器的严格响应 schema。"""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    target_id: str
    expected_revision: int
    patch: SplitVideoPatch
    reason: str = ""


@dataclass
class SplitPatchApplyResult:
    sequence: Any
    modified_refs: list[str] = field(default_factory=list)
    changed_fields: list[str] = field(default_factory=list)


def _validate_duration(
    value: float,
    label: str,
    *,
    min_duration: float = FRAGMENT_MIN_DURATION,
    max_duration: float = FRAGMENT_MAX_DURATION,
) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise PatchValidationError(f"{label} 必须是有限数值")
    if number < min_duration or number > max_duration:
        raise PatchValidationError(
            f"{label} 超出允许范围 [{min_duration}, {max_duration}]"
        )
    return round(number, 3)


def _validate_start_time(value: float, label: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise PatchValidationError(f"{label} 必须是非负有限数值")
    return round(number, 3)


def _timeline_is_contiguous(sequence: Any) -> bool:
    previous_end: float | None = None
    for fragment in sequence.fragments:
        if fragment.start_time < 0:
            return False
        if previous_end is not None and abs(fragment.start_time - previous_end) > (
            _TIMELINE_TOLERANCE
        ):
            return False
        previous_end = fragment.start_time + fragment.duration
    return True


def apply_split_video_patch(
    sequence: Any,
    target_id: str,
    patch: SplitVideoPatch,
    *,
    min_duration: float = FRAGMENT_MIN_DURATION,
    max_duration: float = FRAGMENT_MAX_DURATION,
) -> SplitPatchApplyResult:
    """把边界 patch 应用到隔离副本；不直接修改传入对象。"""
    copied = sequence.model_copy(deep=True)
    fragments = copied.fragments
    index_by_id = {fragment.id: index for index, fragment in enumerate(fragments)}
    target_index = index_by_id.get(target_id)
    if target_index is None:
        raise PatchValidationError(f"target_not_found:{target_id}")

    changed: list[str] = []
    modified_refs: list[str] = []

    if patch.duration is not None:
        duration = _validate_duration(
            patch.duration,
            f"{target_id}.duration",
            min_duration=min_duration,
            max_duration=max_duration,
        )
        if duration != fragments[target_index].duration:
            fragments[target_index].duration = duration
            changed.append(f"{target_id}.duration")
            modified_refs.append(target_id)

    for item in patch.adjacent or []:
        index = index_by_id.get(item.fragment_id)
        if index is None:
            raise PatchValidationError(f"adjacent_not_found:{item.fragment_id}")
        if abs(index - target_index) != 1:
            raise PatchValidationError(f"not_adjacent:{item.fragment_id}")
        fragment = fragments[index]
        touched = False
        if item.duration is not None:
            duration = _validate_duration(
                item.duration,
                f"{item.fragment_id}.duration",
                min_duration=min_duration,
                max_duration=max_duration,
            )
            if duration != fragment.duration:
                fragment.duration = duration
                changed.append(f"{item.fragment_id}.duration")
                touched = True
        if item.start_time is not None:
            start_time = _validate_start_time(
                item.start_time, f"{item.fragment_id}.start_time"
            )
            if start_time != fragment.start_time:
                fragment.start_time = start_time
                changed.append(f"{item.fragment_id}.start_time")
                touched = True
        if touched:
            modified_refs.append(item.fragment_id)

    for fragment in fragments:
        _validate_duration(
            fragment.duration,
            f"{fragment.id}.duration",
            min_duration=min_duration,
            max_duration=max_duration,
        )
        _validate_start_time(fragment.start_time, f"{fragment.id}.start_time")
    if not _timeline_is_contiguous(copied):
        raise PatchValidationError("timeline_not_contiguous")

    if not changed:
        return SplitPatchApplyResult(
            sequence=copied, modified_refs=[], changed_fields=[]
        )
    copied.update_stats()
    return SplitPatchApplyResult(
        sequence=copied,
        modified_refs=list(dict.fromkeys(modified_refs)),
        changed_fields=changed,
    )


def split_patch_summary(patch: SplitVideoPatch) -> dict[str, Any]:
    """生成可写入账本的边界 patch 摘要（不含完整正文）。"""
    summary: dict[str, Any] = {}
    if patch.duration is not None:
        summary["duration"] = patch.duration
    if patch.adjacent:
        summary["adjacent"] = [
            item.model_dump(exclude_none=True) for item in patch.adjacent[:4]
        ]
    return summary


def split_deterministic_check_results(
    code: str,
    *,
    sequence: Any,
    finding: SemanticFinding,
    baseline_sequence: Any | None = None,
) -> dict[str, bool]:
    """执行 split_video 码表声明的确定性检查。"""
    del finding
    spec = spec_for_code(code)
    results: dict[str, bool] = {}
    for check in spec.deterministic_checks:
        if check == "fragment_duration_within_bounds":
            results[check] = all(
                math.isfinite(fragment.duration)
                and FRAGMENT_MIN_DURATION <= fragment.duration <= FRAGMENT_MAX_DURATION
                for fragment in sequence.fragments
            )
        elif check == "fragment_timeline_contiguous":
            results[check] = _timeline_is_contiguous(sequence)
        elif check == "fragment_element_coverage_preserved":
            baseline = baseline_sequence or sequence
            baseline_map = {
                fragment.id: list(fragment.element_ids)
                for fragment in baseline.fragments
            }
            current_map = {
                fragment.id: list(fragment.element_ids)
                for fragment in sequence.fragments
            }
            results[check] = set(baseline_map) == set(current_map) and all(
                set(baseline_map[fragment_id]) == set(current_map[fragment_id])
                for fragment_id in baseline_map
            )
        else:
            results[check] = True
    return results


__all__ = [
    "FRAGMENT_MAX_DURATION",
    "FRAGMENT_MIN_DURATION",
    "PatchValidationError",
    "SplitAdjacentPatch",
    "SplitPatchApplyResult",
    "SplitVideoPatch",
    "SplitVideoPatchResponse",
    "apply_split_video_patch",
    "split_deterministic_check_results",
    "split_patch_summary",
]
