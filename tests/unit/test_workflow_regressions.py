"""工作流回归测试：历史统计、阶段问题、连续性缓存、审查缓存与音频链。"""

import time
from types import SimpleNamespace

from penshot.agents.base.base_repairable_agent import BaseRepairableAgent
from penshot.agents.prompt_generator.llm_prompt_converter import (
    LLMPromptConverter,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
    _canonical_action,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityIssueType,
)
from penshot.agents.quality_validator.llm_quality_auditor import (
    LLMQualityAuditor,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoPrompt,
)
from penshot.core.domain.quality_enums import (
    AuditStatus,
    IssueType,
)
from penshot.core.domain.quality_models import (
    BasicViolation,
    QualityAuditReport,
    SeverityLevel,
)
from penshot.core.domain.script_models import ParsedScript
from penshot.engine.community.retrieval.memory.memory_models import MemoryLevel
from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_memory import (
    WorkflowMemory,
    stage_issues_key,
    unwrap_stage_stats,
)
from penshot.engine.community.workflow.workflow_models import (
    PipelineNode,
    PipelineState,
)
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState

# ===================== 历史统计包装解包 =====================


def test_unwrap_stage_stats_accepts_wrapper_and_plain():
    wrapped = {"summary": "x", "latest_stats": {"completeness_score": 0.3}}
    assert unwrap_stage_stats(wrapped) == {"completeness_score": 0.3}
    assert unwrap_stage_stats({"completeness_score": 0.9}) == {
        "completeness_score": 0.9
    }
    assert unwrap_stage_stats(None) == {}
    assert unwrap_stage_stats("bad") == {}


class _DummyRepairableAgent(BaseRepairableAgent):
    def process(self, *args, **kwargs):
        return None

    def detect_issues(self, result, node_params):
        return []


def test_empty_history_stats_not_marked_poor():
    """无历史统计时不能判定为 poor，否则首轮误开增强验证。"""
    agent = _DummyRepairableAgent()
    agent.apply_historical_context({"historical_stats": {}})

    insights = agent.get_historical_insights()
    assert insights.get("stats") == {}
    assert "quality_level" not in insights


def test_poor_history_stats_still_detected():
    agent = _DummyRepairableAgent()
    agent.apply_historical_context({"historical_stats": {"completeness_score": 0.3}})

    assert agent.get_historical_insights()["quality_level"] == "poor"


def test_non_parse_stats_not_marked_poor():
    """分镜/切片/提示词统计不含 completeness_score，不得按 0 分判为 poor。"""
    agent = _DummyRepairableAgent()
    agent.apply_historical_context(
        {"historical_stats": {"shot_count": 12, "success": True}}
    )

    assert "quality_level" not in agent.get_historical_insights()


# ===================== 阶段问题去重与替换 =====================


class _FakeMemory:
    def __init__(self):
        self.store = {}

    def get(self, key, level=None, default=None):
        return self.store.get(key, default)

    def add(self, input_text, output_text, level=None, metadata=None):
        self.store[input_text] = output_text


def _issue(code, description, fragment_id="frag_001"):
    return {
        "issue_code": code,
        "issue_type": code,
        "description": description,
        "fragment_id": fragment_id,
        "source_node": "convert_prompt",
    }


def test_stage_issues_deduped_and_replaced():
    memory = _FakeMemory()
    workflow_memory = WorkflowMemory("SN", memory, None)
    key = stage_issues_key("convert_prompt")

    workflow_memory.store_stage_issues(
        "convert_prompt", [_issue("a", "重复"), _issue("a", "重复")]
    )
    assert len(workflow_memory.get_memory_list(key, MemoryLevel.SHORT_TERM)) == 1

    workflow_memory.store_stage_issues("convert_prompt", [_issue("b", "新问题")])
    stored = workflow_memory.get_memory_list(key, MemoryLevel.SHORT_TERM)
    assert [item["issue_code"] for item in stored] == ["b"]


