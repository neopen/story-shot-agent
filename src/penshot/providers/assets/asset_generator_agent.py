"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: asset_generator_agent.py
@Description: 资产锚点生成智能体（工作流包装：产出声明式资产计划，可选消费/产出回填清单）
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/05
"""

import copy
import os
from collections.abc import Mapping, Sequence
from typing import Any

from penshot.core.domain.consistency_contract import (
    GlobalConsistencyContract,
)
from penshot.core.domain.prop_usage import (
    advance_prop_state,
    should_reference_prop,
)
from penshot.core.domain.style_anchors import build_style_text
from penshot.logger import debug, info, warning
from penshot.providers.assets.asset_models import (
    AssetGenerationReport,
    AssetManifest,
    AssetPlanDocument,
    AssetPromptEdit,
    AssetSpec,
    AssetStatus,
    AssetType,
    PropStateVariant,
)
from penshot.providers.assets.asset_ref_validation import (
    split_ref_warnings,
    validate_asset_ref,
)
from penshot.providers.assets.character_sheet_generator import (
    backfill_character_outfits,
    build_character_sheet_specs,
    extract_character_clothing_annotations,
)
from penshot.providers.assets.execution_adapter import (
    AssetExecutionAdapter,
    ImageClientExecutionAdapter,
)
from penshot.providers.assets.prop_scene_asset_generator import (
    build_prop_specs,
    build_scene_specs,
)
from penshot.providers.image import (
    BaseImageGenerationClient,
    get_default_image_client,
)


def _field(source: Any, name: str, default: Any = None) -> Any:
    """读取 dataclass / Pydantic / 字典字段"""
    if source is None:
        return default
    value = getattr(source, name, None)
    if value is None and isinstance(source, Mapping):
        value = source.get(name)
    return default if value is None else value


def _fragment_rows(
    fragments: Sequence[Any],
    shots: Any,
    prompts: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """把片段序列归一为「片段 -> 镜头 -> 场景」扁平行

    ``text`` 汇总片段描述与提示词正文，供道具“文本提及”判定使用。
    """
    if isinstance(shots, Mapping):
        shot_index = {str(key): value for key, value in shots.items()}
    else:
        shot_index = {
            str(_field(shot, "id", "")): shot
            for shot in shots or []
            if _field(shot, "id", "")
        }

    prompts = prompts or {}
    rows: list[dict[str, str]] = []
    for fragment in fragments or []:
        fragment_id = str(
            _field(fragment, "id", "") or _field(fragment, "fragment_id", "") or ""
        )
        if not fragment_id:
            continue
        shot = shot_index.get(str(_field(fragment, "shot_id", "") or ""))
        notes = _field(fragment, "continuity_notes", {}) or {}
        main_character = _field(shot, "main_character", None) or _field(
            fragment, "main_character", None
        )
        if not main_character and isinstance(notes, Mapping):
            main_character = notes.get("main_character")
        description = str(_field(fragment, "description", "") or "")
        prompt_text = str(prompts.get(fragment_id, "") or "")
        shot_type = str(
            _field(fragment, "shot_type", "") or _field(shot, "shot_type", "") or ""
        )
        rows.append(
            {
                "id": fragment_id,
                "scene_id": str(_field(shot, "scene_id", "") or ""),
                "location": str(_field(shot, "location", "") or ""),
                "time_of_day": "",
                "main_character": str(main_character or "").strip(),
                "shot_type": shot_type,
                "text": f"{description} {prompt_text}".strip(),
            }
        )
    return rows


def _prompt_texts(instructions: Any) -> dict[str, str]:
    """收集片段ID -> 提示词正文，用于道具文本提及判定"""
    result: dict[str, str] = {}
    for item in getattr(instructions, "fragments", None) or []:
        fragment_id = str(
            _field(item, "fragment_id", "") or _field(item, "id", "") or ""
        )
        text = str(_field(item, "prompt", "") or "").strip()
        if fragment_id and text:
            result[fragment_id] = text
    return result


def _scene_locations(contract: Any, parsed_script: Any) -> dict[str, str]:
    """构建场景ID -> 地点映射；契约优先，解析结果补齐"""
    locations: dict[str, str] = {}
    for scene in getattr(parsed_script, "scenes", None) or []:
        scene_id = str(_field(scene, "id", "") or "")
        location = str(_field(scene, "location", "") or "").strip()
        if scene_id and location:
            locations[scene_id] = location

    scenes = getattr(contract, "scenes", None) or {}
    if isinstance(scenes, Mapping):
        for scene_num, scene in scenes.items():
            location = str(getattr(scene, "location", "") or "").strip()
            if not location:
                continue
            if str(scene_num).isdigit():
                locations[f"scene_{int(scene_num):03d}"] = location
            else:
                locations[str(scene_num)] = location
    return locations


def _scene_times(contract: Any, parsed_script: Any) -> dict[str, str]:
    """构建场景ID -> 时段映射；解析结果优先，契约补齐"""
    times: dict[str, str] = {}
    for scene in getattr(parsed_script, "scenes", None) or []:
        scene_id = str(_field(scene, "id", "") or "")
        time_of_day = str(_field(scene, "time_of_day", "") or "").strip()
        if scene_id and time_of_day:
            times[scene_id] = time_of_day
    scenes = getattr(contract, "scenes", None) or {}
    if isinstance(scenes, Mapping):
        for scene_num, scene in scenes.items():
            time_of_day = str(getattr(scene, "time_of_day", "") or "").strip()
            if not time_of_day:
                continue
            key = (
                f"scene_{int(scene_num):03d}"
                if str(scene_num).isdigit()
                else str(scene_num)
            )
            times.setdefault(key, time_of_day)
    return times


def _time_matches(expected: Any, actual: Any) -> bool:
    """时段匹配：任一侧缺失时不做约束，两侧都有值时要求一致"""
    left = str(expected or "").strip().lower()
    right = str(actual or "").strip().lower()
    if not left or not right:
        return True
    return left == right


def _prop_scene_map(parsed_script: Any) -> dict[str, set[str]]:
    """道具名 -> 出现场景ID集合（来自 global_metadata.key_props.appears_in）"""
    metadata = getattr(parsed_script, "global_metadata", None)
    result: dict[str, set[str]] = {}
    for prop in getattr(metadata, "key_props", None) or []:
        name = str(_field(prop, "name", "") or "").strip()
        scenes = {
            str(scene_id)
            for scene_id in (_field(prop, "appears_in", None) or [])
            if scene_id
        }
        if name and scenes:
            result[name] = scenes
    return result


def _references_by_asset(route_plan: Any) -> dict[str, list[str]]:
    """汇总路由计划中每个片段引用的资产（用于 FR-013 覆盖校验）"""
    packages = _field(route_plan, "adapted_packages", None)
    if packages is None and isinstance(route_plan, Mapping):
        packages = route_plan.get("adapted_packages")
    result: dict[str, list[str]] = {}
    for package in packages or []:
        fragment_id = str(_field(package, "fragment_id", "") or "")
        for reference in _field(package, "references", None) or []:
            asset_id = str(_field(reference, "asset_id", "") or "")
            if fragment_id and asset_id:
                result.setdefault(asset_id, []).append(fragment_id)
    return result


def _character_match_key(name: str, names: Sequence[str], texts: Sequence[str]) -> str:
    """角色正文匹配键：整名逐字出现用整名，否则描述型长名退化到尾部名词

    解析层常用“方位/特征 + 人物”描述角色（如“门口黑影”），正文里通常只出现
    尾部名词，导致三视图 usage 为空、资产链断裂。尾部名词仅在整名从未逐字
    出现、且不被其他角色共享时启用，避免把“门口”这类方位词误判成角色出场。

    Args:
        name: 角色名
        names: 全部角色名（用于别名唯一性判断）
        texts: 片段文本集合（描述 + 提示词）

    Returns:
        可用于正文匹配的键；都不可用时返回空串
    """
    name = str(name or "").strip()
    if not name:
        return ""
    if any(name in text for text in texts):
        return name
    if len(name) < 4:
        return ""
    alias = name[-2:]
    if not alias or alias == name:
        return ""
    if any(
        alias in str(other or "") for other in names if str(other or "").strip() != name
    ):
        return ""
    return alias


def _prop_state_variants(
    owner_name: str, rows: list[dict[str, str]]
) -> list[PropStateVariant]:
    """按片段顺序推导道具状态分组；不足两种状态时不产出变体

    只有被使用范围覆盖的片段参与推导，且状态只允许单向推进：frag_007 揉成团
    之后，后续片段里残留的“皱巴巴”不再把状态回退成 crumpled。
    """
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    current = ""
    for row in rows:
        current = advance_prop_state(current, row["text"], owner_name)
        if not current:
            continue
        if current not in grouped:
            grouped[current] = []
            order.append(current)
        grouped[current].append(row["id"])
    if len(order) < 2:
        return []
    return [PropStateVariant(state=state, fragments=grouped[state]) for state in order]


def backfill_usage(
    plan: Any,
    fragments: Sequence[Any] | None = None,
    shots: Any = None,
    contract: GlobalConsistencyContract | None = None,
    route_plan: Any = None,
    parsed_script: Any = None,
    instructions: Any = None,
) -> AssetPlanDocument:
    """回填资产计划的使用范围（FR-012/013、AC-012..016）

    - 角色三视图：所有以该角色为主角的片段；描述型角色名（正文无整词命中）
      按尾部名词别名补关联，避免“门口黑影”这类资产 usage 为空；
    - 场景锚点：所有位于该场景地点下的片段；
    - 道具静帧：所有位于该道具 ``appears_in`` 场景下、**且片段文本提及该道具**
      的片段；仅按场景整批回填会把同场景内未出现的道具算进使用范围。围巾/饰品
      等著装类道具只在特写聚焦于它时才计入，避免服装描述扩成整场引用；
    - ``route_plan`` 中显式引用的片段并入使用范围（引用集合必须是使用范围的
      子集）；道具引用还要通过同一文本提及判定，过时的引用被丢弃。

    Args:
        plan: 资产计划文档；字典输入会先校验为 ``AssetPlanDocument``
        fragments: 片段序列（``VideoFragment`` 或含 ``fragment_id`` 的提示词）
        shots: 镜头序列或 ``{shot_id: shot}`` 映射
        contract: 全局一致性契约；提供场景地点
        route_plan: 路由计划；提供每片段的资产引用
        parsed_script: 剧本解析结果；提供场景地点与道具 ``appears_in``
        instructions: 提示词指令；提供片段提示词正文（道具文本提及判定）

    Returns:
        原地回填后的资产计划文档
    """
    document = (
        plan
        if isinstance(plan, AssetPlanDocument)
        else AssetPlanDocument.model_validate(plan)
    )

    rows = _fragment_rows(fragments or [], shots, _prompt_texts(instructions))
    scene_locations = _scene_locations(contract, parsed_script)
    scene_times = _scene_times(contract, parsed_script)
    for row in rows:
        row["location"] = scene_locations.get(row["scene_id"], "")
        row["time_of_day"] = scene_times.get(row["scene_id"], "")
    fragment_order = {row["id"]: index for index, row in enumerate(rows)}
    rows_by_id = {row["id"]: row for row in rows}
    prop_scenes = _prop_scene_map(parsed_script)
    referenced = _references_by_asset(route_plan)

    character_names: list[str] = [
        spec.owner_name
        for spec in document.assets
        if spec.asset_type == AssetType.CHARACTER_SHEET
    ]
    for character in getattr(parsed_script, "characters", None) or []:
        name = str(_field(character, "name", "") or "").strip()
        if name and name not in character_names:
            character_names.append(name)
    row_texts = [row["text"] for row in rows]

    for spec in document.assets:
        scene_ids: set[str] = set()
        if spec.asset_type == AssetType.CHARACTER_SHEET:
            key = _character_match_key(spec.owner_name, character_names, row_texts)
            used = [
                row["id"]
                for row in rows
                if row["main_character"] == spec.owner_name
                or (key and key in row["text"])
            ]
        elif spec.asset_type == AssetType.SCENE:
            spec_time = str(spec.metadata.get("time_of_day") or "").strip()
            used = [
                row["id"]
                for row in rows
                if row["location"]
                and row["location"] == spec.owner_name
                and _time_matches(spec_time, row.get("time_of_day"))
            ]
        elif spec.asset_type == AssetType.PROP:
            scene_ids = prop_scenes.get(spec.owner_name, set())
            used = [
                row["id"]
                for row in rows
                if row["scene_id"] in scene_ids
                and should_reference_prop(
                    row["text"], spec.owner_name, row["shot_type"]
                )
            ]
        else:
            used = []

        for fragment_id in referenced.get(spec.asset_id, []):
            ref_row = rows_by_id.get(fragment_id)
            if ref_row is None or fragment_id in used:
                continue
            if spec.asset_type == AssetType.PROP and (
                ref_row["scene_id"] not in scene_ids
                or not should_reference_prop(
                    ref_row["text"], spec.owner_name, ref_row["shot_type"]
                )
            ):
                # 过时引用：同场景但片段未真正需要该道具参考，不并入使用范围
                continue
            used.append(fragment_id)

        spec.usage.fragments = sorted(
            dict.fromkeys(used),
            key=lambda fragment_id: fragment_order.get(
                fragment_id, len(fragment_order)
            ),
        )
        if spec.asset_type == AssetType.PROP:
            used_set = set(spec.usage.fragments)
            spec.state_variants = _prop_state_variants(
                spec.owner_name, [row for row in rows if row["id"] in used_set]
            )

    debug(
        "资产使用范围回填完成: "
        + ", ".join(
            f"{spec.asset_id}={len(spec.usage.fragments)}" for spec in document.assets
        )
    )
    return document


def _script_outfits(parsed_script: Any) -> dict[str, dict[str, str]]:
    """提取剧本结构化服装：角色名 -> {description, material}"""
    metadata = _field(parsed_script, "global_metadata")
    outfits: dict[str, dict[str, str]] = {}
    for outfit in _field(metadata, "character_outfits", []) or []:
        character = str(_field(outfit, "character", "") or "").strip()
        if not character:
            continue
        record = {
            field_name: value
            for field_name in ("description", "color", "style", "material")
            if (value := str(_field(outfit, field_name, "") or "").strip())
        }
        if record:
            outfits[character] = record
    return outfits


def _manifest_revisions(manifest: Any) -> dict[str, int]:
    """提取清单中的 asset_id -> revision；兼容改名映射与字典输入"""
    if not manifest:
        return {}
    model = (
        manifest
        if isinstance(manifest, AssetManifest)
        else AssetManifest.model_validate(manifest)
    )
    revisions: dict[str, int] = {}
    for binding in model.bindings:
        revisions[binding.asset_id] = max(
            revisions.get(binding.asset_id, 0), binding.revision
        )
    for canonical, actual in model.asset_id_map.items():
        if actual in revisions:
            revisions[canonical] = max(revisions.get(canonical, 0), revisions[actual])
    return revisions


def backfill_outfits(
    plan: Any,
    fragments: Sequence[Any] | None = None,
    shots: Any = None,
    instructions: Any = None,
    parsed_script: Any = None,
    manifest: Any = None,
) -> list[str]:
    """路由阶段回填角色服装缺失要素：剧本服装优先，其次片段提示词（0.4.5 T-016/T-017）

    ASSETS 节点早于提示词生成，只能标记服装信息不足；路由节点拿到最终提示词后
    按主角色归属回填，避免三视图停留在“高中校服”这类无颜色/材质的短标签。
    剧本 ``global_metadata.character_outfits`` 的 ``material`` 与 ``description``
    都比片段正文可信；片段正文只采信该角色的服装标注，避免混入同片段的他人着装。
    清单 ``revision > 0`` 的资产不回填；无清单时按未编辑处理并记录降级日志（FR-096）。
    """
    if manifest is None:
        info("资产回填缺少 asset_manifest，无 revision 信息，按未编辑处理")
    rows = _fragment_rows(fragments or [], shots, _prompt_texts(instructions))
    texts: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        if row["main_character"] and row["text"]:
            texts.setdefault(row["main_character"], []).append((row["id"], row["text"]))
        for character in extract_character_clothing_annotations(row["text"]):
            bucket = texts.setdefault(character, [])
            if not any(fragment_id == row["id"] for fragment_id, _ in bucket):
                bucket.append((row["id"], row["text"]))
    return backfill_character_outfits(
        plan,
        texts,
        script_outfits=_script_outfits(parsed_script),
        asset_revisions=_manifest_revisions(manifest),
    )


def _resolve_plan_style_anchor(contract: Any) -> dict[str, Any]:
    """生成与片段同源的风格锚点，消解旧 description 与已决议维度的冲突

    片段风格由 ``build_style_text`` 在渲染时消解冲突，但契约本身不会被回写；
    资产计划若直接透传原始 ``style_anchor``，会残留已被丢弃的氛围短语。
    """
    anchor = dict(getattr(contract, "style_anchor", None) or {})
    if not anchor:
        return anchor

    # build_style_text 会把被丢弃短语写入 provenance，复制后再传入避免污染契约
    provenance = copy.deepcopy(getattr(contract, "style_anchor_provenance", None) or {})
    resolved = build_style_text(anchor, provenance)
    if resolved:
        anchor["description"] = resolved
    else:
        anchor.pop("description", None)
    return anchor


class AssetGeneratorAgent:
    """资产生成智能体

    职责：
    1. 从剧本解析结果与契约构建角色三视图/道具/场景资产规格，产出声明式
       ``AssetPlanDocument``（默认不触发任何外部调用）；
    2. 优先消费下游回填的 ``AssetManifest``，把 ``asset_ref`` 挂回契约；
    3. 仅在显式注入执行器且具备生成条件时调用真实生成器；
    4. 任何情况下都保留 ``pending`` 资产与 ``image_prompt``，不阻断主工作流。
    """

    def __init__(
        self,
        image_client: BaseImageGenerationClient | None = None,
        output_dir: str | None = None,
        execution_adapter: AssetExecutionAdapter | None = None,
        enable_execution: bool = False,
    ):
        self._image_client = image_client
        self._output_dir = output_dir
        self._client_resolved = image_client is not None
        self._execution_adapter = execution_adapter
        # 默认路径只声明资产；真实生成能力必须由调用方显式开启或注入
        self._enable_execution = enable_execution

    @property
    def image_client(self) -> BaseImageGenerationClient | None:
        """惰性获取默认可用的文生图客户端（default -> fallback）"""
        if not self._client_resolved:
            self._image_client = get_default_image_client()
            self._client_resolved = True
            if self._image_client and self._output_dir:
                self._image_client.config.output_dir = self._output_dir
        return self._image_client

    @property
    def execution_adapter(self) -> AssetExecutionAdapter | None:
        """解析执行器：显式注入优先；默认路径不解析任何文生图客户端"""
        if self._execution_adapter is not None:
            return self._execution_adapter
        if self._image_client is not None:
            return (
                ImageClientExecutionAdapter(self._image_client)
                if self._image_client.is_configured()
                else None
            )
        if not self._enable_execution:
            return None
        client = self.image_client
        if client and client.is_configured():
            return ImageClientExecutionAdapter(client)
        return None

    def is_enabled(self) -> bool:
        """是否具备真实生成能力"""
        return self.execution_adapter is not None

    def build_specs(
        self, parsed_script: Any, contract: GlobalConsistencyContract | None
    ) -> list[AssetSpec]:
        """汇总角色三视图、关键道具与场景锚点规格"""
        if contract is None:
            return []
        return [
            *build_character_sheet_specs(parsed_script, contract),
            *build_prop_specs(parsed_script, contract),
            *build_scene_specs(parsed_script, contract),
        ]

    def plan_assets(
        self,
        parsed_script: Any,
        contract: GlobalConsistencyContract | None,
        task_id: str | None = None,
        script_id: str | None = None,
    ) -> AssetPlanDocument:
        """产出声明式资产计划；无论是否启用生成都始终可用"""
        specs = self.build_specs(parsed_script, contract)
        if not specs:
            debug("无可生成的资产锚点")
        return AssetPlanDocument(
            task_id=str(task_id or getattr(contract, "task_id", "") or ""),
            script_id=str(script_id or getattr(contract, "script_id", "") or ""),
            style_anchor=_resolve_plan_style_anchor(contract),
            assets=specs,
        )

    def apply_prompt_edits(
        self,
        plan: AssetPlanDocument,
        contract: GlobalConsistencyContract | None,
        edits: list[Any],
    ) -> list[str]:
        """把人工编辑的资产提示词写回计划与契约

        只允许修改 ``image_prompt`` / ``negative_prompt``；提示词变化后旧资产
        视为失效，状态回到 ``pending`` 并清空 ``asset_ref``，确保下游按新提示词
        重新生成。返回实际修改的 asset_id 列表。
        """
        by_id = {spec.asset_id: spec for spec in plan.assets}
        changed: list[str] = []

        for raw_edit in edits or []:
            try:
                edit = (
                    raw_edit
                    if isinstance(raw_edit, AssetPromptEdit)
                    else AssetPromptEdit.model_validate(raw_edit)
                )
            except Exception as e:
                warning(f"资产提示词编辑记录解析失败（忽略）: {e}")
                continue

            spec = by_id.get(edit.asset_id)
            if spec is None:
                warning(f"人工编辑的资产不存在，已忽略: {edit.asset_id}")
                continue

            updated = False
            if edit.image_prompt and edit.image_prompt.strip() != spec.image_prompt:
                spec.image_prompt = edit.image_prompt.strip()
                updated = True
            if (
                edit.negative_prompt is not None
                and edit.negative_prompt.strip() != spec.negative_prompt
            ):
                spec.negative_prompt = edit.negative_prompt.strip()
                updated = True

            if not updated:
                continue

            # 提示词已变化，旧资产引用必须失效，等待下游重新生成
            if spec.asset_ref:
                spec.asset_ref = ""
                spec.status = AssetStatus.PENDING

            spec.metadata.update(
                {
                    "human_edited": True,
                    "edit_source": edit.source,
                    "edit_revision": edit.revision_id,
                }
            )

            asset = (
                getattr(contract, "assets", {}).get(edit.asset_id) if contract else None
            )
            if asset is not None:
                asset.image_prompt = spec.image_prompt
                if spec.status == AssetStatus.PENDING:
                    asset.status = AssetStatus.PENDING.value
                    asset.asset_ref = ""

            changed.append(edit.asset_id)
            info(
                f"人工编辑资产提示词: {edit.asset_id} "
                f"(来源={edit.source}, 修订={edit.revision_id or '未指定'})"
            )

        return changed

    def invalidate_manifest(
        self, manifest: AssetManifest | None, asset_ids: list[str]
    ) -> AssetManifest | None:
        """移除指定资产的回填绑定，强制下游按人工编辑后的提示词重新生成"""
        if manifest is None or not asset_ids:
            return manifest

        drop_ids = set(asset_ids)
        for asset_id in asset_ids:
            mapped = manifest.asset_id_map.get(asset_id)
            if mapped:
                drop_ids.add(mapped)

        bindings = [b for b in manifest.bindings if b.asset_id not in drop_ids]
        id_map = {
            key: value
            for key, value in manifest.asset_id_map.items()
            if key not in asset_ids and value not in drop_ids
        }
        return manifest.model_copy(
            update={"bindings": bindings, "asset_id_map": id_map}
        )

    def generate_assets(
        self,
        parsed_script: Any,
        contract: GlobalConsistencyContract | None,
        task_id: str | None = None,
        skip_generated: bool = True,
        manifest: Any | None = None,
        plan: AssetPlanDocument | None = None,
        script_id: str | None = None,
        prompt_edits: list[Any] | None = None,
    ) -> AssetGenerationReport:
        """产出资产计划，按需消费回填清单或调用执行器，并挂载到契约

        优先级：
        1. 输入 ``manifest``：以下游回填为唯一事实来源，不重复调用生成；
        2. 无 manifest 且执行器可用：调用执行器生成，产出新的 manifest；
        3. 其余情况：仅保留 ``pending`` 计划，等待下游执行。

        传入 ``prompt_edits`` 时，先应用人工编辑，再让对应资产的旧回填绑定失效，
        确保下游按新提示词重新生成。
        """
        plan = plan or self.plan_assets(
            parsed_script, contract, task_id=task_id, script_id=script_id
        )
        changed_ids = self.apply_prompt_edits(plan, contract, prompt_edits or [])
        specs = plan.assets
        if not specs:
            return AssetGenerationReport.from_specs(
                [],
                enabled=self.execution_adapter is not None,
                mode="plan",
                plan=plan,
            )

        coerced_manifest = self._coerce_manifest(manifest)
        # 人工编辑过的资产，旧回填引用已失效，需要下游重新生成
        if coerced_manifest is not None and changed_ids:
            coerced_manifest = self.invalidate_manifest(coerced_manifest, changed_ids)
        errors: list[str] = []
        applied = 0
        mode = "plan"

        if coerced_manifest is not None:
            mode = "manifest"
            applied, errors = self._apply_manifest(specs, coerced_manifest)
            # 下游尚未回填的资产，若契约中已有可用落盘文件则标记跳过
            if skip_generated:
                specs = self._mark_existing_as_skipped(specs, contract)
        else:
            if skip_generated:
                specs = self._mark_existing_as_skipped(specs, contract)
            adapter = self.execution_adapter
            pending = [s for s in specs if s.status == AssetStatus.PENDING]
            if adapter is not None and pending:
                mode = "generated"
                exec_plan = plan.model_copy(deep=True)
                exec_plan.assets = pending
                coerced_manifest = adapter.generate_assets(
                    exec_plan,
                    {
                        "task_id": task_id or plan.task_id,
                        "script_id": script_id or plan.script_id,
                    },
                )
                applied, errors = self._apply_manifest(specs, coerced_manifest)
            else:
                # 计划模式是显式支持的降级路径，不属于异常场景：
                # 仅在确有 pending 资产时用 INFO 记录数量，避免每轮回炉刷 WARNING
                pending_count = sum(
                    1 for spec in specs if spec.status == AssetStatus.PENDING
                )
                if pending_count:
                    info(
                        f"未启用生成执行器，{pending_count}项资产仅保留提示词"
                        "（pending），不阻断主流程"
                    )
                else:
                    debug("未启用生成执行器，资产均已就绪，无需生成")

        self._attach_to_contract(contract, specs)
        report = AssetGenerationReport.from_specs(
            specs,
            enabled=self.execution_adapter is not None,
            provider=self._provider(coerced_manifest),
            errors=errors,
            mode=mode,
            plan=plan,
            manifest=coerced_manifest,
            manifest_applied=applied,
        )
        info(
            f"资产锚点处理完成: 模式={report.mode}, 总计={report.total}, "
            f"已生成={report.generated}, 失败={report.failed}, "
            f"待生成={report.pending}, 跳过={report.skipped}"
        )
        return report

    def _coerce_manifest(self, manifest: Any | None) -> AssetManifest | None:
        """把字典/模型统一为 AssetManifest；非法输入仅告警不阻断"""
        if manifest is None:
            return None
        if isinstance(manifest, AssetManifest):
            return manifest
        try:
            return AssetManifest.model_validate(manifest)
        except Exception as e:
            warning(f"资产回填清单解析失败（忽略）: {e}")
            return None

    def _apply_manifest(
        self, specs: list[AssetSpec], manifest: AssetManifest
    ) -> tuple[int, list[str]]:
        """把回填清单中的绑定写回资产规格，返回应用数与失败原因

        引用不可用（``file://`` 缺失、校验和不匹配）时保持 pending 并记录错误，
        避免把坏引用挂进契约后让路由误判为可用的首帧资产。
        """
        applied = 0
        errors: list[str] = []
        known_ids = {spec.asset_id for spec in specs}
        for item in manifest.bindings:
            if self._canonical_asset_id(item.asset_id, manifest, known_ids) is None:
                errors.append(f"{item.asset_id}: asset_id 不在资产计划中")

        for spec in specs:
            if spec.status == AssetStatus.SKIPPED:
                continue
            binding = manifest.get_binding(spec.asset_id)
            if binding is None:
                continue
            if binding.asset_ref:
                ref_errors = validate_asset_ref(binding.asset_ref, binding.checksum)
                for message in ref_errors:
                    errors.append(f"{spec.asset_id}: {message}")
                if ref_errors:
                    continue
                for message in split_ref_warnings(binding.asset_ref, binding.checksum):
                    debug(f"{spec.asset_id}: {message}")
                spec.status = AssetStatus.GENERATED
                spec.asset_ref = binding.asset_ref
                spec.metadata.update(
                    {
                        "provider": binding.source or "manifest",
                        "model_name": binding.model,
                        "checksum": binding.checksum,
                        "seed": binding.seed,
                        "revision": binding.revision,
                        "generated_at": binding.generated_at,
                    }
                )
                applied += 1
            elif binding.error:
                spec.status = AssetStatus.FAILED
                errors.append(f"{spec.asset_id}: {binding.error}")
        return applied, errors

    def _canonical_asset_id(
        self, asset_id: str, manifest: AssetManifest, known_ids: set[str]
    ) -> str | None:
        """把下游实际 ID 还原为计划内 asset_id；无法匹配返回 None"""
        if asset_id in known_ids:
            return asset_id
        for canonical, alias in manifest.asset_id_map.items():
            if alias == asset_id and canonical in known_ids:
                return canonical
        return None

    def _provider(self, manifest: AssetManifest | None) -> str:
        """解析报告中的供应商标识；默认路径不触发客户端解析"""
        client = self._image_client
        if client is not None:
            return client.provider
        if manifest is not None:
            for binding in manifest.bindings:
                if binding.asset_ref and binding.source:
                    return binding.source
        return ""

    def _mark_existing_as_skipped(
        self, specs: list[AssetSpec], contract: GlobalConsistencyContract | None
    ) -> list[AssetSpec]:
        """契约中已生成且落盘存在的资产不重复生成"""
        if contract is None:
            return specs
        existing = getattr(contract, "assets", {}) or {}
        for spec in specs:
            if spec.status != AssetStatus.PENDING:
                continue
            asset = existing.get(spec.asset_id)
            if (
                asset is not None
                and getattr(asset, "status", "") == AssetStatus.GENERATED.value
                and getattr(asset, "asset_ref", "")
                and os.path.exists(getattr(asset, "asset_ref", ""))
            ):
                spec.status = AssetStatus.SKIPPED
                spec.asset_ref = asset.asset_ref
        return specs

    def _attach_to_contract(
        self, contract: GlobalConsistencyContract | None, specs: list[AssetSpec]
    ) -> None:
        """把资产规格挂载到全局契约（覆盖同ID资产）"""
        if contract is None:
            return
        for spec in specs:
            contract.register_asset(spec.to_contract())
