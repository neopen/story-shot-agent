"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: image_to_video.py
@Description: 图生视频优先路由（M3：首帧语义、引用语义、asset_ref 收紧）
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/05
"""

import re
from typing import Any

from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.prop_usage import advance_prop_state, mentions_prop
from penshot.logger import info, warning
from penshot.providers.model_adapter.first_frame_builder import (
    SCENE_ASSET_TYPE,
    build_first_frame_prompt,
    build_motion_prompt,
    build_package_references,
    resolve_scene_anchor,
)
from penshot.providers.model_adapter.model_models import (
    AdaptedPromptPackage,
    RouteMode,
)

# 可读文字渲染证据：只有明确要求呈现文字内容时才走两段式。
# 场景里的招牌/屏幕/标牌只作氛围时不构成文字渲染需求，旧的宽子串词表会把
# “texture / exit sign / TV screen”误判为 critical_text（0.4.5 稳定版误报修复）。
READABLE_TEXT_MARKERS_ZH = (
    "文字",
    "字迹",
    "字样",
    "写着",
    "地址",
    "手写",
    "字幕",
    # 招牌/标牌本身只是物体，只有明确要求呈现其上文字（写着/字样/店名）才算
    "店名",
    "海报",
    "书名",
    "报纸",
    "书信",
    "标题",
)

READABLE_TEXT_MARKERS_EN = (
    "text",
    "readable",
    "address",
    "handwriting",
    "subtitle",
    "newspaper",
    "poster",
    "menu",
    "title",
)

# 英文按词边界匹配，避免 texture / context 等词命中 "text"
_READABLE_TEXT_EN_RE = re.compile(
    r"\b(?:" + "|".join(READABLE_TEXT_MARKERS_EN) + r")\b", re.IGNORECASE
)


def contains_readable_text(text: str) -> bool:
    """文本是否明确要求渲染可读文字（路由与 Gate 共用的判定口径）"""
    value = str(text or "")
    if any(marker in value for marker in READABLE_TEXT_MARKERS_ZH):
        return True
    return bool(_READABLE_TEXT_EN_RE.search(value))


def has_critical_text(prompt: str) -> bool:
    """判断片段是否明确要求精确渲染可读文字"""
    return contains_readable_text(prompt)


def _character_has_anchors(prompt: AIVideoPrompt, contract: Any) -> bool:
    """角色是否在契约中登记了外观锚点（需要高强度一致性）"""
    if contract is None or not prompt.main_character:
        return False
    character = getattr(contract, "characters", {}).get(prompt.main_character)
    if character is None:
        return False
    return bool(getattr(character, "appearance_anchors", None))


def _find_character_asset(contract: Any, character_name: str) -> Any | None:
    """在契约资产中查找该角色的三视图；不要求已生成（pending 由下游执行）"""
    if contract is None or not character_name:
        return None
    for asset in getattr(contract, "assets", {}).values():
        if (
            getattr(asset, "asset_type", "") == "character_sheet"
            and getattr(asset, "owner_name", "") == character_name
        ):
            return asset
    return None


def _time_matches(expected: Any, actual: Any) -> bool:
    left = str(expected or "").strip().lower()
    right = str(actual or "").strip().lower()
    if not left or not right:
        return True
    return left == right


def _find_scene_asset(contract: Any, scene: Any) -> Any | None:
    """按场景地点+时段查找场景资产，优先精确时段，其次无时段旧资产。"""
    if contract is None or scene is None:
        return None
    location = str(getattr(scene, "location", "") or "").strip()
    if not location:
        return None
    scene_time = str(getattr(scene, "time_of_day", "") or "").strip()
    location_matches: list[Any] = []
    for asset in getattr(contract, "assets", {}).values():
        if getattr(asset, "asset_type", "") != SCENE_ASSET_TYPE:
            continue
        if str(getattr(asset, "owner_name", "") or "").strip() != location:
            continue
        asset_time = str(getattr(asset, "time_of_day", "") or "").strip()
        if scene_time and asset_time and asset_time.lower() == scene_time.lower():
            return asset
        location_matches.append(asset)
    for asset in location_matches:
        if not str(getattr(asset, "time_of_day", "") or "").strip():
            return asset
    if location_matches and not scene_time:
        return location_matches[0]
    return None


def _manifest_ref(manifest: Any, asset_id: str) -> str | None:
    """从下游回填清单解析资产引用

    返回 ``None`` 表示清单未声明该资产（可回退契约）；返回空字符串表示
    清单已声明但资产未生成，此时不应再使用契约中的旧引用。
    """
    if manifest is None or not asset_id:
        return None

    resolver = getattr(manifest, "get_binding", None)
    if callable(resolver):
        binding = resolver(asset_id)
        return getattr(binding, "asset_ref", "") if binding is not None else None

    if isinstance(manifest, dict):
        bindings = manifest.get("bindings") or []
        id_map = manifest.get("asset_id_map") or {}
        alias = id_map.get(asset_id, asset_id)
        for raw in bindings:
            if isinstance(raw, dict) and raw.get("asset_id") == alias:
                return str(raw.get("asset_ref") or "")
        for raw in bindings:
            if isinstance(raw, dict) and raw.get("asset_id") == asset_id:
                return str(raw.get("asset_ref") or "")
    return None


def _scene_number(scene_id: str) -> int | None:
    """从 ``scene_001`` 形式提取场景序号"""
    if not scene_id:
        return None
    try:
        return int(str(scene_id).split("_")[-1])
    except (ValueError, IndexError):
        return None


def _fragment_scene_id(fragment: Any, shot_index: dict[str, Any]) -> str:
    """解析片段所属场景ID（片段 -> 镜头 -> scene_id）"""
    if fragment is None:
        return ""
    shot = shot_index.get(str(getattr(fragment, "shot_id", "") or ""))
    if shot is None:
        return ""
    return str(getattr(shot, "scene_id", "") or "")


def _resolve_scene(
    contract: Any,
    fragment: Any,
    shot_index: dict[str, Any],
) -> Any | None:
    """按「片段 -> 镜头 -> 契约场景」解析片段的场景锚点

    缺失时返回 ``None``，由首帧构建器按提示词/角色再回退，不猜测错误场景。
    """
    scenes = getattr(contract, "scenes", None) or {}
    if not isinstance(scenes, dict):
        return None
    scene_num = _scene_number(_fragment_scene_id(fragment, shot_index))
    if scene_num is None:
        return None
    for key, scene in scenes.items():
        if str(key) == str(scene_num):
            return scene
    return None


def _scene_for_asset(contract: Any, asset_id: str) -> Any | None:
    """按场景资产反查契约场景（优先同地点+时段），供自动替换后重建首帧提示词"""
    assets = getattr(contract, "assets", None) or {}
    asset = assets.get(asset_id) if isinstance(assets, dict) else None
    location = str(getattr(asset, "owner_name", "") or "")
    asset_time = str(getattr(asset, "time_of_day", "") or "").strip()
    scenes = getattr(contract, "scenes", None) or {}
    values = scenes.values() if isinstance(scenes, dict) else scenes
    fallback = None
    for scene in values:
        if str(getattr(scene, "location", "") or "") != location:
            continue
        scene_time = str(getattr(scene, "time_of_day", "") or "").strip()
        if asset_time and scene_time and asset_time.lower() == scene_time.lower():
            return scene
        if fallback is None:
            fallback = scene
    return fallback


def _plan_scene_downgrade_warning(fragment_id: str, scene: Any) -> str:
    """计划场景无法提供首帧资产时的降级说明（FR-099）"""
    reason = "计划场景缺失" if scene is None else "计划场景无对应资产"
    return f"{fragment_id} {reason}，场景权威降级"


def _props_by_scene(parsed_script: Any) -> dict[str, set[str]]:
    """道具引用约束：场景ID -> 该场景允许引用的道具名集合

    与 ``usage.fragments`` 使用同一 ``appears_in`` 口径，保证引用集合不会
    落在资产使用范围之外（FR-013）。
    """
    metadata = getattr(parsed_script, "global_metadata", None)
    mapping: dict[str, set[str]] = {}
    for prop in getattr(metadata, "key_props", None) or []:
        name = str(getattr(prop, "name", "") or "").strip()
        if not name:
            continue
        for scene_id in getattr(prop, "appears_in", None) or []:
            mapping.setdefault(str(scene_id), set()).add(name)
    return mapping


def _prop_names(parsed_script: Any) -> list[str]:
    """从剧本元数据读取全局道具名（保持声明顺序）"""
    metadata = getattr(parsed_script, "global_metadata", None)
    names: list[str] = []
    for prop in getattr(metadata, "key_props", None) or []:
        name = str(getattr(prop, "name", "") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _prop_state_maps(
    prompts: dict[str, AIVideoPrompt],
    fragments: list[Any] | None,
    parsed_script: Any,
) -> dict[str, dict[str, str]]:
    """按片段顺序推导每个道具的状态，返回 道具名 -> {片段ID: 状态}

    与 ``backfill_usage`` 共用 ``advance_prop_state`` 的单向状态机：
    frag_007 揉成团后，后续片段即使文本仍写“皱巴巴”也保持 balled。
    """
    names = _prop_names(parsed_script)
    if not names:
        return {}

    ordered: list[tuple[str, str]] = []
    for fragment in fragments or []:
        fragment_id = str(getattr(fragment, "id", "") or "")
        prompt = prompts.get(fragment_id)
        if not fragment_id or prompt is None:
            continue
        description = str(getattr(fragment, "description", "") or "")
        ordered.append((fragment_id, f"{description} {prompt.prompt}".strip()))

    result: dict[str, dict[str, str]] = {}
    for name in names:
        current = ""
        states: dict[str, str] = {}
        for fragment_id, text in ordered:
            if not mentions_prop(text, name):
                continue
            current = advance_prop_state(current, text, name)
            if current:
                states[fragment_id] = current
        result[name] = states
    return result


def should_use_image_to_video(prompt: AIVideoPrompt, contract: Any = None) -> bool:
    """是否应优先使用「文生图 -> 图生视频」两段式生成"""
    if has_critical_text(prompt.prompt):
        return True
    return _character_has_anchors(prompt, contract)


def apply_image_to_video_routing(
    packages: list[AdaptedPromptPackage],
    instructions: AIVideoInstructions,
    contract: Any = None,
    manifest: Any = None,
    fragments: list[Any] | None = None,
    shots: list[Any] | None = None,
    parsed_script: Any = None,
) -> int:
    """为满足条件的片段标注两段式路由，返回触发片段数（FR-010/011/016）

    规则（M3）：
    - ``critical_text``：片段含精确文字/屏幕内容；
    - ``high_consistency``：片段主角色在契约中登记了外观锚点。

    命中后写入片段专属首帧提示词（场景 + 外观 + 景别 + 动作 + 风格）与
    声明式引用：角色三视图只作 ``identity_reference``，场景锚点作唯一首帧。
    ``asset_ref`` 只承载**下游回填清单中的场景首帧绑定**，角色三视图的真实
    引用不会写入 ``asset_ref``。

    Args:
        packages: 目标模型适配后的提示词包（原地修改）
        instructions: 片段提示词指令集
        contract: 全局一致性契约；提供场景、外观与资产锚点
        manifest: 下游回填清单；场景首帧 ``asset_ref`` 的唯一来源
        fragments: 可选片段序列；用于解析片段所属镜头与场景
        shots: 可选镜头序列；配合 ``fragments`` 定位场景锚点
        parsed_script: 可选剧本解析结果；按 ``appears_in`` 约束道具引用

    Returns:
        触发两段式生成的片段数
    """
    prompts: dict[str, AIVideoPrompt] = {
        fragment.fragment_id: fragment for fragment in instructions.fragments
    }
    fragment_index = {
        str(
            getattr(fragment, "id", "") or getattr(fragment, "fragment_id", "")
        ): fragment
        for fragment in fragments or []
    }
    shot_index = {
        str(getattr(shot, "id", "")): shot
        for shot in shots or []
        if getattr(shot, "id", "")
    }
    prop_scene_map = _props_by_scene(parsed_script)
    prop_state_maps = _prop_state_maps(prompts, fragments, parsed_script)
    scene_prompt_conflicts = (
        instructions.metadata.get("scene_prompt_conflicts") or {}
        if isinstance(instructions.metadata, dict)
        else {}
    )

    triggered = 0
    for package in packages:
        prompt = prompts.get(package.fragment_id)
        if prompt is None:
            continue

        fragment = fragment_index.get(package.fragment_id)
        scene = _resolve_scene(contract, fragment, shot_index)
        plan_scene_asset = _find_scene_asset(contract, scene)
        plan_scene_asset_id = str(
            getattr(plan_scene_asset, "asset_id", "") or ""
        ).strip()

        critical = has_critical_text(prompt.prompt)
        anchors = _character_has_anchors(prompt, contract)
        # 场景资产已覆盖该片段时同样具备可用的首帧视觉锚点，不应退化为纯文生视频
        has_scene_frame = _find_scene_asset(contract, scene) is not None
        if not critical and not anchors and not has_scene_frame:
            continue

        # 高一致性片段既缺角色三视图又无场景首帧时无法兑现身份约束，回退文生视频
        if anchors and not critical and not has_scene_frame:
            if _find_character_asset(contract, prompt.main_character or "") is None:
                continue

        allowed_props = None
        if prop_scene_map:
            scene_id = _fragment_scene_id(fragment, shot_index)
            if scene_id:
                allowed_props = sorted(prop_scene_map.get(scene_id, set()))

        package.mode = RouteMode.IMAGE_TO_VIDEO
        # 场景权威来源：计划场景有对应资产时以计划为准，否则降级为提示词推断
        package.model_params["scene_anchor_source"] = (
            "plan" if plan_scene_asset_id else "plan_missing"
        )
        prop_states = {
            name: states[package.fragment_id]
            for name, states in prop_state_maps.items()
            if package.fragment_id in states
        }
        package.references = build_package_references(
            prompt,
            contract,
            scene=scene,
            fragment=fragment,
            prop_names=allowed_props,
            prop_states=prop_states,
        )
        package.image_prompt = build_first_frame_prompt(
            prompt, contract, scene=scene, fragment=fragment
        )
        package.motion_prompt = build_motion_prompt(prompt, fragment)
        motion_text = package.motion_prompt or prompt.prompt

        scene_reference = next(
            (
                reference
                for reference in package.references
                if reference.role == "first_frame" and reference.as_first_frame
            ),
            None,
        )
        # 0.4.7 T-101：计划场景有资产时以其为准，仅计划缺失/无资产才允许替换
        if scene_reference is not None:
            resolution = resolve_scene_anchor(
                prompt,
                contract,
                scene=scene,
                fragment=fragment,
                first_frame_asset_id=scene_reference.asset_id,
                plan_scene_asset_id=plan_scene_asset_id,
            )
            if resolution is not None:
                package.warnings.append(resolution.message)
                if resolution.reason == "auto_replace" and resolution.target_asset_id:
                    scene_reference.asset_id = resolution.target_asset_id
                    # 首帧提示词必须与替换后的场景资产同源，避免“资产是教室、提示词写走廊”
                    package.image_prompt = build_first_frame_prompt(
                        prompt,
                        contract,
                        scene=_scene_for_asset(contract, resolution.target_asset_id),
                        fragment=fragment,
                    )
                    info(f"场景锚定已自动替换: {resolution.message}")
                else:
                    package.status = "needs_manual_fix"
                    warning(f"场景锚定已阻断: {resolution.message}")
            elif not plan_scene_asset_id:
                package.warnings.append(
                    _plan_scene_downgrade_warning(package.fragment_id, scene)
                )
        elif not plan_scene_asset_id:
            package.warnings.append(
                _plan_scene_downgrade_warning(package.fragment_id, scene)
            )

        # 0.4.7 T-102：地点冲突未消除的片段不得以 ready 状态进入下游
        conflict_entries = scene_prompt_conflicts.get(package.fragment_id) or []
        if conflict_entries:
            package.status = "needs_manual_fix"
            terms = ", ".join(
                sorted(
                    {
                        str(entry.get("term", ""))
                        for entry in conflict_entries
                        if isinstance(entry, dict) and entry.get("term")
                    }
                )
            )
            # 阻断信息补充计划地点与期望首帧资产，便于人工按计划场景修正
            plan_locations = sorted(
                {
                    str(entry.get("plan_location", "") or "")
                    for entry in conflict_entries
                    if isinstance(entry, dict) and entry.get("plan_location")
                }
            )
            if not plan_locations:
                scene_location = str(getattr(scene, "location", "") or "").strip()
                plan_locations = [scene_location] if scene_location else []
            details: list[str] = []
            if plan_locations:
                details.append(f"计划地点={'/'.join(plan_locations)}")
            if plan_scene_asset_id:
                details.append(f"期望首帧资产={plan_scene_asset_id}")
            message = (
                f"地点冲突未解决，片段已阻断: {package.fragment_id}"
                f"（{terms or '地点冲突'}"
                f"{'；' + '；'.join(details) if details else ''}）"
            )
            package.warnings.append(message)
            warning(message)

        scene_asset_ref = (
            _manifest_ref(manifest, scene_reference.asset_id)
            if scene_reference is not None
            else None
        )
        if scene_asset_ref:
            package.asset_ref = scene_asset_ref
            package.first_frame_instruction = (
                f"Use reference image {scene_asset_ref} as the first frame; "
                f"animate: {motion_text}"
            )
        else:
            # 场景首帧尚未回填时保留声明式首帧提示词，由下游生成后再作首帧
            package.asset_ref = ""
            package.first_frame_instruction = (
                f"Generate first frame with prompt: {package.image_prompt}; "
                f"then use it as the first frame and animate: {motion_text}"
            )
        triggered += 1

    return triggered


def _first_frame_asset_id(references: Any) -> str:
    """从包的声明式引用中取首帧场景资产ID（无则返回空串）"""
    for reference in references or []:
        if not isinstance(reference, dict):
            continue
        if str(reference.get("role") or "") != "first_frame":
            continue
        asset_id = str(reference.get("asset_id") or "").strip()
        if asset_id:
            return asset_id
    return ""


def _scene_label(scene: Any, fragment: Any) -> str:
    """生成违规项中的场景标识：优先镜头 scene_id，退回契约场景序号"""
    scene_id = str(getattr(fragment, "scene_id", "") or "").strip()
    if scene_id:
        return scene_id
    scene_num = getattr(scene, "scene_num", None)
    if isinstance(scene_num, int):
        return f"scene_{scene_num:03d}"
    return ""


def collect_plan_scene_violations(
    route_plan: Any,
    fragments: list[Any] | None,
    shots: list[Any] | None,
    contract: Any,
) -> list[dict[str, Any]]:
    """收集「计划场景 vs 首帧资产」不一致的契约违规项（T-103/FR-099a）

    只检查走图生视频且有首帧引用的包；计划场景存在且契约有对应资产时，
    首帧 ``asset_id`` 必须等于该计划场景资产，否则说明路由期锚点漂移。
    违规项交 ``merge_violations`` 合并后由审查按 MAJOR 计入，避免
    “计划场景有资产、首帧用了别的场景”仍判审查通过。
    """
    if not isinstance(route_plan, dict) or contract is None:
        return []

    fragment_index = {
        str(
            getattr(fragment, "id", "") or getattr(fragment, "fragment_id", "")
        ): fragment
        for fragment in fragments or []
    }
    shot_index = {
        str(getattr(shot, "id", "")): shot
        for shot in shots or []
        if getattr(shot, "id", "")
    }

    violations: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for package in route_plan.get("adapted_packages") or []:
        if not isinstance(package, dict):
            continue
        if str(package.get("mode") or "") != RouteMode.IMAGE_TO_VIDEO.value:
            continue
        fragment_id = str(package.get("fragment_id") or "").strip()
        if not fragment_id:
            continue

        fragment = fragment_index.get(fragment_id)
        scene = _resolve_scene(contract, fragment, shot_index)
        plan_asset = _find_scene_asset(contract, scene)
        plan_asset_id = str(getattr(plan_asset, "asset_id", "") or "").strip()
        if not plan_asset_id:
            continue

        first_frame_asset_id = _first_frame_asset_id(package.get("references"))
        if not first_frame_asset_id or first_frame_asset_id == plan_asset_id:
            continue

        key = (fragment_id, first_frame_asset_id)
        if key in seen:
            continue
        seen.add(key)

        scene_ref = _scene_label(scene, fragment)
        location = str(getattr(scene, "location", "") or "").strip()
        plan_desc = f"{scene_ref}（{location}）" if location else scene_ref
        violations.append(
            {
                "type": "scene_anchor_mismatch",
                "stage": "route_model",
                "issue_code": "scene_anchor_mismatch",
                "fragment_id": fragment_id,
                "shot_id": str(getattr(fragment, "shot_id", "") or ""),
                "scene": scene_ref,
                "plan_location": location,
                "expected_asset_id": plan_asset_id,
                "actual_asset_id": first_frame_asset_id,
                "message": (
                    f"{fragment_id} 首帧场景与镜头计划不一致："
                    f"计划场景 {plan_desc} 期望资产 {plan_asset_id}，"
                    f"实际首帧 {first_frame_asset_id}"
                ),
            }
        )

    return violations