def test_stage_issues_cleared_when_round_has_none():
    memory = _FakeMemory()
    workflow_memory = WorkflowMemory("SN", memory, None)
    key = stage_issues_key("segment_shot")

    workflow_memory.store_stage_issues("segment_shot", [_issue("a", "旧问题")])
    workflow_memory.store_stage_issues("segment_shot", [])

    assert workflow_memory.get_memory_list(key, MemoryLevel.SHORT_TERM) == []


class _CleanSegmenter:
    """修复后已无问题的分镜器桩，记录重算调用次数"""

    def __init__(self):
        self.calls = 0

    def detect_issues(self, shot_sequence, parsed_script):
        self.calls += 1
        return []


def test_refresh_stage_issues_clears_fixed_issues():
    """修复后必须重算阶段问题，避免已修复的 shot_repetitive 残留并触发空转。"""
    memory = _FakeMemory()
    nodes = object.__new__(WorkflowNodes)
    nodes.workflow_memory = WorkflowMemory("SN", memory, None)
    nodes.shot_segmenter = _CleanSegmenter()
    state = SimpleNamespace(
        domain=SimpleNamespace(shot_sequence=object(), parsed_script=object())
    )
    key = stage_issues_key("segment_shot")

    nodes.workflow_memory.store_stage_issues(
        "segment_shot", [_issue("shot_repetitive", "重复镜头", fragment_id="shot_006")]
    )
    nodes._refresh_stage_issues(state, [PipelineNode.SEGMENT_SHOT])

    assert nodes.shot_segmenter.calls == 1
    assert nodes.workflow_memory.get_memory_list(key, MemoryLevel.SHORT_TERM) == []


# ===================== 动作判定与跨轮缓存 =====================


def test_negated_action_is_ignored():
    assert _canonical_action("他没有回头") is None
    assert _canonical_action("她没回头继续走") is not None  # 走的动作未被否定


def test_non_negated_turn_action_matches_group():
    canonical = _canonical_action("他回头看")
    assert canonical is not None and "回头" in canonical


def _action_break_shots():
    return SimpleNamespace(
        shots=[
            SimpleNamespace(
                id="s1",
                description="小明向前走",
                main_character="小明",
                scene_id="scene_001",
            ),
            SimpleNamespace(
                id="s2",
                description="小明转身跑开",
                main_character="小明",
                scene_id="scene_001",
            ),
        ]
    )


def test_action_break_reported_every_round_and_not_auto_fixable():
    """跨轮复用 checker 时，同一动作断裂每轮都必须重新上报。"""
    checker = ContinuityGuardianChecker()
    context = {"shot_sequence": _action_break_shots()}

    first = checker.check_all_continuity(context)
    second = checker.check_all_continuity(context)

    for result in (first, second):
        issues = result.issues_by_type.get(ContinuityIssueType.ACTION_BREAK.value)
        assert issues
        assert all(issue.auto_fixable is False for issue in issues)


# ===================== LLM 审查内容指纹缓存 =====================


class _CountingAuditor(LLMQualityAuditor):
    def __init__(self):
        self.calls = 0
        super().__init__(llm_client=None, config=ShotConfig(enable_llm=False))

    def _call_llm_audit(self, instructions, historical_context=None):
        self.calls += 1
        return {
            "status": AuditStatus.PASSED.value,
            "summary": "ok",
            "issues": [],
            "fragments_checked": [
                fragment.fragment_id for fragment in instructions.fragments
            ],
            "quality_score": 90,
            "timestamp": time.time(),
        }


def _audit_instructions(prompt="a"):
    return SimpleNamespace(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=2)],
        project_info={"title": "测试"},
    )


def test_llm_audit_reruns_when_prompt_changes():
    auditor = _CountingAuditor()
    instructions = _audit_instructions("原始提示词")

    auditor.audit(instructions)
    assert auditor.calls == 1

    # 内容未变时走缓存
    auditor.audit(instructions)
    assert auditor.calls == 1

    # 修复轮改写提示词后必须重新审查
    auditor.audit(_audit_instructions("修复后的提示词"))
    assert auditor.calls == 2


