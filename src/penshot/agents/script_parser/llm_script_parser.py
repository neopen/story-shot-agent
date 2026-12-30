"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: llm_script_parser.py
@Description: LLM 剧本解析智能体实现
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/9 21:23
"""

import json
import re
from typing import Any

from penshot.agents.base.base_llm_agent import BaseLLMAgent
from penshot.agents.common.tools.json_parser_tool import parse_json_response
from penshot.agents.script_parser.base_script_parser import BaseScriptParser
from penshot.agents.script_parser.dialogue_recovery import (
    restore_spoken_dialogues,
)
from penshot.agents.script_parser.scene_metadata import fill_scene_metadata
from penshot.config.ai_config import AIConfig
from penshot.core.domain.dialogue_cues import find_spoken_quotes
from penshot.core.domain.quality_models import (
    QualityRepairParams,
)
from penshot.core.domain.script_models import ElementType, ParsedScript, ScriptType
from penshot.logger import debug, error, info, warning


class LLMScriptParser(BaseScriptParser, BaseLLMAgent):
    AGENT_NAME = "script_parser"
    MIN_AGENT_MAX_TOKENS = 8192

    def __init__(self, llm_client, config: AIConfig):
        """
        初始化剧本解析智能体

        Args:
            llm_client: 语言模型实例（推荐GPT-4o）
        """
        BaseScriptParser.__init__(self)
        BaseLLMAgent.__init__(self, llm_client, config)
        self.config = config

        self.system_prompts = {
            ScriptType.NATURAL_LANGUAGE: self._get_natural_language_prompt(),
            ScriptType.STANDARD_SCRIPT: self._get_standard_script_prompt(),
            ScriptType.AI_STORYBOARD: self._get_ai_storyboard_prompt(),
            ScriptType.STRUCTURED_SCENE: self._get_structured_scene_prompt(),
            ScriptType.DIALOGUE_ONLY: self._get_dialogue_only_prompt(),
            "default": self._get_default_prompt(),
        }

    def parser(
        self,
        script_text: Any,
        script_format: ScriptType,
        repair_params: QualityRepairParams | None,
        historical_context: dict[str, Any] | None,
    ) -> ParsedScript | None:
        """
        优化版剧本解析函数
        将整段中文剧本转换为结构化动作序列

        Args:
            script_text: 原始剧本文本
            script_format: 原始剧本类型
            repair_params: 修复参数
            historical_context: 历史上下文（来自记忆模块）

        Returns:
            结构化的剧本动作序列
        """
        # 构建针对格式的系统提示词
        system_prompt = self.system_prompts.get(
            script_format, self.system_prompts["default"]
        )

        # 构建修复提示
        repair_hint = ""
        if repair_params and repair_params.fix_needed and repair_params.issue_types:
            issue_details = repair_params.format_issue_details()
            detail_text = (
                "\n                    - 具体问题:\n"
                + "\n".join(f"                      - {line}" for line in issue_details)
                if issue_details
                else ""
            )
            repair_hint = f"""
                【重要：修复要求】
                    之前的解析存在以下问题：
                    - 问题类型: {", ".join(repair_params.issue_types)}
                    - 修复建议: {json.dumps(repair_params.suggestions, ensure_ascii=False) if repair_params.suggestions else "无"}{detail_text}

                    请逐条核查上述问题并调整解析策略，避免再次出现相同问题。
                """

        # 构建历史上下文提示
        history_hint = ""
        if historical_context:
            history_hint = self._build_history_hint(historical_context)

        # 构建用户提示词
        prompt_template = self._build_user_prompt(script_text, script_format)

        user_prompt = prompt_template.format(
            script_text=script_text, repair_hint=repair_hint, history_hint=history_hint
        )

        debug(f"AI系统提示词（摘要）: {system_prompt[:150]}...")
        debug(f"AI用户提示词（摘要）: {user_prompt[:150]}...")

        # 调用LLM
        parsed_data = self._call_llm_parse_with_retry(system_prompt, user_prompt)

        # 转换为模型对象
        parsed_script = self._build_parsed_script(parsed_data)

        # 用规则场景边界补齐原文行号与标题标记
        parsed_script = fill_scene_metadata(parsed_script, script_text)

        # 后处理
        parsed_script = self.post_process(parsed_script)
        recovered = restore_spoken_dialogues(parsed_script)
        if recovered:
            info(f"从动作/场景文本恢复 {recovered} 条口头对白")
            parsed_script = self.post_process(parsed_script)

        # 自检与自反思：把结构问题反馈给模型，让其反复核查并修正
        parsed_script = self._self_reflect_parse(
            parsed_script=parsed_script,
            script_text=script_text,
            system_prompt=system_prompt,
            base_user_prompt=user_prompt,
        )
        if not parsed_script.scenes and str(script_text or "").strip():
            raise RuntimeError("LLM 剧本解析未产出任何场景，拒绝返回空结果")

        # 验证结果
        if not self.validate_parsed_result(parsed_script):
            warning("剧本解析结果可能存在问题")

        return parsed_script

    def _self_reflect_parse(
        self,
        parsed_script: ParsedScript,
        script_text: str,
        system_prompt: str,
        base_user_prompt: str,
        max_rounds: int = 2,
    ) -> ParsedScript:
        """剧本解析自检自反思：将结构问题放回上下文让模型重新修正。"""
        current = parsed_script
        last_error: str | None = None
        for round_idx in range(1, max_rounds + 1):
            issues = self._collect_structure_issues(current, script_text)
            if not issues and not last_error:
                return current

            warning(
                f"剧本解析自检发现 {len(issues)} 个结构问题，"
                f"开始第 {round_idx} 轮自反思修正: {'；'.join(issues[:5])}"
            )
            feedback = "\n".join(f"- {issue}" for issue in issues[:15])
            error_feedback = (
                f"\n\n上一轮修正输出无法通过校验，请务必避免同样错误：{last_error}"
                if last_error
                else ""
            )
            reflection_prompt = (
                f"{base_user_prompt}\n\n"
                "【自检反思：请逐条核查并修正以下问题】\n"
                f"{feedback}{error_feedback}\n\n"
                "修正要求：\n"
                "1. 重新输出完整、合法的 JSON，保持原有剧情、角色和台词内容不丢失；\n"
                "2. scenes 中每一项都必须是合法场景（id 为 scene_001、scene_002 递增，location 有效）；\n"
                "3. 不要把 element 对象直接放进 scenes，元素必须放在对应场景的 elements 数组内；\n"
                "4. 每个场景的 elements 数组不能为空，元素 id 使用 elem_XXX 递增编号；\n"
                "5. 数组字段（visual_cues、appears_in、key_traits 等）必须输出为 JSON 数组，不能输出字符串；\n"
                "6. elements 中出现的 character / target_character 必须都能在 characters 列表中找到对应角色；\n"
                "7. 原文中的口头对白必须输出为 type=dialogue 元素（含单字回答如“好。”），"
                "便利贴、纸条、标语等书面文字不得作为对白。"
            )
            try:
                reflected_data = self._call_llm_parse_with_retry(
                    system_prompt, reflection_prompt
                )
                if not isinstance(reflected_data, dict):
                    last_error = "模型未返回 JSON 对象"
                    warning(f"第 {round_idx} 轮自反思未返回有效 JSON，保留上一轮结果")
                    continue
                candidate = self._build_parsed_script(reflected_data)
                candidate = fill_scene_metadata(candidate, script_text)
                recovered = restore_spoken_dialogues(candidate)
                if recovered:
                    info(f"自反思结果恢复 {recovered} 条口头对白")
                candidate = self.post_process(candidate)
            except Exception as exc:
                # 不直接放弃：把校验错误继续放回上下文，让下一轮模型修正
                last_error = str(exc)
                warning(
                    f"第 {round_idx} 轮自反思输出校验失败，将携带错误信息进入下一轮: {exc}"
                )
                continue

            last_error = None
            candidate_issues = self._collect_structure_issues(candidate, script_text)
            if len(candidate_issues) <= len(issues):
                current = candidate
            if not candidate_issues:
                info(f"剧本解析自反思修正成功（第 {round_idx} 轮）")
                return current
            warning(
                f"第 {round_idx} 轮自反思后仍存在 {len(candidate_issues)} 个结构问题: "
                f"{'；'.join(candidate_issues[:5])}"
            )

        remaining = self._collect_structure_issues(current, script_text)
        if remaining:
            warning(
                f"剧本解析自反思结束后仍存在 {len(remaining)} 个结构问题: "
                f"{'；'.join(remaining[:5])}"
            )
        return current

    @staticmethod
    def _collect_structure_issues(
        parsed_script: ParsedScript, script_text: str | None = None
    ) -> list[str]:
        """检查解析结果的结构合法性，作为自反思反馈输入。"""
        issues: list[str] = []
        if not parsed_script.scenes:
            return ["未解析出任何场景（scenes 为空）"]

        character_names = {
            str(character.name).strip()
            for character in (parsed_script.characters or [])
            if getattr(character, "name", None)
        }
        seen_element_ids: set[str] = set()
        dialogue_count = 0
        for scene in parsed_script.scenes:
            scene_id = str(scene.id or "").strip()
            if not re.fullmatch(r"scene_\d+", scene_id):
                issues.append(
                    f"场景 id '{scene_id}' 不合法，应为 scene_XXX 格式（疑似把元素当成场景）"
                )
            location = str(scene.location or "").strip()
            if not location or location.lower() == "none":
                issues.append(f"场景 {scene_id} 缺少有效的 location")
            if not scene.elements:
                issues.append(f"场景 {scene_id} 没有任何 elements（场景内容为空）")
            for element in scene.elements:
                elem_id = str(element.id or "").strip()
                if not re.fullmatch(r"elem_\d+", elem_id):
                    issues.append(
                        f"场景 {scene_id} 中的元素 id '{elem_id}' 不合法，应为 elem_XXX 格式"
                    )
                elif elem_id in seen_element_ids:
                    issues.append(f"元素 id '{elem_id}' 重复出现")
                else:
                    seen_element_ids.add(elem_id)
                if element.type == ElementType.DIALOGUE:
                    dialogue_count += 1
                for field_name in ("character", "target_character"):
                    ref_name = str(getattr(element, field_name, None) or "").strip()
                    if ref_name and ref_name not in character_names:
                        issues.append(
                            f"场景 {scene_id} 的元素 {elem_id} 引用了未登记角色 "
                            f"'{ref_name}'，请补充到 characters 列表"
                        )
        if (
            script_text
            and dialogue_count == 0
            and bool(find_spoken_quotes(script_text))
        ):
            issues.append(
                "原文包含口头对白，但 elements 中没有任何 dialogue 元素；"
                "请把口头引语拆分为 type=dialogue，便利贴/纸条等书面文字保留为动作或场景"
            )
        return issues

    def _build_history_hint(self, historical_context: dict[str, Any]) -> str:
        """构建历史上下文提示"""
        if not historical_context:
            return ""

        hints = []

        # 1. 常见问题模式
        common_hint = self._get_common_issues_hint(historical_context, "解析问题")
        if common_hint:
            hints.append(common_hint)

        # 2. 历史统计信息
        historical_stats = historical_context.get("historical_stats")
        if historical_stats and isinstance(historical_stats, dict):
            avg_completeness = historical_stats.get("completeness_score", 0)
            if avg_completeness < 0.6:
                hints.append(
                    f"历史解析平均完整度较低({avg_completeness:.0%})，请提高解析质量。"
                )
            elif avg_completeness < 0.8:
                hints.append(
                    f"历史解析平均完整度为{avg_completeness:.0%}，请关注关键字段识别。"
                )

        # 3. 最近策略建议
        recent_strategy = historical_context.get("recent_strategy")
        if recent_strategy and isinstance(recent_strategy, dict):
            strategy_hint = recent_strategy.get("suggestion") or recent_strategy.get(
                "strategy"
            )
            if strategy_hint:
                hints.append(f"参考最近成功策略: {strategy_hint}")

        if not hints:
            return ""

        return "\n".join(
            ["", "【历史参考信息】", *[f"  - {hint}" for hint in hints], ""]
        )

    def _get_default_prompt(self) -> str:
        """获取默认系统提示词"""
        return self._get_prompt_template("script_parser_system")

    def _get_natural_language_prompt(self) -> str:
        """自然语言描述的系统提示词"""
        return self._get_default_prompt() + self._get_prompt_template(
            "natural_language_script"
        )

    def _get_standard_script_prompt(self) -> str:
        """标准剧本格式的系统提示词"""
        return self._get_default_prompt() + self._get_prompt_template(
            "screenplay_format_script"
        )

    def _get_ai_storyboard_prompt(self) -> str:
        """AI分镜脚本的系统提示词"""
        return self._get_default_prompt() + self._get_prompt_template(
            "ai_storyboard_script"
        )

    def _get_structured_scene_prompt(self) -> str:
        """结构化场景描述的系统提示词"""
        return self._get_default_prompt() + self._get_prompt_template(
            "structured_scene_script"
        )

    def _get_dialogue_only_prompt(self) -> str:
        """纯对话剧本的系统提示词"""
        return self._get_default_prompt() + self._get_prompt_template(
            "dialogue_only_script"
        )

    def _build_user_prompt(self, text: str, format_type: ScriptType) -> str:
        """构建用户提示词"""
        # format_instructions = {
        #     ScriptType.NATURAL_LANGUAGE: "这是一个自然语言描述的剧本，请从中提取结构化信息。",
        #     ScriptType.STANDARD_SCRIPT: "这是一个标准格式的剧本，请按照剧本格式规范解析。",
        #     ScriptType.AI_STORYBOARD: "这是一个AI生成的分镜脚本，请解析镜头描述。",
        #     ScriptType.STRUCTURED_SCENE: "这是一个结构化场景描述，请提取各部分的详细信息。",
        #     ScriptType.DIALOGUE_ONLY: "这是一个纯对话剧本，请补充推断的场景和动作信息。"
        # }
        # instruction = format_instructions.get(format_type, "请解析以下剧本内容：")

        return self._get_prompt_template("script_parser_user")

    def _parse_llm_response(self, ai_response: str) -> dict[str, Any]:
        """解析AI返回的JSON响应"""
        try:
            parsed_result = parse_json_response(ai_response)

            # 验证基本结构
            required_sections = ["scenes", "characters"]
            for section in required_sections:
                if section not in parsed_result:
                    warning(f" AI响应缺少{section}部分")
                    parsed_result[section] = []

            return parsed_result

        except json.JSONDecodeError as e:
            error(f" AI返回了无效的JSON: {e}")
            # 如果无法提取JSON，返回空结构
            return {"scenes": [], "characters": []}
