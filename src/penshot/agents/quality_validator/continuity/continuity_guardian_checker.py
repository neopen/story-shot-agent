"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: continuity_guardian_checker.py
@Description: 连续性检查器 - 实现连续性检测逻辑
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/3/28 20:45
"""

import re
import time
import uuid
from functools import lru_cache
from itertools import pairwise
from re import Pattern
from typing import Any

from penshot.core.constants.appearance import (
    COLOR_FAMILIES,
    COLOR_GENERIC_KEYWORDS,
    COLOR_KEYWORDS,
    MAIN_GARMENT_KEYWORDS,
)
from penshot.core.constants.continuity import (
    CONTINUITY_WINDOW_SCENES,
    get_action_synonym_groups,
    get_holding_verbs,
    get_observe_action_groups,
    get_prop_object_pattern_template,
)
from penshot.core.domain.appearance_anchors import contains_keyword
from penshot.core.domain.character_names import is_non_entity_character
from penshot.core.domain.consistency_contract import GlobalConsistencyContract
from penshot.core.domain.script_models import ElementType
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.logger import info

from .continuity_guardian_models import (
    CharacterState,
    ContinuityAnchor,
    ContinuityCheckResult,
    ContinuityIssue,
    ContinuityIssueType,
    ContinuitySeverity,
    StateSnapshot,
    StateTimeline,
)
from .continuity_windows import iter_continuity_windows, summarize_window

# 只用“主体服装名词集合”比较换装：片段措辞（身穿/佩戴/修饰语增减）与
# 单件细节（鞋袜、配饰）差异都不算外观变化，避免反复误报。


@lru_cache(maxsize=8)
def _prop_object_pattern(language: str = "zh") -> Pattern[str]:
    """按语言构建“持握动词 + 对象”匹配模式（词表与模板见 constants.continuity）"""
    verbs = get_holding_verbs(language)
    template = get_prop_object_pattern_template(language)
    # 用 replace 而非 str.format：模板中的 {1,8} 是正则量词，不是格式占位符
    pattern = template.replace("{verbs}", "|".join(map(re.escape, verbs)))
    return re.compile(pattern)


_NEGATION_PATTERN = re.compile(r"(?:不|没|未|别|无|勿|莫)(?:有|再|曾|想|要|敢)?$")
_ACTION_TEXT_EXCLUSIONS = ("走廊", "走道", "跑道", "走神")


def _is_negated(text: str, start: int) -> bool:
    """判断关键词前是否紧邻否定词，如“没有回头”“不再看”"""
    return _NEGATION_PATTERN.search(text[:start]) is not None


def _mask_action_exclusions(text: str) -> str:
    """屏蔽含动作字但非动作语义的复合词，避免“走廊”误命中“走”。"""
    masked = text
    for phrase in _ACTION_TEXT_EXCLUSIONS:
        if phrase in masked:
            masked = masked.replace(phrase, " " * len(phrase))
    return masked


def _canonical_action(text: str, language: str = "zh") -> str | None:
    """把文本中的动作归一到同义组标识，未命中的返回 None"""
    source = str(text or "")
    masked = _mask_action_exclusions(source)
    for group in get_action_synonym_groups(language):
        for keyword in sorted(group, key=len, reverse=True):
            for match in re.finditer(re.escape(keyword), masked):
                if not _is_negated(masked, match.start()):
                    return "|".join(sorted(group))
    return None


@lru_cache(maxsize=8)
def _observe_action_keys(language: str = "zh") -> frozenset[str]:
    """观察类动作的归一标识集合

    观察（看向/凝视）与任何动作都相容：走 -> 看 -> 走 属于正常叙事推进，
    不能判为动作断裂。返回归一后的组标识，便于与 `_canonical_action` 对齐。
    """
    return frozenset(
        "|".join(sorted(group)) for group in get_observe_action_groups(language)
    )


def _extract_prop_objects(text: str, language: str = "zh") -> list[str]:
    """提取持握动词后的道具对象短语（仅取对象，不把动词当道具）"""
    objects = []
    for match in _prop_object_pattern(language).finditer(text or ""):
        obj = match.group(1).strip("的了着，。！？、；,.!?; ")
        if len(obj) >= 1:
            objects.append(obj)
    return objects


def _same_object(left: str, right: str) -> bool:
    """道具对象相同：互相包含即视为同一对象（避免“照片/旧照片”误报）"""
    return left in right or right in left


# 释放类动作：道具被放下/交出/脱下/撞倒后角色不再持有，不能当作“持有道具变化”
_PROP_RELEASE_PATTERN = re.compile(
    r"(?:放(?:在|下|到|回)|搁(?:在|下)|递给|交给|塞给|扔|丢|摔|碰倒|打翻|脱下|脱掉|摘下|取下|卸下)"
)
_RELEASE_OBJECT_WINDOW = 10


def _shares_object_token(text: str, obj: str) -> bool:
    """判断道具短语是否在文本中提及；长短语允许按 2 字段共享

    文本抽取会把量词和后续动宾一起截进对象（如“一份餐盒爬上六楼”），
    直接互相包含无法与“餐盒”对齐，故对较长的对象做 2 字片段重合判定。
    """
    if not text or not obj:
        return False
    if obj in text or text in obj:
        return True
    if len(obj) <= 2:
        return False
    return any(obj[i : i + 2] in text for i in range(len(obj) - 1))


def _is_released(content: str, obj: str) -> bool:
    """判断道具在元素内容中是否已被放下/交出/撞倒"""
    if not content or not obj:
        return False
    for match in _PROP_RELEASE_PATTERN.finditer(content):
        start = max(0, match.start() - _RELEASE_OBJECT_WINDOW)
        end = min(len(content), match.end() + _RELEASE_OBJECT_WINDOW)
        if _shares_object_token(content[start:end], obj):
            return True
    return False


def _main_garment_signature(text: str) -> set[str]:
    """提取片段中出现的主体服装词，未描述服装时返回空集"""
    return {
        keyword
        for keyword in MAIN_GARMENT_KEYWORDS
        if contains_keyword(text, (keyword,))
    }


def _color_signature(text: str) -> set[str]:
    """提取片段中出现的颜色（归一到颜色族），用于同款服装的配色漂移检测"""
    return {
        COLOR_FAMILIES.get(keyword, keyword)
        for keyword in COLOR_KEYWORDS
        if contains_keyword(text, (keyword,))
    }


#: 片段中颜色词超过该数量时说明是罗列/泛指（含负面提示），不代表确定的服装配色
_COLOR_DRIFT_MAX_COLORS = 2


def _colors_conflict(current: set[str], previous: set[str]) -> bool:
    """判断两组颜色是否真的构成配色漂移

    同族颜色（蓝/blue）、任一侧为泛指色（深色/彩色）都不算冲突；
    只有两侧都是具体且完全不相交的颜色时才算漂移。

    Args:
        current: 当前片段的颜色族集合
        previous: 上次记录的服装颜色族集合

    Returns:
        bool: 构成配色漂移时为 True
    """
    if not current or not previous:
        return False
    if current & previous:
        return False
    if current & COLOR_GENERIC_KEYWORDS or previous & COLOR_GENERIC_KEYWORDS:
        return False
    return (
        len(current) <= _COLOR_DRIFT_MAX_COLORS
        and len(previous) <= _COLOR_DRIFT_MAX_COLORS
    )


class ContinuityGuardianChecker:
    """连续性检查器 - 负责检测跨阶段的连续性问题"""

    def __init__(self) -> None:
        self.timeline = StateTimeline()
        self.snapshot_counter = 0
        self._last_appearance: dict[str, set[str]] = {}  # 临时存储上次外观
        self._last_color: dict[str, set[str]] = {}  # 临时存储上次服装配色

        # 去重缓存
        self._seen_issues: set[str] = set()
        self._processed_shots: set[str] = set()
        self._seen_actions: set[str] = set()
        self._seen_style_issues: set[str] = set()
        # 已上报过修复的场景跳转（跨轮保留，避免对结构性场景切换反复重试）
        self._reported_scene_jumps: set[str] = set()

    def check_all_continuity(self, context: dict[str, Any]) -> ContinuityCheckResult:
        """执行所有连续性检查"""
        # 清望去重缓存（动作/风格缓存跨轮保留会让已复现的问题被永久吞掉）
        self._seen_issues.clear()
        self._processed_shots.clear()
        self._seen_actions.clear()
        self._seen_style_issues.clear()
        # 外观基线只在本轮片段序列内有效，跨轮保留会让首片段与上轮末片段误比较
        self._last_appearance.clear()
        self._last_color.clear()

        result = ContinuityCheckResult()

        # 1. 角色连续性检查
        self.check_character_continuity(context, result)

        # 2. 场景连续性检查
        self.check_scene_continuity(context, result)

        # 3. 动作连续性检查
        self.check_action_continuity(context, result)

        # 4. 视觉风格连续性检查
        self.check_style_continuity(context, result)

        # 5. 时间连续性检查
        self.check_time_continuity(context, result)

        # 6. 道具连续性检查
        self.check_prop_continuity(context, result)

        info(f"连续性检查完成: 发现{len(result.issues)}个问题(去重后)")

        return result

    def _create_issue(
        self,
        issue_type: ContinuityIssueType,
        description: str,
        severity: ContinuitySeverity,
        **kwargs: Any,
    ) -> ContinuityIssue | None:
        """创建连续性问题"""
        # 生成唯一签名用于去重
        fragment_id = kwargs.get("fragment_id", "") or kwargs.get("shot_id", "") or ""
        scene_id = kwargs.get("scene_id", "") or ""
        position = kwargs.get("position", 0)
        description_hash = description[:100] if description else ""

        signature = f"{issue_type.value}_{fragment_id}_{scene_id}_{severity.value}_{position}_{description_hash}"

        # 跳过已存在的问题
        if signature in self._seen_issues:
            return None

        self._seen_issues.add(signature)

        # 截断过长的描述（限制500字符）
        if len(description) > 500:
            description = description[:497] + "..."

        return ContinuityIssue(
            id=f"{issue_type.value}_{uuid.uuid4().hex[:8]}",
            type=issue_type,
            description=description,
            severity=severity,
            **kwargs,
        )

    def check_character_continuity(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """检查角色连续性"""
        parsed_script = context.get("parsed_script")
        shot_sequence = context.get("shot_sequence")

        if not parsed_script or not shot_sequence:
            return

        # 收集所有角色
        characters = {c.name: c for c in parsed_script.characters}

        # 跟踪角色出现情况
        character_appearances: dict[str, list[str]] = {char: [] for char in characters}

        # 去重：跟踪已处理的角色-场景对
        processed_character_scene = set()

        for shot in shot_sequence.shots:
            if shot.main_character and shot.main_character in character_appearances:
                character_appearances[shot.main_character].append(shot.id)

        # 检查角色是否在应该出现的场景中出现
        for scene in parsed_script.scenes:
            scene_characters = set()
            for elem in scene.elements:
                if elem.character:
                    scene_characters.add(elem.character)

            for char in scene_characters:
                # 非实体描述（人影/画外音/人群等）无法安排镜头，不作为缺失角色
                if is_non_entity_character(char):
                    continue
                # 去重：避免重复报告同一角色在同一场景的问题
                char_scene_key = f"{char}_{scene.id}"
                if char_scene_key in processed_character_scene:
                    continue

                if char not in character_appearances or not character_appearances[char]:
                    processed_character_scene.add(char_scene_key)

                    issue = self._create_issue(
                        issue_type=ContinuityIssueType.CHARACTER_MISSING,
                        description=f"角色'{char}'在场景{scene.id}中有对话但无对应镜头",
                        severity=ContinuitySeverity.MAJOR,
                        scene_id=scene.id,
                        suggestion=f"为角色'{char}'添加镜头",
                        source_stage=PipelineNode.SEGMENT_SHOT.value,
                        auto_fixable=True,
                    )
                    if issue:
                        result.add_issue(issue)

        # 检查角色外观连续性（基于提示词）
        instructions = context.get("instructions")
        if instructions:
            for i, prompt in enumerate(instructions.fragments):
                if prompt.main_character:
                    self._check_character_appearance_continuity(
                        prompt.main_character,
                        prompt.prompt,
                        i,
                        prompt.fragment_id,
                        result,
                    )

    def _check_character_appearance_continuity(
        self,
        character: str,
        prompt: str,
        index: int,
        fragment_id: str,
        result: ContinuityCheckResult,
    ) -> None:
        """检查角色服装连续性

        比较片段间命中的主体服装词：只有片段明确描述了服装、且与上次已知服装
        完全不相交时才算换装；片段未描述服装时沿用上次已知集合，避免
        “这一句没提衣服”被当成换装，也避免“身穿/佩戴”等措辞差异触发误报。
        """
        garments = _main_garment_signature(prompt)
        previous = self._last_appearance.get(character)
        if garments and previous and not previous & garments:
            issue = self._create_issue(
                issue_type=ContinuityIssueType.CHARACTER_APPEARANCE_CHANGE,
                description=(
                    f"角色'{character}'的服装发生变化: "
                    f"{'、'.join(sorted(previous))} -> {'、'.join(sorted(garments))}"
                ),
                severity=ContinuitySeverity.WARNING,
                fragment_id=fragment_id,
                position=index,
                suggestion="保持角色外观一致性",
                source_stage=PipelineNode.CONVERT_PROMPT.value,
                auto_fixable=True,
            )
            if issue:
                result.add_issue(issue)

        # 同一件服装的配色漂移：服装词重叠但颜色族完全不相交
        colors = _color_signature(prompt)
        previous_colors = self._last_color.get(character) or set()
        if (
            garments
            and previous
            and garments & previous
            and _colors_conflict(colors, previous_colors)
        ):
            issue = self._create_issue(
                issue_type=ContinuityIssueType.COLOR_INCONSISTENT,
                description=(
                    f"角色'{character}'服装配色不一致: "
                    f"{'、'.join(sorted(previous_colors))} -> "
                    f"{'、'.join(sorted(colors))}"
                ),
                severity=ContinuitySeverity.WARNING,
                fragment_id=fragment_id,
                position=index,
                suggestion="统一角色服装配色",
                source_stage=PipelineNode.CONVERT_PROMPT.value,
                auto_fixable=True,
            )
            if issue:
                result.add_issue(issue)

        if garments:
            self._last_appearance[character] = garments
        if colors:
            self._last_color[character] = colors

    def check_scene_continuity(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """检查场景连续性"""
        shot_sequence = context.get("shot_sequence")

        if not shot_sequence or len(shot_sequence.shots) < 2:
            return

        prev_scene = None
        scene_jump_count = 0
        seen_jumps = set()  # 场景跳过去重

        for i, shot in enumerate(shot_sequence.shots):
            # 去重：跳过已处理的镜头
            if shot.id in self._processed_shots:
                continue
            self._processed_shots.add(shot.id)

            if prev_scene and prev_scene != shot.scene_id:
                # 去重：避免重复报告相同的场景跳转
                jump_key = f"{prev_scene}_{shot.scene_id}"
                if jump_key not in seen_jumps:
                    seen_jumps.add(jump_key)
                    scene_jump_count += 1

                    # 已尝试过修复仍未消除，说明是剧本固有的场景结构，不再重复触发修复
                    if jump_key in self._reported_scene_jumps:
                        info(f"场景跳转已尝试修复，跳过重复上报: {jump_key}")
                        prev_scene = shot.scene_id
                        continue

                    # 过渡镜头本身或紧随过渡镜头的切点视为已平滑
                    prev_shot = shot_sequence.shots[i - 1]
                    if prev_shot.is_transition or shot.is_transition:
                        prev_scene = shot.scene_id
                        continue

                    # 仅当上一镜头与当前场景首镜头景别相同（缺乏视觉切换提示）时才判定为突兀
                    if prev_shot.shot_type == shot.shot_type:
                        self._reported_scene_jumps.add(jump_key)
                        issue = self._create_issue(
                            issue_type=ContinuityIssueType.SCENE_JUMP,
                            description=f"场景切换突兀: {prev_scene} -> {shot.scene_id}",
                            severity=ContinuitySeverity.WARNING,
                            shot_id=shot.id,
                            scene_id=shot.scene_id,
                            position=i,
                            suggestion="在场景边界插入过渡镜头（空镜/角色反应镜头）",
                            source_stage=PipelineNode.SEGMENT_SHOT.value,
                            auto_fixable=True,
                            metadata={
                                "prev_scene": prev_scene,
                                "next_scene": shot.scene_id,
                                "boundary_shot_id": shot.id,
                                "prev_shot_type": prev_shot.shot_type.value,
                            },
                        )
                        if issue:
                            result.add_issue(issue)
            prev_scene = shot.scene_id

        if scene_jump_count > len(shot_sequence.shots) * 0.3:
            issue = self._create_issue(
                issue_type=ContinuityIssueType.SCENE_TOO_FREQUENT,
                description=f"场景切换过于频繁: {scene_jump_count}次切换于{len(shot_sequence.shots)}个镜头中",
                severity=ContinuitySeverity.MODERATE,
                suggestion="减少场景切换频率或增加过渡效果",
                source_stage=PipelineNode.SEGMENT_SHOT.value,
                # 场景数量由剧本结构决定，分镜阶段无法自动削减，仅记录
                auto_fixable=False,
            )
            if issue:
                result.add_issue(issue)

    def check_action_continuity(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """检查动作连续性"""
        shot_sequence = context.get("shot_sequence")

        if not shot_sequence or len(shot_sequence.shots) < 2:
            return

        previous_shot = None
        previous_action: str | None = None
        observe_keys = _observe_action_keys()

        for i, shot in enumerate(shot_sequence.shots):
            # 注意：不复用场景检查的 _processed_shots，否则动作检查会被整体跳过
            # 近义动作归一后再比较，避免“走 -> 步行”这类同义改写被误报；
            # 只比较相邻且同一主角的镜头：跨越多镜头后的动作推进（凝视 -> 拾起
            # -> 迈步）属于正常叙事，不应判为动作断裂
            current_action = _canonical_action(shot.description)
            if (
                current_action
                and shot.main_character
                and previous_action
                and previous_shot is not None
                and previous_shot.main_character == shot.main_character
                and current_action != previous_action
                # 观察类动作与任何动作相容（走 -> 看 -> 走 不是断裂）
                and current_action not in observe_keys
                and previous_action not in observe_keys
            ):
                # 去重：避免重复报告相同的动作变化
                action_key = f"{shot.main_character}_{previous_action}_{current_action}"
                if action_key not in self._seen_actions:
                    self._seen_actions.add(action_key)

                    issue = self._create_issue(
                        issue_type=ContinuityIssueType.ACTION_BREAK,
                        description=f"角色'{shot.main_character}'动作不连续: {previous_action} -> {current_action}",
                        severity=ContinuitySeverity.MODERATE,
                        shot_id=shot.id,
                        position=i,
                        suggestion="确保动作前后连贯",
                        source_stage=PipelineNode.SEGMENT_SHOT.value,
                        # 动作词表判定仅为启发式，重跑分镜无法确定性修复，避免自动重试空转
                        auto_fixable=False,
                    )
                    if issue:
                        result.add_issue(issue)

            previous_shot = shot
            previous_action = current_action

    def check_style_continuity(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """检查视觉风格连续性"""
        instructions = context.get("instructions")

        if not instructions or len(instructions.fragments) < 2:
            return

        styles: list[str] = []
        style_count: dict[str, int] = {}

        # 记录已处理的关键词
        seen_keywords: set[str] = set()
        previous_style_tokens: set[str] | None = None

        for index, prompt in enumerate(instructions.fragments):
            # 注意：不复用角色检查的 _processed_fragments，否则风格检查会被整体跳过
            prompt_style = getattr(prompt, "style", None)
            if prompt_style:
                styles.append(prompt_style)
                style_count[prompt_style] = style_count.get(prompt_style, 0) + 1

                # 检查风格关键词一致性
                style_keywords = prompt_style.lower().split()
                for kw in style_keywords:
                    if len(kw) > 3:  # 忽略过短的词
                        seen_keywords.add(kw)

                # 相邻片段风格关键词完全不相交 → 风格突变
                current_tokens = {token for token in style_keywords if len(token) > 2}
                if (
                    previous_style_tokens
                    and current_tokens
                    and not previous_style_tokens & current_tokens
                ):
                    issue = self._create_issue(
                        issue_type=ContinuityIssueType.STYLE_SUDDEN_CHANGE,
                        description=(
                            f"片段'{prompt.fragment_id}'风格突变: "
                            f"{' '.join(sorted(previous_style_tokens))} -> "
                            f"{' '.join(sorted(current_tokens))}"
                        ),
                        severity=ContinuitySeverity.WARNING,
                        fragment_id=prompt.fragment_id,
                        position=index,
                        suggestion="在风格变化处补充过渡描述或统一风格",
                        source_stage=PipelineNode.CONVERT_PROMPT.value,
                        auto_fixable=True,
                    )
                    if issue:
                        result.add_issue(issue)
                if current_tokens:
                    previous_style_tokens = current_tokens

        unique_styles = set(styles)
        if len(unique_styles) > 2:
            # 限制风格列表长度，避免描述过长
            style_list = list(unique_styles)
            if len(style_list) > 5:
                style_list = style_list[:5] + ["..."]

            # 去重：避免重复报告
            style_key = f"style_{len(unique_styles)}_{hash(str(sorted(style_list)))}"
            if style_key not in self._seen_style_issues:
                self._seen_style_issues.add(style_key)

                issue = self._create_issue(
                    issue_type=ContinuityIssueType.STYLE_INCONSISTENT,
                    description=f"检测到{len(unique_styles)}种不同风格: {', '.join(style_list)}",
                    severity=ContinuitySeverity.MODERATE,
                    suggestion="统一使用1-2种视觉风格保持连贯性",
                    source_stage=PipelineNode.CONVERT_PROMPT.value,
                )
                if issue:
                    result.add_issue(issue)

    def check_time_continuity(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """检查时间连续性"""
        fragment_sequence = context.get("fragment_sequence")

        if not fragment_sequence or len(fragment_sequence.fragments) < 2:
            return

        fragments = fragment_sequence.fragments

        # 记录已处理的间隔
        seen_gaps = set()
        seen_overlaps = set()

        for i in range(len(fragments) - 1):
            curr = fragments[i]
            nxt = fragments[i + 1]

            # 去重：跳过已处理的片段对
            pair_key = f"{curr.id}_{nxt.id}"

            expected_start = curr.start_time + curr.duration

            # 时间倒流：后一片段的起点早于前一片段起点，属于结构性错误
            if nxt.start_time < curr.start_time - 0.1:
                reverse_key = f"reverse_{pair_key}"
                if reverse_key not in seen_overlaps:
                    seen_overlaps.add(reverse_key)
                    issue = self._create_issue(
                        issue_type=ContinuityIssueType.TIME_REVERSE,
                        description=(
                            f"片段时间倒流: {nxt.id}({nxt.start_time:.2f}s) "
                            f"早于 {curr.id}({curr.start_time:.2f}s)"
                        ),
                        severity=ContinuitySeverity.ERROR,
                        fragment_id=nxt.id,
                        position=i,
                        suggestion="按镜头顺序重排片段时间轴",
                        source_stage=PipelineNode.SPLIT_VIDEO.value,
                        auto_fixable=True,
                    )
                    if issue:
                        result.add_issue(issue)
                continue

            if abs(nxt.start_time - expected_start) > 0.1:
                if nxt.start_time > expected_start:
                    gap = nxt.start_time - expected_start
                    if pair_key not in seen_gaps:
                        seen_gaps.add(pair_key)
                        issue = self._create_issue(
                            issue_type=ContinuityIssueType.TIME_GAP,
                            description=f"片段间存在时间间隙: {gap:.2f}秒 ({curr.id} -> {nxt.id})",
                            severity=ContinuitySeverity.MAJOR,
                            fragment_id=curr.id,
                            position=i,
                            suggestion="修复时间连续性，确保片段首尾相接",
                            source_stage=PipelineNode.SPLIT_VIDEO.value,
                            auto_fixable=True,
                        )
                        if issue:
                            result.add_issue(issue)
                else:
                    overlap = expected_start - nxt.start_time
                    if pair_key not in seen_overlaps:
                        seen_overlaps.add(pair_key)
                        issue = self._create_issue(
                            issue_type=ContinuityIssueType.TIME_OVERLAP,
                            description=f"片段间存在时间重叠: {overlap:.2f}秒 ({curr.id} -> {nxt.id})",
                            severity=ContinuitySeverity.ERROR,
                            fragment_id=curr.id,
                            position=i,
                            suggestion="调整片段时间，避免重叠",
                            source_stage=PipelineNode.SPLIT_VIDEO.value,
                            auto_fixable=True,
                        )
                        if issue:
                            result.add_issue(issue)

    def check_prop_continuity(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """检查道具连续性"""
        parsed_script = context.get("parsed_script")

        if not parsed_script:
            return

        # 角色当前持有道具；放下/交出/撞倒后清空，不做“持有道具变化”比较
        held_prop: dict[str, str] = {}
        held_scene: dict[str, str] = {}
        # 角色出场节拍：只有相邻两次出场之间的持有道具变化才算断裂，
        # 隔了其他描写（提着餐盒 -> 查看尸体 -> 掏出手机）属于正常叙事推进
        character_beats: dict[str, int] = {}
        held_beat: dict[str, int] = {}
        seen_prop_changes: set[str] = set()

        for scene in parsed_script.scenes:
            for elem in scene.elements:
                if not elem.character:
                    continue
                character_beats[elem.character] = (
                    character_beats.get(elem.character, 0) + 1
                )
                current_beat = character_beats[elem.character]
                # 台词中提到的道具是话题（“这书是你的？”），不代表角色持有
                elem_type = getattr(elem, "type", None)
                if str(getattr(elem_type, "value", elem_type) or "") == (
                    ElementType.DIALOGUE.value
                ):
                    continue
                # 优先消费解析期结构化 prop_object；规则/旧数据再回退到文本提取。
                # 结构化道具需在元素原文中出现，避免把其他角色/容器里的道具
                # （外卖箱里的书）算作当前角色的持有状态。
                structured_prop = getattr(elem, "prop_object", None)
                content = getattr(elem, "content", "") or ""
                if structured_prop and _shares_object_token(content, structured_prop):
                    objects = [structured_prop]
                else:
                    objects = _extract_prop_objects(content)
                # 当前持有道具被放下/交出/脱下/撞倒：先清空，避免跨元素的假变化
                current_held = held_prop.get(elem.character)
                if current_held and _is_released(content, current_held):
                    held_prop.pop(elem.character, None)
                    held_scene.pop(elem.character, None)
                    held_beat.pop(elem.character, None)
                for obj in objects:
                    # 道具在元素内被明确放下/交出/脱下/撞倒：不再持有，不算道具变化
                    if _is_released(content, obj):
                        held = held_prop.get(elem.character)
                        if held and _shares_object_token(held, obj):
                            held_prop.pop(elem.character, None)
                            held_scene.pop(elem.character, None)
                            held_beat.pop(elem.character, None)
                        continue
                    previous = held_prop.get(elem.character)
                    # 仅比较相邻出场节拍；间隔出场说明中间发生了其他动作，
                    # 道具可能已更换（提着餐盒 -> 查看尸体 -> 掏出手机）
                    adjacent = held_beat.get(elem.character) == current_beat - 1
                    if previous and adjacent and not _same_object(previous, obj):
                        change_key = f"{elem.character}_{previous}_{obj}"
                        if change_key not in seen_prop_changes:
                            seen_prop_changes.add(change_key)
                            issue = self._create_issue(
                                issue_type=ContinuityIssueType.PROP_CHANGE,
                                description=(
                                    f"角色'{elem.character}'持有道具变化:"
                                    f" {previous} -> {obj}"
                                ),
                                severity=ContinuitySeverity.WARNING,
                                scene_id=held_scene.get(elem.character, scene.id),
                                suggestion="确保道具前后一致",
                                source_stage=PipelineNode.PARSE_SCRIPT.value,
                                # 解析阶段没有确定性道具修复能力，避免自动修复空转
                                auto_fixable=False,
                            )
                            if issue:
                                result.add_issue(issue)
                    held_prop[elem.character] = obj
                    held_scene[elem.character] = scene.id
                    held_beat[elem.character] = current_beat

    def check_with_contract(
        self, context: dict[str, Any], contract: GlobalConsistencyContract
    ) -> ContinuityCheckResult:
        """带契约的连续性检查（主链入口）

        先执行原有六项基础检查，再叠加契约校验与结构化锚点，
        避免出现“契约方法已定义但主链不生效”的情况。
        """
        result = self.check_all_continuity(context)

        if contract:
            self._apply_contract_checks(context, contract, result)

        return result

    def _apply_contract_checks(
        self,
        context: dict[str, Any],
        contract: GlobalConsistencyContract,
        result: ContinuityCheckResult,
    ) -> None:
        """契约校验：角色缺席、场景角色与结构化锚点"""
        # 1. 角色长期缺席：结构性问题，解析/分镜无法确定性修复
        for issue_data in contract.get_character_appearance_consistency():
            issue = self._create_issue(
                issue_type=ContinuityIssueType.CHARACTER_DISAPPEAR,
                description=issue_data.get("suggestion", ""),
                severity=ContinuitySeverity(issue_data.get("severity", "moderate")),
                suggestion=issue_data.get("suggestion"),
                source_stage=PipelineNode.CONTINUITY_CHECK,
                auto_fixable=False,
            )
            if issue:
                result.add_issue(issue)

        # 2. 场景角色一致性
        for issue in self._check_scene_consistency_with_contract(context, contract):
            if issue:
                result.add_issue(issue)

        # 3. 结构化锚点（ContinuityAnchor）：角色外观 / 场景 / 风格
        anchors = self.build_anchors_from_contract(contract)
        self._check_character_appearance_anchors(context, anchors, result)
        self._check_scene_anchors(context, anchors, result)
        self._check_style_anchor(context, anchors, result)

        # 4. 滑动窗口边界连续性
        self._check_window_transitions(context, result)

    def build_anchors_from_contract(
        self, contract: GlobalConsistencyContract
    ) -> list[ContinuityAnchor]:
        """把全局契约转换为结构化连续性锚点，并登记到时间线"""
        anchors: list[ContinuityAnchor] = []

        for name, char in (getattr(contract, "characters", {}) or {}).items():
            anchors.append(
                ContinuityAnchor(
                    anchor_id=f"character_{name}",
                    anchor_type="character",
                    name=name,
                    value=dict(getattr(char, "appearance_anchors", {}) or {}),
                    priority=2,
                )
            )

        for num, scene in (getattr(contract, "scenes", {}) or {}).items():
            anchors.append(
                ContinuityAnchor(
                    anchor_id=f"scene_{num}",
                    anchor_type="scene",
                    name=str(num),
                    value={
                        "location": getattr(scene, "location", ""),
                        "time_of_day": getattr(scene, "time_of_day", ""),
                        "weather": getattr(scene, "weather", ""),
                        "characters": list(
                            getattr(scene, "characters_in_scene", []) or []
                        ),
                    },
                    priority=1,
                )
            )

        style_anchor = getattr(contract, "style_anchor", {}) or {}
        if style_anchor:
            anchors.append(
                ContinuityAnchor(
                    anchor_id="style",
                    anchor_type="style",
                    name="global_style",
                    value=dict(style_anchor),
                    priority=3,
                )
            )

        self.timeline.continuity_anchors = {
            anchor.anchor_id: anchor.model_dump() for anchor in anchors
        }
        return anchors

    def _check_style_anchor(
        self,
        context: dict[str, Any],
        anchors: list[ContinuityAnchor],
        result: ContinuityCheckResult,
    ) -> None:
        """校验片段是否落实风格锚点（有锚点但片段缺风格即提示）"""
        style_anchor = next(
            (anchor for anchor in anchors if anchor.anchor_type == "style"), None
        )
        if not style_anchor or not style_anchor.value:
            return

        instructions = context.get("instructions")
        if not instructions:
            return

        missing = [
            prompt.fragment_id
            for prompt in instructions.fragments
            if not (prompt.style or "").strip()
        ]
        if not missing:
            return

        issue = self._create_issue(
            issue_type=ContinuityIssueType.STYLE_INCONSISTENT,
            description=(
                f"{len(missing)}个片段未落实全局风格锚点: {', '.join(missing[:5])}"
            ),
            severity=ContinuitySeverity.WARNING,
            fragment_id=missing[0],
            suggestion="按契约风格锚点补齐片段风格描述",
            source_stage=PipelineNode.CONVERT_PROMPT.value,
            auto_fixable=True,
        )
        if issue:
            result.add_issue(issue)

    def _check_character_appearance_anchors(
        self,
        context: dict[str, Any],
        anchors: list[ContinuityAnchor],
        result: ContinuityCheckResult,
    ) -> None:
        """用角色外观锚点校验片段服装；首个片段也有基线，不再只比较上一片段"""
        instructions = context.get("instructions")
        if not instructions:
            return

        anchors_by_name = {
            anchor.name: (anchor.value or {})
            for anchor in anchors
            if anchor.anchor_type == "character"
        }

        for index, prompt in enumerate(instructions.fragments):
            character = getattr(prompt, "main_character", None)
            if not character:
                continue
            anchor_value = anchors_by_name.get(character) or {}
            expected = _main_garment_signature(
                str(anchor_value.get("clothing", "") or "")
            )
            if not expected:
                continue

            actual = _main_garment_signature(getattr(prompt, "prompt", "") or "")
            if not actual or actual & expected:
                continue

            issue = self._create_issue(
                issue_type=ContinuityIssueType.CHARACTER_APPEARANCE_CHANGE,
                description=(
                    f"角色'{character}'服装与契约锚点不一致: "
                    f"期望 {'、'.join(sorted(expected))}，"
                    f"实际 {'、'.join(sorted(actual))}"
                ),
                severity=ContinuitySeverity.WARNING,
                fragment_id=prompt.fragment_id,
                position=index,
                suggestion="按契约外观锚点修正片段服装描述",
                source_stage=PipelineNode.CONVERT_PROMPT.value,
                auto_fixable=True,
            )
            if issue:
                result.add_issue(issue)

    def _check_scene_anchors(
        self,
        context: dict[str, Any],
        anchors: list[ContinuityAnchor],
        result: ContinuityCheckResult,
    ) -> None:
        """用场景锚点校验分镜场景是否越界，以及相邻场景地点/时间是否冲突"""
        scene_anchors = sorted(
            (anchor for anchor in anchors if anchor.anchor_type == "scene"),
            key=lambda anchor: int(anchor.name) if str(anchor.name).isdigit() else 0,
        )
        if not scene_anchors:
            return

        known_scenes = {
            f"scene_{int(anchor.name):03d}"
            for anchor in scene_anchors
            if str(anchor.name).isdigit()
        }
        reported_scenes: set[str] = set()
        shots = getattr(context.get("shot_sequence"), "shots", []) or []
        for shot in shots:
            scene_id = getattr(shot, "scene_id", None)
            if not scene_id or scene_id in known_scenes or scene_id in reported_scenes:
                continue
            reported_scenes.add(scene_id)
            issue = self._create_issue(
                issue_type=ContinuityIssueType.SCENE_INCONSISTENT,
                description=f"镜头{shot.id}的场景'{scene_id}'不在契约场景锚点中",
                severity=ContinuitySeverity.WARNING,
                shot_id=shot.id,
                scene_id=scene_id,
                suggestion="检查分镜场景编号，或补登记对应契约场景",
                source_stage=PipelineNode.SEGMENT_SHOT.value,
                auto_fixable=True,
            )
            if issue:
                result.add_issue(issue)

        for previous, current in pairwise(scene_anchors):
            prev_value = previous.value or {}
            curr_value = current.value or {}
            shared_characters = set(prev_value.get("characters") or []) & set(
                curr_value.get("characters") or []
            )
            if (
                prev_value.get("location")
                and prev_value.get("location") == curr_value.get("location")
                and prev_value.get("time_of_day") != curr_value.get("time_of_day")
                and shared_characters
            ):
                issue = self._create_issue(
                    issue_type=ContinuityIssueType.SCENE_INCONSISTENT,
                    description=(
                        f"场景{previous.name}->{current.name} 地点相同但时间不一致: "
                        f"{prev_value.get('time_of_day')} -> {curr_value.get('time_of_day')}"
                    ),
                    severity=ContinuitySeverity.WARNING,
                    scene_id=(
                        f"scene_{int(current.name):03d}"
                        if str(current.name).isdigit()
                        else current.name
                    ),
                    suggestion="补充时间过渡说明或统一场景时间",
                    source_stage=PipelineNode.CONTINUITY_CHECK,
                    auto_fixable=False,
                )
                if issue:
                    result.add_issue(issue)

    def _check_window_transitions(
        self, context: dict[str, Any], result: ContinuityCheckResult
    ) -> None:
        """用重叠滑动窗口检查相邻场景范围间的角色连续性。"""
        parsed_script = context.get("parsed_script")
        if not parsed_script:
            return

        scenes = getattr(parsed_script, "scenes", []) or []
        if len(scenes) <= CONTINUITY_WINDOW_SCENES:
            return

        windows = list(iter_continuity_windows(scenes))
        summaries = [summarize_window(window) for window in windows]
        window_membership: dict[str, int] = {}
        for summary in summaries:
            for name in summary["characters"]:
                window_membership[name] = window_membership.get(name, 0) + 1
        main_characters = {
            name for name, count in window_membership.items() if count >= 2
        }

        for previous, current in pairwise(summaries):
            missing = (
                set(previous["characters"]) - set(current["characters"])
            ) & main_characters
            for character in sorted(missing):
                issue = self._create_issue(
                    issue_type=ContinuityIssueType.CHARACTER_MISSING,
                    description=f"角色'{character}'在连续性窗口边界后消失",
                    severity=ContinuitySeverity.WARNING,
                    scene_id=current["first_scene_id"],
                    suggestion="在窗口边界补充角色出场/退场过渡",
                    source_stage=PipelineNode.CONTINUITY_CHECK,
                    auto_fixable=False,
                )
                if issue:
                    result.add_issue(issue)

    def check_style_drift_with_guardian(
        self,
        context: dict[str, Any],
        guardian: Any,
        result: ContinuityCheckResult,
    ) -> None:
        """使用 PromptStyleGuardian 检测提示词风格漂移并转为连续性问题"""
        instructions = context.get("instructions")
        if guardian is None or not instructions or not instructions.fragments:
            return

        prompts = [prompt.prompt or "" for prompt in instructions.fragments]
        try:
            drift_issues = guardian.detect_style_drift(prompts)
        except Exception as e:
            info(f"风格漂移检测失败，跳过: {e}")
            return

        for item in drift_issues:
            index = item.get("fragment_index", 0)
            if not 0 <= index < len(instructions.fragments):
                continue
            prompt = instructions.fragments[index]
            is_drift = item.get("issue") == "style_drift"
            issue = self._create_issue(
                issue_type=ContinuityIssueType.STYLE_INCONSISTENT,
                description=(
                    f"片段'{prompt.fragment_id}'风格与全局风格画像差异过大"
                    f"(相似度={item.get('similarity', 0):.2f})"
                ),
                severity=(
                    ContinuitySeverity.MODERATE
                    if is_drift
                    else ContinuitySeverity.WARNING
                ),
                fragment_id=prompt.fragment_id,
                position=index,
                suggestion=item.get("suggestion", "统一片段风格描述"),
                source_stage=PipelineNode.CONVERT_PROMPT.value,
                auto_fixable=True,
            )
            if issue:
                result.add_issue(issue)

    def _check_scene_consistency_with_contract(
        self, context: dict[str, Any], contract: GlobalConsistencyContract
    ) -> list[ContinuityIssue]:
        """检查场景与契约的一致性"""
        issues: list[ContinuityIssue] = []
        shot_sequence = context.get("shot_sequence")

        if not shot_sequence:
            return issues

        # 追踪场景中出现的角色
        scene_characters: dict[str, set[str]] = {}
        seen_scene_keys: set[str] = set()

        for shot in shot_sequence.shots:
            if shot.scene_id not in scene_characters:
                scene_characters[shot.scene_id] = set()
            if shot.main_character:
                scene_characters[shot.scene_id].add(shot.main_character)

        # 验证每个场景是否有契约中定义的角色
        for scene_num, scene_contract in contract.scenes.items():
            scene_key = f"scene_{scene_num:03d}"
            if scene_key in scene_characters:
                missing_chars = {
                    name
                    for name in (
                        set(scene_contract.characters_in_scene)
                        - scene_characters[scene_key]
                    )
                    if not is_non_entity_character(name)
                }
                if missing_chars:
                    missing_key = (
                        f"{scene_key}_missing_{','.join(sorted(missing_chars))}"
                    )
                    if missing_key not in seen_scene_keys:
                        seen_scene_keys.add(missing_key)
                        issue = self._create_issue(
                            issue_type=ContinuityIssueType.CHARACTER_MISSING,
                            description=f"场景{scene_num}缺失角色: {', '.join(missing_chars)}",
                            severity=ContinuitySeverity.MAJOR,
                            scene_id=scene_key,
                            suggestion="为缺失的角色添加镜头",
                            source_stage=PipelineNode.CONTINUITY_CHECK,
                            auto_fixable=True,
                        )
                        if issue:
                            issues.append(issue)

        return issues

    def take_snapshot(self, context: dict[str, Any]) -> StateSnapshot:
        """创建状态快照（记录角色外观与当前片段进度）"""
        self.snapshot_counter += 1

        snapshot = StateSnapshot(
            timestamp=time.time(),
            snapshot_id=f"snapshot_{self.snapshot_counter:04d}",
            character_states={},
            scene_state=None,
        )

        parsed_script = context.get("parsed_script")
        if parsed_script:
            for char in parsed_script.characters:
                snapshot.character_states[char.name] = CharacterState(
                    character_name=char.name,
                    appearance={"description": char.description or ""},
                    emotion={"type": "neutral", "intensity": 0.5},
                )

        # 用最新片段序列补全快照引用，便于按时间回溯“当时执行到哪”
        instructions = context.get("instructions")
        fragments = getattr(instructions, "fragments", None) or []
        if fragments:
            last_fragment = fragments[-1]
            snapshot.references = {
                "fragment_id": getattr(last_fragment, "fragment_id", None),
                "shot_id": None,
                "element_ids": [],
            }
            snapshot.global_state = {
                **snapshot.global_state,
                "fragment_count": len(fragments),
                "fragment_ids": [f.fragment_id for f in fragments[:20]],
                "anchor_count": len(self.timeline.continuity_anchors),
            }

        self.timeline.add_snapshot(snapshot)
        return snapshot