# ===================== 音频链跨轮重置 =====================


class _TrackingConverter(LLMPromptConverter):
    def __init__(self):
        self.seen_audio_ids = []
        super().__init__(llm_client=None, config=ShotConfig(enable_llm=False))

    def _build_element_map(self):
        self.element_map = {}

    def _convert_fragment_with_llm(self, fragment, historical_context):
        self.seen_audio_ids.append(self.last_audio_id)
        return AIVideoPrompt(fragment_id=fragment.id, prompt="test", duration=2)


def test_convert_resets_audio_chain_per_round():
    converter = _TrackingConverter()
    converter.last_audio_id = "audio_010"

    fragment_sequence = SimpleNamespace(
        source_info={},
        stats={},
        fragments=[SimpleNamespace(id="frag_001")],
    )

    converter.convert(fragment_sequence, ParsedScript(title="测试"), None, None)

    assert converter.seen_audio_ids == [None]


# ===================== 审计决策写入状态 =====================


def test_decide_after_audit_persists_last_audit_result():
    """审计决策必须能写入 last_audit_result，供执行汇总读取。"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES, score=90.0
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.VALID
    assert state.domain.last_audit_result["score"] == 90.0
    assert state.domain.last_audit_result["status"] == AuditStatus.MINOR_ISSUES.value


def _moderate_violation(issue_code: str) -> BasicViolation:
    return BasicViolation.create(
        issue_code=issue_code,
        issue_type=IssueType.CHARACTER,
        issue_desc="角色未在镜头中出现",
        severity=SeverityLevel.MODERATE,
    )


def test_decide_after_audit_continues_for_manual_only_moderate_issues():
    """中度问题已如实标记人工项（无自动策略）时不得反复修复直至循环超时"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MODERATE_ISSUES,
        score=85.0,
        violations=[_moderate_violation("character_not_in_shots")],
        metadata={
            "requires_manual_fix": [
                {
                    "stage": "分镜生成",
                    "issue_code": "character_not_in_shots",
                    "fragment_id": "",
                    "reason": "修复器无对应策略",
                }
            ]
        },
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.VALID


def test_decide_after_audit_repairs_moderate_issues_with_auto_strategy():
    """存在自动策略可覆盖的中度问题时仍需修复"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MODERATE_ISSUES,
        score=85.0,
        violations=[_moderate_violation("shot_repetitive")],
        metadata={},
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.NEEDS_REPAIR


def test_decide_after_audit_manual_only_wins_over_loop_limit():
    """最后一轮审计只剩人工项时不得因循环上限误判为需要人工"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    # 让本轮成为允许的最后一轮：再次进入即触发节点循环上限
    state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 2
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MODERATE_ISSUES,
        score=85.0,
        violations=[_moderate_violation("character_not_in_shots")],
        metadata={
            "requires_manual_fix": [
                {
                    "stage": "分镜生成",
                    "issue_code": "character_not_in_shots",
                    "fragment_id": "",
                    "reason": "修复器无对应策略",
                }
            ]
        },
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.VALID


def test_decide_after_audit_auto_fixable_still_blocked_by_loop_limit():
    """仍有可自动修复项时，循环上限照常生效"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 2
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MODERATE_ISSUES,
        score=85.0,
        violations=[_moderate_violation("shot_repetitive")],
        metadata={},
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.FAILED


def test_decide_after_audit_passed_wins_over_loop_limit():
    """最后一轮审计通过时必须直接放行，不得被循环上限误判失败"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 2
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.PASSED,
        score=100.0,
        violations=[],
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.SUCCESS


