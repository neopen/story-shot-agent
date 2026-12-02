"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: continuity_windows.py
@Description: 连续性检查的滑动场景窗口
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/11/30
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from penshot.neopen.constants.continuity import (
    CONTINUITY_WINDOW_OVERLAP,
    CONTINUITY_WINDOW_SCENES,
)


@dataclass(frozen=True)
class ContinuityWindow:
    """按剧本顺序覆盖一段场景的连续性窗口。"""

    start: int
    end: int
    scenes: tuple[Any, ...]


def iter_continuity_windows(
    scenes: Sequence[Any],
) -> Iterator[ContinuityWindow]:
    """生成首尾相接且带重叠场景的滑动窗口。"""
    if not scenes:
        return

    start = 0
    while start < len(scenes):
        end = min(start + CONTINUITY_WINDOW_SCENES, len(scenes))
        yield ContinuityWindow(start, end, tuple(scenes[start:end]))
        if end == len(scenes):
            break
        start = end - CONTINUITY_WINDOW_OVERLAP


def summarize_window(window: ContinuityWindow) -> dict[str, Any]:
    """提取窗口边界检查所需的角色与地点摘要。"""
    characters: list[str] = []
    first_location = ""
    last_location = ""
    for scene in window.scenes:
        location = getattr(scene, "location", "") or ""
        if location and not first_location:
            first_location = location
        if location:
            last_location = location
        for element in getattr(scene, "elements", []) or []:
            name = getattr(element, "character", None)
            if name and name not in characters:
                characters.append(name)
    return {
        "characters": characters,
        "first_location": first_location,
        "last_location": last_location,
        "first_scene_id": getattr(window.scenes[0], "id", ""),
    }
