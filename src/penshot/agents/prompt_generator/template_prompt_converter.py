"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: template_prompt_converter.py
@Description:
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/26 23:41
"""

from typing import Any

from penshot.agents.prompt_generator.base_prompt_converter import BasePromptConverter
from penshot.agents.prompt_generator.script_language import detect_script_language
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
)
from penshot.core.domain.prompt_converter_models import (
    AIAudioDialogueCue,
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
    AudioModelType,
    AudioVoiceType,
)
from penshot.core.domain.quality_models import QualityRepairParams
from penshot.core.domain.script_models import ParsedScript
from penshot.core.domain.shot_models import ShotType
from penshot.logger import info


class TemplatePromptConverter(BasePromptConverter):
    """基于模板的提示词转换器 - MVP版本"""

    def __init__(self, config: ShotConfig | None):
        super().__init__(config)
        # 定义简单模板
        self.templates = {
            ShotType.CLOSE_UP: "{character} close-up shot, {action}, cinematic lighting, detailed facial expression",
            ShotType.MEDIUM_SHOT: "Medium shot of {character}, {action}, {location}, cinematic style",
            ShotType.WIDE_SHOT: "Wide shot, {location}, {description}, cinematic, establishing shot",
        }

    def convert(
        self,
        fragment_sequence: FragmentSequence,
        parsed_script: ParsedScript,
        repair_params: QualityRepairParams | None,
        historical_context: dict[str, Any] | None,
    ) -> AIVideoInstructions:
        """使用模板将片段转换为提示词"""
        info(f"开始提示词转换，片段数: {len(fragment_sequence.fragments)}")

        prompts = []

        # 设置项目信息
        project_info = {
            "title": fragment_sequence.source_info.get("title", "AI视频项目"),
            "total_fragments": fragment_sequence.stats.get("fragment_count", 0),
            "total_duration": fragment_sequence.stats.get("total_duration", 0.0),
        }

        # 转换每个片段
        language = (
            detect_script_language(parsed_script) if parsed_script is not None else "zh"
        )
        for fragment in fragment_sequence.fragments:
            cues = (
                build_dialogue_cues(parsed_script, fragment, language)
                if parsed_script is not None
                else []
            )
            prompt = self.convert_fragment(fragment, cues=cues, language=language)
            prompts.append(prompt)

        # 构建指令集
        instructions = AIVideoInstructions(
            project_info=project_info,
            fragments=prompts,
            global_settings={
                "style_consistency": True,
                "use_common_negative_prompt": True,
            },
        )

        # 后处理
        return self.post_process(instructions)

    def convert_fragment(
        self,
        fragment: VideoFragment,
        *,
        cues: list[AIAudioDialogueCue] | None = None,
        language: str = "zh",
    ) -> AIVideoPrompt:
        """转换单个片段为提示词；有结构化对白时同步生成音频并剥离画面台词。"""
        shot_type = self._resolve_shot_type(fragment)
        cue_list = list(cues or [])

        # 获取连续性信息
        continuity = fragment.continuity_notes or {}
        character = str(continuity.get("main_character") or "").strip()
        location = str(continuity.get("location") or "scene").strip()
        action = str(
            continuity.get("main_action")
            or fragment.description
            or f"video fragment {fragment.id}"
        ).strip()
        description = str(fragment.description or action)
        if cue_list:
            action = self._strip_cue_text(action, cue_list, language)
            description = self._strip_cue_text(description, cue_list, language)

        # 选择模板并填充
        template = self.templates.get(shot_type, self.templates[ShotType.MEDIUM_SHOT])
        if not character and shot_type == ShotType.CLOSE_UP:
            prompt_text = (
                f"Close-up shot, {action}, cinematic lighting, "
                "detailed facial expression"
            )
        elif not character and shot_type == ShotType.MEDIUM_SHOT:
            prompt_text = f"Medium shot, {action}, {location}, cinematic style"
        else:
            prompt_text = template.format(
                character=character,
                action=action,
                location=location,
                description=description,
            )

        # 添加风格提示
        style_hint = "cinematic"
        if "紧张" in fragment.description or "恐惧" in fragment.description:
            style_hint = "suspense, dramatic lighting"
        elif "开心" in fragment.description or "微笑" in fragment.description:
            style_hint = "warm, bright lighting"

        # 构建完整提示词
        full_prompt = f"{prompt_text}, {style_hint}, high quality, 4K"

        # 截断到合理长度
        # if len(full_prompt) > self.config.max_prompt_length:
        #     full_prompt = full_prompt[:self.config.max_prompt_length - 3] + "..."

        # 创建提示词对象
        prompt = AIVideoPrompt(
            fragment_id=fragment.id,
            prompt=full_prompt,
            negative_prompt=self.config.default_negative_prompt,
            duration=fragment.duration,
            seed=self.config.video_seed,
            main_character=character or None,
            model=self.config.video_model,
            style=style_hint,
            requires_special_attention=fragment.requires_special_attention,
            camera=build_camera_control(full_prompt, fragment.shot_type),
        )
        if cue_list:
            prompt.audio = self._build_audio(fragment, cue_list, language)
        return prompt

    @staticmethod
    def _strip_cue_text(
        text: str, cues: list[AIAudioDialogueCue], language: str
    ) -> str:
        """画面提示词不保留台词原文，改为说话动作描述。"""
        cleaned = str(text or "")
        replacement = "正在说话" if language == "zh" else "speaking"
        for cue in cues:
            cue_text = str(getattr(cue, "text", "") or "").strip()
            if not cue_text or cue_text not in cleaned:
                continue
            for quoted in (f"「{cue_text}」", f"“{cue_text}”", f'"{cue_text}"'):
                cleaned = cleaned.replace(quoted, replacement)
            cleaned = cleaned.replace(cue_text, replacement)
        return cleaned

    @staticmethod
    def _build_audio(
        fragment: VideoFragment,
        cues: list[AIAudioDialogueCue],
        language: str,
    ) -> AIAudioPrompt:
        audio_id = (
            f"audio{fragment.id[4:]}"
            if fragment.id.startswith("frag_")
            else f"audio_{fragment.id}"
        )
        base_prompt = "环境底噪" if language == "zh" else "ambient room tone"
        audio = AIAudioPrompt(
            audio_id=audio_id,
            prompt=base_prompt,
            model_type=AudioModelType.XTTSv2,
            voice_type=AudioVoiceType.CHARACTER_DIALOGUE,
            dialogue_language="en" if language == "en" else "zh",
            duration_seconds=fragment.duration,
        )
        audio = apply_dialogue_cues(audio, cues)
        return enforce_audio_dialogue_consistency(audio, cues, language)

    def _resolve_shot_type(self, fragment: VideoFragment) -> ShotType:
        """结构化景别优先，缺失或非法时再按描述推断。"""
        raw = str(getattr(fragment, "shot_type", "") or "").strip()
        if raw:
            try:
                return ShotType(raw)
            except ValueError:
                pass
        return self._infer_shot_type(fragment.description or "")

    def _infer_shot_type(self, description: str) -> ShotType:
        """从描述推断镜头类型"""
        description_lower = (description or "").lower()

        if "特写" in description_lower or ShotType.CLOSE_UP.value in description_lower:
            return ShotType.CLOSE_UP
        elif (
            "全景" in description_lower or ShotType.WIDE_SHOT.value in description_lower
        ):
            return ShotType.WIDE_SHOT
        else:
            return ShotType.MEDIUM_SHOT