def test_decide_after_audit_minor_issues_win_over_loop_limit():
    """最后一轮审计为可接受的轻微问题时必须直接放行，而不是耗尽循环转人工"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 2
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES,
        score=90.0,
        violations=[
            BasicViolation.create(
                issue_code="action_insufficient",
                issue_type=IssueType.ACTION,
                issue_desc="轻微动作描写不足",
                severity=SeverityLevel.WARNING,
            )
        ],
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.VALID


def test_decide_after_audit_minor_issues_over_three_still_release():
    """轻微问题数量超过 3 个时仍属于可放行结论，不得触发审计循环失败"""
    decision = PipelineDecision()
    state = WorkflowState.from_raw_script("测试剧本")
    state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 2
    state.domain.audit_report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES,
        score=80.0,
        violations=[
            BasicViolation.create(
                issue_code="fragment_no_elements",
                issue_type=IssueType.FRAGMENT,
                issue_desc="片段未关联剧本元素",
                severity=SeverityLevel.WARNING,
                fragment_id=f"frag_{index:03d}",
            )
            for index in range(1, 5)
        ],
    )

    result = decision.decide_after_audit(state)

    assert result == PipelineState.VALID


# ===================== 修复反复失败根因回归 =====================


def test_llm_violation_without_code_falls_into_unclassified():
    """LLM 未返回问题码时归入 UNCLASSIFIED，不再生成合成码"""
    auditor = _CountingAuditor()

    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "issues": [
                {
                    "target_refs": ["frag_001"],
                    "message": "手指悬停动作不明确",
                    "severity": "MAJOR",
                    "expected": "补充手指细节",
                }
            ],
        },
        [{"id": "frag_001", "prompt": "a hand hovering near a door"}],
    )

    issue = normalized["issues"][0]
    assert issue["code"] == "UNCLASSIFIED"
    assert issue["target_refs"] == ["frag_001"]
    assert normalized["normalization"]["unclassified"] == 1


def test_parse_scene_insufficient_not_flagged_for_natural_single_scene():
    """自然语言单场短剧本不应被误判为场景数不足"""
    from penshot.agents.script_parser.agent import ScriptParserAgent
    from penshot.core.domain.script_models import (
        BaseElement,
        CharacterInfo,
        ElementType,
        SceneInfo,
    )

    agent = ScriptParserAgent(llm=None, config=ShotConfig(enable_llm=False))
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_001",
                location="客厅",
                elements=[
                    BaseElement(
                        id="e1",
                        type=ElementType.DIALOGUE,
                        sequence=1,
                        character="周宁",
                        content="你还没睡？",
                        emotion="neutral",
                        duration=2.0,
                    )
                ],
            )
        ],
        characters=[
            CharacterInfo(
                name="周宁",
                gender="unknown",
                role="protagonist",
                description="主角，短发，深色外套",
            )
        ],
    )
    issues = agent.detect_parse_issues(script, "周宁：你还没睡？")

    assert "scene_insufficient" not in {issue.issue_code for issue in issues}


def test_quality_repair_convergence_escalates_repeated_findings():
    """同一批高优问题修复后重复出现时停止自动重试并转人工"""
    nodes = object.__new__(WorkflowNodes)
    state = WorkflowState.from_raw_script("测试剧本")
    violation = BasicViolation.create(
        "llm_action_frag_001",
        IssueType.ACTION,
        "手指悬停动作不明确",
        severity=SeverityLevel.MAJOR,
        fragment_id="frag_001",
    )
    report = QualityAuditReport(
        status=AuditStatus.MAJOR_ISSUES, score=65.0, violations=[violation]
    )

    nodes._check_quality_repair_convergence(state, report, [])
    assert state.execution.needs_human_review is False

    nodes._check_quality_repair_convergence(state, report, [])
    assert state.execution.needs_human_review is True
    assert report.metadata["repair_stagnated"] is True
    assert report.metadata["repair_stagnated_findings"][0]["issue_code"] == (
        "llm_action_frag_001"
    )
    assert state.execution.human_intervention_info["reason"] == (
        "quality_repair_stagnated"
    )

    state.domain.audit_report = report
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN
