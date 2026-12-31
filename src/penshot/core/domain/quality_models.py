"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: quality_models.py
@Description: 质量审核模型
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/19 22:58
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from penshot.core.domain.quality_enums import (
    AuditStatus,
    IssueType,
    RuleType,
    SeverityLevel,
)
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.version import __version__


class BasicViolation(BaseModel):
    """MVP违规记录"""

    issue_type: IssueType = Field(..., description="问题类型")
    issue_code: str | None = Field(
        default=None,
        description="问题子类型，如 'empty', 'too_long', 'missing_character' 等",
    )
    issue_desc: str | None = Field(default=None, description="问题描述")
    issue_value: Any | None = Field(default=None, description="问题值，如 '508' 等")
    standard_value: Any | None = Field(default=None, description="标准规范值")
    source_node: PipelineNode | None = Field(default=None, description="问题来源阶段")
    severity: Literal[
        SeverityLevel.INFO,
        SeverityLevel.WARNING,
        SeverityLevel.ERROR,
        SeverityLevel.MAJOR,
        SeverityLevel.MODERATE,
        SeverityLevel.CRITICAL,
    ] = Field(default=SeverityLevel.WARNING, description="严重程度")
    description: str | None = Field(default=None, description="详细描述")
    fragment_id: str | None = Field(default=None, description="涉及的片段ID")
    asset_id: str | None = Field(
        default=None, description="涉及的资产ID（FR-064：资产相关违规需可定位）"
    )
    suggestion: str | None = Field(default=None, description="改进建议")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BasicViolation":
        """从字典创建实例"""
        return cls(
            issue_code=data.get("issue_code", ""),
            issue_type=IssueType(data.get("issue_type", "other")),
            issue_desc=data.get("issue_desc", ""),
            severity=SeverityLevel(data.get("severity", "warning")),
            fragment_id=data.get("fragment_id"),
            asset_id=data.get("asset_id"),
            suggestion=data.get("suggestion"),
            source_node=PipelineNode(data.get("source_node"))
            if data.get("source_node")
            else None,
        )

    @classmethod
    def create(
        cls,
        issue_code: str,
        issue_type: IssueType,
        issue_desc: str,
        issue_value: Any | None = None,
        standard_value: Any | None = None,
        severity: SeverityLevel = SeverityLevel.WARNING,
        fragment_id: str | None = None,
        asset_id: str | None = None,
        suggestion: str | None = None,
        source_node: PipelineNode = PipelineNode.AUDIT_QUALITY,
    ) -> "BasicViolation":
        """添加违规记录"""
        return BasicViolation(
            issue_type=issue_type,
            issue_code=issue_code,
            issue_desc=issue_desc,
            issue_value=issue_value,
            standard_value=standard_value,
            source_node=source_node,
            severity=severity,
            fragment_id=fragment_id,
            asset_id=asset_id,
            suggestion=suggestion,
        )

    @classmethod
    def create_violation(
        cls,
        rule_type: RuleType,
        issue_value: Any | None = None,
        standard_value: Any | None = None,
        severity: SeverityLevel = SeverityLevel.WARNING,
        fragment_id: str | None = None,
        asset_id: str | None = None,
        suggestion: str | None = None,
        source_node: PipelineNode = PipelineNode.AUDIT_QUALITY,
    ) -> "BasicViolation":
        """添加违规记录"""
        return cls.create(
            issue_code=rule_type.code,
            issue_type=rule_type.issue_type,
            issue_desc=rule_type.description,
            issue_value=issue_value,
            standard_value=standard_value,
            severity=severity,
            fragment_id=fragment_id,
            asset_id=asset_id,
            suggestion=suggestion,
            source_node=source_node,
        )


class QualityRepairParams(BaseModel):
    fix_needed: bool = Field(default=False, description="是否需要修复")

    issue_count: int = Field(default=0, description="问题数量")

    issue_types: list[str] = Field(default_factory=list, description="修复类型")

    issue_codes: list[str] = Field(
        default_factory=list, description="确定性问题码，供确定性修复分支精确匹配"
    )

    issues: list[Any] = Field(
        default_factory=list,
        description="完整问题列表（可以是 BasicViolation 或 ContinuityIssue）",
    )

    fragments: list[str] = Field(default_factory=list, description="对应的片段ID集合")

    suggestions: dict[str, list[str]] | None = Field(
        default=None, description="修复建议"
    )

    severity_summary: dict[str, int] | None = Field(
        default=None, description="严重程度摘要"
    )

    def add_issue_type(self, issue_type: Any) -> None:
        """添加问题类型（自动转换为字符串）"""
        if hasattr(issue_type, "value"):
            type_str = issue_type.value
        else:
            type_str = str(issue_type)

        if type_str not in self.issue_types:
            self.issue_types.append(type_str)

    def add_issue_code(self, issue_code: Any) -> None:
        """添加确定性问题码（canonical 大写并去重）"""
        code_str = str(getattr(issue_code, "value", issue_code) or "").strip().upper()
        if code_str and code_str not in self.issue_codes:
            self.issue_codes.append(code_str)

    def add_suggestion(self, key: str, suggestion: str) -> None:
        """添加修复建议（同一键下相同建议只保留一份）"""
        if self.suggestions is None:
            self.suggestions = {}
        bucket = self.suggestions.setdefault(key, [])
        if suggestion not in bucket:
            bucket.append(suggestion)

    def get_issue_type_objects(self) -> list[Any]:
        """获取原始问题类型对象（需要外部转换）"""
        # 注意：这个方法返回的是字符串，需要外部根据上下文转换
        return self.issue_types

    def format_issue_details(self, limit: int = 20) -> list[str]:
        """把完整问题列表压缩为可放入模型上下文的自检反馈条目。"""
        details: list[str] = []
        for issue in (self.issues or [])[:limit]:
            if isinstance(issue, dict):
                code = issue.get("issue_code") or issue.get("issue_type") or ""
                desc = issue.get("issue_desc") or issue.get("description") or ""
                fragment_id = issue.get("fragment_id") or ""
                suggestion = issue.get("suggestion") or ""
            else:
                code = getattr(issue, "issue_code", "") or getattr(
                    issue, "issue_type", ""
                )
                desc = getattr(issue, "issue_desc", "") or getattr(
                    issue, "description", ""
                )
                fragment_id = getattr(issue, "fragment_id", "") or ""
                suggestion = getattr(issue, "suggestion", "") or ""

            parts = [
                str(part).strip() for part in (code, desc, fragment_id, suggestion)
            ]
            code_text, desc_text, fragment_text, suggestion_text = parts
            line = code_text or desc_text
            if fragment_text:
                line = (
                    f"{line}（片段 {fragment_text}）"
                    if line
                    else f"片段 {fragment_text}"
                )
            if desc_text and desc_text != code_text:
                line = f"{line}: {desc_text}" if line else desc_text
            if suggestion_text:
                line = (
                    f"{line}；修复建议: {suggestion_text}" if line else suggestion_text
                )
            if line:
                details.append(line)
        return details


