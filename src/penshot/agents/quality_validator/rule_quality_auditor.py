"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: rule_quality_auditor.py
@Description: 基于基本规则的审查器
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/27 0:00
"""

from collections.abc import Mapping
from typing import Any

from penshot.agents.base.base_models import parse_model_name
from penshot.agents.quality_validator.base_quality_auditor import BaseQualityAuditor
from penshot.config.shot_config import ShotConfig
from penshot.core.constants.appearance import EXCLUDE_KEYWORDS
from penshot.core.domain.appearance_anchors import (
    classify_anchor_domains,
    contains_keyword,
)
from penshot.core.domain.camera_builder import (
    check_motion_consistency,
    detect_shot_type_from_text,
)
from penshot.core.domain.prompt_converter_models import AIVideoInstructions
from penshot.core.domain.quality_models import (
    IssueType,
    QualityAuditReport,
    RuleType,
    SeverityLevel,
)
from penshot.core.domain.style_anchors import (
    LIGHTING_FAMILY_MARKERS,
)
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.logger import info, warning
from penshot.providers.model_adapter.capability_registry import (
    get_capability,
    list_model_names,
)
from penshot.utils.str_count_utils import count_prompt_length

# 半截词尾部标记：子句边界截断不应以这些标记结尾（FR-060）
_DANGLING_TAIL_MARKERS = ("的", "和", "与", "或", "及", "、", "，", ",", "(", "（")

# 以半截词标记字符结尾但属于完整词语的常见后缀，避免“温和”“参与”等误报
_DANGLING_TAIL_COMPLETE_SUFFIXES = (
    "温和",
    "平和",
    "柔和",
    "暖和",
    "缓和",
    "亲和",
    "随和",
    "祥和",
    "调和",
    "饱和",
    "总和",
    "参与",
    "给与",
    "赠与",
    "赋予",
    "或许",
    "涉及",
    "普及",
    "波及",
    "顾及",
    "提及",
    "企及",
    "以及",
    "来不及",
)


def _has_dangling_tail(text: str) -> bool:
    """判断锚点是否以半截词结尾，同时排除完整词语误报。"""
    stripped = text.strip()
    if not stripped.endswith(_DANGLING_TAIL_MARKERS):
        return False
    return not stripped.endswith(_DANGLING_TAIL_COMPLETE_SUFFIXES)


class RuleQualityAuditor(BaseQualityAuditor):
    """基于基本规则的审查器 - MVP版本"""

    def __init__(self, config: ShotConfig | None):
        super().__init__(config)
        self.last_audit_result = None
        self.audit_count = 0

    def audit(
        self,
        instructions: AIVideoInstructions,
        historical_context: dict[str, Any] | None = None,
        contract: Any | None = None,
        contract_violations: list[dict[str, Any]] | None = None,
    ) -> QualityAuditReport:
        """执行基本规则审查

        Args:
            instructions: AI 视频指令集
            historical_context: 历史上下文（基本规则审查暂不使用）
            contract: 全局一致性契约；用于外观锚点污染检查与契约违规复核（FR-060）
            contract_violations: 契约校验违规项（Validator 产物，审计前复检合并传入）
        """
        info(f"开始基本规则审查，片段数: {len(instructions.fragments)}")

        if self._should_use_cached_result():
            warning("使用缓存的审查结果，避免重复审查")
            return self.last_audit_result

        report = QualityAuditReport(
            project_info={
                "title": instructions.project_info.get("title", "未命名项目"),
                "fragment_count": len(instructions.fragments),
                "total_duration": instructions.project_info.get("total_duration", 0.0),
            }
        )

        # 执行各项检查
        self._check_fragment_duration(instructions, report)
        self._check_prompt_content(instructions, report)
        self._check_prompt_length(instructions, report)
        self._check_fragment_count(instructions, report)
        self._check_model_support(instructions, report)
        # G 质量门禁（FR-060..FR-064）
        self._check_appearance_anchor_pollution(contract, report)
        self._check_contract_violations(contract, contract_violations, report)
        self._check_shot_type_prompt_consistency(instructions, report)
        self._check_camera_motion_prompt_consistency(instructions, report)
        self._check_style_lighting_conflict(instructions, report)
        self._check_asset_usage(instructions, report)

        self.last_audit_result = report
        self.audit_count += 1

        return self.post_process(report)

    def _should_use_cached_result(self) -> bool:
        return False

    def _check_fragment_duration(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查片段时长"""
        check_name = "片段时长限制检查"
        violations_count = 0

        for fragment in instructions.fragments:
            if fragment.duration > self.config.duration_split_threshold:
                self._add_violation(
                    report=report,
                    rule_type=RuleType.FRAGMENT_DURATION_LIMIT,
                    source_node=PipelineNode.SEGMENT_SHOT,
                    issue_value=fragment.duration,
                    standard_value=self.config.duration_split_threshold,
                    severity=SeverityLevel.ERROR,
                    fragment_id=fragment.fragment_id,
                    suggestion=f"将片段时长调整为 ≤{self.config.duration_split_threshold}秒",
                )
                violations_count += 1

            if fragment.duration < self.config.min_fragment_duration:
                self._add_violation(
                    report=report,
                    rule_type=RuleType.FRAGMENT_DURATION_LIMIT,
                    source_node=PipelineNode.SEGMENT_SHOT,
                    issue_value=fragment.duration,
                    standard_value=self.config.min_fragment_duration,
                    severity=SeverityLevel.WARNING,
                    fragment_id=fragment.fragment_id,
                    suggestion=f"将片段时长调整为 ≥{self.config.min_fragment_duration}秒",
                )
                violations_count += 1

        if violations_count == 0:
            self._add_check(report, check_name, "passed", "所有片段时长符合要求")
        else:
            self._add_check(
                report, check_name, "failed", f"发现{violations_count}个时长问题"
            )

    def _check_prompt_content(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查提示词内容"""
        check_name = "提示词内容检查"
        empty_count = 0

        for fragment in instructions.fragments:
            if not fragment.prompt or not fragment.prompt.strip():
                self._add_violation(
                    report=report,
                    rule_type=RuleType.PROMPT_EMPTY,
                    source_node=PipelineNode.CONVERT_PROMPT,
                    severity=SeverityLevel.ERROR,
                    fragment_id=fragment.fragment_id,
                    suggestion="为片段添加描述性的提示词",
                )
                empty_count += 1

        if empty_count == 0:
            self._add_check(report, check_name, "passed", "所有提示词非空")
        else:
            self._add_check(
                report, check_name, "failed", f"发现{empty_count}个空提示词"
            )

    def _check_prompt_length(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查提示词长度"""
        check_name = "提示词长度检查"
        too_long_count = 0
        too_short_count = 0

        for fragment in instructions.fragments:
            prompt_length = count_prompt_length(fragment.prompt)

            if prompt_length > self.config.prompt_length_max_threshold:
                self._add_violation(
                    report=report,
                    rule_type=RuleType.PROMPT_TOO_LONG,
                    source_node=PipelineNode.CONVERT_PROMPT,
                    issue_value=prompt_length,
                    standard_value=self.config.max_prompt_length,
                    severity=SeverityLevel.WARNING,
                    fragment_id=fragment.fragment_id,
                    suggestion=f"将提示词缩短到{self.config.max_prompt_length} 个单词以内",
                )
                too_long_count += 1

            if prompt_length < self.config.prompt_length_min_threshold:
                self._add_violation(
                    report=report,
                    rule_type=RuleType.PROMPT_TOO_SHORT,
                    source_node=PipelineNode.CONVERT_PROMPT,
                    issue_value=prompt_length,
                    standard_value=self.config.min_prompt_length,
                    severity=SeverityLevel.WARNING,
                    fragment_id=fragment.fragment_id,
                    suggestion="添加更多描述性内容到提示词",
                )
                too_short_count += 1

        if too_long_count == 0 and too_short_count == 0:
            self._add_check(report, check_name, "passed", "所有提示词长度合适")
        else:
            details = []
            if too_long_count > 0:
                details.append(f"{too_long_count}个过长")
            if too_short_count > 0:
                details.append(f"{too_short_count}个过短")
            self._add_check(report, check_name, "needs_review", ", ".join(details))

    def _check_fragment_count(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查片段数量"""
        check_name = "片段数量检查"
        fragment_count = len(instructions.fragments)

        if fragment_count == 0:
            self._add_violation(
                report=report,
                rule_type=RuleType.FRAGMENT_MISSING,
                source_node=PipelineNode.SEGMENT_SHOT,
                severity=SeverityLevel.ERROR,
            )
            self._add_check(report, check_name, "failed", "没有片段")
        else:
            self._add_check(report, check_name, "passed", f"共{fragment_count}个片段")

    def _check_model_support(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查模型支持

        路由产物（如 kling_3/runway_gen4）以能力注册表为准；旧版
        `VideoModelType` 仅作别名兜底，不能反过来把已注册模型判为不支持。
        """
        check_name = "模型支持检查"
        unsupported_models = []

        for fragment in instructions.fragments:
            model_name = str(fragment.model or "").strip()
            if get_capability(model_name) is None and not parse_model_name(model_name):
                unsupported_models.append(model_name)

        if unsupported_models:
            unique_models = list(dict.fromkeys(unsupported_models))
            self._add_violation(
                report=report,
                rule_type=RuleType.MODEL_UNSUPPORTED,
                source_node=PipelineNode.CONVERT_PROMPT,
                issue_value=f"{', '.join(unique_models)}",
                severity=SeverityLevel.WARNING,
                suggestion=f"使用已注册模型: {', '.join(sorted(list_model_names()))}",
            )
            self._add_check(
                report, check_name, "warning", f"发现{len(unique_models)}个不支持的模型"
            )
        else:
            self._add_check(report, check_name, "passed", "所有模型都受支持")

    def _check_appearance_anchor_pollution(
        self, contract: Any | None, report: QualityAuditReport
    ) -> None:
        """检查外观锚点污染（FR-060/FR-064）

        命中任一条件即为污染：``clothing`` 含情绪/动作/表演词、锚点以半截词
        收尾、同一锚点混入多个外观语义域。违规带 ``asset_id`` 便于下游定位角色设定图。
        """
        check_name = "外观锚点污染检查"
        if contract is None:
            self._add_check(
                report, check_name, "skipped", "缺少一致性契约，跳过锚点污染校验"
            )
            return

        characters = getattr(contract, "characters", None) or {}
        pollution_count = 0
        for name, character in characters.items():
            anchors = getattr(character, "appearance_anchors", None) or {}
            asset_id = self._find_character_asset_id(contract, name)
            for field_name, value in anchors.items():
                text = str(value or "").strip()
                if not text:
                    continue

                reasons: list[str] = []
                if field_name == "clothing" and contains_keyword(
                    text, EXCLUDE_KEYWORDS
                ):
                    reasons.append("含情绪/动作/表演词")
                if _has_dangling_tail(text):
                    reasons.append("含半截词")
                domains = classify_anchor_domains(text)
                if len(domains) >= 2:
                    reasons.append(f"混入多个语义域({'+'.join(domains)})")
                if not reasons:
                    continue

                pollution_count += 1
                self._add_violation(
                    report=report,
                    rule_type=RuleType.APPEARANCE_ANCHOR_POLLUTED,
                    issue_value={"character": name, "field": field_name, "value": text},
                    standard_value="外观锚点仅含单一语义域、完整子句、无表演词",
                    severity=SeverityLevel.MAJOR,
                    asset_id=asset_id,
                    suggestion=f"角色{name}的{field_name}锚点需重新提取：{'；'.join(reasons)}",
                )

        if pollution_count == 0:
            self._add_check(report, check_name, "passed", "所有角色外观锚点字段纯净")
        else:
            self._add_check(
                report, check_name, "failed", f"发现{pollution_count}个锚点污染问题"
            )

    def _check_contract_violations(
        self,
        contract: Any | None,
        contract_violations: list[dict[str, Any]] | None,
        report: QualityAuditReport,
    ) -> None:
        """检查契约校验违规项（FR-060..FR-064 补强）

        切镜/切片/路由决策产出的契约违规项（unknown_character /
        orphan_fragment / scene_anchor_mismatch）在审计前对最终产物复检
        合并后传入；审查报告必须计入这些违规并按 MAJOR 扣分，否则会出现
        "契约已告警而审查 100 分"的割裂。
        """
        check_name = "契约一致性复核检查"
        if contract is None:
            self._add_check(
                report, check_name, "skipped", "缺少一致性契约，跳过契约违规复核"
            )
            return
        if not contract_violations:
            self._add_check(report, check_name, "passed", "最终产物通过契约一致性复核")
            return

        stage_nodes = {
            "segment_shot": PipelineNode.SEGMENT_SHOT,
            "split_video": PipelineNode.SPLIT_VIDEO,
            "route_model": PipelineNode.ROUTE_MODEL,
        }
        suggestions = {
            "unknown_character": (
                "该角色未通过契约一致性校验：剧本角色需补登记契约锚点，"
                "幻觉角色需清除主角色标注"
            ),
            "orphan_fragment": "片段关联的镜头不存在：重新关联有效镜头或移除该片段",
            "scene_anchor_mismatch": (
                "首帧场景资产与镜头计划场景不一致：以计划场景资产重建首帧，"
                "或人工确认计划场景是否错误"
            ),
        }
        for violation in contract_violations:
            issue_code = str(violation.get("type") or "contract_violation")
            self._add_base_violation(
                report=report,
                issue_code=issue_code,
                issue_type=IssueType.CONTINUITY,
                issue_desc=str(violation.get("message") or "契约一致性校验违规"),
                issue_value=violation,
                severity=SeverityLevel.MAJOR,
                fragment_id=violation.get("fragment_id"),
                source_node=stage_nodes.get(
                    str(violation.get("stage") or ""), PipelineNode.SEGMENT_SHOT
                ),
                suggestion=suggestions.get(
                    issue_code, str(violation.get("message") or "")
                ),
            )

        self._add_check(
            report, check_name, "failed", f"发现{len(contract_violations)}个契约违规项"
        )

    def _check_shot_type_prompt_consistency(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查 camera.shot_type 与最终提示词景别表述是否一致（FR-061/FR-064）

        结构化景别以镜头计划（source_shot_type）为准，提示词里的景别短语只作
        构图提示；两者不同时按 WARNING 记录，避免把措辞漂移升级为修复项。
        """
        check_name = "景别与提示词一致性检查"
        mismatch_count = 0

        for fragment in instructions.fragments:
            camera = getattr(fragment, "camera", None)
            if camera is None:
                continue
            expected = str(getattr(camera, "shot_type", "") or "").strip()
            if not expected:
                continue

            detected = detect_shot_type_from_text(fragment.prompt)
            if not detected or detected == expected:
                continue

            mismatch_count += 1
            self._add_violation(
                report=report,
                rule_type=RuleType.SHOT_TYPE_PROMPT_MISMATCH,
                source_node=PipelineNode.CONVERT_PROMPT,
                issue_value={
                    "camera_shot_type": expected,
                    "prompt_shot_type": detected,
                },
                standard_value=expected,
                severity=SeverityLevel.WARNING,
                fragment_id=fragment.fragment_id,
                suggestion=f"景别已由提示词归一收敛，残留即阻断复查（计划景别 {expected}）",
            )

        if mismatch_count == 0:
            self._add_check(report, check_name, "passed", "景别与提示词表述一致")
        else:
            self._add_check(
                report, check_name, "failed", f"发现{mismatch_count}个景别不一致片段"
            )

    def _check_camera_motion_prompt_consistency(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """反向校验 camera.motion 与最终提示词运镜表述（0.4.5 任务 5）

        推镜/拉镜/变焦同属 dolly 族，不告警；提示词写死 static 而 motion 是运动族
        才记为 WARNING。提示词未写运镜而 motion 非 static 仅记录 info 级日志，
        避免把“镜头语言完全省略”也升级成违规。
        """
        check_name = "运镜与提示词一致性检查"
        mismatch_count = 0

        for fragment in instructions.fragments:
            camera = getattr(fragment, "camera", None)
            if camera is None:
                continue
            motion = getattr(camera, "motion", None)
            result = check_motion_consistency(fragment.prompt, motion)
            if result is None:
                continue
            level, message = result
            if level != "warning":
                info(f"{fragment.fragment_id}: {message}")
                continue

            mismatch_count += 1
            self._add_violation(
                report=report,
                rule_type=RuleType.CAMERA_MOTION_PROMPT_MISMATCH,
                source_node=PipelineNode.CONVERT_PROMPT,
                issue_value={
                    "camera_motion": str(getattr(motion, "value", motion) or ""),
                    "detail": message,
                },
                standard_value="运镜表述与 camera.motion 一致",
                severity=SeverityLevel.WARNING,
                fragment_id=fragment.fragment_id,
                suggestion=message,
            )

        if mismatch_count == 0:
            self._add_check(report, check_name, "passed", "运镜与提示词表述一致")
        else:
            self._add_check(
                report, check_name, "failed", f"发现{mismatch_count}个运镜不一致片段"
            )

    def _check_style_lighting_conflict(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查风格前缀中的互斥打光并存（FR-062/FR-064）

        同一风格字符串只报一次，并以首个使用该风格的片段作为定位点。
        """
        check_name = "风格打光冲突检查"
        seen_styles = set()
        conflict_count = 0

        for fragment in instructions.fragments:
            style = str(getattr(fragment, "style", "") or "").strip()
            if not style or style in seen_styles:
                continue

            lowered = style.lower()
            markers = [
                marker for marker in LIGHTING_FAMILY_MARKERS if marker in lowered
            ]
            if len(markers) < 2:
                continue

            seen_styles.add(style)
            conflict_count += 1
            self._add_violation(
                report=report,
                rule_type=RuleType.STYLE_LIGHTING_CONFLICT,
                source_node=PipelineNode.CONVERT_PROMPT,
                issue_value={"style": style, "markers": markers},
                standard_value="同一风格前缀只保留一个打光族",
                severity=SeverityLevel.WARNING,
                fragment_id=fragment.fragment_id,
                suggestion=f"合并互斥打光表述：{', '.join(markers)}",
            )

        if conflict_count == 0:
            self._add_check(report, check_name, "passed", "风格前缀打光表述互斥")
        else:
            self._add_check(
                report, check_name, "failed", f"发现{conflict_count}个互斥打光并存"
            )

    def _check_asset_usage(
        self, instructions: AIVideoInstructions, report: QualityAuditReport
    ) -> None:
        """检查 route_plan 引用的资产是否在 usage.fragments 中声明（FR-063/FR-064）

        读取 M3 已回填的 ``asset_plan`` / ``route_plan``：路由引用集合必须是
        资产使用范围的子集；违规带 ``fragment_id`` 与 ``asset_id``。
        """
        check_name = "资产使用范围一致性检查"
        route_plan = getattr(instructions, "route_plan", None)
        asset_plan = getattr(instructions, "asset_plan", None)
        if not route_plan or not asset_plan:
            self._add_check(
                report,
                check_name,
                "skipped",
                "缺少路由计划或资产计划，跳过使用范围校验",
            )
            return

        usage_by_asset: dict[str, set] = {}
        for spec in self._read_field(asset_plan, "assets", None) or []:
            asset_id = str(self._read_field(spec, "asset_id", "") or "")
            if not asset_id:
                continue
            usage = self._read_field(spec, "usage", None)
            used_fragments = self._read_field(usage, "fragments", None) or []
            usage_by_asset[asset_id] = {
                str(fragment_id) for fragment_id in used_fragments
            }

        missing_count = 0
        for package in self._read_field(route_plan, "adapted_packages", None) or []:
            fragment_id = str(self._read_field(package, "fragment_id", "") or "")
            for reference in self._read_field(package, "references", None) or []:
                asset_id = str(self._read_field(reference, "asset_id", "") or "")
                if not asset_id or not fragment_id:
                    continue

                used = usage_by_asset.get(asset_id)
                if used is None:
                    reason = "资产未出现在资产计划中"
                elif fragment_id not in used:
                    reason = "片段未出现在 usage.fragments 中"
                else:
                    continue

                missing_count += 1
                self._add_violation(
                    report=report,
                    rule_type=RuleType.ASSET_USAGE_MISSING,
                    source_node=PipelineNode.ROUTE_MODEL,
                    issue_value={
                        "fragment_id": fragment_id,
                        "asset_id": asset_id,
                        "reason": reason,
                    },
                    standard_value="route_plan 引用的资产必须声明该片段的使用范围",
                    severity=SeverityLevel.MAJOR,
                    fragment_id=fragment_id,
                    asset_id=asset_id,
                    suggestion=f"回填资产{asset_id}的 usage.fragments，加入片段{fragment_id}",
                )

        if missing_count == 0:
            self._add_check(
                report, check_name, "passed", "路由引用资产均已声明使用片段"
            )
        else:
            self._add_check(
                report, check_name, "failed", f"发现{missing_count}个资产使用范围缺失"
            )

    @staticmethod
    def _find_character_asset_id(contract: Any, name: str) -> str | None:
        """按角色名查找角色设定图资产ID（FR-064 定位用）"""
        assets = getattr(contract, "assets", None) or {}
        for asset in assets.values():
            if (
                getattr(asset, "asset_type", "") == "character_sheet"
                and getattr(asset, "owner_name", "") == name
            ):
                return getattr(asset, "asset_id", None)
        return None

    @staticmethod
    def _read_field(obj: Any, name: str, default: Any = None) -> Any:
        """兼容字典与对象两种形状读取字段（route_plan/asset_plan 可能已序列化）"""
        if obj is None:
            return default
        if isinstance(obj, Mapping):
            return obj.get(name, default)
        return getattr(obj, name, default)
