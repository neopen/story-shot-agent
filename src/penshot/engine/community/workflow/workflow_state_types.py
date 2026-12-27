"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_state_types.py
@Description: 分离的状态类型定义 - 执行状态与领域状态
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/4/29
"""

import time
import uuid
from collections.abc import Mapping
from dataclasses import field
from datetime import datetime
from typing import Any

from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    field_validator,
    model_serializer,
    model_validator,
)

from penshot.agents.storyboard_generator.video_splitter_models import FragmentSequence
from penshot.config.shot_config import ShotConfig
from penshot.core.contracts import FilmPlan
from penshot.core.domain.consistency_contract import (
    GlobalConsistencyContract,
)
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
)
from penshot.core.domain.quality_loop.repair_state import RepairState
from penshot.core.domain.quality_models import (
    QualityAuditReport,
    QualityRepairParams,
)
from penshot.core.domain.script_models import ParsedScript
from penshot.core.domain.shot_models import ShotSequence
from penshot.engine.community.workflow.workflow_film_plan import (
    create_film_plan,
    film_plan_from_legacy_domain,
    fragment_sequence_from_film_plan,
    instructions_from_film_plan,
    parsed_script_from_film_plan,
    quality_report_from_film_plan,
    rebind_film_plan,
    shot_sequence_from_film_plan,
    snapshot_agent_view,
    upsert_fragment_sequence,
    upsert_instructions,
    upsert_parsed_script,
    upsert_quality_report,
    upsert_shot_sequence,
)
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode


# ============================================================================
# 输入状态
# ============================================================================
class InputState(BaseModel):
    """工作流输入状态"""

    raw_script: str
    user_config: ShotConfig | None = None
    script_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    task_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    # 工作流总超时（秒）；None 表示回落到用户配置或默认值
    timeout: int | None = None

    # 下游回填的资产清单（M0.4.2）：允许调用方在提交任务时带回真实 asset_ref
    asset_manifest: dict[str, Any] | None = None

    @field_validator("raw_script")
    def script_not_empty(cls, v):
        if not v or not v.strip():
            raise ValueError("raw_script must not be empty")
        return v


# ============================================================================
# 领域状态 - 业务数据
# ============================================================================
class DomainState(BaseModel):
    """FilmPlan 聚合根与工作流执行辅助状态。"""

    film_plan: FilmPlan | None = None
    parse_errors: list[str] = Field(default_factory=list)
    parse_warnings: list[str] = Field(default_factory=list)

    current_shot_index: int | None = None
    shot_errors: dict[str, list] = Field(default_factory=dict)
    fragment_quality_scores: dict[str, float] = Field(default_factory=dict)
    prompt_templates_used: list[str] = Field(default_factory=list)

    audit_failures: list[str] = Field(default_factory=list)
    audit_warnings: list[str] = Field(default_factory=list)
    script_fidelity_report: dict[str, Any] | None = None
    # 忠实度修复后需回到某个阶段重建片段/提示词并重新审计的显式标记。
    fidelity_rebuild_pending: bool = False
    # 重建起始阶段：解析变更从 segment_shot 起，镜头变更从 split_video 起。
    fidelity_rebuild_from: str | None = None
    fidelity_reaudit_pending: bool = False
    # 连续人工 CONTINUE 但修复无进展的次数；达到上限后禁止继续空转。
    fidelity_stagnant_rounds: int = 0
    # 主质量修复收敛守门：同一批未解决问题反复出现时停止自动重试。
    quality_repair_fingerprint: str | None = None
    quality_repair_stagnant_rounds: int = 0
    # Phase B：跨审计轮次持久化反思计划与执行账本，支持 checkpoint 恢复。
    reflection_plan: dict[str, Any] | None = None
    reflection_history: list[dict[str, Any]] = Field(default_factory=list)
    reflection_round: int = 0
    # 修复执行器回执账本；与计划分离，避免把“计划”误当成“已修复”。
    reflection_execution_results: list[dict[str, Any]] = Field(default_factory=list)
    reflection_loop_report: dict[str, Any] | None = None
    human_review_records: list[dict[str, Any]] = Field(default_factory=list)
    audit_history: list[dict[str, Any]] = Field(default_factory=list)
    audit_executed: bool = False
    audit_timestamp: str | None = None
    last_audit_result: dict[str, Any] | None = None
    # Phase C：长剧本故事记忆索引与本轮证据化召回快照。

    contract: GlobalConsistencyContract | None = None
    asset_report: dict[str, Any] | None = None
    asset_plan: dict[str, Any] | None = None
    asset_manifest: dict[str, Any] | None = None
    contract_violations: list[dict[str, Any]] = Field(default_factory=list)

    continuity_issues: list[Any] = Field(default_factory=list)
    continuity_passed: bool = False
    continuity_retry_count: int = 0
    max_continuity_retries: int = 3
    needs_continuity_repair: bool = False
    continuity_rounds: list[dict[str, Any]] = Field(default_factory=list)

    fix_summary: dict[str, Any] = Field(default_factory=dict)
    repair_params: dict[PipelineNode, QualityRepairParams] = Field(default_factory=dict)
    repair_state: RepairState = Field(default_factory=RepairState)
    node_execution_history: list[dict[str, Any]] = Field(default_factory=list)

    _context_script_id: str = PrivateAttr(default="pending_script")
    _context_raw_script: str = PrivateAttr(default="")
    _context_task_id: str | None = PrivateAttr(default=None)
    _input_bound: bool = PrivateAttr(default=False)
    _view_source: FilmPlan | None = PrivateAttr(default=None)
    _view_snapshots: dict[str, Any] = PrivateAttr(default_factory=dict)
    _parsed_script_view: Any = PrivateAttr(default=None)
    _shot_sequence_view: Any = PrivateAttr(default=None)
    _fragment_sequence_view: Any = PrivateAttr(default=None)
    _instructions_view: Any = PrivateAttr(default=None)
    _audit_report_view: Any = PrivateAttr(default=None)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_domain(cls, value):
        """读取旧 DomainState checkpoint 并迁移到 FilmPlan。"""
        if not isinstance(value, Mapping) or "film_plan" in value:
            return value
        legacy_fields = {
            "parsed_script",
            "shot_sequence",
            "fragment_sequence",
            "instructions",
            "audit_report",
        }
        if not legacy_fields.intersection(value):
            return value
        parsed = value.get("parsed_script")
        parsed_data = snapshot_agent_view(parsed) if parsed is not None else {}
        metadata = parsed_data.get("metadata") or {}
        script_id = metadata.get("script_id") or "legacy_script"
        raw_script = metadata.get("raw_script") or "旧版检查点剧本"
        migrated = dict(value)
        migrated["film_plan"] = film_plan_from_legacy_domain(
            value, script_id, raw_script
        )
        for name in legacy_fields:
            migrated.pop(name, None)
        return migrated

    def bind_input(
        self, script_id: str, raw_script: str, task_id: str | None = None
    ) -> None:
        """绑定工作流输入，保证聚合根身份与输入一致。"""
        if (
            self._input_bound
            and self._context_script_id == script_id
            and self._context_raw_script == raw_script
            and self._context_task_id == task_id
        ):
            return
        self._commit_agent_views()
        self._context_script_id = script_id
        self._context_raw_script = raw_script
        self._context_task_id = task_id
        self._input_bound = True
        if self.film_plan is None:
            self.film_plan = create_film_plan(script_id, raw_script, task_id)
        else:
            self.film_plan = rebind_film_plan(
                self.film_plan, script_id, raw_script, task_id
            )
        self._invalidate_views()

    def _invalidate_views(self) -> None:
        self._view_source = self.film_plan
        self._view_snapshots = {}
        self._parsed_script_view = None
        self._shot_sequence_view = None
        self._fragment_sequence_view = None
        self._instructions_view = None
        self._audit_report_view = None

    def _ensure_view_source(self) -> None:
        if self._view_source is not self.film_plan:
            self._invalidate_views()

    def _read_view(self, name: str, reader) -> Any:
        self._ensure_view_source()
        view = getattr(self, f"_{name}_view")
        if view is None and self.film_plan is not None:
            view = reader(self.film_plan)
            setattr(self, f"_{name}_view", view)
            if view is not None:
                self._view_snapshots[name] = snapshot_agent_view(view)
        return view

    def _write_view(self, name: str, value: Any, writer) -> None:
        self._commit_agent_views(exclude={name})
        if value is None:
            setattr(self, f"_{name}_view", None)
            self._view_snapshots.pop(name, None)
            return
        if self.film_plan is None:
            self.film_plan = create_film_plan(
                self._context_script_id,
                self._context_raw_script or "待解析剧本",
                self._context_task_id,
            )
        self.film_plan = writer(self.film_plan, value)
        self._invalidate_views()
        setattr(self, f"_{name}_view", value)
        self._view_snapshots[name] = snapshot_agent_view(value)

    def _commit_agent_views(self, exclude: set[str] | None = None) -> None:
        self._ensure_view_source()
        excluded = exclude or set()
        writers = {
            "parsed_script": upsert_parsed_script,
            "shot_sequence": upsert_shot_sequence,
            "fragment_sequence": upsert_fragment_sequence,
            "instructions": upsert_instructions,
            "audit_report": upsert_quality_report,
        }
        dirty_views = [
            (getattr(self, f"_{name}_view"), writer)
            for name, writer in writers.items()
            if name not in excluded
            and getattr(self, f"_{name}_view") is not None
            and snapshot_agent_view(getattr(self, f"_{name}_view"))
            != self._view_snapshots.get(name)
        ]
        for view, writer in dirty_views:
            self.film_plan = writer(self.film_plan, view)
        if dirty_views:
            self._invalidate_views()

    @model_serializer(mode="wrap")
    def serialize_domain(self, handler):
        """checkpoint 只序列化 FilmPlan，不持久化 Agent DTO 视图。"""
        self._commit_agent_views()
        return handler(self)

    @property
    def parsed_script(self) -> ParsedScript | None:
        return self._read_view("parsed_script", parsed_script_from_film_plan)

    @parsed_script.setter
    def parsed_script(self, value: ParsedScript | None) -> None:
        self._write_view("parsed_script", value, upsert_parsed_script)

    @property
    def shot_sequence(self) -> ShotSequence | None:
        return self._read_view("shot_sequence", shot_sequence_from_film_plan)

    @shot_sequence.setter
    def shot_sequence(self, value: ShotSequence | None) -> None:
        self._write_view("shot_sequence", value, upsert_shot_sequence)

    @property
    def fragment_sequence(self) -> FragmentSequence | None:
        return self._read_view("fragment_sequence", fragment_sequence_from_film_plan)

    @fragment_sequence.setter
    def fragment_sequence(self, value: FragmentSequence | None) -> None:
        self._write_view("fragment_sequence", value, upsert_fragment_sequence)

    @property
    def instructions(self) -> AIVideoInstructions | None:
        return self._read_view("instructions", instructions_from_film_plan)

    @instructions.setter
    def instructions(self, value: AIVideoInstructions | None) -> None:
        self._write_view("instructions", value, upsert_instructions)

    @property
    def audit_report(self) -> QualityAuditReport | None:
        return self._read_view("audit_report", quality_report_from_film_plan)

    @audit_report.setter
    def audit_report(self, value: QualityAuditReport | None) -> None:
        self._write_view("audit_report", value, upsert_quality_report)

    def add_node_execution(self, node: PipelineNode):
        """添加节点执行记录"""
        self.node_execution_history.append(
            {
                "node": node.value,
                "timestamp": datetime.now().isoformat(),
            }
        )

    def current_revision(self) -> int:
        """返回 FilmPlan 当前 revision（未初始化时先绑定输入）。"""
        if self.film_plan is None:
            self.bind_input(
                self._context_script_id,
                self._context_raw_script or "待解析剧本",
                self._context_task_id,
            )
        return int(self.film_plan.revision) if self.film_plan is not None else 0

    def snapshot_film_plan(self) -> dict[str, Any] | None:
        """导出可供回滚的 FilmPlan 快照。"""
        if self.film_plan is None:
            return None
        return self.film_plan.model_dump(mode="json", by_alias=True)

    def restore_film_plan_snapshot(self, snapshot: dict[str, Any]) -> int:
        """从快照恢复 FilmPlan，并生成新的 revision（不复用旧号）。"""
        data = dict(snapshot)
        current_revision = int(self.film_plan.revision) if self.film_plan else 0
        snapshot_revision = int(data.get("revision", 0) or 0)
        data["revision"] = max(current_revision, snapshot_revision) + 1
        self.film_plan = FilmPlan.model_validate(data)
        self._invalidate_views()
        return int(self.film_plan.revision)


# ============================================================================
# 执行状态 - 控制流程
# ============================================================================
class ExecutionState(BaseModel):
    """执行状态 - 包含所有流程控制数据"""

    # 当前位置
    current_stage: AgentStage = AgentStage.START
    current_node: PipelineNode | None = None
    last_node: PipelineNode | None = None

    # 节点循环控制
    node_max_loops: dict[PipelineNode, int] = {
        PipelineNode.PARSE_SCRIPT: 3,
        PipelineNode.GENERATE_ASSETS: 2,
        PipelineNode.SEGMENT_SHOT: 5,
        PipelineNode.SPLIT_VIDEO: 5,
        PipelineNode.CONVERT_PROMPT: 5,
        PipelineNode.ROUTE_MODEL: 5,
        PipelineNode.AUDIT_QUALITY: 3,
        PipelineNode.CONTINUITY_CHECK: 5,
        PipelineNode.ERROR_HANDLER: 5,
        # 循环计数使用 >= 判断，2 表示允许一次人工决策
        PipelineNode.HUMAN_INTERVENTION: 2,
    }
    node_current_loops: dict[PipelineNode, int] = {}
    node_loop_exceeded: dict[PipelineNode, bool] = {}

    # 阶段重试控制
    stage_max_retries: dict[PipelineNode, int] = {
        PipelineNode.PARSE_SCRIPT: 3,
        PipelineNode.GENERATE_ASSETS: 2,
        PipelineNode.SEGMENT_SHOT: 3,
        PipelineNode.SPLIT_VIDEO: 3,
        PipelineNode.CONVERT_PROMPT: 3,
        PipelineNode.ROUTE_MODEL: 2,
        PipelineNode.AUDIT_QUALITY: 2,
        PipelineNode.CONTINUITY_CHECK: 2,
    }
    stage_current_retries: dict[PipelineNode, int] = {}

    # 全局循环控制
    global_max_loops: int = 30
    global_current_loops: int = 0
    global_loop_exceeded: bool = False

    # 重试统计
    total_retries: int = 0
    node_loop_details: list[dict[str, Any]] = []

    # 恢复标记
    recovery_flags: dict[str, Any] = {}

    # 时间管理
    workflow_start_time: float = field(default_factory=lambda: time.time())
    loop_warning_issued: bool = False

    # 人工干预
    needs_human_review: bool = False
    human_feedback: dict[str, Any] = {}
    human_intervention_info: dict[str, Any] = {}
    # 人工对资产提示词的编辑记录，跨多次生成节点累计保留
    asset_prompt_edits: list[dict[str, Any]] = []

    # 中止控制
    should_abort: bool = False

    def increment_node_loop(self, node: PipelineNode) -> bool:
        """增加节点循环计数，返回是否超限"""
        current = self.node_current_loops.get(node, 0)
        self.node_current_loops[node] = current + 1
        self.global_current_loops += 1

        max_loops = self.node_max_loops.get(node, 3)
        if current + 1 >= max_loops:
            self.node_loop_exceeded[node] = True
            return True

        if self.global_current_loops >= self.global_max_loops:
            self.global_loop_exceeded = True
            return True

        return False

    def increment_stage_retry(self, node: PipelineNode):
        """增加阶段重试计数"""
        current = self.stage_current_retries.get(node, 0)
        self.stage_current_retries[node] = current + 1
        self.total_retries += 1

    def can_retry_stage(self, node: PipelineNode) -> bool:
        """检查阶段是否可以重试"""
        current = self.stage_current_retries.get(node, 0)
        max_retries = self.stage_max_retries.get(node, 3)
        return current < max_retries and not self.global_loop_exceeded


# ============================================================================
# 错误状态 - 统一错误管理
# ============================================================================
class ErrorState(BaseModel):
    """错误状态 - 统一的错误管理"""

    error: str | None = None
    error_source: PipelineNode | None = None
    error_messages: list[str] = []
    error_handling_history: list[dict[str, Any]] = []
    last_error_timestamp: str | None = None

    def add_error(self, message: str, source: PipelineNode | None = None):
        """添加错误信息"""
        self.error_messages.append(message)
        self.error = message
        if source:
            self.error_source = source
        self.last_error_timestamp = datetime.now().isoformat()

        self.error_handling_history.append(
            {
                "message": message,
                "source": source.value if source else None,
                "timestamp": self.last_error_timestamp,
                "retry_count": len(
                    [
                        e
                        for e in self.error_handling_history
                        if e.get("source") == (source.value if source else None)
                    ]
                ),
            }
        )

    def clear_errors(self):
        """清除所有错误"""
        self.error = None
        self.error_source = None
        self.error_messages = []

    def has_errors(self) -> bool:
        """检查是否有错误"""
        return len(self.error_messages) > 0


# ============================================================================
# 配置状态 - 运行时配置
# ============================================================================
class ConfigState(BaseModel):
    """配置状态 - 运行时配置参数"""

    # 镜头参数
    max_shot_duration: float = 30.0
    min_shot_duration: float = 1.0

    # 片段参数
    max_fragment_duration: float = 5.0
    min_fragment_duration: float = 1.0

    # 提示词参数
    max_prompt_length: int = 200
    min_prompt_length: int = 10

    @field_validator("max_fragment_duration")
    def fragment_duration_valid(cls, v, values):
        min_dur = values.data.get("min_fragment_duration", 1.0)
        if v <= min_dur:
            raise ValueError(
                "max_fragment_duration must be greater than min_fragment_duration"
            )
        return v

    @field_validator("max_prompt_length")
    def prompt_length_valid(cls, v, values):
        min_len = values.data.get("min_prompt_length", 10)
        if v <= min_len:
            raise ValueError("max_prompt_length must be greater than min_prompt_length")
        return v


# ============================================================================
# 输出状态 - 最终结果
# ============================================================================
class OutputState(BaseModel):
    """输出状态 - 工作流输出结果"""

    final_output: dict[str, Any] | None = None
    workflow_status: str = "running"

    def set_completed(self, data: dict[str, Any]):
        """标记任务完成"""
        self.final_output = data
        self.workflow_status = "completed"

    def set_failed(self, error: str):
        """标记任务失败"""
        self.final_output = {"error": error}
        self.workflow_status = "failed"


# ============================================================================
# 组合状态 - 完整的工作流状态
# ============================================================================
class WorkflowState(BaseModel):
    """
    完整的工作流状态 - 使用组合而非继承
    """

    # 输入
    input: InputState

    # 领域数据
    domain: DomainState = field(default_factory=DomainState)

    # 执行控制
    execution: ExecutionState = field(default_factory=ExecutionState)

    # 错误管理
    errors: ErrorState = field(default_factory=ErrorState)

    # 配置
    config: ConfigState = field(default_factory=ConfigState)

    # 输出
    output: OutputState = field(default_factory=OutputState)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_checkpoint(cls, value):
        """迁移旧 WorkflowState checkpoint 的领域字段。"""
        if not isinstance(value, Mapping):
            return value
        domain = value.get("domain")
        if not isinstance(domain, Mapping) or "film_plan" in domain:
            return value
        legacy_fields = {
            "parsed_script",
            "shot_sequence",
            "fragment_sequence",
            "instructions",
            "audit_report",
        }
        if not legacy_fields.intersection(domain):
            return value
        input_data = snapshot_agent_view(value.get("input", {}))
        migrated = dict(value)
        migrated_domain = dict(domain)
        migrated_domain["film_plan"] = film_plan_from_legacy_domain(
            domain,
            input_data.get("script_id", "legacy_script"),
            input_data.get("raw_script", "旧版检查点剧本"),
            input_data.get("task_id"),
        )
        for name in legacy_fields:
            migrated_domain.pop(name, None)
        migrated["domain"] = migrated_domain
        return migrated

    @model_validator(mode="after")
    def validate_consistency(self):
        """验证状态一致性并初始化 FilmPlan。"""
        self.domain.bind_input(
            self.input.script_id,
            self.input.raw_script,
            self.input.task_id,
        )
        # 验证片段时长配置
        if self.config.max_fragment_duration <= self.config.min_fragment_duration:
            raise ValueError(
                "max_fragment_duration must be greater than min_fragment_duration"
            )
        # 验证提示词长度配置
        if self.config.max_prompt_length <= self.config.min_prompt_length:
            raise ValueError("max_prompt_length must be greater than min_prompt_length")
        return self

    def snapshot(self) -> "WorkflowState":
        """提交缓存视图并创建可异步消费的深拷贝。"""
        self.domain._commit_agent_views()
        return self.model_copy(deep=True)

    @classmethod
    def from_raw_script(cls, raw_script: str, **kwargs) -> "WorkflowState":
        """从原始剧本创建工作流状态"""
        return cls(input=InputState(raw_script=raw_script, **kwargs))

    def model_dump(self, *args, exclude_unset=True, **kwargs):
        """优化序列化，默认排除未设置的字段。"""
        self.domain.bind_input(
            self.input.script_id,
            self.input.raw_script,
            self.input.task_id,
        )
        return super().model_dump(*args, exclude_unset=exclude_unset, **kwargs)

    def model_dump_json(self, *args, exclude_unset=True, **kwargs):
        """优化JSON序列化，默认排除未设置的字段。"""
        self.domain.bind_input(
            self.input.script_id,
            self.input.raw_script,
            self.input.task_id,
        )
        return super().model_dump_json(*args, exclude_unset=exclude_unset, **kwargs)

    # 向后兼容属性
    @property
    def raw_script(self):
        return self.input.raw_script

    @property
    def task_id(self):
        return self.input.task_id

    @property
    def script_id(self):
        return self.input.script_id

    @property
    def current_stage(self):
        return self.execution.current_stage

    @current_stage.setter
    def current_stage(self, value):
        self.execution.current_stage = value

    @property
    def current_node(self):
        return self.execution.current_node

    @current_node.setter
    def current_node(self, value):
        self.execution.current_node = value

    def add_error(self, message: str, source: PipelineNode | None = None):
        """向后兼容的错误添加方法"""
        self.errors.add_error(message, source)

    def add_node_execution(self, node: PipelineNode):
        """向后兼容的节点执行记录方法"""
        self.domain.add_node_execution(node)