class QualityAuditReport(BaseModel):
    """MVP质量审查报告"""

    # 元数据
    metadata: dict[str, Any] = Field(
        default_factory=lambda: {
            "audited_at": datetime.now().isoformat(),
            "version": __version__,
            "auditor_type": "basic",
        }
    )

    # 项目信息
    project_info: dict[str, Any] = Field(
        default_factory=lambda: {
            "title": "",
            "fragment_count": 0,
            "total_duration": 0.0,
        }
    )

    # 审查状态
    status: AuditStatus = Field(
        default=AuditStatus.PASSED,
        description="审查状态：passed=通过, needs_revision=需要调整, failed=失败",
    )

    # 检查明细
    checks: list[dict[str, Any]] = Field(
        default_factory=list, description="执行的检查项目"
    )

    # 违规记录
    violations: list[BasicViolation] = Field(
        default_factory=list, description="发现的违规问题"
    )

    # 统计数据
    stats: dict[str, Any] = Field(
        default_factory=lambda: {
            "total_checks": 0,
            "passed_checks": 0,
            SeverityLevel.WARNING.value: 0,
            SeverityLevel.ERROR.value: 0,
            "fragments_checked": 0,
        }
    )

    # 简单建议
    suggestions: list[str] = Field(
        default_factory=lambda: ["检查所有片段时长是否≤5秒", "确保没有空提示词"]
    )

    # 最终结论
    conclusion: str = Field(
        default="审查通过，可以开始视频生成", description="审查结论"
    )

    score: float = Field(
        default=100.0,
        description="质量评分（0-100）；检测阶段即本值，修复后见 post_repair_score",
    )

    detection_score: float = Field(
        default=100.0,
        description="检测评分（修复前），用于和修复后评分分列展示",
    )

    post_repair_score: float | None = Field(
        default=None,
        description="修复后评分；未执行任何修复时与 detection_score 一致",
    )

    detailed_analysis: dict[str, Any] | None = Field(
        default=None, description="详细分析报告"
    )

    issues_source: dict[PipelineNode, list[BasicViolation]] | None = Field(
        default=None, description="问题来源"
    )

    repair_params: dict[PipelineNode, QualityRepairParams] | None = Field(
        default=None, description="修复参数"
    )

    def calculate_weighted_score(self) -> float:
        """统一计算加权分数"""
        if not self.violations:
            return 100.0

        severity_weights = {
            "info": 0,
            "warning": 5,
            "moderate": 10,
            "major": 25,
            "critical": 40,
            "error": 60,
        }

        base_score = 100.0
        for v in self.violations:
            severity: Any = v.severity
            if hasattr(severity, "value"):
                severity = severity.value
            penalty = severity_weights.get(str(severity).lower(), 5)
            base_score -= penalty

        return max(0.0, min(100.0, base_score))

    def determine_status_from_score(self) -> "AuditStatus":
        """根据分数确定状态"""
        if self.score >= 90:
            return AuditStatus.PASSED
        elif self.score >= 75:
            return AuditStatus.MINOR_ISSUES
        elif self.score >= 60:
            return AuditStatus.MODERATE_ISSUES
        elif self.score >= 40:
            return AuditStatus.MAJOR_ISSUES
        elif self.score >= 20:
            return AuditStatus.CRITICAL_ISSUES
        else:
            return AuditStatus.FAILED

    def _has_severity(self, severity: SeverityLevel) -> bool:
        """检查是否存在指定严重程度的问题"""
        if not hasattr(self, "stats"):
            return False
        severity_str = severity.value if hasattr(severity, "value") else str(severity)
        return int(self.stats.get(severity_str, 0)) > 0


@dataclass
class RepairHistory:
    """修复历史记录"""

    timestamp: float
    stage: str
    issue_count: int
    issues_fixed: list[str]
    success: bool
