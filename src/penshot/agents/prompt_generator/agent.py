"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: prompt_converter_agent.py
@Description: 提示词转换智能体
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/18 14:23
"""

import hashlib
import json
import time
from typing import Any

from penshot.agents.base.base_models import AgentMode, parse_model_name
from penshot.agents.base.base_repairable_agent import BaseRepairableAgent
from penshot.agents.base.repair_outcome import record_repair_outcome
from penshot.agents.prompt_generator.prompt_converter_factory import (
    PromptConverterFactory,
)
from penshot.agents.prompt_generator.scene_prompt_realign import (
    apply_scene_prompt_realignment,
)
from penshot.agents.prompt_generator.style_prompt_repair import (
    is_style_issue,
    normalize_instruction_lens,
    repair_prompt_contradiction,
    repair_prompt_styles,
    repair_style_from_codes,
)
from penshot.agents.storyboard_generator.video_splitter_models import FragmentSequence
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.camera_builder import (
    normalize_instructions_shot_phrases,
    normalize_prompt_shot_phrase,
    repair_motion_conflict,
    strip_conflicting_static_phrases,
)
from penshot.core.domain.consistency_contract import (
    GlobalConsistencyContract,
)
from penshot.core.domain.dialogue_cues import (
    enforce_audio_dialogue_consistency,
    extract_spoken_prompt_quotes,
    strip_spoken_dialogue_from_prompt,
)
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.prompt_length import shorten_prompt_to_limit
from penshot.core.domain.prompt_sanitize import strip_character_id_tokens
from penshot.core.domain.quality_models import (
    BasicViolation,
    IssueType,
    RuleType,
    SeverityLevel,
)
from penshot.core.domain.script_models import ParsedScript
from penshot.core.domain.style_anchors import (
    build_style_prefix,
    build_style_text,
)
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.logger import debug, error, info, warning
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.providers.model_adapter.capability_registry import (
    get_capability,
    list_model_names,
)
from penshot.providers.model_adapter.quality_gate import (
    apply_silhouette_constraints_to_prompt,
)
from penshot.utils.log_utils import print_log_exception
from penshot.utils.str_count_utils import count_prompt_length

# 提示词修复器可自动处理的 issue_code；其余问题必须标记为人工处理
_PROMPT_REPAIR_AUTO_CODES = frozenset(
    {
        "PROMPT_EMPTY",
        "PROMPT_MISSING",
        "PROMPT_TOO_LONG",
        "PROMPT_TOO_SHORT",
        "PROMPT_TRUNCATED",
        "PROMPT_INCOMPLETE",
        "TEXT_TRUNCATED",
        # 风格问题由确定性收敛处理：未收敛时转人工，不计入自动修复覆盖率
        "NEGATIVE_PROMPT_MISSING",
        "NEGATIVE_PROMPT_INSUFFICIENT",
        "AUDIO_PROMPT_MISSING",
        "AUDIO_MISSING",
        "AUDIO_DURATION_MISMATCH",
        "AUDIO_DIALOGUE_STRAY",
        "AUDIO_DIALOGUE_CUE_MISMATCH",
        "PROMPT_SHOT_PHRASE_CONFLICT",
        "PROMPT_SILHOUETTE_CONFLICT",
        "PROMPT_CONTRADICTORY",
        "STYLE_LIGHTING_CONFLICT",
        "APPEARANCE_ANCHOR_POLLUTED",
        RuleType.CAMERA_MOTION_PROMPT_MISMATCH.code,
        RuleType.SHOT_TYPE_PROMPT_MISMATCH.code,
    }
)


_PROMPT_RULE_UNSUPPORTED_CODES = frozenset(
    {
        "AUDIO_BGM_MISSING",
        "AUDIO_SFX_MISSING",
    }
)


def supports_prompt_rule_repair(code: str) -> bool:
    """判断 convert_prompt 规则码是否有确定性修复策略，避免无执行器空转。"""
    return str(code or "").strip().upper() not in _PROMPT_RULE_UNSUPPORTED_CODES


class PromptConverterAgent(BaseRepairableAgent[AIVideoInstructions, FragmentSequence]):
    """提示指令转换器"""

    def __init__(self, llm, config: ShotConfig | None):
        """
        初始化分镜生成智能体

        Args:
            llm: 语言模型实例
            config: 配置
        """
        super().__init__()
        self.llm = llm
        self.config = config or {}
        if self.config.enable_llm:
            self.converter = PromptConverterFactory.create_converter(
                AgentMode.LLM, config, llm
            )
        else:
            self.converter = PromptConverterFactory.create_converter(
                AgentMode.RULE, config
            )

        # 历史记录
        self.convert_history = []
        self.last_instructions = None

        # 历史上下文相关变量
        self._common_issue_patterns: dict[str, int] = {}
        self._focus_on_prompt_quality: bool = False
        self._focus_on_audio_quality: bool = False
        self._focus_on_style_consistency: bool = False
        self._need_extra_validation: bool = False

        # 修复阶段复用的剧本场景来源（T-102 地点重写需要计划地点）
        self.parsed_script: ParsedScript | None = None

    def process(
        self, fragment_sequence: FragmentSequence, parsed_script: ParsedScript
    ) -> AIVideoInstructions | None:
        """
        处理提示词转换

        直接使用 self.current_repair_params 和 self.current_historical_context
        """
        # 使用历史上下文优化策略
        if self.current_historical_context:
            debug("使用历史上下文优化提示词转换")

            # 根据历史问题调整转换策略
            if self._focus_on_prompt_quality:
                debug("启用提示词质量增强模式")
            if self._focus_on_audio_quality:
                debug("启用音频质量增强模式")
            if self._focus_on_style_consistency:
                debug("启用风格一致性增强模式")

        return self.prompt_process(fragment_sequence, parsed_script)

    def repair_result(
        self,
        instructions: AIVideoInstructions,
        issues: list[BasicViolation],
        fragment_sequence: FragmentSequence,
    ) -> AIVideoInstructions:
        """实现基类的修复方法"""
        return self.repair_prompts(instructions, issues, fragment_sequence)

    def detect_issues(
        self, instructions: AIVideoInstructions, fragment_sequence: FragmentSequence
    ) -> list[BasicViolation]:
        return self.detect_prompt_issues(instructions, fragment_sequence)

    def _on_historical_context_applied(self) -> None:
        """历史上下文应用后的自定义处理"""
        if not self.current_historical_context:
            return

        insights = self.get_historical_insights()

        # 使用基类方法获取高频问题
        high_freq_issues = {
            str(key).strip().upper(): value
            for key, value in (insights.get("high_freq_issues") or {}).items()
        }

        if "PROMPT_TOO_LONG" in high_freq_issues:
            info("根据历史经验，提示词过长问题频繁，将加强长度控制")
            self._focus_on_prompt_quality = True

        if "PROMPT_TOO_SHORT" in high_freq_issues:
            info("根据历史经验，提示词过短问题频繁，将加强描述完整性")
            self._focus_on_prompt_quality = True

        if "PROMPT_TRUNCATED" in high_freq_issues:
            info("根据历史经验，提示词截断问题频繁，将确保输出完整性")
            self._focus_on_prompt_quality = True

        if "STYLE_INCONSISTENT" in high_freq_issues:
            info("根据历史经验，风格不一致问题频繁，将加强风格统一")
            self._focus_on_style_consistency = True

        if (
            "AUDIO_PROMPT_MISSING" in high_freq_issues
            or "AUDIO_PROMPT_TOO_SHORT" in high_freq_issues
        ):
            info("根据历史经验，音频提示词问题频繁，将加强音频生成质量")
            self._focus_on_audio_quality = True

        # 根据质量等级调整
        if self.should_use_enhanced_validation():
            info("启用增强验证模式，将更严格检查提示词质量")
            self._need_extra_validation = True

        # 使用基类方法安全获取统计信息
        historical_stats = self.current_historical_context.get("historical_stats")
        if historical_stats and isinstance(historical_stats, dict):
            avg_prompt_length = historical_stats.get("avg_prompt_length", 0)
            prompt_count = historical_stats.get("prompt_count", 1)
            audio_count = historical_stats.get("audio_prompt_count", 0)
            audio_count_ratio = audio_count / max(prompt_count, 1)

            if avg_prompt_length:
                debug(
                    f"历史转换统计: 平均提示词长度={avg_prompt_length:.0f}, 音频覆盖率={audio_count_ratio:.0%}"
                )

            if (
                avg_prompt_length
                and avg_prompt_length > self.config.prompt_length_max_threshold * 0.8
            ):
                self._focus_on_prompt_quality = True
                debug("历史平均提示词长度偏高，将优先控制长度")

            if audio_count_ratio < 0.5:
                self._focus_on_audio_quality = True
                debug("历史音频覆盖率偏低，将加强音频生成")

        # 使用基类方法安全获取成功模式
        successful_patterns = self.current_historical_context.get("successful_patterns")
        if successful_patterns:
            debug(
                f"已加载 {len(successful_patterns) if isinstance(successful_patterns, list) else 1} 条成功模式"
            )

    def process_with_style_consistency(
        self,
        fragment_sequence: FragmentSequence,
        parsed_script: ParsedScript,
        contract: GlobalConsistencyContract,
    ) -> AIVideoInstructions | None:
        """带风格一致性的提示词生成"""

        instructions = self.prompt_process(fragment_sequence, parsed_script)

        if not instructions or not contract:
            return instructions

        # 应用风格锚点
        style_anchor = contract.style_anchor
        if style_anchor:
            provenance = getattr(contract, "style_anchor_provenance", None)
            # 一次渲染同时产出前缀与 fragment.style（FR-025），避免两处各自声明风格/打光
            style_text = build_style_text(style_anchor, provenance)
            style_prefix = f"[Style: {style_text}]" if style_text else ""

            for fragment in instructions.fragments:
                if style_prefix and style_prefix not in fragment.prompt:
                    fragment.prompt = f"{style_prefix} {fragment.prompt}"
                if style_text:
                    fragment.style = style_text

        # 注入角色外观锚点（同一角色在跨片段使用契约中的统一外观）
        self._apply_character_anchors(instructions, fragment_sequence, contract)

        return instructions

    def _build_style_prefix(self, genre: str, style_desc: str) -> str:
        """构建英文风格前缀（保持旧签名，内部复用统一风格构建器）"""
        return build_style_prefix({"genre": genre, "description": style_desc})

    def _apply_character_anchors(
        self,
        instructions: AIVideoInstructions,
        fragment_sequence: FragmentSequence,
        contract: GlobalConsistencyContract,
    ) -> None:
        """按片段主角色注入契约中的外观锚点，保证跨片段外观一致"""
        # 建立 fragment_id -> 主角色 映射（rule 切片路径会写入 main_character）
        character_by_fragment: dict[str, str] = {}
        for frag in fragment_sequence.fragments:
            notes = frag.continuity_notes or {}
            if isinstance(notes, dict):
                character_by_fragment[frag.id] = notes.get("main_character") or ""

        for prompt in instructions.fragments:
            character = character_by_fragment.get(prompt.fragment_id, "")
            anchor_suffix = self._build_character_anchor_suffix(character, contract)
            if anchor_suffix and anchor_suffix not in prompt.prompt:
                prompt.prompt = f"{prompt.prompt} {anchor_suffix}"

    @staticmethod
    def _build_character_anchor_suffix(
        character: str, contract: GlobalConsistencyContract
    ) -> str:
        """构建角色外观锚点后缀；无角色或契约无锚点时返回空串"""
        if not character:
            return ""
        characters = getattr(contract, "characters", {}) or {}
        char_contract = characters.get(character)
        if not char_contract:
            return ""
        anchors = getattr(char_contract, "appearance_anchors", {}) or {}
        parts = [f"{key}: {value}" for key, value in anchors.items() if value]
        if not parts:
            return ""
        return f"[Character consistency: {character}, {'; '.join(parts)}]"

    def prompt_process(
        self, fragment_sequence: FragmentSequence, parsed_script: ParsedScript
    ) -> AIVideoInstructions | None:
        """视频片段转换提示词"""
        debug("开始视频转换提示词")

        historical_context = self.current_historical_context
        repair_params = self.current_repair_params

        # 记录历史上下文信息
        if historical_context:
            debug(
                f"历史上下文已加载: 常见问题模式={len(historical_context.get('common_issues', []))}种"
            )

            # 使用历史上下文优化解析策略
            common_issues = historical_context.get("common_issues")
            if common_issues:
                debug(f"加载了 {len(common_issues)} 条常见问题模式，用于优化提示词生成")

            historical_stats = historical_context.get("historical_stats")
            if historical_stats:
                debug(
                    f"历史转换统计: 平均完整度={historical_stats.get('completeness_score', 0)}"
                )

            successful_patterns = historical_context.get("successful_patterns")
            if successful_patterns:
                debug(
                    f"加载了 {len(successful_patterns) if isinstance(successful_patterns, list) else 1} 条成功模式"
                )

        # 记录转换尝试
        attempt = len(self.convert_history) + 1
        self.convert_history.append({"attempt": attempt, "timestamp": time.time()})
        self.parsed_script = parsed_script

        try:
            # 调用转换器 - 传递历史上下文
            instructions = self.converter.convert(
                fragment_sequence,
                parsed_script,
                repair_params,
                historical_context,  # 传递历史上下文
            )

            if not instructions:
                error("提示词转换失败")
                return None

            debug(f"提示词转换完成，指令数: {len(instructions.fragments)}")

            # 清除模型误写入的示例 character_id/角色ID，避免角色锚点污染
            sanitized_fragments = 0
            for fragment in instructions.fragments:
                cleaned, removed = strip_character_id_tokens(fragment.prompt or "")
                if removed and cleaned != fragment.prompt:
                    fragment.prompt = cleaned
                    sanitized_fragments += 1
            if sanitized_fragments:
                info(f"已清除 {sanitized_fragments} 个片段中误写的角色ID参数")

            lens_changes = normalize_instruction_lens(instructions)
            if lens_changes:
                info(f"已统一全片镜头语言: {len(lens_changes)} 项调整")

            # 统计提示词长度
            prompt_lengths = [len(f.prompt) for f in instructions.fragments]
            debug(
                f"提示词长度统计: 平均={sum(prompt_lengths) / len(prompt_lengths):.0f}, "
                f"最小={min(prompt_lengths)}, 最大={max(prompt_lengths)}"
            )

            # 记录音频提示词统计
            audio_count = sum(1 for f in instructions.fragments if f.audio)
            debug(f"音频提示词生成: {audio_count}/{len(instructions.fragments)}个片段")

            # 地点重写（FR-098）：以镜头计划场景为准收敛提示词地点短语；
            # 汇总与跳过明细由 apply_scene_prompt_realignment 统一输出
            apply_scene_prompt_realignment(
                instructions, fragment_sequence.fragments, parsed_script
            )

            # 风格确定性收敛（T-115）：修复参数含风格问题码时，以契约风格统一
            # 提示词前缀并移除冲突风格短语，不再只依赖再次调用 LLM 收敛
            if repair_params and repair_params.fix_needed:
                style_result = repair_style_from_codes(
                    instructions, repair_params.issue_codes or []
                )
                if style_result.actions:
                    info(
                        f"确定性风格收敛: 目标风格={style_result.target_style}，"
                        f"调整片段数={len(style_result.actions)}"
                    )

            # 记录修复历史
            if repair_params and repair_params.fix_needed:
                if not hasattr(instructions, "metadata"):
                    instructions.metadata = {}
                if "repair_history" not in instructions.metadata:
                    instructions.metadata["repair_history"] = []
                instructions.metadata["repair_history"].append(
                    {
                        "timestamp": time.time(),
                        "repair_params": {
                            "issue_types": repair_params.issue_types,
                            "suggestions": repair_params.suggestions,
                        },
                    }
                )

            self._apply_video_seed(instructions, parsed_script)
            self.last_instructions = instructions
            return instructions

        except LLMBudgetExceeded:
            raise
        except Exception as e:
            print_log_exception()
            error(f"视频转换提示词异常: {e}")
            return None

    def _apply_video_seed(
        self, instructions: AIVideoInstructions, parsed_script: ParsedScript
    ) -> None:
        """为所有片段补齐固定 seed：显式配置优先，否则按剧本内容派生稳定值"""
        if not instructions or not instructions.fragments:
            return

        config = getattr(self, "config", None)
        seed = getattr(config, "video_seed", None)
        if seed is None and parsed_script is not None:
            try:
                if hasattr(parsed_script, "model_dump"):
                    payload = parsed_script.model_dump()
                else:
                    payload = parsed_script.dict()
                # 排除解析时间/统计等易变字段，保证同一剧本重复运行得到同一 seed
                for volatile_key in ("metadata", "stats"):
                    payload.pop(volatile_key, None)
                serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
                seed = int(
                    hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:8], 16
                ) % (2**31 - 1)
            except Exception as e:
                debug(f"派生视频 seed 失败，保持为空: {e}")
                return

        for fragment in instructions.fragments:
            if fragment.seed is None:
                fragment.seed = seed

    def detect_prompt_issues(
        self, instructions: AIVideoInstructions, fragment_sequence: FragmentSequence
    ) -> list[BasicViolation]:
        """
        检测提示词转换中的问题 - 供质量审查节点调用

        Args:
            instructions: 生成的提示词指令
            fragment_sequence: 原始片段序列

        Returns:
            问题列表
        """
        issues = []

        if not instructions or not instructions.fragments:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.PROMPT_MISSING,
                    severity=SeverityLevel.ERROR,
                    source_node=PipelineNode.CONVERT_PROMPT,
                    suggestion="请检查片段序列是否正确",
                )
            )
            return issues

        prompts = instructions.fragments

        # 1. 检查提示词为空
        for prompt in prompts:
            if not prompt.prompt or not prompt.prompt.strip():
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.PROMPT_EMPTY,
                        severity=SeverityLevel.ERROR,
                        fragment_id=prompt.fragment_id,
                        source_node=PipelineNode.CONVERT_PROMPT,
                        suggestion="为片段添加描述性提示词",
                    )
                )

        # 2. 检查提示词长度
        for prompt in prompts:
            prompt_length = count_prompt_length(prompt.prompt)

            if prompt_length > self.config.prompt_length_max_threshold:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.PROMPT_TOO_LONG,
                        issue_value=prompt_length,
                        standard_value=self.config.prompt_length_max_threshold,
                        severity=SeverityLevel.WARNING,
                        fragment_id=prompt.fragment_id,
                        source_node=PipelineNode.CONVERT_PROMPT,
                        suggestion=f"将提示词缩短到{self.config.max_prompt_length}单词以内",
                    )
                )
            elif prompt_length < self.config.prompt_length_min_threshold:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.PROMPT_TOO_SHORT,
                        issue_value=prompt_length,
                        standard_value=self.config.prompt_length_min_threshold,
                        severity=SeverityLevel.WARNING,
                        fragment_id=prompt.fragment_id,
                        source_node=PipelineNode.CONVERT_PROMPT,
                        suggestion=f"添加更多描述性内容，至少{self.config.min_prompt_length}个单词",
                    )
                )

        # 3. 检查提示词截断
        for prompt in prompts:
            if prompt.prompt.endswith("...") or prompt.prompt.endswith("…"):
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.PROMPT_TRUNCATED,
                        severity=SeverityLevel.MAJOR,
                        fragment_id=prompt.fragment_id,
                        source_node=PipelineNode.CONVERT_PROMPT,
                        suggestion="检查提示词是否完整，确保没有被截断",
                    )
                )

        # 4. 检查风格一致性
        styles = set()
        for prompt in prompts:
            if prompt.style:
                styles.add(prompt.style)
        if len(styles) > 3:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.STYLE_INCONSISTENT,
                    issue_value=len(styles),
                    standard_value=3,
                    severity=SeverityLevel.MODERATE,
                    source_node=PipelineNode.CONVERT_PROMPT,
                    suggestion="统一使用1-2种视觉风格保持连贯性",
                )
            )

        # 5. 检查负面提示词
        for prompt in prompts:
            if not prompt.negative_prompt or len(prompt.negative_prompt.strip()) < 10:
                negative_len = (
                    len(prompt.negative_prompt.strip()) if prompt.negative_prompt else 0
                )
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.NEGATIVE_PROMPT_MISSING,
                        issue_value=negative_len,
                        standard_value=10,
                        severity=SeverityLevel.INFO,
                        fragment_id=prompt.fragment_id,
                        source_node=PipelineNode.CONVERT_PROMPT,
                        suggestion="添加负面提示词避免生成不良内容",
                    )
                )

        # 6. 检查音频提示词
        for prompt in prompts:
            if prompt.audio:
                audio = prompt.audio
                # 检查音频提示词长度
                if len(audio.prompt) < 10:
                    issues.append(
                        BasicViolation.create_violation(
                            rule_type=RuleType.AUDIO_PROMPT_TOO_SHORT,
                            issue_value=len(audio.prompt),
                            standard_value=10,
                            severity=SeverityLevel.WARNING,
                            fragment_id=prompt.fragment_id,
                            source_node=PipelineNode.CONVERT_PROMPT,
                            suggestion="添加更详细的音频描述",
                        )
                    )
                # 检查音频时长
                if (
                    audio.duration_seconds
                    and abs(audio.duration_seconds - prompt.duration) > 0.5
                ):
                    issues.append(
                        BasicViolation.create_violation(
                            rule_type=RuleType.AUDIO_DURATION_MISMATCH,
                            issue_value=audio.duration_seconds,
                            standard_value=prompt.duration,
                            severity=SeverityLevel.MAJOR,
                            fragment_id=prompt.fragment_id,
                            source_node=PipelineNode.CONVERT_PROMPT,
                            suggestion="调整音频时长使其与视频片段匹配",
                        )
                    )
            else:
                # 检查是否应该有音频提示词（基于原始片段是否有对话）
                if self._should_have_audio(prompt.fragment_id, fragment_sequence):
                    issues.append(
                        BasicViolation.create_violation(
                            rule_type=RuleType.AUDIO_PROMPT_MISSING,
                            severity=SeverityLevel.MODERATE,
                            fragment_id=prompt.fragment_id,
                            source_node=PipelineNode.CONVERT_PROMPT,
                            suggestion="检查片段是否包含对话，为有对话的片段生成音频提示词",
                        )
                    )

        # 7. 检查模型支持（以能力注册表为准：路由产出的 kling_3/runway_gen4 均为已注册模型）
        for prompt in prompts:
            model_name = str(prompt.model or "").strip()
            if get_capability(model_name) is not None or parse_model_name(model_name):
                continue
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.MODEL_UNSUPPORTED,
                    issue_value=model_name,
                    standard_value=self.config.video_model,
                    severity=SeverityLevel.WARNING,
                    fragment_id=prompt.fragment_id,
                    source_node=PipelineNode.CONVERT_PROMPT,
                    suggestion=f"使用已注册模型: {', '.join(sorted(list_model_names()))}",
                )
            )

        return issues

    def _should_have_audio(
        self, fragment_id: str, fragment_sequence: FragmentSequence
    ) -> bool:
        """判断片段是否应该有音频提示词"""
        for fragment in fragment_sequence.fragments:
            if fragment.id == fragment_id:
                # 检查片段是否有对话相关的元素
                if hasattr(fragment, "metadata") and fragment.metadata:
                    element_ids = fragment.metadata.get("element_ids", [])
                    if element_ids:
                        # 这里需要检查是否有对话类型，简化处理
                        return True
                # 检查连续性注释中是否有角色
                if fragment.continuity_notes.get("main_character"):
                    return True
                break
        return False

    def repair_prompts(
        self,
        instructions: AIVideoInstructions,
        issues: list[BasicViolation],
        fragment_sequence: FragmentSequence,
    ) -> AIVideoInstructions:
        """
        根据问题列表修复提示词 - 供质量审查节点调用

        Args:
            instructions: 待修复的提示词指令
            issues: 检测到的问题列表
            fragment_sequence: 原始片段序列

        Returns:
            修复后的提示词指令
        """
        info(f"开始修复提示词，发现{len(issues)}个问题")

        for issue in issues:
            debug(
                f"  提示词问题: issue_code={issue.issue_code}, issue_desc={issue.issue_desc[:50]}, fragment_id={issue.fragment_id}"
            )

        # 记录原始状态
        original_stats = {
            "prompt_count": len(instructions.fragments),
            "avg_prompt_length": sum(len(p.prompt) for p in instructions.fragments)
            / len(instructions.fragments)
            if instructions.fragments
            else 0,
            "audio_count": sum(1 for p in instructions.fragments if p.audio),
        }

        repair_actions = []

        # 问题分类 - 使用 issue_type 进行主分类，更精确和类型安全
        empty_issues = [
            i for i in issues if i.issue_code in ["PROMPT_EMPTY", "PROMPT_MISSING"]
        ]
        length_issues = [
            i
            for i in issues
            if i.issue_type == IssueType.PROMPT
            and i.issue_code in ["PROMPT_TOO_LONG", "PROMPT_TOO_SHORT"]
        ]
        truncated_issues = [
            i
            for i in issues
            if i.issue_type == IssueType.TRUNCATION
            or i.issue_code
            in ["PROMPT_TRUNCATED", "PROMPT_INCOMPLETE", "TEXT_TRUNCATED"]
        ]
        style_issues = [i for i in issues if is_style_issue(i)]
        negative_issues = [
            i
            for i in issues
            if i.issue_code
            in ["NEGATIVE_PROMPT_MISSING", "NEGATIVE_PROMPT_INSUFFICIENT"]
        ]
        audio_issues = [i for i in issues if i.issue_type == IssueType.AUDIO]

        # 创建片段ID到原始片段的映射
        fragment_map = {f.id: f for f in fragment_sequence.fragments}

        # ========== 1. 修复空提示词 ==========
        if empty_issues:
            for issue in empty_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                prompt = self._find_prompt(instructions, fragment_id)
                if not prompt:
                    continue

                # 从原始片段获取描述
                if fragment_id in fragment_map:
                    fragment = fragment_map[fragment_id]
                    prompt.prompt = fragment.description or "视频片段"
                    repair_actions.append(
                        f"从片段补充提示词: {fragment_id} -> {prompt.prompt[:50]}..."
                    )

        # ========== 2. 修复长度问题 ==========
        if length_issues:
            for issue in length_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                prompt = self._find_prompt(instructions, fragment_id)
                if not prompt:
                    continue

                prompt_length = count_prompt_length(prompt.prompt)
                if (
                    "过长" in (issue.issue_desc or "")
                    or issue.issue_code == "PROMPT_TOO_LONG"
                ) and prompt_length > self.config.prompt_length_max_threshold:
                    shortened = shorten_prompt_to_limit(
                        prompt.prompt, self.config.prompt_length_max_threshold
                    )
                    if shortened != prompt.prompt:
                        prompt.prompt = shortened
                        repair_actions.append(
                            f"缩短过长提示词: {fragment_id} {prompt_length} -> {count_prompt_length(prompt.prompt)} 个词元"
                        )

                elif (
                    "过短" in (issue.issue_desc or "")
                    and prompt_length < self.config.prompt_length_min_threshold
                ):
                    # 扩展提示词
                    if fragment_id in fragment_map:
                        fragment = fragment_map[fragment_id]
                        extension = (
                            f"，{fragment.description}"
                            if fragment.description
                            else "，高清画质"
                        )
                        prompt.prompt = prompt.prompt + extension
                        repair_actions.append(
                            f"扩展过短提示词: {fragment_id} {prompt_length} -> {count_prompt_length(prompt.prompt)} 个单词"
                        )

        # ========== 3. 修复截断问题 ==========
        if truncated_issues:
            for issue in truncated_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                prompt = self._find_prompt(instructions, fragment_id)
                if not prompt:
                    continue

                # 移除末尾的截断标记
                original_prompt = prompt.prompt
                cleaned_prompt = original_prompt.rstrip(".").rstrip("…").strip()

                # 检查是否还有不完整的标点
                if cleaned_prompt and cleaned_prompt[-1] in [
                    "，",
                    "、",
                    "；",
                    "：",
                    ",",
                    ";",
                    ":",
                ]:
                    cleaned_prompt = cleaned_prompt[:-1]

                # 尝试从原始片段补全（如果有对话）
                if fragment_id in fragment_map:
                    fragment = fragment_map[fragment_id]
                    # 检查是否有被截断的对话
                    if fragment.description and "说" in fragment.description:
                        # 提取完整对话
                        import re

                        dialogue_match = re.search(
                            r'[‘"「](.+?)[’"」]', fragment.description
                        )
                        if dialogue_match:
                            full_dialogue = dialogue_match.group(1)
                            if full_dialogue not in cleaned_prompt:
                                cleaned_prompt = f"{cleaned_prompt} '{full_dialogue}'"

                if cleaned_prompt != original_prompt:
                    prompt.prompt = cleaned_prompt
                    repair_actions.append(
                        f"修复截断: {fragment_id} ({len(original_prompt)} -> {len(cleaned_prompt)}字符)"
                    )

                    # 额外记录原始截断问题
                    if not hasattr(instructions, "_truncation_fixes"):
                        instructions._truncation_fixes = []
                    instructions._truncation_fixes.append(
                        {
                            "fragment_id": fragment_id,
                            "original_length": len(original_prompt),
                            "fixed_length": len(cleaned_prompt),
                            "was_truncated": True,
                        }
                    )

        # ========== 4. 修复风格不一致（确定性收敛，不依赖再次调用 LLM） ==========
        style_resolved: list[Any] = []
        if style_issues:
            # 与风格前缀同源（FR-025）：以多数片段的契约风格为目标，
            # 统一 [Style: ...] 前缀并移除冲突风格短语
            style_result = repair_prompt_styles(instructions, style_issues)
            repair_actions.extend(style_result.actions)
            repair_actions.extend(normalize_instruction_lens(instructions))
            style_resolved = style_result.resolved
            if not style_result.target_style:
                warning("未找到可用风格来源，风格问题直接转人工处理，不再重试")
            else:
                info(
                    f"确定性风格收敛: 目标风格={style_result.target_style}，"
                    f"收敛问题={len(style_result.resolved)}个，"
                    f"未收敛问题={len(style_result.unresolved)}个"
                )

        # ========== 5. 修复负面提示词 ==========
        if negative_issues:
            default_negative = (
                self.config.default_negative_prompt or "low quality, blurry, distorted"
            )
            for prompt in instructions.fragments:
                if (
                    not prompt.negative_prompt
                    or len(prompt.negative_prompt.strip()) < 10
                ):
                    prompt.negative_prompt = default_negative
                    repair_actions.append(f"添加负面提示词: {prompt.fragment_id}")

        # ========== 6. 修复音频问题 ==========
        if audio_issues:
            for issue in audio_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                prompt = self._find_prompt(instructions, fragment_id)
                if not prompt:
                    continue

                if (
                    issue.issue_type == IssueType.AUDIO
                    and "MISSING" in (issue.issue_code or "").upper()
                ):
                    # 创建默认音频提示词
                    from penshot.core.domain.prompt_converter_models import (
                        AIAudioPrompt,
                        AudioModelType,
                        AudioVoiceType,
                    )

                    prompt.audio = AIAudioPrompt(
                        audio_id=f"audio{fragment_id[4:]}",
                        prompt=f"音频片段，时长{prompt.duration}秒",
                        model_type=AudioModelType.XTTSv2,
                        voice_type=AudioVoiceType.CHARACTER_DIALOGUE,
                        duration_seconds=prompt.duration,
                    )
                    repair_actions.append(f"创建默认音频提示词: {fragment_id}")

                elif "DURATION_MISMATCH" in (issue.issue_code or "").upper():
                    # 修复音频时长
                    if prompt.audio:
                        prompt.audio.duration_seconds = prompt.duration
                        repair_actions.append(
                            f"修复音频时长: {fragment_id} -> {prompt.duration}s"
                        )

        # ========== 7. 修复运镜冲突（按提示词具体短语收敛 camera.motion） ==========
        unresolved_motion: list[Any] = []
        motion_issues = [
            i
            for i in issues
            if i.issue_code == RuleType.CAMERA_MOTION_PROMPT_MISMATCH.code
        ]
        for issue in motion_issues:
            fragment_id = issue.fragment_id
            prompt = (
                self._find_prompt(instructions, fragment_id) if fragment_id else None
            )
            if prompt is None or prompt.camera is None:
                unresolved_motion.append(issue)
                continue
            before_prompt = prompt.prompt
            repaired = repair_motion_conflict(prompt.prompt, prompt.camera.motion)
            if repaired is not None:
                prompt.camera.motion, detail = repaired
                repair_actions.append(f"{fragment_id} {detail}")
            cleaned, removed_markers = strip_conflicting_static_phrases(
                prompt.prompt, prompt.camera.motion
            )
            if cleaned != prompt.prompt:
                prompt.prompt = cleaned
                repair_actions.append(
                    f"{fragment_id} 移除与运镜冲突的静止描述"
                    f"（{'/'.join(removed_markers)}）"
                )
            if repaired is None and cleaned == before_prompt:
                unresolved_motion.append(issue)

        # ========== 8. 修复景别表述（确定性归一，与审计共用映射表） ==========
        shot_type_issues = [
            i for i in issues if i.issue_code == RuleType.SHOT_TYPE_PROMPT_MISMATCH.code
        ]
        for issue in shot_type_issues:
            fragment_id = issue.fragment_id
            prompt = (
                self._find_prompt(instructions, fragment_id) if fragment_id else None
            )
            if prompt is None or prompt.camera is None:
                continue
            shot_type = (
                prompt.camera.source_shot_type or prompt.camera.shot_type or ""
            ).strip()
            updated, applied = normalize_prompt_shot_phrase(prompt.prompt, shot_type)
            if applied is None or updated == prompt.prompt:
                continue
            prompt.prompt = updated
            repair_actions.append(
                f"归一景别表述: {fragment_id} -> {applied}（camera.shot_type={shot_type}）"
            )

        # ========== 8.5 对白绑定/残留台词确定性收敛 ==========
        dialogue_audio_issues = [
            i
            for i in issues
            if i.issue_code in {"AUDIO_DIALOGUE_STRAY", "AUDIO_DIALOGUE_CUE_MISMATCH"}
        ]
        for issue in dialogue_audio_issues:
            fragment_id = issue.fragment_id
            prompt = (
                self._find_prompt(instructions, fragment_id) if fragment_id else None
            )
            if prompt is None:
                continue
            language = (
                getattr(prompt.audio, "dialogue_language", "zh")
                if prompt.audio
                else "zh"
            ) or "zh"
            cues = list(getattr(prompt.audio, "dialogue_cues", None) or [])
            if prompt.audio is not None:
                updated_audio = enforce_audio_dialogue_consistency(
                    prompt.audio,
                    cues,
                    language,
                )
                if updated_audio.prompt != prompt.audio.prompt:
                    prompt.audio = updated_audio
                    repair_actions.append(
                        f"收敛音频对白: {fragment_id} 仅保留本片段 dialogue_cues"
                    )
            if issue.issue_code != "AUDIO_DIALOGUE_STRAY":
                continue
            value = issue.issue_value if isinstance(issue.issue_value, dict) else {}
            nested = value.get("issue_value")
            if "unexpected_quotes" not in value and isinstance(nested, dict):
                value = nested
            target_quotes = [
                str(quote).strip()
                for quote in (value.get("unexpected_quotes") or [])
                if str(quote).strip()
            ]
            if not target_quotes:
                target_quotes = extract_spoken_prompt_quotes(prompt.prompt or "", cues)
            if not target_quotes:
                continue
            cleaned = strip_spoken_dialogue_from_prompt(
                prompt.prompt or "", target_quotes, cues
            )
            if cleaned != prompt.prompt:
                prompt.prompt = cleaned
                repair_actions.append(f"移除视频提示词台词: {fragment_id}")

        # ========== 8.55 提示词内部矛盾确定性收敛（互斥光照） ==========
        unresolved_contradiction: list[Any] = []
        contradiction_issues = [
            i
            for i in issues
            if i.issue_code in {"PROMPT_CONTRADICTORY", "STYLE_LIGHTING_CONFLICT"}
        ]
        for issue in contradiction_issues:
            fragment_id = issue.fragment_id
            prompt = (
                self._find_prompt(instructions, fragment_id) if fragment_id else None
            )
            if prompt is None:
                unresolved_contradiction.append(issue)
                continue
            value = issue.issue_value if isinstance(issue.issue_value, dict) else {}
            nested = value.get("issue_value")
            if "source_excerpt" not in value and isinstance(nested, dict):
                value = nested
            source_excerpt = str(value.get("source_excerpt") or "")
            repaired_contradiction = repair_prompt_contradiction(
                prompt.prompt or "", source_excerpt
            )
            if repaired_contradiction is None:
                unresolved_contradiction.append(issue)
                continue
            updated, removed, kept = repaired_contradiction
            if updated == prompt.prompt:
                unresolved_contradiction.append(issue)
                continue
            prompt.prompt = updated
            repair_actions.append(
                f"消解提示词矛盾: {fragment_id} 移除 {', '.join(removed)}"
                f"（保留 {kept} 光照）"
            )

        # ========== 8.6 剪影降级提示词确定性收敛 ==========
        silhouette_issues = [
            i for i in issues if i.issue_code == "PROMPT_SILHOUETTE_CONFLICT"
        ]
        for issue in silhouette_issues:
            fragment_id = issue.fragment_id
            prompt = (
                self._find_prompt(instructions, fragment_id) if fragment_id else None
            )
            if prompt is None:
                continue
            if apply_silhouette_constraints_to_prompt(prompt):
                repair_actions.append(f"移除剪影片段面部/服装细节: {fragment_id}")

        # ========== 8.7 移除提示词中的示例角色 ID 污染 ==========
        anchor_issues = [
            i for i in issues if i.issue_code == "APPEARANCE_ANCHOR_POLLUTED"
        ]
        for issue in anchor_issues:
            fragment_id = issue.fragment_id
            prompt = (
                self._find_prompt(instructions, fragment_id) if fragment_id else None
            )
            if prompt is None:
                continue
            cleaned, removed = strip_character_id_tokens(prompt.prompt or "")
            if removed and cleaned != prompt.prompt:
                prompt.prompt = cleaned
                repair_actions.append(
                    f"移除角色ID污染: {fragment_id}（{', '.join(removed)}）"
                )

        # ========== 9. 全局景别兜底归一（长度截断等修复可能删除开头景别） ==========
        for change in normalize_instructions_shot_phrases(instructions):
            repair_actions.append(
                f"归一景别表述: {change['fragment_id']} -> {change['applied_phrase']}"
                f"（camera.shot_type={change['shot_type']}）"
            )

        # ========== 10. 地点重写（以镜头计划场景为准） ==========
        apply_scene_prompt_realignment(
            instructions,
            fragment_sequence.fragments,
            getattr(self, "parsed_script", None),
        )
        for record in instructions.metadata.get("scene_prompt_realigned") or []:
            repair_actions.append(
                f"地点重写: {record['fragment_id']} {record['from']} -> {record['to']}"
            )

        # ========== 11. 更新统计信息 ==========
        new_stats = {
            "prompt_count": len(instructions.fragments),
            "avg_prompt_length": sum(len(p.prompt) for p in instructions.fragments)
            / len(instructions.fragments)
            if instructions.fragments
            else 0,
            "audio_count": sum(1 for p in instructions.fragments if p.audio),
        }

        # 记录修复历史
        if not hasattr(instructions, "metadata"):
            instructions.metadata = {}
        if "repair_history" not in instructions.metadata:
            instructions.metadata["repair_history"] = []

        instructions.metadata["repair_history"].append(
            {
                "timestamp": time.time(),
                "actions": repair_actions,
                "issue_count": len(issues),
                "original_stats": original_stats,
                "new_stats": new_stats,
                "fixed_issues": len(repair_actions),
            }
        )

        info(f"提示词修复完成，执行了{len(repair_actions)}个修复操作")
        if repair_actions:
            debug(f"修复操作详情: {repair_actions[:10]}")
        record_repair_outcome(
            instructions.metadata,
            "提示词转换",
            issues,
            repair_actions,
            auto_codes=_PROMPT_REPAIR_AUTO_CODES,
            manual_issues=[*unresolved_motion, *unresolved_contradiction],
            resolved_issues=style_resolved,
        )

        return instructions

    def _find_prompt(
        self, instructions: AIVideoInstructions, fragment_id: str
    ) -> AIVideoPrompt | None:
        """根据片段ID查找提示词"""
        for prompt in instructions.fragments:
            if prompt.fragment_id == fragment_id:
                return prompt
        return None
