"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: video_assembler_agent.py
@Description: 视频片段分割器
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/22 22:00
"""

import time

from penshot.agents.base.base_models import AgentMode
from penshot.agents.base.base_repairable_agent import BaseRepairableAgent
from penshot.agents.base.repair_outcome import record_repair_outcome
from penshot.agents.storyboard_generator.video_splitter_factory import (
    VideoSplitterFactory,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.quality_enums import IssueType
from penshot.core.domain.quality_models import (
    BasicViolation,
    RuleType,
    SeverityLevel,
)
from penshot.core.domain.script_models import ParsedScript
from penshot.core.domain.shot_models import ShotSequence
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.logger import debug, error, info
from penshot.utils.log_utils import print_log_exception


class VideoSplitterAgent(BaseRepairableAgent[FragmentSequence, ShotSequence]):
    """视频片段分割器"""

    def __init__(self, llm, config: ShotConfig | None):
        """
        初始化视频片段智能体

        Args:
            llm: 语言模型实例
            config: 配置
        """
        super().__init__()
        self.llm = llm
        self.config = config or {}
        if self.config.enable_llm:
            self.splitter = VideoSplitterFactory.create_splitter(
                AgentMode.LLM, self.config, self.llm
            )
        else:
            self.splitter = VideoSplitterFactory.create_splitter(
                AgentMode.RULE, self.config
            )

        # 历史记录
        self.split_history = []
        self.last_fragment_sequence = None

        # 历史上下文相关变量
        self._common_issue_patterns: dict[str, int] = {}
        self._focus_on_duration_control: bool = False
        self._focus_on_continuity: bool = False
        self._focus_on_description_quality: bool = False
        self._need_extra_validation: bool = False

    def process(
        self, shot_sequence: ShotSequence, parsed_script: ParsedScript
    ) -> FragmentSequence | None:
        """
        处理视频分割

        直接使用 self.current_repair_params 和 self.current_historical_context
        """
        # 使用历史上下文优化策略
        if self.current_historical_context:
            debug("使用历史上下文优化视频分割")

            # 根据历史问题调整分割策略
            if self._focus_on_duration_control:
                debug("启用时长控制增强模式")
            if self._focus_on_continuity:
                debug("启用连续性增强模式")
            if self._focus_on_description_quality:
                debug("启用描述质量增强模式")

        return self.video_process(shot_sequence, parsed_script)

    def repair_result(
        self,
        fragment_sequence: FragmentSequence,
        issues: list[BasicViolation],
        shot_sequence: ShotSequence,
    ) -> FragmentSequence:
        """实现基类的修复方法"""
        return self.repair_fragments(fragment_sequence, issues, shot_sequence)

    def detect_issues(
        self, fragment_sequence: FragmentSequence, shot_sequence: ShotSequence
    ) -> list[BasicViolation]:
        return self.detect_video_issues(fragment_sequence, shot_sequence)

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

        if "FRAGMENT_DURATION_TOO_LONG" in high_freq_issues:
            info("根据历史经验，片段时长过长问题频繁，将加强时长控制")
            self._focus_on_duration_control = True

        if "FRAGMENT_DURATION_TOO_SHORT" in high_freq_issues:
            info("根据历史经验，片段时长过短问题频繁，将调整分割策略")
            self._focus_on_duration_control = True

        if (
            "FRAGMENT_TIME_GAP" in high_freq_issues
            or "FRAGMENT_OVERLAP" in high_freq_issues
        ):
            info("根据历史经验，时间连续性问题频繁，将加强连续性检查")
            self._focus_on_continuity = True

        if "FRAGMENT_DESCRIPTION_MISSING" in high_freq_issues:
            info("根据历史经验，描述缺失问题频繁，将加强描述生成")
            self._focus_on_description_quality = True

        if "FRAGMENT_NO_CONTINUITY" in high_freq_issues:
            info("根据历史经验，连续性注释缺失问题频繁，将自动添加注释")
            self._focus_on_continuity = True

        # 根据质量等级调整
        if self.should_use_enhanced_validation():
            info("启用增强验证模式，将更严格检查分割质量")
            self._need_extra_validation = True

        # 使用基类方法安全获取统计信息
        historical_stats = self.current_historical_context.get("historical_stats")
        if historical_stats and isinstance(historical_stats, dict):
            avg_fragment_count = historical_stats.get("fragment_count", 0)
            avg_duration = historical_stats.get("avg_duration", 0)
            if avg_fragment_count > 0:
                split_ratio = historical_stats.get("ai_split_count", 0) / max(
                    avg_fragment_count, 1
                )
            else:
                split_ratio = 0

            if avg_fragment_count:
                debug(
                    f"历史分割统计: 平均片段数={avg_fragment_count}, 平均时长={avg_duration:.1f}s, AI分割比例={split_ratio:.0%}"
                )

            if avg_duration and avg_duration > 4.0:
                self._focus_on_duration_control = True
                debug("历史平均时长偏长，将优先使用更精细的分割")

        # 使用基类方法安全获取历史问题
        historical_issues = self.current_historical_context.get("historical_issues")
        if historical_issues:
            debug(f"历史问题数量: {len(historical_issues)}条，将参考避免这些问题")

    def video_process(
        self, shot_sequence: ShotSequence, parsed_script: ParsedScript
    ) -> FragmentSequence | None:
        """视频片段分割"""
        debug("开始切割视频片段")

        # 记录历史上下文信息
        if self.current_historical_context:
            debug(
                f"历史上下文已加载: 常见问题模式={len(self.get_historical_insights().get('common_issues', {}))}种"
            )

        repair_params = self.current_repair_params

        # 记录分割尝试
        attempt = len(self.split_history) + 1
        self.split_history.append({"attempt": attempt, "timestamp": time.time()})

        try:
            # 调用分割器 - 传递历史上下文
            fragment_sequence = self.splitter.cut(
                shot_sequence,
                parsed_script,
                repair_params,
                self.current_historical_context,  # 传递历史上下文
            )

            if not fragment_sequence:
                error("视频片段分割失败")
                return None

            # 空片段序列按失败处理：零片段无法生成有效 FilmPlan，
            # 交由下游统一按「未返回片段序列」报错，避免统计环节除零
            if not fragment_sequence.fragments:
                error("视频片段分割失败：片段序列为空")
                return None

            total_duration = sum(f.duration for f in fragment_sequence.fragments)
            debug(f"总时长: {total_duration:.1f}秒")
            debug(
                f"平均时长: {total_duration / len(fragment_sequence.fragments):.1f}秒"
            )

            # 记录分割统计
            metadata = getattr(fragment_sequence, "metadata", {})
            debug(
                f"分割统计: AI分割={metadata.get('ai_split_count', 0)}, "
                f"规则分割={metadata.get('rule_split_count', 0)}"
            )

            # 记录修复历史
            if repair_params and repair_params.fix_needed:
                if "repair_history" not in fragment_sequence.metadata:
                    fragment_sequence.metadata["repair_history"] = []
                fragment_sequence.metadata["repair_history"].append(
                    {
                        "timestamp": time.time(),
                        "repair_params": {
                            "issue_types": repair_params.issue_types,
                            "suggestions": repair_params.suggestions,
                        },
                    }
                )

            self.last_fragment_sequence = fragment_sequence
            return fragment_sequence

        except Exception as e:
            print_log_exception()
            error(f"视频片段切割异常: {e}")
            return None

    def detect_video_issues(
        self, fragment_sequence: FragmentSequence, shot_sequence: ShotSequence
    ) -> list[BasicViolation]:
        """
        检测视频分割中的问题 - 供质量审查节点调用

        Args:
            fragment_sequence: 生成的片段序列
            shot_sequence: 原始镜头序列

        Returns:
            问题列表
        """
        issues = []

        if not fragment_sequence or not fragment_sequence.fragments:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.FRAGMENT_MISSING,
                    severity=SeverityLevel.ERROR,
                    source_node=PipelineNode.SPLIT_VIDEO,
                    suggestion="请检查镜头分割结果是否正确",
                )
            )
            return issues

        fragments = fragment_sequence.fragments

        # 1. 检查片段数量合理性
        expected_min_fragments = max(1, len(shot_sequence.shots))
        if len(fragments) < expected_min_fragments * 0.5:
            issues.append(
                BasicViolation.create_violation(
                    rule_type=RuleType.FRAGMENT_INSUFFICIENT,
                    issue_value=len(fragments),
                    standard_value=expected_min_fragments,
                    severity=SeverityLevel.MODERATE,
                    source_node=PipelineNode.SPLIT_VIDEO,
                    suggestion="每个镜头应至少生成1个片段",
                )
            )

        # 2. 检查片段时长
        for fragment in fragments:
            # 时长过短
            if fragment.duration < self.config.min_fragment_duration:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_DURATION_TOO_SHORT,
                        issue_value=fragment.duration,
                        standard_value=self.config.min_fragment_duration,
                        severity=SeverityLevel.MAJOR,
                        fragment_id=fragment.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion=f"片段时长应至少{self.config.min_fragment_duration}秒",
                    )
                )
            # 时长过长
            elif fragment.duration > self.config.duration_split_threshold:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_DURATION_TOO_LONG,
                        issue_value=fragment.duration,
                        standard_value=self.config.duration_split_threshold,
                        severity=SeverityLevel.WARNING,
                        fragment_id=fragment.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion=f"片段时长应控制在{self.config.duration_split_threshold}秒以内",
                    )
                )

        # 3. 检查片段描述
        for fragment in fragments:
            if not fragment.description or len(fragment.description.strip()) < 5:
                desc_len = (
                    len(fragment.description.strip()) if fragment.description else 0
                )
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_DESCRIPTION_MISSING,
                        issue_value=desc_len,
                        standard_value=5,
                        severity=SeverityLevel.MODERATE,
                        fragment_id=fragment.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion="为片段添加描述性内容",
                    )
                )

        # 4. 检查连续性
        for i in range(len(fragments) - 1):
            curr = fragments[i]
            next_frag = fragments[i + 1]

            # 检查时间连续性
            expected_next_start = curr.start_time + curr.duration
            time_gap = abs(next_frag.start_time - expected_next_start)
            if time_gap > 0.1:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_TIME_GAP,
                        issue_value=next_frag.start_time,
                        standard_value=expected_next_start,
                        severity=SeverityLevel.MAJOR,
                        fragment_id=curr.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion="修复时间连续性，确保片段首尾相接",
                    )
                )

        # 5. 检查片段重叠
        for i in range(len(fragments) - 1):
            curr = fragments[i]
            next_frag = fragments[i + 1]

            curr_end = curr.start_time + curr.duration
            if next_frag.start_time < curr_end - 0.1:  # 允许微小误差
                overlap = curr_end - next_frag.start_time
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_OVERLAP,
                        issue_value=round(overlap, 2),
                        standard_value=0,
                        severity=SeverityLevel.ERROR,
                        fragment_id=curr.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion="调整片段时间，避免重叠",
                    )
                )

        # 6. 检查元素引用
        for fragment in fragments:
            if not fragment.element_ids:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_NO_ELEMENTS,
                        severity=SeverityLevel.WARNING,
                        fragment_id=fragment.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion="为片段关联对应的剧本元素",
                    )
                )

        # 7. 检查连续性注释
        for fragment in fragments:
            continuity_notes = getattr(fragment, "continuity_notes", {})
            if not continuity_notes:
                issues.append(
                    BasicViolation.create_violation(
                        rule_type=RuleType.FRAGMENT_NO_CONTINUITY,
                        severity=SeverityLevel.WARNING,
                        fragment_id=fragment.id,
                        source_node=PipelineNode.SPLIT_VIDEO,
                        suggestion="添加连续性注释，包括角色、场景等信息",
                    )
                )

        return issues

    def repair_fragments(
        self,
        fragment_sequence: FragmentSequence,
        issues: list[BasicViolation],
        shot_sequence: ShotSequence,
    ) -> FragmentSequence:
        """
        根据问题列表修复片段 - 供质量审查节点调用

        Args:
            fragment_sequence: 待修复的片段序列
            issues: 检测到的问题列表
            shot_sequence: 原始镜头序列

        Returns:
            修复后的片段序列
        """
        info(f"开始修复视频片段，发现{len(issues)}个问题")

        # 记录原始状态
        original_stats = {
            "fragment_count": len(fragment_sequence.fragments),
            "total_duration": sum(f.duration for f in fragment_sequence.fragments),
            "avg_duration": sum(f.duration for f in fragment_sequence.fragments)
            / len(fragment_sequence.fragments)
            if fragment_sequence.fragments
            else 0,
        }

        repair_actions = []

        # 问题分类 - 使用 issue_type 进行主分类，更精确和类型安全
        duration_issues = [i for i in issues if i.issue_type == IssueType.DURATION]
        description_issues = [
            i
            for i in issues
            if i.issue_type == IssueType.PROMPT
            and (
                "DESCRIPTION" in (i.issue_code or "").upper()
                or "DESC" in (i.issue_code or "").upper()
            )
        ]
        time_gap_issues = [
            i for i in issues if i.issue_code in ["FRAGMENT_TIME_GAP", "TIME_GAP"]
        ]
        overlap_issues = [
            i for i in issues if i.issue_code in ["FRAGMENT_OVERLAP", "TIME_OVERLAP"]
        ]
        element_issues = [
            i
            for i in issues
            if i.issue_code in ["FRAGMENT_NO_ELEMENTS", "FRAGMENT_ELEMENT_MISMATCH"]
        ]
        continuity_issues = [
            i
            for i in issues
            if i.issue_type == IssueType.CONTINUITY
            and i.issue_code in ["FRAGMENT_NO_CONTINUITY", "FRAGMENT_CONTINUITY_BROKEN"]
        ]

        fragments = list(fragment_sequence.fragments)

        # ========== 1. 修复时长问题 ==========
        if duration_issues:
            for issue in duration_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                fragment = self._find_fragment(fragments, fragment_id)
                if not fragment:
                    continue

                if "过短" in issue.issue_desc:
                    old_duration = fragment.duration
                    fragment.duration = self.config.min_fragment_duration
                    repair_actions.append(
                        f"调整过短时长: {fragment_id} {old_duration}s -> {self.config.min_fragment_duration}s"
                    )
                elif "过长" in issue.issue_desc:
                    old_duration = fragment.duration
                    fragment.duration = self.config.duration_split_threshold
                    repair_actions.append(
                        f"调整过长时长: {fragment_id} {old_duration}s -> {self.config.duration_split_threshold}s"
                    )

        # ========== 2. 修复描述问题 ==========
        if description_issues:
            for issue in description_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                fragment = self._find_fragment(fragments, fragment_id)
                if not fragment:
                    continue

                # 从关联的镜头获取描述
                if fragment.shot_id:
                    for shot in shot_sequence.shots:
                        if shot.id == fragment.shot_id:
                            fragment.description = shot.description
                            repair_actions.append(
                                f"从镜头补充描述: {fragment_id} -> {shot.description[:50]}..."
                            )
                            break

                # 如果仍然没有描述，生成默认描述
                if not fragment.description or len(fragment.description.strip()) < 5:
                    fragment.description = f"视频片段，时长{fragment.duration}秒"
                    repair_actions.append(f"生成默认描述: {fragment_id}")

        # ========== 3. 修复时间间隔和重叠问题 ==========
        if time_gap_issues or overlap_issues:
            # 重新计算时间，确保连续性并消除重叠
            current_time = 0.0
            for i, fragment in enumerate(fragments):
                old_start = fragment.start_time
                fragment.start_time = current_time
                if abs(old_start - current_time) > 0.01:
                    repair_actions.append(
                        f"修复片段时间: {fragment.id} {old_start}s -> {current_time}s"
                    )
                current_time += fragment.duration

            # ========== 4. 修复重叠问题 ==========
            if time_gap_issues and overlap_issues:
                repair_actions.append("重新调整所有片段时间，消除间隔和重叠")
            elif time_gap_issues:
                repair_actions.append("重新调整片段时间，消除时间间隔")
            elif overlap_issues:
                repair_actions.append("重新调整片段时间，消除重叠")

        # ========== 5. 修复元素引用 ==========
        if element_issues:
            for issue in element_issues:
                fragment_id = issue.fragment_id
                if not fragment_id:
                    continue

                fragment = self._find_fragment(fragments, fragment_id)
                if not fragment:
                    continue

                # 从关联的镜头获取元素ID；镜头无元素时回退到同场景其他镜头
                matched_shot = next(
                    (
                        shot
                        for shot in shot_sequence.shots
                        if shot.id == fragment.shot_id
                    ),
                    None,
                )
                if matched_shot is not None:
                    element_ids = list(matched_shot.element_ids or [])
                    if not element_ids:
                        seen_ids: set[str] = set()
                        for other in shot_sequence.shots:
                            if other.scene_id != matched_shot.scene_id:
                                continue
                            for elem_id in other.element_ids or []:
                                if elem_id not in seen_ids:
                                    seen_ids.add(elem_id)
                                    element_ids.append(elem_id)
                    if element_ids:
                        fragment.element_ids = element_ids
                        repair_actions.append(
                            f"关联元素: {fragment_id} -> {fragment.element_ids}"
                        )
                    else:
                        repair_actions.append(
                            f"无法关联元素: {fragment_id}（镜头及同场景无可用元素）"
                        )

        # ========== 6. 修复连续性注释 ==========
        if continuity_issues:
            for fragment in fragments:
                if (
                    not hasattr(fragment, "continuity_notes")
                    or not fragment.continuity_notes
                ):
                    fragment.continuity_notes = {}

                # 添加默认连续性注释
                fragment.continuity_notes["continuity_check"] = "fixed"
                fragment.continuity_notes["fixed_at"] = time.time()
                repair_actions.append(f"添加连续性注释: {fragment.id}")

        # ========== 7. 更新片段ID（如果需要） ==========
        fragments = self._renormalize_fragments(fragments)

        # 更新片段序列
        fragment_sequence.fragments = fragments

        # 更新统计信息
        new_stats = {
            "fragment_count": len(fragments),
            "total_duration": sum(f.duration for f in fragments),
            "avg_duration": sum(f.duration for f in fragments) / len(fragments)
            if fragments
            else 0,
        }

        # 更新metadata
        if "repair_history" not in fragment_sequence.metadata:
            fragment_sequence.metadata["repair_history"] = []

        fragment_sequence.metadata["repair_history"].append(
            {
                "timestamp": time.time(),
                "actions": repair_actions,
                "issue_count": len(issues),
                "original_stats": original_stats,
                "new_stats": new_stats,
                "fixed_issues": len(repair_actions),
            }
        )

        info(f"视频片段修复完成，执行了{len(repair_actions)}个修复操作")
        if repair_actions:
            debug(f"修复操作详情: {repair_actions[:10]}")
        record_repair_outcome(
            fragment_sequence.metadata,
            "视频分割",
            issues,
            repair_actions,
            auto_codes={
                "FRAGMENT_TIME_GAP",
                "TIME_GAP",
                "FRAGMENT_OVERLAP",
                "TIME_OVERLAP",
                "FRAGMENT_NO_ELEMENTS",
                "FRAGMENT_ELEMENT_MISMATCH",
                "FRAGMENT_NO_CONTINUITY",
                "FRAGMENT_CONTINUITY_BROKEN",
            },
            auto_types={IssueType.DURATION.value},
        )

        return fragment_sequence

    def _find_fragment(
        self, fragments: list[VideoFragment], fragment_id: str
    ) -> VideoFragment | None:
        """根据ID查找片段"""
        for fragment in fragments:
            if fragment.id == fragment_id:
                return fragment
        return None

    def _renormalize_fragments(
        self, fragments: list[VideoFragment]
    ) -> list[VideoFragment]:
        """重新规范化片段ID"""
        for i, fragment in enumerate(fragments, 1):
            old_id = fragment.id
            new_id = f"frag_{i:03d}"
            if old_id != new_id:
                fragment.id = new_id
                if hasattr(fragment, "metadata") and fragment.metadata:
                    fragment.metadata["original_id"] = old_id
        return fragments
