"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: script_parser_agent.py
@Description: LLM 剧本解析基类，包含复杂度评估和路由决策逻辑
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/10 - 2025/11
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from penshot.agents.common.tools.script_assessor_tool import ComplexityAssessor
from penshot.core.domain.quality_models import QualityRepairParams
from penshot.core.domain.script_models import (
    BaseElement,
    CharacterInfo,
    CharacterOutfit,
    CharacterType,
    ElementAudioContext,
    ElementType,
    EnvironmentSound,
    GlobalMetadata,
    LocationItem,
    ParsedScript,
    PropItem,
    SceneAudioContext,
    SceneInfo,
    ScriptType,
)
from penshot.logger import debug, error, warning
from penshot.version import __version__


class BaseScriptParser(ABC):
    """优化版剧本解析智能体"""

    def __post_init__(self):
        """
        初始化剧本解析智能体
        """
        self.complexity_assessor = ComplexityAssessor()

    @abstractmethod
    def parser(
        self,
        script_text: Any,
        script_format: ScriptType,
        repair_params: QualityRepairParams | None,
        historical_context: dict[str, Any] | None,
    ) -> ParsedScript:
        """处理输入数据（子类实现）"""
        raise NotImplementedError("子类必须实现process方法")

    @staticmethod
    def _normalize_scene_element_sequences(scenes) -> None:
        """将每个场景内的元素按 sequence 排序并重新编号为 1..N。"""
        for scene in scenes:
            elements = list(getattr(scene, "elements", None) or [])
            if not elements:
                continue

            def _sort_key(item: tuple[int, Any]) -> tuple[float, int]:
                index, element = item
                sequence = getattr(element, "sequence", None)
                try:
                    return (float(sequence), index)
                except (TypeError, ValueError):
                    return (float(index), index)

            ordered = sorted(enumerate(elements), key=_sort_key)
            normalized = [element for _, element in ordered]
            for index, element in enumerate(normalized, start=1):
                element.sequence = index
            scene.elements = normalized

    def post_process(self, parsed_script: ParsedScript) -> ParsedScript:
        """后处理：填充统计数据等"""
        self._normalize_scene_element_sequences(parsed_script.scenes)

        # 计算统计数据
        total_elements = 0
        total_duration = 0.0
        dialogue_count = 0
        action_count = 0

        for scene in parsed_script.scenes:
            total_elements += len(scene.elements)
            for element in scene.elements:
                total_duration += element.duration
                if element.type == ElementType.DIALOGUE:
                    dialogue_count += 1
                elif element.type == ElementType.ACTION:
                    action_count += 1

        # 更新统计数据
        parsed_script.stats.update(
            {
                "total_elements": total_elements,
                "total_duration": round(total_duration, 2),
                "dialogue_count": dialogue_count,
                "action_count": action_count,
            }
        )

        # 更新元数据
        if not parsed_script.metadata.get("parser_type"):
            parsed_script.metadata["parser_type"] = self.__class__.__name__

        debug(f"解析完成: {total_elements}个元素, {len(parsed_script.scenes)}个场景")
        return parsed_script

    def validate_parsed_result(self, parsed_script: ParsedScript) -> bool:
        """验证解析结果的基本有效性"""
        if not parsed_script.scenes:
            error("解析结果为空：没有找到任何场景")
            return False

        # 检查元素顺序连续性：sequence 是场景内编号，按场景逐一校验
        for scene in parsed_script.scenes:
            sequences = [elem.sequence for elem in scene.elements]
            if sequences and sorted(sequences) != list(range(1, len(sequences) + 1)):
                warning(f"场景 {scene.id} 元素顺序不连续: {sequences}")

        return True

    def _generate_element_id(self, scene_idx: int, elem_idx: int) -> str:
        """生成元素ID"""
        return f"elem_{scene_idx + 1:03d}_{elem_idx + 1:03d}"

    def _generate_scene_id(self, scene_idx: int) -> str:
        """生成场景ID"""
        return f"scene_{scene_idx + 1:03d}"

    def _build_parsed_script(self, data: dict[str, Any]) -> ParsedScript:
        """构建解析结果对象"""
        # 构建场景列表（模型偶尔把 scenes/elements 返回为 null，按空列表兜底）
        scenes = []
        raw_scenes = data.get("scenes") or []
        if isinstance(raw_scenes, dict):
            raw_scenes = [raw_scenes]
        for scene_idx, scene_data in enumerate(raw_scenes):
            if not isinstance(scene_data, dict):
                continue
            scene = self._build_scene_data(scene_data, scene_idx)
            scenes.append(scene)

        # 构建角色列表
        characters = self._build_character_data(data)
        global_metadata = self._build_global_metadata(data.get("global_metadata", {}))

        # LLM 未填 prop_object 时，用关键道具名做确定性回填
        self._bind_prop_objects(scenes, global_metadata)

        # sequence 语义是场景内编号，模型可能输出全局序号，这里统一归一化
        self._normalize_scene_element_sequences(scenes)

        # 返回完整解析结果
        return ParsedScript(
            title=data.get("title"),
            characters=characters,
            scenes=scenes,
            global_metadata=global_metadata,
            metadata={
                "parsed_at": datetime.now().isoformat(),
                "version": __version__,
                "parser_type": self.__class__.__name__,
            },
        )

    @staticmethod
    def _bind_prop_objects(scenes, global_metadata: GlobalMetadata) -> None:
        """优先保留模型输出的 prop_object，缺失时按关键道具名回填"""
        prop_names = sorted(
            (
                getattr(prop, "name", "")
                for prop in getattr(global_metadata, "key_props", None) or []
            ),
            key=len,
            reverse=True,
        )
        prop_names = [name for name in prop_names if name]
        if not prop_names:
            return

        for scene in scenes:
            for element in getattr(scene, "elements", None) or []:
                if getattr(element, "prop_object", None):
                    continue
                text = f"{element.content} {getattr(element, 'description', '') or ''}"
                matched = next((name for name in prop_names if name in text), None)
                if matched:
                    element.prop_object = matched

    @staticmethod
    def _normalize_character_type(
        raw_type: Any, character_name: str | None = None
    ) -> CharacterType:
        """将 LLM 输出的角色类型归一化为 CharacterType，非法值回退为 default。"""
        if isinstance(raw_type, CharacterType):
            return raw_type
        if isinstance(raw_type, str):
            normalized = raw_type.strip().lower()
            if normalized:
                try:
                    return CharacterType(normalized)
                except ValueError:
                    pass
        if raw_type not in (None, ""):
            name_hint = f"角色 {character_name} 的" if character_name else "角色"
            warning(f"{name_hint}类型 '{raw_type}' 无效，回退为 default")
        return CharacterType.DEFAULT

    def _build_character_data(self, data: dict[str, Any]) -> list[CharacterInfo]:
        """构建角色对象"""
        characters = []
        for char_data in data.get("characters") or []:
            if not isinstance(char_data, dict) or not char_data.get("name"):
                continue
            characters.append(
                CharacterInfo(
                    name=char_data["name"],
                    gender=char_data.get("gender", "未知"),
                    type=self._normalize_character_type(
                        char_data.get("type", "default"), char_data.get("name")
                    ),
                    role=char_data.get("role", "配角"),
                    description=char_data.get("description"),
                    key_traits=self._ensure_str_list(char_data.get("key_traits")),
                )
            )
        return characters

    def _build_scene_data(
        self, scene_data: dict[str, Any], scene_idx: int
    ) -> SceneInfo:
        """构建场景对象"""
        elements = []
        raw_elements = scene_data.get("elements") or []
        if isinstance(raw_elements, dict):
            raw_elements = [raw_elements]
        for elem_idx, elem_data in enumerate(raw_elements):
            if not isinstance(elem_data, dict):
                continue
            # 构建元素对象
            element = self._build_element_data(elem_data, scene_idx, elem_idx)
            elements.append(element)

        return SceneInfo(
            id=scene_data.get("id", self._generate_scene_id(scene_idx)),
            location=scene_data.get("location", "none"),
            description=scene_data.get("description"),
            time_of_day=scene_data.get("time_of_day"),
            weather=scene_data.get("weather"),
            # 处理场景级音频上下文
            audio_context=self._build_audio_context(
                scene_data.get("audio_context", {})
            ),
            elements=elements,
        )

    def _build_element_data(
        self, elem_data: dict[str, Any], scene_idx: int, elem_idx: int
    ) -> BaseElement:
        """构建元素对象"""
        # 确保元素类型是ElementType枚举
        raw_type = str(elem_data.get("type", "action")).strip().lower()
        try:
            elem_type = ElementType(raw_type)
        except ValueError:
            warning(
                f"元素 {elem_data.get('id', '')} 的类型 '{raw_type}' 无效，回退为 action"
            )
            elem_type = ElementType.ACTION

        # 处理节点音频上下文
        _element_audio_context = elem_data.get("audio_context")
        element_audio_context = None
        if isinstance(_element_audio_context, dict) and _element_audio_context:
            element_audio_context = ElementAudioContext(
                sound_type=_element_audio_context.get("sound_type", ""),
                description=_element_audio_context.get("description", ""),
                intensity=_element_audio_context.get("intensity", 0.5),
            )

        return BaseElement(
            id=elem_data.get("id", self._generate_element_id(scene_idx, elem_idx)),
            type=elem_type,
            sequence=elem_data.get("sequence", elem_idx + 1),
            duration=elem_data.get("duration", 3.0),
            confidence=elem_data.get("confidence", 0.8),
            content=elem_data.get("content", ""),
            character=elem_data.get("character"),
            target_character=elem_data.get("target_character"),
            description=elem_data.get("description", ""),
            prop_object=elem_data.get("prop_object"),
            intensity=elem_data.get("intensity", 0.5),
            emotion=elem_data.get("emotion", "neutral"),
            audio_context=element_audio_context,
        )

    def _build_audio_context(self, audio_data: dict[str, Any]) -> SceneAudioContext:
        """构建场景级音频上下文"""
        if not isinstance(audio_data, dict) or not audio_data:
            return SceneAudioContext(scene_type="other")

        env_sounds = []
        for env_sound in audio_data.get("env_sounds") or []:
            if not isinstance(env_sound, dict):
                continue
            env_sounds.append(
                EnvironmentSound(
                    sound_type=env_sound.get("sound_type", ""),
                    description=env_sound.get("description"),
                    continuous=env_sound.get("continuous", True),
                    intensity=env_sound.get("intensity", 0.5),
                    timing=env_sound.get("timing"),
                )
            )

        return SceneAudioContext(
            scene_type=audio_data.get("scene_type", "other"),
            env_sounds=env_sounds,
            has_dialogue=audio_data.get("has_dialogue", False),
            has_voiceover=audio_data.get("has_voiceover", False),
            atmosphere=audio_data.get("atmosphere", "neutral"),
            reverb=audio_data.get("reverb", 0.2),
        )

    @staticmethod
    def _ensure_str_list(value: Any) -> list[str]:
        """把模型可能返回的字符串/None/列表统一为字符串列表。"""
        if value is None:
            return []
        if isinstance(value, str):
            cleaned = value.strip()
            return [cleaned] if cleaned else []
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        cleaned = str(value).strip()
        return [cleaned] if cleaned else []

    def _build_global_metadata(self, global_data: dict[str, Any]) -> GlobalMetadata:
        """构建全局元数据对象"""
        if not isinstance(global_data, dict) or not global_data:
            return GlobalMetadata()

        key_props = []
        for prop_data in global_data.get("key_props") or []:
            if not isinstance(prop_data, dict):
                continue
            key_props.append(
                PropItem(
                    name=prop_data.get("name", "未知道具"),
                    description=prop_data.get("description", ""),
                    importance=prop_data.get("importance", "medium"),
                    color=prop_data.get("color", ""),
                    appears_in=self._ensure_str_list(prop_data.get("appears_in")),
                )
            )

        character_outfits = []
        for outfit_data in global_data.get("character_outfits") or []:
            if not isinstance(outfit_data, dict):
                continue
            character_outfits.append(
                CharacterOutfit(
                    character=outfit_data.get("character", "未知角色"),
                    description=outfit_data.get("description", ""),
                    style=outfit_data.get("style", ""),
                    color=outfit_data.get("color", ""),
                    material=outfit_data.get("material", ""),
                )
            )

        key_locations = []
        for loc_data in global_data.get("key_locations") or []:
            if not isinstance(loc_data, dict):
                continue
            key_locations.append(
                LocationItem(
                    name=loc_data.get("name", "未知地点"),
                    description=loc_data.get("description", ""),
                    appears_in=self._ensure_str_list(loc_data.get("appears_in")),
                    visual_cues=self._ensure_str_list(loc_data.get("visual_cues")),
                )
            )

        return GlobalMetadata(
            key_props=key_props,
            character_outfits=character_outfits,
            key_locations=key_locations,
            continuity_notes=global_data.get("continuity_notes", ""),
            audio_atmosphere=global_data.get("audio_atmosphere", "neutral"),
            recurring_sounds=self._ensure_str_list(global_data.get("recurring_sounds")),
        )
