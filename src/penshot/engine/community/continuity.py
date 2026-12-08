"""跨窗口连续性状态合并。

窗口计划只看到部分场景，角色长缺席必须跨块累计判断。Pro 按顺序传入
上一块的上下文，本模块负责合并出现记录并在缺席"闭合"时产出问题。
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityIssue,
    ContinuityIssueType,
    ContinuitySeverity,
)

if TYPE_CHECKING:
    from penshot.agents.quality_validator.continuity.consistency_contract import (
        GlobalConsistencyContract,
    )

# 与全剧本契约检查保持同一口径
MAX_GAP_SCENES = 5
MIN_SCENES_FOR_GAP_CHECK = 10
STATE_VERSION = 1


def extract_character_state(
    contract: GlobalConsistencyContract,
) -> dict[str, dict[str, object]]:
    """从窗口契约提取角色出现记录，场景号沿用全剧本编号。"""
    state: dict[str, dict[str, object]] = {}
    for name, character in contract.characters.items():
        appearances = sorted(set(character.appearance_scenes))
        if not appearances:
            continue
        state[name] = {
            "first_scene": appearances[0],
            "last_scene": appearances[-1],
            "appearance_scenes": appearances,
        }
    return state


def merge_character_state(
    previous: Mapping[str, Mapping[str, object]] | None,
    current: Mapping[str, Mapping[str, object]],
) -> dict[str, dict[str, object]]:
    """合并上一块与当前块的角色出现记录。"""
    merged = {name: dict(item) for name, item in (previous or {}).items()}
    for name, item in current.items():
        if name not in merged:
            merged[name] = dict(item)
            continue
        appearances = sorted(
            set(_as_ints(merged[name].get("appearance_scenes")))
            | set(_as_ints(item.get("appearance_scenes")))
        )
        merged[name] = {
            "first_scene": appearances[0],
            "last_scene": appearances[-1],
            "appearance_scenes": appearances,
        }
    return merged


def build_cross_window_issues(
    merged_state: Mapping[str, Mapping[str, object]],
    current_state: Mapping[str, Mapping[str, object]],
    total_scenes: int,
    existing_messages: Iterable[str] = (),
) -> list[ContinuityIssue]:
    """只对在当前窗口闭合的长缺席产出问题，避免重复上报。"""
    if total_scenes <= MIN_SCENES_FOR_GAP_CHECK:
        return []

    known = set(existing_messages)
    issues: list[ContinuityIssue] = []
    for name, item in merged_state.items():
        appearances = _as_ints(item.get("appearance_scenes"))
        current_appearances = set(
            _as_ints(current_state.get(name, {}).get("appearance_scenes"))
        )
        for before, after in itertools.pairwise(appearances):
            gap = after - before - 1
            if gap <= MAX_GAP_SCENES or after not in current_appearances:
                continue
            message = f"角色{name}已消失{gap}个场景，考虑是否应继续出现"
            if message in known:
                continue
            issues.append(
                ContinuityIssue(
                    id=f"cross_{name}_{after}",
                    type=ContinuityIssueType.CHARACTER_DISAPPEAR,
                    severity=ContinuitySeverity.MODERATE,
                    description=message,
                    suggestion=message,
                )
            )
    return issues


def build_continuity_state(
    previous: Mapping[str, object] | None,
    contract: GlobalConsistencyContract,
    total_scenes: int,
) -> tuple[
    dict[str, object], dict[str, dict[str, object]], dict[str, dict[str, object]]
]:
    """返回（输出上下文、合并后状态、当前窗口状态）。"""
    current = extract_character_state(contract)
    previous_characters = None
    if previous is not None:
        previous_characters = previous.get("characters")
    merged = merge_character_state(
        previous_characters if isinstance(previous_characters, Mapping) else None,
        current,
    )
    state: dict[str, object] = {
        "version": STATE_VERSION,
        "total_scenes": total_scenes,
        "characters": merged,
    }
    return state, merged, current


def _as_ints(value: object) -> list[int]:
    """把上下文中的场景号安全转换为整数列表。"""
    if not isinstance(value, (list, tuple)):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result
