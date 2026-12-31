"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: llm_prompt_converter.py
@Description: 基于LLM的提示词转换器 - 音频参数由LLM直接从CharacterInfo解析
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/26 23:36
"""

import json
import time
from collections.abc import Callable
from typing import Any, Literal

from penshot.agents.base.base_llm_agent import BaseLLMAgent
from penshot.agents.prompt_generator.base_prompt_converter import BasePromptConverter
from penshot.agents.prompt_generator.script_language import (
    detect_script_language,
    normalize_audio_language,
    normalize_video_prompt_language,
)
from penshot.agents.prompt_generator.template_prompt_converter import (
    TemplatePromptConverter,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.camera_builder import build_camera_control
from penshot.core.domain.dialogue_cues import (
    apply_dialogue_cues,
    build_dialogue_cues,
    enforce_audio_dialogue_consistency,
    fragment_element_ids,
)
from penshot.core.domain.prompt_converter_models import (
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
    AudioModelType,
    AudioVoiceType,
    VideoStyle,
)
from penshot.core.domain.prompt_length import shorten_prompt_to_limit
from penshot.core.domain.quality_models import QualityRepairParams
from penshot.core.domain.script_models import ElementType, ParsedScript
from penshot.core.domain.shot_language import get_language
from penshot.logger import error, info, warning
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.utils.log_utils import print_log_exception
from penshot.utils.str_count_utils import count_prompt_length


class LLMPromptConverter(BasePromptConverter, BaseLLMAgent):
    """基于LLM的提示词转换器 - 音频参数由LLM直接从CharacterInfo解析"""

    AGENT_NAME = "prompt_converter"
    MIN_AGENT_MAX_TOKENS = 2048

    def __init__(self, llm_client, config: ShotConfig):
        BasePromptConverter.__init__(self, config)
        BaseLLMAgent.__init__(self, llm_client, config)
        self.llm_client = llm_client
        self.parsed_script = None
        self.global_metadata = None
        self.script_language: Literal["zh", "en"] = "zh"
        self.last_audio_id = None
        self.element_map = {}  # 元素ID到原始内容的映射
        self.current_repair_params = None
        self.current_historical_context = None
        self._batch_fragment_count = 0

        # 初始化提示词
        self._init_prompts()

    def _resolve_agent_max_tokens(self) -> int | None:
        """提示词转换按批次规模预留输出预算，避免长批次截断。"""
        base = super()._resolve_agent_max_tokens()
        count = int(getattr(self, "_batch_fragment_count", 0) or 0)
        batch_floor = 2048
        if count > 8:
            batch_floor = 4096
        elif count > 4:
            batch_floor = 3072
        if base is None:
            return batch_floor
        return max(base, batch_floor)

    def _init_prompts(self):
        """初始化提示词模板"""
        self.system_prompt = self._get_prompt_template("prompt_converter_system")
        self.user_prompt_template = self._get_prompt_template("prompt_converter_user")

    def convert(
        self,
        fragment_sequence: FragmentSequence,
        parsed_script: ParsedScript,
        repair_params: QualityRepairParams | None,
        historical_context: dict[str, Any] | None,
    ) -> AIVideoInstructions:
        """使用LLM转换提示词 - 同时生成视频和音频提示词"""
        info(
            f"使用LLM转换提示词，片段数: {len(fragment_sequence.fragments)}。此过程较耗时，可能需要数分钟，请耐心等待...."
        )

        # 保存历史上下文
        self.current_historical_context = historical_context

        # 如果有修复参数，保存到实例
        if repair_params:
            self.current_repair_params = repair_params

        # 保存ParsedScript供后续使用
        self.parsed_script = parsed_script
        self.global_metadata = parsed_script.global_metadata
        self.script_language = detect_script_language(parsed_script)
        info(f"剧本语言推断: {self.script_language}")

        # === 构建全局元素映射 ===
        self._build_element_map()

        # 转换器实例会跨轮复用，音频链必须从本轮首片段重新开始
        self.last_audio_id = None
        self._batch_fragment_count = len(fragment_sequence.fragments)

        prompts = []
        project_info = {
            "title": fragment_sequence.source_info.get("title", "AI视频项目"),
            "total_fragments": fragment_sequence.stats.get("fragment_count", 0),
            "total_duration": fragment_sequence.stats.get("total_duration", 0.0),
        }

        for fragment in fragment_sequence.fragments:
            try:
                prompt = self._convert_fragment_with_llm(fragment, historical_context)
                prompts.append(prompt)
            except LLMBudgetExceeded:
                raise
            except Exception as e:
                print_log_exception()
                error(f"片段{fragment.id}转换失败: {e!s}")
                prompts.append(self._fallback_fragment_prompt(fragment))

        instructions = AIVideoInstructions(project_info=project_info, fragments=prompts)

        # 应用修复参数
        if self.current_repair_params and self.current_repair_params.fix_needed:
            instructions = self._apply_repair_params(instructions, fragment_sequence)

        return self.post_process(instructions)

    def _fallback_fragment_prompt(self, fragment: VideoFragment) -> AIVideoPrompt:
        """单个片段 LLM 转换失败时用模板兜底，同时补齐对白音频与 cue。"""
        cues = build_dialogue_cues(
            getattr(self, "parsed_script", None),
            fragment,
            self.script_language,
        )
        template_converter = TemplatePromptConverter(self.config)
        return template_converter.convert_fragment(
            fragment,
            cues=cues,
            language=self.script_language,
        )

    def _apply_repair_params(
        self, instructions: AIVideoInstructions, fragment_sequence: FragmentSequence
    ) -> AIVideoInstructions:
        """应用修复参数调整提示词"""
        if not self.current_repair_params:
            return instructions

        info(
            f"应用修复参数调整提示词，问题码: {self.current_repair_params.issue_codes}"
        )

        issue_codes = {
            str(code).strip().upper()
            for code in (self.current_repair_params.issue_codes or [])
        }
        applied: list[dict[str, Any]] = []

        def apply_repair(
            issue_code: str, fix: Callable[[AIVideoInstructions], AIVideoInstructions]
        ) -> AIVideoInstructions:
            """执行单项修复并记录实际发生变化的片段数"""
            before = {p.fragment_id: p.model_dump() for p in instructions.fragments}
            updated = fix(instructions)
            changed = [
                p.fragment_id
                for p in updated.fragments
                if before.get(p.fragment_id) != p.model_dump()
            ]
            if changed:
                applied.append(
                    {
                        "issue_code": issue_code,
                        "fixed_issues": len(changed),
                        "fragments": changed,
                    }
                )
            return updated

        # 1. 修复空提示词
        if "PROMPT_EMPTY" in issue_codes:
            instructions = apply_repair(
                "PROMPT_EMPTY",
                lambda i: self._fix_empty_prompts(i, fragment_sequence),
            )

        # 2. 修复长度问题
        if "PROMPT_TOO_LONG" in issue_codes:
            instructions = apply_repair("PROMPT_TOO_LONG", self._fix_length_issues)
        if "PROMPT_TOO_SHORT" in issue_codes:
            instructions = apply_repair("PROMPT_TOO_SHORT", self._fix_length_issues)

        # 3. 修复截断问题
        if "PROMPT_TRUNCATED" in issue_codes:
            instructions = apply_repair("PROMPT_TRUNCATED", self._fix_truncated_prompts)

        # 4. 修复风格不一致
        if "STYLE_INCONSISTENT" in issue_codes:
            instructions = apply_repair(
                "STYLE_INCONSISTENT", self._fix_style_consistency
            )

        # 5. 修复负面提示词
        if "NEGATIVE_PROMPT_MISSING" in issue_codes:
            instructions = apply_repair(
                "NEGATIVE_PROMPT_MISSING", self._fix_negative_prompts
            )

        # 6. 修复音频问题（兼容 audio_missing/audio_prompt_missing 等具体问题码）
        audio_codes = sorted(code for code in issue_codes if "AUDIO" in code)
        for audio_code in audio_codes:
            instructions = apply_repair(audio_code, self._fix_audio_issues)

        if applied:
            history = instructions.metadata.setdefault("repair_history", [])
            history.append(
                {
                    "timestamp": time.time(),
                    "repair_params": {
                        "issue_types": self.current_repair_params.issue_types,
                        "issue_codes": self.current_repair_params.issue_codes,
                    },
                    "applied": applied,
                    "fixed_issues": sum(item["fixed_issues"] for item in applied),
                }
            )

        return instructions

    def _fix_empty_prompts(
        self, instructions: AIVideoInstructions, fragment_sequence: FragmentSequence
    ) -> AIVideoInstructions:
        """修复空提示词"""
        fragment_map = {f.id: f for f in fragment_sequence.fragments}

        for prompt in instructions.fragments:
            if not prompt.prompt or not prompt.prompt.strip():
                if prompt.fragment_id in fragment_map:
                    fragment = fragment_map[prompt.fragment_id]
                    prompt.prompt = fragment.description or "视频片段"
                    info(f"修复空提示词: {prompt.fragment_id}")
                else:
                    prompt.prompt = "默认视频片段"
                    info(f"使用默认提示词: {prompt.fragment_id}")

        return instructions

    def _fix_length_issues(
        self, instructions: AIVideoInstructions
    ) -> AIVideoInstructions:
        """修复长度问题"""
        for prompt in instructions.fragments:
            prompt_length = count_prompt_length(prompt.prompt)

            if prompt_length > self.config.prompt_length_max_threshold:
                prompt.prompt = shorten_prompt_to_limit(
                    prompt.prompt, self.config.prompt_length_max_threshold
                )
                info(
                    f"缩短过长提示词: {prompt.fragment_id} {prompt_length} -> {count_prompt_length(prompt.prompt)}"
                )

            elif prompt_length < self.config.prompt_length_min_threshold:
                # 扩展
                extension = "，高清画质，电影级质感"
                prompt.prompt = prompt.prompt + extension
                info(
                    f"扩展过短提示词: {prompt.fragment_id} {prompt_length} -> {count_prompt_length(prompt.prompt)}"
                )

        return instructions

    def _fix_truncated_prompts(
        self, instructions: AIVideoInstructions
    ) -> AIVideoInstructions:
        """修复截断提示词"""
        for prompt in instructions.fragments:
            if prompt.prompt.endswith("...") or prompt.prompt.endswith("…"):
                prompt.prompt = prompt.prompt.rstrip(".").rstrip("…")
                info(f"修复截断提示词: {prompt.fragment_id}")
        return instructions

    def _fix_style_consistency(
        self, instructions: AIVideoInstructions
    ) -> AIVideoInstructions:
        """修复风格一致性

        以多数片段的既有风格为统一目标，避免用默认风格覆盖来源风格；
        契约风格由调用方在同一渲染结果上注入（FR-025）。
        """
        style_counts: dict[str, int] = {}
        for prompt in instructions.fragments:
            if prompt.style:
                style_counts[prompt.style] = style_counts.get(prompt.style, 0) + 1

        if len(style_counts) <= 1:
            return instructions

        target_style = max(style_counts, key=lambda value: style_counts[value])
        for prompt in instructions.fragments:
            if prompt.style and prompt.style != target_style:
                old_style = prompt.style
                prompt.style = target_style
                info(f"统一风格: {prompt.fragment_id} {old_style} -> {target_style}")
        return instructions

    def _fix_negative_prompts(
        self, instructions: AIVideoInstructions
    ) -> AIVideoInstructions:
        """修复负面提示词"""
        default_negative = (
            self.config.default_negative_prompt
            or "low quality, blurry, distorted, bad anatomy"
        )
        for prompt in instructions.fragments:
            if not prompt.negative_prompt or len(prompt.negative_prompt.strip()) < 10:
                prompt.negative_prompt = default_negative
                info(f"添加负面提示词: {prompt.fragment_id}")
        return instructions

    def _fix_audio_issues(
        self, instructions: AIVideoInstructions
    ) -> AIVideoInstructions:
        """修复音频问题"""
        from penshot.core.domain.prompt_converter_models import (
            AIAudioPrompt,
            AudioModelType,
            AudioVoiceType,
        )

        for prompt in instructions.fragments:
            if not prompt.audio:
                # 创建默认音频提示词
                default_prompt = (
                    f"Audio fragment, {prompt.duration} seconds"
                    if self.script_language == "en"
                    else f"音频片段，时长{prompt.duration}秒"
                )
                prompt.audio = AIAudioPrompt(
                    audio_id=f"audio{prompt.fragment_id[4:]}",
                    prompt=default_prompt,
                    model_type=AudioModelType.XTTSv2,
                    voice_type=AudioVoiceType.CHARACTER_DIALOGUE,
                    dialogue_language=self.script_language,
                    duration_seconds=prompt.duration,
                )
                info(f"创建默认音频提示词: {prompt.fragment_id}")
            elif (
                prompt.audio.duration_seconds
                and abs(prompt.audio.duration_seconds - prompt.duration) > 0.5
            ):
                # 修复时长不匹配
                prompt.audio.duration_seconds = prompt.duration
                info(f"修复音频时长: {prompt.fragment_id} -> {prompt.duration}s")

        return instructions

    def _build_history_hint(self, historical_context: dict[str, Any] | None) -> str:
        """构建历史上下文提示"""
        if not historical_context:
            return ""

        hints = []

        # 1. 常见问题模式
        common_hint = self._get_common_issues_hint(historical_context, "提示词问题")
        if common_hint:
            hints.append(common_hint)

        # 2. 历史统计信息
        historical_stats = historical_context.get("historical_stats")
        if historical_stats and isinstance(historical_stats, dict):
            avg_prompt_length = historical_stats.get("avg_prompt_length", 0)
            audio_count = historical_stats.get("audio_prompt_count", 0)
            prompt_count = historical_stats.get("prompt_count", 1)
            audio_ratio = audio_count / max(prompt_count, 1)

            if avg_prompt_length > 0:
                hints.append(
                    f"历史转换统计: 平均提示词长度={avg_prompt_length:.0f}字符, 音频覆盖率={audio_ratio:.0%}"
                )

            if avg_prompt_length > 200:
                hints.append("历史数据表明提示词偏长，建议精简描述，保持简洁。")
            elif avg_prompt_length < 50:
                hints.append("历史数据表明提示词偏短，建议增加细节描述。")

            if audio_ratio < 0.5:
                hints.append(
                    "历史数据表明音频提示词覆盖率较低，请为有对话或环境音的片段生成音频描述。"
                )

        # 3. 成功模式参考
        successful_patterns = historical_context.get("successful_patterns")
        if (
            successful_patterns
            and isinstance(successful_patterns, list)
            and successful_patterns
        ):
            pattern_summary = (
                successful_patterns[0][:100]
                if isinstance(successful_patterns[0], str)
                else str(successful_patterns[0])[:100]
            )
            hints.append(f"参考成功模式: {pattern_summary}...")

        if not hints:
            return ""

        return "\n".join(
            ["", "【历史提示词参考信息】", *[f"  - {hint}" for hint in hints], ""]
        )

    def _convert_fragment_with_llm(
        self, fragment: VideoFragment, historical_context: dict[str, Any] | None
    ) -> AIVideoPrompt:
        """使用LLM转换单个片段 - 同时生成视频和音频提示词"""

        # 检测原始剧本语言
        original_language = self._detect_original_language(fragment)

        # 获取当前片段对应的场景和元素信息
        scene_info = self._get_scene_info_for_fragment(fragment)
        element_info = self._get_element_info_for_fragment(fragment)

        # 格式化全局上下文
        global_context = self._format_global_context(self.global_metadata)

        # 获取完整剧本上下文
        full_script_context = self._get_full_script_context(fragment)

        # 获取音频相关的上下文
        audio_context = self._get_audio_context_for_fragment(fragment)

        # 获取角色信息JSON
        characters_json = self._get_character_info_json()

        # 构建修复提示
        repair_hint = ""
        if (
            self.current_repair_params
            and self.current_repair_params.fix_needed
            and self.current_repair_params.issue_types
        ):
            issue_details = self.current_repair_params.format_issue_details()
            detail_text = (
                "\n            - 具体问题:\n"
                + "\n".join(f"              - {line}" for line in issue_details)
                if issue_details
                else ""
            )
            repair_hint = f"""
            【重要：修复要求】
            之前的提示词存在以下问题：
            - 问题类型: {", ".join(self.current_repair_params.issue_types)}
            - 修复建议: {json.dumps(self.current_repair_params.suggestions, ensure_ascii=False) if self.current_repair_params.suggestions else "无"}{detail_text}
        
            请逐条核查上述问题并调整提示词生成策略，避免再次出现相同问题。
            """

        # 构建历史上下文提示
        history_hint = self._build_history_hint(historical_context)

        # 准备提示词 - 要求同时生成视频和音频
        user_prompt = self.user_prompt_template.format(
            fragment_id=fragment.id,
            description=fragment.description,
            duration=fragment.duration,
            character=fragment.continuity_notes.get("main_character", ""),
            location=fragment.continuity_notes.get("location", ""),
            original_language=original_language,
            dm_model=self.config.video_model,
            video_style=self.config.default_style,
            max_length=self.config.max_prompt_length,
            min_length=self.config.min_prompt_length,
            global_context=global_context,
            scene_info=scene_info,
            element_info=element_info,
            full_script_context=full_script_context,
            audio_context=json.dumps(audio_context, ensure_ascii=False, indent=2),
            characters_json=characters_json,
            repair_hint=repair_hint,
            history_hint=history_hint,  # 添加历史上下文提示
        )

        # 调用LLM
        result = self._call_llm_parse_with_retry(self.system_prompt, user_prompt)

        # 获取生成的视频提示词
        english_prompt = result.get("prompt", "")
        original_prompt = result.get("original_prompt", "")
        # 中文剧本的英文描述段不得残留英文台词（FR-086 延伸），中文对照段保留
        english_prompt = normalize_video_prompt_language(
            english_prompt, self.script_language
        )
        combined_prompt = f"{english_prompt}\n\n{original_prompt}"

        # 解析LLM返回的音频提示词
        audio = self._build_audio_prompt_from_llm_result(result, fragment)
        self.last_audio_id = audio.audio_id if audio else self.last_audio_id

        return AIVideoPrompt(
            fragment_id=fragment.id,
            prompt=combined_prompt,
            main_character=fragment.continuity_notes.get("main_character", ""),
            negative_prompt=result.get(
                "negative_prompt", self.config.default_negative_prompt
            ),
            duration=fragment.duration,
            seed=self.config.video_seed,
            model=self.config.video_model,
            style=result.get("style_hint"),
            audio=audio,
            camera=build_camera_control(combined_prompt, fragment.shot_type),
        )

    def _build_element_map(self):
        """构建元素ID到原始内容的映射"""
        if not self.parsed_script:
            return

        for scene in self.parsed_script.scenes:
            for elem in scene.elements:
                self.element_map[elem.id] = {
                    "type": elem.type,
                    "character": elem.character,
                    "content": elem.content,
                    "description": elem.description,
                    "scene_id": scene.id,
                    "sequence": elem.sequence,
                    "emotion": elem.emotion,
                    "intensity": elem.intensity,
                }

    def _get_character_info_json(self) -> str:
        """将角色信息格式化为JSON字符串，供LLM直接使用"""
        if not self.parsed_script or not self.parsed_script.characters:
            return "[]"

        characters_data = []
        for char in self.parsed_script.characters:
            char_dict = {
                "name": char.name,
                "gender": char.gender,
                "role": char.role,
                "description": char.description or "",
                "key_traits": char.key_traits or [],
            }
            characters_data.append(char_dict)

        return json.dumps(characters_data, ensure_ascii=False, indent=2)

    def _get_audio_context_for_fragment(
        self, fragment: VideoFragment
    ) -> dict[str, Any]:
        """从ParsedScript中获取已解析的音频上下文"""
        if not self.parsed_script:
            return {}

        # 找到片段对应的场景
        scene_id = None
        if "location" in fragment.continuity_notes:
            location = fragment.continuity_notes["location"]
            for scene in self.parsed_script.scenes:
                if location in scene.location or scene.id in location:
                    scene_id = scene.id
                    break

        # 获取场景的音频上下文
        scene_audio = None
        if scene_id:
            for scene in self.parsed_script.scenes:
                if scene.id == scene_id:
                    scene_audio = scene.audio_context
                    break

        # 获取元素的音频上下文（兼容顶层 element_ids 与 metadata 继承）
        element_audios = []
        element_ids = fragment_element_ids(fragment)

        for scene in self.parsed_script.scenes:
            for elem in scene.elements:
                if elem.id in element_ids and elem.audio_context:
                    element_audios.append(elem.audio_context.model_dump())

        # 构建完整的音频上下文
        context = {
            "scene_audio": scene_audio.model_dump() if scene_audio else {},
            "element_audios": element_audios,
            "element_ids": element_ids,
            "global_atmosphere": self.global_metadata.audio_atmosphere
            if self.global_metadata
            else "neutral",
            "recurring_sounds": self.global_metadata.recurring_sounds
            if self.global_metadata
            else [],
        }

        return context

    def _build_audio_prompt_from_llm_result(
        self, result: dict[str, Any], fragment: VideoFragment
    ) -> AIAudioPrompt | None:
        """从LLM返回的数据构建AIAudioPrompt对象"""
        if "audio" in result:
            audio_data = result["audio"]

            # 处理模型类型枚举
            model_type_str = audio_data.get("model_type", "XTTSv2")
            try:
                model_type = AudioModelType(model_type_str)
            except ValueError:
                model_type = AudioModelType.XTTSv2

            # 处理人声类型枚举
            voice_type_str = audio_data.get("voice_type")
            voice_type = None
            if voice_type_str:
                try:
                    voice_type = AudioVoiceType(voice_type_str)
                except ValueError:
                    voice_type = AudioVoiceType.CHARACTER_DIALOGUE

            # 处理音频风格
            audio_style_str = audio_data.get("audio_style", "cinematic")
            try:
                audio_style = VideoStyle(audio_style_str)
            except ValueError:
                audio_style = VideoStyle.CINEMATIC

            english_prompt = audio_data.get("prompt", "")
            original_prompt = audio_data.get("original_prompt", "")
            combined_prompt = f"{english_prompt}\n\n{original_prompt}"

            # 语言字段以LLM声明为准，缺失时用剧本推断值（FR-084/FR-085）
            dialogue_language = self._resolve_dialogue_language(
                audio_data.get("dialogue_language")
            )

            # 创建音频提示词对象
            audio = AIAudioPrompt(
                audio_id=f"audio{fragment.id[4:]}",
                prompt=combined_prompt,
                negative_prompt=audio_data.get(
                    "negative_prompt",
                    "noisy, low quality, distorted, robotic, bad audio",
                ),
                model_type=model_type,
                voice_type=voice_type,
                dialogue_language=dialogue_language,
                audio_style=audio_style,
                voice_character=audio_data.get("voice_character"),
                voice_description=audio_data.get("voice_description"),
                speed=audio_data.get("speed", 1.0),
                pitch_shift=audio_data.get("pitch_shift", 0),
                emotion=audio_data.get("emotion", "neutral"),
                stability=audio_data.get("stability", 0.7),
                duration_seconds=audio_data.get("duration_seconds", fragment.duration),
                sound_attributes=audio_data.get("sound_attributes"),
                format=audio_data.get("format", "wav"),
                sample_rate=audio_data.get("sample_rate", 24000),
                seed=audio_data.get("seed"),
                scene_context=audio_data.get("scene_context"),
                previous_audio_id=self.last_audio_id,
            )
            # 确定性归一为准，不依赖LLM自行遵守台词语言约束（FR-086/FR-087）
            audio = normalize_audio_language(audio, dialogue_language)
            # 对白归属以剧本元素为准：多说话人写入 dialogue_cues，
            # 单说话人同步 voice_character，避免 LLM 把不同角色混成一个音色
            parsed_script = getattr(self, "parsed_script", None)
            cues = build_dialogue_cues(parsed_script, fragment, dialogue_language)
            audio = apply_dialogue_cues(audio, cues)
            if parsed_script is not None:
                # 以剧本对白元素为准：剥离跨片段/截断台词，补齐本片段结构化台词
                audio = enforce_audio_dialogue_consistency(
                    audio, cues, dialogue_language
                )
            return audio

    def _resolve_dialogue_language(self, declared: Any) -> Literal["zh", "en"]:
        """确定台词语言：LLM声明合法时优先，否则采用剧本推断值"""
        language = str(declared or "").strip().lower()
        if language == "en":
            return "en"
        if language == "zh":
            return "zh"
        return self.script_language

    def _get_scene_info_for_fragment(self, fragment: VideoFragment) -> str:
        """获取片段对应的场景信息"""
        if not self.parsed_script:
            return ""

        # 从fragment的shot_id中提取场景ID
        scene_id = None

        # 遍历所有场景，找到包含该镜头的场景
        for scene in self.parsed_script.scenes:
            if hasattr(scene, "elements") and scene.elements:
                if "location" in fragment.continuity_notes:
                    location = fragment.continuity_notes["location"]
                    if location in scene.location or scene.id in location:
                        scene_id = scene.id
                        break

        if not scene_id:
            return ""

        for scene in self.parsed_script.scenes:
            if scene.id == scene_id:
                weather = getattr(scene, "weather", "未知")
                time_of_day = getattr(scene, "time_of_day", "未知")
                characters = []
                for elem in scene.elements:
                    if elem.character and elem.character not in characters:
                        characters.append(elem.character)

                return f"当前场景：{scene.location}，天气：{weather}，时间：{time_of_day}，角色：{', '.join(characters)}"
        return ""

    def _get_element_info_for_fragment(self, fragment: VideoFragment) -> str:
        """获取片段对应的原始元素信息 - 基于element_ids精准获取"""
        if not self.parsed_script:
            return ""

        # 元素关联以顶层 element_ids + metadata 继承为准，保持首次出现顺序
        element_ids = fragment_element_ids(fragment)

        if not element_ids:
            return "本片段无对应原始元素"

        # 构建元素ID到原始内容的映射
        if not self.element_map:
            return "本片段无对应原始元素"

        # 格式化输出
        elements_text = []
        for elem_id in element_ids:  # 保持原始顺序
            if elem_id in self.element_map:
                elem = self.element_map[elem_id]
                elem_type = (
                    "对话"
                    if elem["type"] == ElementType.DIALOGUE
                    else "动作"
                    if elem["type"] == ElementType.ACTION
                    else "场景"
                )
                char_info = (
                    f"（角色：{elem['character']}）" if elem["character"] else ""
                )

                # 优先使用content（包含完整描述），其次使用description
                content = elem["content"] if elem["content"] else elem["description"]

                elements_text.append(f"  - [{elem_type}{char_info}] {content}")

        if elements_text:
            return "本片段包含的原始元素：\n" + "\n".join(elements_text)

        warning(
            f"片段 {fragment.id} 的 element_ids 无法对应任何剧本元素: {element_ids}"
        )
        return "本片段无对应原始元素"

    def _get_full_script_context(self, fragment: VideoFragment) -> str:
        """获取完整的剧本上下文"""
        if not self.parsed_script:
            return ""

        timeline = []
        for scene_idx, scene in enumerate(self.parsed_script.scenes):
            scene_desc = f"场景{scene_idx + 1}：{scene.location}，{getattr(scene, 'time_of_day', '未知')}，{getattr(scene, 'weather', '未知')}"
            key_elements = []
            for elem in scene.elements[:3]:
                if elem.type == ElementType.DIALOGUE and elem.content:
                    key_elements.append(f"「{elem.character}：{elem.content[:30]}」")
                elif elem.type == ElementType.ACTION and elem.description:
                    key_elements.append(f"[{elem.description[:30]}]")
            if key_elements:
                scene_desc += "：" + "；".join(key_elements)
            timeline.append(scene_desc)

        return "完整剧本时间线：\n" + "\n".join(timeline)

    def _detect_original_language(self, fragment: VideoFragment) -> str:
        """检测原始剧本语言"""
        if hasattr(fragment, "metadata") and fragment.metadata:
            return fragment.metadata.get("original_language", "zh")
        return get_language().value
