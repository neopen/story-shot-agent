"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: script_parser_agent.py
@Description: 剧本解析智能体，将整段中文剧本转换为结构化动作序列
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/10 - 2025/11
"""

import re
import time

from penshot.agents.base.base_llm_agent import LLMTruncationError
from penshot.agents.base.base_models import AgentMode
from penshot.agents.base.base_repairable_agent import BaseRepairableAgent
from penshot.agents.base.repair_outcome import record_repair_outcome
from penshot.agents.script_parser.dialogue_recovery import (
    restore_spoken_dialogues,
)
from penshot.agents.script_parser.llm_script_parser import LLMScriptParser
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.character_names import is_non_entity_character
from penshot.core.domain.consistency_contract import (
    CharacterContract,
    GlobalConsistencyContract,
    SceneContract,
)
from penshot.core.domain.quality_models import (
    BasicViolation,
    IssueType,
    RuleType,
    SeverityLevel,
)
from penshot.core.domain.script_models import (
    CharacterInfo,
    CharacterType,
    ElementType,
    ParsedScript,
    SceneInfo,
    ScriptType,
)
from penshot.core.domain.style_anchors import (
    infer_style_anchor_with_provenance,
)
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.logger import debug, info, warning
from penshot.providers.llm_budget import LLMBudgetExceeded

from .rule_script_parser import RuleScriptParser


def _scene_number(scene: SceneInfo, fallback: int) -> int:
    """从 SceneInfo.id（如 scene_001）提取场景序号，失败则退回顺序号"""
    scene_id = getattr(scene, "id", "") or ""
    digits = "".join(ch for ch in scene_id if ch.isdigit())
    return int(digits) if digits else fallback


def _scene_characters(scene: SceneInfo) -> list[str]:
    """从场景元素的 character 字段提取出场角色（去重保序）"""
    names: list[str] = []
    for element in getattr(scene, "elements", []) or []:
        name = getattr(element, "character", None)
        if name and name not in names:
            names.append(name)
    return names


def _scene_props_index(global_metadata: object) -> dict[str, dict[str, str]]:
    """把 global_metadata.key_props 归一化为“场景ID -> {道具名: 状态}”"""
    index: dict[str, dict[str, str]] = {}
    for prop in getattr(global_metadata, "key_props", None) or []:
        name = str(getattr(prop, "name", "") or "").strip()
        if not name:
            continue
        state = str(
            getattr(prop, "description", "") or getattr(prop, "color", "") or "present"
        ).strip()
        for scene_id in getattr(prop, "appears_in", None) or []:
            index.setdefault(str(scene_id), {})[name] = state
    return index


def _character_outfit_index(global_metadata: object) -> dict[str, dict[str, str]]:
    """把 global_metadata.character_outfits 归一化为“角色名 -> 结构化服装”

    结构化服装是外观锚点的优先来源（FR-001），自由文本只在缺失时回退（FR-002）。
    """
    index: dict[str, dict[str, str]] = {}
    for outfit in getattr(global_metadata, "character_outfits", None) or []:
        name = str(getattr(outfit, "character", "") or "").strip()
        if not name:
            continue
        record = {
            field_name: value
            for field_name in ("description", "color", "style", "material")
            if (value := str(getattr(outfit, field_name, "") or "").strip())
        }
        if record:
            index[name] = record
    return index


def build_contract_from_parsed(
    parsed_script: ParsedScript,
    script_id: str | None = None,
    contract: GlobalConsistencyContract | None = None,
) -> GlobalConsistencyContract:
    """从 ParsedScript 构建全局一致性契约（纯函数，不触发 LLM / 磁盘 IO）

    契约填充逻辑从 ``ScriptParserAgent.process_with_contract`` 原样抽取，
    供解析链路与离线校准脚本共用，确保召回查询所依赖的契约与生产一致。

    Args:
        parsed_script: 剧本解析结果
        script_id: 剧本ID（新建契约时用于生成默认 ID）
        contract: 既有契约；传入时在原契约上追加填充

    Returns:
        填充后的全局一致性契约
    """
    # 创建或更新契约
    if contract is None:
        contract = GlobalConsistencyContract(
            script_id=script_id or f"script_{int(time.time())}",
            task_id=script_id or f"task_{int(time.time())}",
        )

    # 全局元数据：道具用于场景契约，服装用于外观锚点
    global_metadata = getattr(parsed_script, "global_metadata", None)
    props_index = _scene_props_index(global_metadata)

    # 从解析结果填充契约（适配当前 SceneInfo / ParsedScript 模型）
    for index, scene in enumerate(parsed_script.scenes, start=1):
        scene_id = getattr(scene, "id", "")
        # 全局关键道具 + 元素级结构化道具都进入场景道具表
        scene_props = dict(props_index.get(scene_id, {}))
        for element in getattr(scene, "elements", None) or []:
            prop_object = getattr(element, "prop_object", None)
            if prop_object:
                scene_props.setdefault(prop_object, "present")
        scene_contract = SceneContract(
            scene_num=_scene_number(scene, index),
            location=getattr(scene, "location", None) or "unknown",
            time_of_day=getattr(scene, "time_of_day", None) or "day",
            weather=getattr(scene, "weather", None) or "clear",
            characters_in_scene=_scene_characters(scene),
            props_in_scene=scene_props,
            main_emotion="neutral",
        )
        contract.register_scene(scene_contract)

    # 结构化服装按角色建索引，供外观锚点优先使用
    outfit_index = _character_outfit_index(global_metadata)

    # 从角色描述中提取外观锚点，统一驱动后续片段中的角色外观
    for char in getattr(parsed_script, "characters", []) or []:
        name = getattr(char, "name", None)
        if not name:
            continue
        if is_non_entity_character(name):
            # 非实体描述仍登记为契约角色（避免镜头侧被判为未知角色），
            # 但不提取外观锚点，也没有可固定的视觉形象
            contract.characters.setdefault(name, CharacterContract(name=name))
            continue
        description = getattr(char, "description", None) or ""
        outfit = outfit_index.get(name)
        char_contract = contract.characters.get(name)
        if char_contract is None:
            # 场景元素未覆盖的剧本角色（如只出现在悬念/动作描写中）也必须登记，
            # 否则分镜校验会把剧本真实角色误判为契约外角色并空转修复
            char_contract = CharacterContract(name=name)
            contract.characters[name] = char_contract
        if description or outfit:
            char_contract._extract_appearance_features(description, outfit)

    # 提取风格锚点（ParsedScript 无 genre 字段，改用全局元数据与标题）
    if global_metadata is not None:
        notes = getattr(global_metadata, "continuity_notes", "") or ""
        if notes:
            # 原始中文连续性要点保留供审计，英文风格由 infer_style_anchor 归一化
            contract.set_style_anchor("source_notes", notes[:200])
        atmosphere = getattr(global_metadata, "audio_atmosphere", "") or ""
        if atmosphere and atmosphere != "neutral":
            contract.set_style_anchor("atmosphere", atmosphere)
    title = getattr(parsed_script, "title", None)
    if title:
        contract.set_style_anchor("title", title)

    # 推断六维风格锚点，并把来源/候选溯源一并写入契约（FR-029）
    anchor, provenance = infer_style_anchor_with_provenance(parsed_script)
    for key, value in anchor.items():
        contract.set_style_anchor(key, value)
    if provenance:
        contract.set_style_anchor_provenance(provenance)

    return contract


class ScriptParserAgent(BaseRepairableAgent[ParsedScript, str]):
    """优化版剧本解析智能体 - 支持工作流联动和修复"""

    def __init__(self, llm, config: ShotConfig | None):
        """
        初始化剧本解析智能体

        Args:
            llm: 语言模型实例（推荐GPT-4o）
            config: 配置
        """
        super().__init__()
        self.config = config or {}
        self.use_local_rules = self.config.use_local_rules  # 是否启用本地规则校验和补全

        self.script_parser = {
            AgentMode.LLM: LLMScriptParser(llm, self.config),
            AgentMode.RULE: RuleScriptParser(),
        }

        # 解析历史记录（用于修复）
        self.parsing_history = []
        self.last_parsed_script = None

    def process(
        self, script_text: str, knowledge_manager=None, script_id=None
    ) -> ParsedScript | None:
        """
        处理剧本解析

        Args:
            script_text: 原始剧本文本
            knowledge_manager: 知识管理器（可选）
            script_id: 剧本ID（可选）
        """
        parsed_script = self.parser_process(script_text)

        if parsed_script and knowledge_manager:
            try:
                knowledge_manager.add_parsed_script(parsed_script, script_id)
                info(f"剧本解析结果已存入知识库: {script_id}")
            except Exception as e:
                warning(f"存入知识库失败: {e}")

        return parsed_script

    def repair_result(
        self,
        parsed_script: ParsedScript,
        issues: list[BasicViolation],
        original_text: str | None = None,
    ) -> ParsedScript:
        return self.repair_script(parsed_script, issues, original_text)

    def detect_issues(
        self, parsed_script: ParsedScript, original_text: str
    ) -> list[BasicViolation]:
        return self.detect_parse_issues(parsed_script, original_text)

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

        if "SCENE_INSUFFICIENT" in high_freq_issues:
            info("根据历史经验，将加强场景识别")
            # 可以设置内部标志或调整提示词

        if "CHARACTER_MISSING" in high_freq_issues:
            info("根据历史经验，将加强角色识别")

        if "DIALOGUE_MISSING" in high_freq_issues:
            info("根据历史经验，将加强对话识别")

        # 根据质量等级调整
        if self.should_use_enhanced_validation():
            info("启用增强验证模式")

        # 使用基类方法安全获取统计信息
        historical_stats = self.current_historical_context.get("historical_stats")
        if historical_stats and isinstance(historical_stats, dict):
            avg_completeness = historical_stats.get("completeness_score", 0)
            if avg_completeness:
                debug(f"历史解析平均完整度: {avg_completeness:.0%}")

    def _on_repair_params_applied(self) -> None:
        """修复参数应用后的回调方法"""
        if not self.current_repair_params:
            return

        info(
            f"应用修复参数: {self.current_repair_params.issue_codes or self.current_repair_params.issue_types}"
        )

        # 可根据修复参数调整解析策略
        issue_codes = {
            str(code).strip().upper()
            for code in (self.current_repair_params.issue_codes or [])
        }
        if "SCENE_INSUFFICIENT" in issue_codes:
            self._focus_on_scene_detection = True
        if "CHARACTER_MISSING" in issue_codes:
            self._focus_on_character_detection = True

    def parser_process(self, script_text: str) -> ParsedScript | None:
        """
        优化版剧本解析函数
        将整段中文剧本转换为结构化动作序列

        Args:
            script_text: 原始剧本文本

        Returns:
            结构化的剧本动作序列
        """
        debug(f"开始解析剧本: {script_text[:100]}...")

        # 记录解析尝试
        attempt = len(self.parsing_history) + 1
        self.parsing_history.append({"attempt": attempt, "timestamp": time.time()})

        # 步骤1：识别格式
        format_type = self._detect_format(script_text)
        info(f"识别格式: {format_type.value}")

        # 步骤2：AI深度解析（如果提供了修复参数，传递给LLM）
        # debug(" 调用AI进行深度解析...")
        llm_fallback_info: dict[str, object] | None = None
        if not getattr(self.config, "enable_llm", True):
            # 未启用 LLM 时直接走规则解析，保证社区版最小安装可运行
            parsed_script = self.script_parser.get(AgentMode.RULE).parser(
                script_text,
                format_type,
                self.current_repair_params,
                self.current_historical_context,
            )
        else:
            try:
                info(
                    "通过 LLM 进行深度解析剧本中，此过程较慢，可能需要数分钟，请耐心等待...."
                )
                parsed_script = self.script_parser.get(AgentMode.LLM).parser(
                    script_text,
                    format_type,
                    self.current_repair_params,
                    self.current_historical_context,
                )
                llm_parser = self.script_parser.get(AgentMode.LLM)
                usage_meta = getattr(llm_parser, "last_llm_metadata", None) or {}
                parsed_script.metadata["llm_usage"] = dict(
                    usage_meta.get("usage") or {}
                )
                parsed_script.metadata["llm_usage_summary"] = (
                    llm_parser.get_llm_usage_summary()
                    if hasattr(llm_parser, "get_llm_usage_summary")
                    else {}
                )

                # 步骤3：规则校验和补全
                if self.use_local_rules:
                    info("使用本地规则校验和补全...")
                    # parsed_script = self.script_parser.get(ParserType.RULE_PARSER).parser(script_text,format_type)

            except LLMBudgetExceeded:
                raise
            except Exception as e:
                error_text = str(e)
                truncated = isinstance(e, LLMTruncationError) or any(
                    marker in error_text.lower()
                    for marker in (
                        "length limit was reached",
                        "finish_reason=length",
                        "truncated",
                        "截断",
                    )
                )
                warning(f"使用LLM 解析异常: {e!s}，尝试使用本地规则方式解析")
                parsed_script = self.script_parser.get(AgentMode.RULE).parser(
                    script_text,
                    format_type,
                    self.current_repair_params,
                    self.current_historical_context,
                )
                llm_fallback_info = {
                    "llm_parse_failed": True,
                    "fallback_parser": "RuleScriptParser",
                    "fallback_reason": (
                        "llm_output_truncated" if truncated else "llm_parse_error"
                    ),
                    "fallback_error_type": type(e).__name__,
                    "fallback_error": error_text[:500],
                }
                if truncated:
                    llm_fallback_info["truncated"] = True
                llm_parser = self.script_parser.get(AgentMode.LLM)
                if hasattr(llm_parser, "last_llm_metadata"):
                    llm_fallback_info["llm_usage"] = dict(
                        getattr(llm_parser, "last_llm_metadata", {}).get("usage") or {}
                    )
                if hasattr(llm_parser, "get_llm_usage_summary"):
                    llm_fallback_info["llm_usage_summary"] = (
                        llm_parser.get_llm_usage_summary()
                    )
                parsed_script.metadata.update(llm_fallback_info)
                parse_warnings = list(
                    parsed_script.metadata.get("parse_warnings") or []
                )
                parse_warnings.append(
                    "LLM 剧本解析失败，已降级为本地规则解析："
                    + ("输出被截断" if truncated else type(e).__name__)
                )
                parsed_script.metadata["parse_warnings"] = parse_warnings

        # 步骤4：质量评估 - 生成问题列表
        completeness_score, warnings, issues = self._evaluate_completeness(
            parsed_script, script_text
        )
        if llm_fallback_info:
            warnings.append(
                "LLM 解析失败并回退规则解析（"
                f"{llm_fallback_info.get('fallback_reason')}），解析置信度较低"
            )

        if warnings:
            warning(f"评估解析质量：{warnings}")

        # 步骤5：设置解析置信度
        parsing_confidence = self._calculate_confidence(parsed_script)

        parsed_script.stats.update(
            {
                "completeness_score": round(completeness_score, 2),
                "parsing_confidence": parsing_confidence,
                "parse_attempts": len(self.parsing_history),
            }
        )

        # 保存最后解析结果
        self.last_parsed_script = parsed_script

        info(f"解析完成！最终完整性评分: {completeness_score:.2f}/1.0")
        debug(f"   场景: {len(parsed_script.scenes)}个")
        debug(f"   角色: {len(parsed_script.characters)}个")
        debug(f"   节点: {parsed_script.stats.get('total_elements', 0)}个")
        debug(f"   发现问题: {len(issues)}个")

        return parsed_script

    def process_with_contract(
        self,
        script_text: str,
        knowledge_manager=None,
        script_id=None,
        contract: GlobalConsistencyContract = None,
    ) -> tuple[ParsedScript | None, GlobalConsistencyContract]:
        """带契约的剧本解析

        解析剧本后，从 ParsedScript 的真实结构（SceneInfo.id / elements、
        GlobalMetadata）填充全局一致性契约，供后续切镜/切片/提示词阶段消费。
        """

        parsed_script = self.parser_process(script_text)

        if not parsed_script:
            return None, contract

        contract = build_contract_from_parsed(
            parsed_script, script_id=script_id, contract=contract
        )

        # 保存到知识库（契约仅在内存中随状态传递）
        if knowledge_manager:
            try:
                knowledge_manager.add_parsed_script(parsed_script, script_id)
            except Exception as e:
                warning(f"存入知识库失败: {e}")

        return parsed_script, contract

    @staticmethod
    def build_contract_from_parsed(
        parsed_script: ParsedScript,
        script_id: str | None = None,
        contract: GlobalConsistencyContract | None = None,
    ) -> GlobalConsistencyContract:
        """从解析结果构建契约（兼容入口，逻辑见模块级同名函数）"""
        return build_contract_from_parsed(parsed_script, script_id, contract)

    @staticmethod
    def _scene_number(scene: SceneInfo, fallback: int) -> int:
        """从 SceneInfo.id（如 scene_001）提取场景序号，失败则退回顺序号"""
        return _scene_number(scene, fallback)

    @staticmethod
    def _scene_characters(scene: SceneInfo) -> list[str]:
        """从场景元素的 character 字段提取出场角色（去重保序）"""
        return _scene_characters(scene)

    @staticmethod
    def _count_scene_headers(text: str | None) -> int:
        """统计原文中的显式场景标题数量，用于判断场景缺失是否成立。"""
        if not text:
            return 0
        pattern = re.compile(
            r"^\s*(?:#+\s*|第[一二三四五六七八九十百零〇\d]+[场幕集]|"
            r"场景\s*\d+|内景|外景|INT\.|EXT\.)",
            re.IGNORECASE,
        )
        return sum(1 for line in text.splitlines() if pattern.match(line))

    def detect_parse_issues(
        self, parsed_script: ParsedScript, original_text: str
    ) -> list[BasicViolation]:
        """
        检测解析问题 - 供质量审查节点调用

        Args:
            parsed_script: 解析后的剧本
            original_text: 原始文本

        Returns:
            问题列表
        """
        issues = []

        # 1. 检查场景完整性
        if not parsed_script.scenes:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.SCENE_MISSING,
                    severity=SeverityLevel.ERROR,
                    source_node=PipelineNode.PARSE_SCRIPT,
                    suggestion="请检查剧本格式是否规范",
                )
            )
        elif (
            len(parsed_script.scenes) < 2
            and self._count_scene_headers(original_text) >= 2
        ):
            # 只有原文确实包含多个场景标题时才判定“场景数不足”；
            # 自然语言单场短剧本解析出 1 个场景是正常结果，不应反复触发修复。
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.SCENE_INSUFFICIENT,
                    severity=SeverityLevel.WARNING,
                    source_node=PipelineNode.PARSE_SCRIPT,
                    suggestion="原文包含多个场景标题，但解析结果场景数不足",
                )
            )

        # 2. 检查角色完整性
        if not parsed_script.characters:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.CHARACTER_MISSING,
                    severity=SeverityLevel.ERROR,
                    source_node=PipelineNode.PARSE_SCRIPT,
                    suggestion="剧本中需要包含角色信息",
                )
            )

        # 3. 检查对话提取
        dialogues = [
            e
            for s in parsed_script.scenes
            for e in s.elements
            if e.type == ElementType.DIALOGUE
        ]
        dialogue_indicators = ['"', "说", "道", "：", ":"]
        has_dialogue_in_original = any(
            ind in original_text for ind in dialogue_indicators
        )

        if has_dialogue_in_original and not dialogues:
            dialogue_anchor = next(
                (
                    element.id
                    for scene in parsed_script.scenes
                    for element in scene.elements
                    if getattr(element, "id", None)
                ),
                None,
            )
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.DIALOGUE_MISSING,
                    severity=SeverityLevel.MAJOR,
                    fragment_id=dialogue_anchor,
                    source_node=PipelineNode.PARSE_SCRIPT,
                    suggestion=(
                        "检查对话格式是否正确；若原文含口头引语，"
                        "应从动作/场景元素拆分为 DIALOGUE 元素并保留书面文字为非对白"
                    ),
                )
            )

        # 4. 检查动作提取
        actions = [
            e
            for s in parsed_script.scenes
            for e in s.elements
            if e.type == ElementType.ACTION
        ]
        action_verbs = ["走", "跑", "坐", "站", "拿", "看", "笑", "哭", "转身"]
        verb_count = sum(1 for verb in action_verbs if verb in original_text)

        if verb_count > 3 and len(actions) < verb_count * 0.3:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.ACTION_INSUFFICIENT,
                    severity=SeverityLevel.MODERATE,
                    source_node=PipelineNode.PARSE_SCRIPT,
                    suggestion="动作描述需要更明确的表述",
                )
            )

        # 5. 检查角色一致性
        char_names = [c.name for c in parsed_script.characters]
        for scene in parsed_script.scenes:
            for elem in scene.elements:
                if elem.character and elem.character not in char_names:
                    issues.append(
                        BasicViolation.create_violation(
                            rule_type=RuleType.CHARACTER_INCONSISTENT,
                            severity=SeverityLevel.MAJOR,
                            source_node=PipelineNode.PARSE_SCRIPT,
                            suggestion=f"请确保所有引用的角色都在characters列表中（当前引用：'{elem.character}'）",
                        )
                    )

        # ========== 新增：6. 检查时长合理性 ==========
        total_duration = sum(
            e.duration for s in parsed_script.scenes for e in s.elements
        )
        if total_duration > 0:
            # 检查是否有过短的片段
            short_elements = [
                e for s in parsed_script.scenes for e in s.elements if e.duration < 1.0
            ]
            if short_elements:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.ELEMENT_DURATION_TOO_SHORT,
                        severity=SeverityLevel.WARNING,
                        source_node=PipelineNode.PARSE_SCRIPT,
                        suggestion="每个元素时长应至少1秒",
                    )
                )

        # ========== 新增：7. 检查元素顺序 ==========
        for scene in parsed_script.scenes:
            sequences = [e.sequence for e in scene.elements]
            if sequences != sorted(sequences):
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.ELEMENT_SEQUENCE_WRONG,
                        severity=SeverityLevel.MODERATE,
                        source_node=PipelineNode.PARSE_SCRIPT,
                        suggestion="按剧情发展顺序排列元素",
                    )
                )

        # ========== 新增：8. 检查情感标注 ==========
        for scene in parsed_script.scenes:
            for elem in scene.elements:
                if elem.type == ElementType.DIALOGUE and (
                    not elem.emotion or elem.emotion == "neutral"
                ):
                    # 对话内容可能包含情感，但标注为中性
                    if any(
                        word in elem.content.lower()
                        for word in ["笑", "开心", "哭", "伤心", "怒", "生气"]
                    ):
                        issues.append(
                            BasicViolation.create_violation(
                                rule_type=RuleType.EMOTION_MISMATCH,
                                severity=SeverityLevel.INFO,
                                source_node=PipelineNode.PARSE_SCRIPT,
                                suggestion="根据对话内容标注正确的情感",
                            )
                        )

        # ========== 新增：9. 检查角色描述完整性 ==========
        for char in parsed_script.characters:
            if not char.description or len(char.description) < 5:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.CHARACTER_DESC_MISSING,
                        severity=SeverityLevel.WARNING,
                        source_node=PipelineNode.PARSE_SCRIPT,
                        suggestion=f"为角色'{char.name}'添加外貌、性格等描述信息",
                    )
                )

        return issues

    def repair_script(
        self,
        parsed_script: ParsedScript,
        issues: list[BasicViolation],
        original_text: str | None = None,
    ) -> ParsedScript:
        """
        根据问题列表修复剧本 - 供质量审查节点调用

        Args:
            parsed_script: 待修复的剧本
            issues: 检测到的问题列表
            original_text: 原始剧本文本（可选，用于参考）

        Returns:
            修复后的剧本
        """
        info(f"开始修复剧本，发现{len(issues)}个问题")

        for issue in issues:
            debug(
                f"  问题: issue_code={issue.issue_code}, issue_desc={issue.issue_desc[:50]}..."
            )

        # 记录原始状态用于对比
        original_stats = {
            "scene_count": len(parsed_script.scenes),
            "character_count": len(parsed_script.characters),
            "element_count": sum(len(s.elements) for s in parsed_script.scenes),
        }

        # 问题分类
        scene_issues = [i for i in issues if i.issue_type == IssueType.SCENE]
        character_issues = [i for i in issues if IssueType.CHARACTER == i.issue_type]
        dialogue_issues = [i for i in issues if IssueType.DIALOGUE == i.issue_type]
        action_issues = [i for i in issues if IssueType.ACTION == i.issue_type]
        format_issues = [i for i in issues if IssueType.FORMAT == i.issue_type]
        consistency_issues = [i for i in issues if IssueType.CONTINUITY == i.issue_type]

        # 记录修复操作
        repair_actions = []

        # ========== 1. 修复场景问题 ==========
        if scene_issues:
            # 检查是否需要创建默认场景
            if not parsed_script.scenes:
                default_scene = SceneInfo(
                    id="scene_001",
                    location="未指定地点",
                    description="默认场景（自动创建）",
                    time_of_day="未知",
                    weather="未知",
                    elements=[],
                )
                parsed_script.scenes.append(default_scene)
                repair_actions.append("创建默认场景")
                info("创建默认场景")

            # 检查场景数不足：不得凭段落伪造空场景（会产生无元素的幽灵场景，
            # 进而触发忠实度“场景未被覆盖”阻断），仅记录建议说明。
            elif len(parsed_script.scenes) < 2:
                info("场景数不足：不自动创建空场景，建议人工检查剧本结构")

        # ========== 2. 修复角色问题 ==========
        if character_issues:
            # 收集所有未定义的角色
            undefined_chars = set()
            for scene in parsed_script.scenes:
                for elem in scene.elements:
                    if elem.character and elem.character not in [
                        c.name for c in parsed_script.characters
                    ]:
                        undefined_chars.add(elem.character)

            # 为每个未定义角色创建默认角色
            for char_name in undefined_chars:
                # 根据名称推断性别
                gender = "未知"
                if "女" in char_name or "妹" in char_name or "姐" in char_name:
                    gender = "女"
                elif "男" in char_name or "哥" in char_name or "弟" in char_name:
                    gender = "男"

                new_char = CharacterInfo(
                    name=char_name,
                    gender=gender,
                    type=CharacterType.ADULT
                    if "孩" not in char_name
                    else CharacterType.CHILD,
                    role="配角",
                    description=f"自动创建的角色: {char_name}",
                    key_traits=[],
                )
                parsed_script.characters.append(new_char)
                repair_actions.append(f"创建缺失角色: {char_name}")
                info(f"创建缺失角色: {char_name}")

            # 检查是否有重复角色（名称相似）
            char_names = [c.name for c in parsed_script.characters]
            for i, name1 in enumerate(char_names):
                for j, name2 in enumerate(char_names[i + 1 :], i + 1):
                    # 简单相似度检查：一个包含另一个
                    if name1 in name2 or name2 in name1:
                        if len(name1) < len(name2) and name1 in name2:
                            # 可能是简称和全称，保留全称
                            repair_actions.append(
                                f"检测到相似角色: {name1} 和 {name2}，建议确认"
                            )

        # ========== 3. 修复对话问题 ==========
        if dialogue_issues:
            restored = restore_spoken_dialogues(parsed_script)
            if restored:
                repair_actions.append(f"从动作/场景文本恢复对白: {restored}条")
                info(f"从动作/场景文本恢复 {restored} 条口头对白")

            # 收集所有场景中的对话
            all_dialogues = []
            for scene in parsed_script.scenes:
                for elem in scene.elements:
                    if elem.type == ElementType.DIALOGUE:
                        all_dialogues.append(elem)

            # 检查对话是否缺少角色
            for elem in all_dialogues:
                if not elem.character:
                    # 尝试从内容推断角色
                    content = elem.content.lower()
                    for char in parsed_script.characters:
                        if char.name.lower() in content:
                            elem.character = char.name
                            repair_actions.append(f"为对话添加角色: {char.name}")
                            break
                    else:
                        # 无法推断，使用默认角色
                        if parsed_script.characters:
                            elem.character = parsed_script.characters[0].name
                            repair_actions.append(
                                f"为对话使用默认角色: {parsed_script.characters[0].name}"
                            )

            # 检查对话的情感标注
            for elem in all_dialogues:
                if not elem.emotion or elem.emotion == "neutral":
                    # 根据内容推断情感
                    content = elem.content.lower()
                    if any(word in content for word in ["笑", "开心", "高兴", "哈哈"]):
                        elem.emotion = "happy"
                        repair_actions.append(f"更新对话情感: {elem.id} -> happy")
                    elif any(word in content for word in ["哭", "伤心", "难过", "泪"]):
                        elem.emotion = "sad"
                        repair_actions.append(f"更新对话情感: {elem.id} -> sad")
                    elif any(word in content for word in ["怒", "生气", "骂", "恨"]):
                        elem.emotion = "angry"
                        repair_actions.append(f"更新对话情感: {elem.id} -> angry")

        # ========== 4. 修复动作问题 ==========
        if action_issues:
            # 收集所有动作
            all_actions = []
            for scene in parsed_script.scenes:
                for elem in scene.elements:
                    if elem.type == ElementType.ACTION:
                        all_actions.append(elem)

            # 检查动作是否缺少描述
            for elem in all_actions:
                if not elem.description or len(elem.description) < 10:
                    # 从content生成简单描述
                    if elem.content:
                        elem.description = f"动作: {elem.content}"
                        repair_actions.append(f"为动作添加描述: {elem.id}")

            # 检查动作强度
            for elem in all_actions:
                if elem.intensity == 0.5:  # 默认值
                    # 根据内容调整强度
                    content = elem.content.lower()
                    if any(word in content for word in ["猛", "用力", "剧烈", "爆发"]):
                        elem.intensity = 0.8
                        repair_actions.append(f"调整动作强度: {elem.id} -> 0.8")
                    elif any(word in content for word in ["轻轻", "缓缓", "慢慢"]):
                        elem.intensity = 0.3
                        repair_actions.append(f"调整动作强度: {elem.id} -> 0.3")

        # ========== 5. 修复格式问题 ==========
        if format_issues:
            # 统一ID格式
            for i, scene in enumerate(parsed_script.scenes, 1):
                if not scene.id.startswith("scene_"):
                    old_id = scene.id
                    scene.id = f"scene_{i:03d}"
                    repair_actions.append(f"统一场景ID: {old_id} -> {scene.id}")

                # 统一元素ID
                for j, elem in enumerate(scene.elements, 1):
                    if not elem.id.startswith("elem_"):
                        old_id = elem.id
                        elem.id = f"elem_{(i - 1) * 100 + j:03d}"
                        repair_actions.append(f"统一元素ID: {old_id} -> {elem.id}")

        # ========== 6. 修复一致性问题 ==========
        if consistency_issues:
            # 检查元素顺序是否合理
            for scene in parsed_script.scenes:
                # 按sequence排序
                scene.elements.sort(key=lambda x: x.sequence)

                # 检查sequence是否连续
                for j, elem in enumerate(scene.elements, 1):
                    if elem.sequence != j:
                        old_seq = elem.sequence
                        elem.sequence = j
                        repair_actions.append(
                            f"调整元素顺序: {elem.id} {old_seq} -> {j}"
                        )

            # 检查时长是否合理
            for scene in parsed_script.scenes:
                for elem in scene.elements:
                    if elem.duration < 1.0:
                        elem.duration = 2.0
                        repair_actions.append(f"调整过短时长: {elem.id} 1.0 -> 2.0")
                    elif elem.duration > 10.0:
                        elem.duration = 5.0
                        repair_actions.append(f"调整过长时长: {elem.id} -> 5.0")

        # ========== 7. 更新统计信息 ==========
        new_stats = {
            "scene_count": len(parsed_script.scenes),
            "character_count": len(parsed_script.characters),
            "element_count": sum(len(s.elements) for s in parsed_script.scenes),
            "dialogue_count": sum(
                1
                for s in parsed_script.scenes
                for e in s.elements
                if e.type == ElementType.DIALOGUE
            ),
            "action_count": sum(
                1
                for s in parsed_script.scenes
                for e in s.elements
                if e.type == ElementType.ACTION
            ),
        }

        # 记录修复历史
        if not hasattr(parsed_script, "metadata") or parsed_script.metadata is None:
            parsed_script.metadata = {}

        if "repair_history" not in parsed_script.metadata:
            parsed_script.metadata["repair_history"] = []

        parsed_script.metadata["repair_history"].append(
            {
                "timestamp": time.time(),
                "actions": repair_actions,
                "issue_count": len(issues),
                "original_stats": original_stats,
                "new_stats": new_stats,
                "fixed_issues": len(repair_actions),
            }
        )

        # 更新剧本的stats
        parsed_script.stats.update(
            {
                "total_elements": new_stats["element_count"],
                "total_duration": sum(
                    e.duration for s in parsed_script.scenes for e in s.elements
                ),
                "dialogue_count": new_stats["dialogue_count"],
                "action_count": new_stats["action_count"],
                "completeness_score": min(
                    1.0,
                    parsed_script.stats.get("completeness_score", 0)
                    + 0.1 * (len(repair_actions) > 0),
                ),
            }
        )

        info(f"修复完成，执行了{len(repair_actions)}个修复操作")
        if repair_actions:
            debug(f"修复操作详情: {repair_actions[:10]}")
        record_repair_outcome(
            parsed_script.metadata,
            "剧本解析",
            issues,
            repair_actions,
            auto_types={
                IssueType.SCENE.value,
                IssueType.CHARACTER.value,
                IssueType.DIALOGUE.value,
                IssueType.ACTION.value,
                IssueType.FORMAT.value,
                IssueType.CONTINUITY.value,
            },
        )

        return parsed_script

    def _detect_format(self, text: str) -> ScriptType:
        """识别剧本格式"""
        text_lower = text.lower()

        # 检查标准剧本格式标记
        if re.search(r"(INT\.|EXT\.|INT/EXT|内景|外景|场景\d+[:：])", text):
            return ScriptType.STANDARD_SCRIPT

        # 检查AI分镜格式
        if re.search(r"(镜头\d+|shot \d+|分镜\d+|画面描述[:：])", text_lower):
            return ScriptType.AI_STORYBOARD

        # 检查结构化场景
        if re.search(r"(场景[:：]|地点[:：]|时间[:：]|角色[:：])", text_lower):
            return ScriptType.STRUCTURED_SCENE

        # 检查纯对话
        dialogue_lines = re.findall(r"^[^:：]{1,20}[:：].+$", text, re.MULTILINE)
        if len(dialogue_lines) > len(text.split("\n")) * 0.7:  # 70%以上是对话行
            return ScriptType.DIALOGUE_ONLY

        # 检查是否主要是叙述性描述
        if len(re.findall(r"[。！？]", text)) > len(re.findall(r'[:："\']', text)):
            return ScriptType.NATURAL_LANGUAGE

        # 默认：混合格式
        return ScriptType.MIXED_FORMAT

    def _evaluate_completeness(
        self, script: ParsedScript, original_text: str
    ) -> tuple[float, list[str], list[BasicViolation]]:
        """评估解析完整性，返回评分、警告和问题列表"""
        warnings = []
        issues = []
        score_factors = []
        weights = {
            "scenes": 0.25,
            "characters": 0.25,
            "dialogues": 0.2,
            "actions": 0.2,
            "coverage": 0.1,
        }

        # 1. 场景完整性 (权重0.25)
        if not script.scenes:
            warnings.append("未识别到明确场景")
            issues.append(
                BasicViolation.create_violation(
                    RuleType.SCENE_MISSING,
                    severity=SeverityLevel.ERROR,
                )
            )
            scene_score = 0.0
        else:
            # 考虑场景数量和质量
            scene_count_score = min(1.0, len(script.scenes) / 3.0)
            # 检查场景描述质量
            scene_desc_score = sum(
                1 for s in script.scenes if s.description and len(s.description) > 10
            ) / max(len(script.scenes), 1)
            scene_score = (scene_count_score + scene_desc_score) / 2
        score_factors.append(scene_score * weights["scenes"])

        # 2. 角色完整性 (权重0.25)
        if not script.characters:
            warnings.append("未识别到明确角色")
            issues.append(
                BasicViolation.create_violation(
                    RuleType.CHARACTER_MISSING, severity=SeverityLevel.ERROR
                )
            )
            char_score = 0.0
        else:
            char_count_score = min(1.0, len(script.characters) / 2.0)
            char_desc_score = sum(
                1 for c in script.characters if c.description and len(c.description) > 5
            ) / max(len(script.characters), 1)
            char_score = (char_count_score + char_desc_score) / 2
        score_factors.append(char_score * weights["characters"])

        # 3. 对话完整性 (权重0.2)
        dialogues = [
            e
            for s in script.scenes
            for e in s.elements
            if e.type == ElementType.DIALOGUE
        ]
        dialogue_indicators = ['"', "说", "道", "：", ":"]
        has_dialogue_in_original = any(
            ind in original_text for ind in dialogue_indicators
        )

        if has_dialogue_in_original and not dialogues:
            warnings.append("对话提取可能不完整")
            issues.append(
                BasicViolation.create_violation(
                    RuleType.DIALOGUE_INSUFFICIENT,
                    issue_value=len(dialogues),
                    severity=SeverityLevel.MODERATE,
                )
            )
            dialogue_score = 0.3
        elif dialogues:
            # 对话数量合理性
            expected_dialogues = (
                original_text.count("说")
                + original_text.count("道")
                + original_text.count("：")
            )
            dialogue_score = min(1.0, len(dialogues) / max(expected_dialogues, 1))
        else:
            dialogue_score = 0.5
        score_factors.append(dialogue_score * weights["dialogues"])

        # 4. 动作完整性 (权重0.2)
        actions = [
            e for s in script.scenes for e in s.elements if e.type == ElementType.ACTION
        ]
        action_verbs = [
            "走",
            "跑",
            "坐",
            "站",
            "拿",
            "看",
            "笑",
            "哭",
            "转身",
            "点头",
            "摇头",
            "开门",
            "关门",
            "吃",
            "喝",
            "打",
            "跳",
            "飞",
            "唱",
        ]
        verb_count = sum(1 for verb in action_verbs if verb in original_text)

        if verb_count > 0:
            action_score = min(1.0, len(actions) / max(verb_count * 0.5, 1))
        else:
            action_score = 0.5
        score_factors.append(action_score * weights["actions"])

        # 5. 总体覆盖率 (权重0.1)
        extracted_content = sum(
            len(str(e)) for s in script.scenes for e in s.elements
        ) + sum(len(str(c)) for c in script.characters)
        coverage = min(1.0, extracted_content / max(len(original_text), 1) * 2)
        score_factors.append(coverage * weights["coverage"])

        # 计算总分
        completeness_score = sum(score_factors)

        # 根据问题数量调整分数
        issue_penalty = min(0.2, len(issues) * 0.05)
        completeness_score = max(0.0, min(1.0, completeness_score - issue_penalty))

        return round(completeness_score, 2), warnings, issues

    def _calculate_confidence(self, script: ParsedScript) -> dict[str, float]:
        """计算各部分的解析置信度"""
        confidence = {}

        # 场景置信度：基于场景数量和描述质量
        if script.scenes:
            scene_count_conf = min(1.0, len(script.scenes) / 5.0)
            scene_desc_conf = sum(
                1 for s in script.scenes if s.description and len(s.description) > 20
            ) / max(len(script.scenes), 1)
            confidence["scenes"] = round((scene_count_conf + scene_desc_conf) / 2, 2)

        # 角色置信度：基于角色数量和描述质量
        if script.characters:
            char_count_conf = min(1.0, len(script.characters) / 4.0)
            char_desc_conf = sum(
                1
                for c in script.characters
                if c.description and len(c.description) > 10
            ) / max(len(script.characters), 1)
            confidence["characters"] = round((char_count_conf + char_desc_conf) / 2, 2)

        # 对话置信度：基于对话完整性和情感标注
        dialogues = [
            e
            for s in script.scenes
            for e in s.elements
            if e.type == ElementType.DIALOGUE
        ]
        if dialogues:
            dialogue_emotion_conf = sum(
                1 for e in dialogues if e.emotion and e.emotion != "neutral"
            ) / len(dialogues)
            dialogue_content_conf = sum(
                1 for e in dialogues if e.content and len(e.content) > 5
            ) / len(dialogues)
            confidence["dialogues"] = round(
                (dialogue_emotion_conf + dialogue_content_conf) / 2, 2
            )

        # 动作置信度：基于动作描述和强度
        actions = [
            e for s in script.scenes for e in s.elements if e.type == ElementType.ACTION
        ]
        if actions:
            action_desc_conf = sum(
                1 for e in actions if e.description and len(e.description) > 10
            ) / len(actions)
            action_intensity_conf = sum(1 for e in actions if e.intensity != 0.5) / len(
                actions
            )
            confidence["actions"] = round(
                (action_desc_conf + action_intensity_conf) / 2, 2
            )

        # 总体置信度
        if confidence:
            confidence["overall"] = round(sum(confidence.values()) / len(confidence), 2)
        else:
            confidence["overall"] = 0.5

        return confidence
