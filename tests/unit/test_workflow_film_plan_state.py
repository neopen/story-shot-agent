"""FilmPlan 规范工作流状态与旧 Agent 视图的兼容测试。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from penshot.agents.prompt_generator.prompt_converter_models import (
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
    CameraControl,
)
from penshot.agents.quality_validator.continuity.consistency_contract import (
    GlobalConsistencyContract,
)
from penshot.agents.quality_validator.quality_auditor_models import (
    QualityAuditReport,
)
from penshot.agents.script_parser.script_parser_models import (
    BaseElement,
    CharacterInfo,
    ParsedScript,
    SceneInfo,
)
from penshot.agents.shot_planner.shot_segmenter_models import (
    ShotInfo,
    ShotSequence,
    ShotType,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.core.contracts import validate_film_plan
from penshot.engine.community.workflow.workflow_state_types import WorkflowState

VIEW_NAMES = (
    "parsed_script",
    "shot_sequence",
    "fragment_sequence",
    "instructions",
    "audit_report",
)


def _legacy_views() -> dict[str, Any]:
    """构造覆盖五个 Agent 边界的最小 DTO 集合。"""
    return {
        "parsed_script": ParsedScript(
            title="雨夜",
            characters=[
                CharacterInfo(name="林小雨", gender="female", role="主角"),
                CharacterInfo(name="李雷", gender="male", role="主角"),
            ],
            scenes=[
                SceneInfo(
                    id="scene_001",
                    location="咖啡店",
                    time_of_day="night",
                    weather="rainy",
                    elements=[
                        BaseElement(
                            id="elem_001",
                            type="dialogue",
                            sequence=1,
                            content="你来了。",
                            character="林小雨",
                            target_character="李雷",
                        )
                    ],
                )
            ],
        ),
        "shot_sequence": ShotSequence(
            shots=[
                ShotInfo(
                    id="shot_001",
                    scene_id="scene_001",
                    description="林小雨抬头看向门口",
                    duration=3.0,
                    shot_type=ShotType.WIDE_SHOT,
                    main_character="林小雨",
                    element_ids=["elem_001"],
                )
            ]
        ),
        "fragment_sequence": FragmentSequence(
            fragments=[
                VideoFragment(
                    id="frag_001",
                    shot_id="shot_001",
                    scene_id="scene_001",
                    duration=3.0,
                    description="林小雨抬头",
                    continuity_notes={"main_character": "林小雨"},
                    element_ids=["elem_001"],
                )
            ]
        ),
        "instructions": AIVideoInstructions(
            fragments=[
                AIVideoPrompt(
                    fragment_id="frag_001",
                    prompt="雨夜咖啡店，林小雨抬头看向门口",
                    duration=3.0,
                    main_character="林小雨",
                    audio=AIAudioPrompt(audio_id="audio_001", prompt="你来了。"),
                    camera=CameraControl(),
                )
            ],
            metadata={"video_model": "runway_gen2"},
        ),
        "audit_report": QualityAuditReport(score=95.0),
    }


def _state() -> WorkflowState:
    """创建已填充全部 Agent 视图的规范状态。"""
    state = WorkflowState.from_raw_script(
        "雨夜，林小雨在咖啡店等李雷。",
        script_id="script_001",
        task_id="task_001",
    )
    for name, value in _legacy_views().items():
        setattr(state.domain, name, value)
    return state


def _dump(state: WorkflowState) -> dict[str, Any]:
    """序列化完整状态，避免默认 exclude_unset 省略执行通道。"""
    return state.model_dump(mode="json", exclude_unset=False)


def test_initial_state_serializes_only_canonical_film_plan() -> None:
    """初始 checkpoint 只保留 FilmPlan 领域聚合。"""
    state = WorkflowState.from_raw_script("测试剧本", script_id="s1", task_id="t1")

    payload = _dump(state)
    domain = payload["domain"]

    assert "film_plan" in domain
    assert not set(VIEW_NAMES).intersection(domain)
    assert domain["film_plan"]["schema"] == "penshot.film_plan"
    assert validate_film_plan(domain["film_plan"]) == []


def test_contract_survives_checkpoint_roundtrip() -> None:
    """全局一致性契约经 checkpoint 序列化后仍恢复为类型化对象。"""
    state = WorkflowState.from_raw_script("测试剧本", script_id="s1", task_id="t1")
    contract = GlobalConsistencyContract(script_id="s1", task_id="t1")
    contract.register_character("林小雨", 1, "黑色短发")
    contract.set_style_anchor("genre", "悬疑")
    state.domain.contract = contract

    restored = WorkflowState.model_validate(_dump(state))
    restored_contract = restored.domain.contract

    assert isinstance(restored_contract, GlobalConsistencyContract)
    assert restored_contract.style_anchor == {"genre": "悬疑"}
    assert "林小雨" in restored_contract.characters


def test_agent_views_roundtrip_through_canonical_state() -> None:
    """五类 Agent DTO 经 FilmPlan 序列化后保持内容一致。"""
    state = _state()

    assert validate_film_plan(state.domain.film_plan) == []
    restored = WorkflowState.model_validate(_dump(state))

    assert validate_film_plan(restored.domain.film_plan) == []
    for name in VIEW_NAMES:
        assert getattr(restored.domain, name).model_dump(mode="json") == getattr(
            state.domain, name
        ).model_dump(mode="json")


def test_direct_agent_view_mutation_is_committed_before_checkpoint() -> None:
    """节点直接修改缓存 DTO 时，序列化前必须回写 FilmPlan。"""
    state = _state()
    instructions = state.domain.instructions
    assert instructions is not None
    instructions.fragments[0].prompt = "雨夜咖啡店，林小雨缓缓抬头"
    instructions.metadata["route_checked"] = True

    restored = WorkflowState.model_validate(_dump(state))
    restored_instructions = restored.domain.instructions

    assert restored_instructions is not None
    assert restored_instructions.fragments[0].prompt == instructions.fragments[0].prompt
    assert restored_instructions.metadata["route_checked"] is True
    assert (
        restored.domain.film_plan.prompts[0].content == instructions.fragments[0].prompt
    )


def test_partial_parsed_script_view_uses_dto_defaults() -> None:
    """旧调用方可只提供角色姓名和描述，边界层补齐其余 DTO 字段。"""
    state = WorkflowState.from_raw_script("门口出现一个黑影。")
    state.domain.parsed_script = SimpleNamespace(
        characters=[SimpleNamespace(name="门口黑影", description="模糊的人影")],
        scenes=[],
        global_metadata=None,
        title=None,
    )

    restored = WorkflowState.model_validate(_dump(state))
    character = restored.domain.parsed_script.characters[0]

    assert character.name == "门口黑影"
    assert character.gender == "unknown"
    assert character.role == "unknown"
    assert restored.domain.parsed_script.global_metadata.key_props == []


def test_partial_shot_sequence_view_uses_description_default() -> None:
    """旧调用方可省略镜头描述，边界层使用 DTO 的空描述默认值。"""
    state = WorkflowState.from_raw_script("林小雨站在门口。")
    state.domain.shot_sequence = SimpleNamespace(
        shots=[
            SimpleNamespace(
                id="shot_001",
                scene_id="scene_001",
                main_character="林小雨",
            )
        ]
    )

    restored = WorkflowState.model_validate(_dump(state))

    assert restored.domain.shot_sequence.shots[0].description == ""
    assert restored.domain.film_plan.shots[0].shot_id == "shot_001"


def test_assigning_another_view_preserves_pending_mutations() -> None:
    """写入新视图前先提交其他视图的直接修改。"""
    state = _state()
    instructions = state.domain.instructions
    assert instructions is not None
    instructions.route_plan = {
        "blocked_fragments": ["frag_001"],
        "warnings": [{"type": "quality_gate"}],
    }

    state.domain.audit_report = QualityAuditReport(
        score=85.0,
        metadata={"quality_gate": {"status": "below_threshold"}},
    )
    restored = WorkflowState.model_validate(_dump(state))

    assert restored.domain.instructions.route_plan == instructions.route_plan
    assert restored.domain.audit_report.score == 85.0


def test_reassigning_mutated_view_increments_revision_once() -> None:
    """显式回写同一缓存视图时不得先提交一次再重复写入。"""
    state = _state()
    revision = state.domain.film_plan.revision
    instructions = state.domain.instructions
    instructions.metadata["route_checked"] = True

    state.domain.instructions = instructions

    assert state.domain.film_plan.revision == revision + 1


def test_legacy_domain_checkpoint_migrates_to_film_plan() -> None:
    """旧 DomainState checkpoint 自动迁移且不持久化旧领域字段。"""
    state = _state()
    payload = _dump(state)
    domain = payload["domain"]
    domain.pop("film_plan")
    domain.update(
        {name: value.model_dump(mode="json") for name, value in _legacy_views().items()}
    )

    restored = WorkflowState.model_validate(payload)
    restored_domain = _dump(restored)["domain"]

    assert "film_plan" in restored_domain
    assert not set(VIEW_NAMES).intersection(restored_domain)
    assert restored.domain.parsed_script.title == "雨夜"
    assert restored.domain.instructions.fragments[0].fragment_id == "frag_001"
    assert restored.domain.audit_report.score == 95.0


def test_intermediate_invalid_references_remain_representable() -> None:
    """契约修复回路仍可暂存孤立片段和未知角色引用。"""
    state = _state()
    fragments = state.domain.fragment_sequence
    shots = state.domain.shot_sequence
    assert fragments is not None
    assert shots is not None
    fragments.fragments[0].shot_id = "shot_missing"
    shots.shots[0].main_character = "神秘人"

    restored = WorkflowState.model_validate(_dump(state))

    assert restored.domain.film_plan.fragments[0].source_shot_id == "shot_missing"
    assert restored.domain.shot_sequence.shots[0].main_character == "神秘人"
    assert validate_film_plan(restored.domain.film_plan)


def test_fragment_main_character_aligns_to_registered_character_id() -> None:
    """复合角色值按角色粒度对齐到首个已登记角色 ID。"""
    state = _state()
    fragments = state.domain.fragment_sequence
    shots = state.domain.shot_sequence
    assert fragments is not None
    assert shots is not None
    shots.shots[0].main_character = "林小雨、李雷"
    fragments.fragments[0].continuity_notes = {"main_character": "林小雨、李雷"}

    restored = WorkflowState.model_validate(_dump(state))

    assert validate_film_plan(restored.domain.film_plan) == []
    main_character = restored.domain.film_plan.fragments[0].main_character
    assert main_character is not None
    assert main_character.root == "林小雨"


def test_fragment_unknown_main_character_is_nulled() -> None:
    """未登记的角色名在契约实体中置空，原始值仍保留在 Agent 视图中。"""
    state = _state()
    fragments = state.domain.fragment_sequence
    shots = state.domain.shot_sequence
    assert fragments is not None
    assert shots is not None
    shots.shots[0].main_character = "神秘人"
    fragments.fragments[0].continuity_notes = {"main_character": "神秘人"}

    restored = WorkflowState.model_validate(_dump(state))

    assert validate_film_plan(restored.domain.film_plan) == []
    assert restored.domain.film_plan.fragments[0].main_character is None
    assert restored.domain.shot_sequence.shots[0].main_character == "神秘人"
