"""连续性加固测试：快照、结构化锚点、seed、关键词误报与风格守护。"""

import json
from itertools import pairwise
from types import SimpleNamespace

import pytest
from llama_index.core.embeddings import MockEmbedding

from penshot.neopen.agent.base_models import ElementType
from penshot.neopen.agent.continuity_guardian.consistency_contract import (
    CharacterContract,
    GlobalConsistencyContract,
    SceneContract,
)
from penshot.neopen.agent.continuity_guardian.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.neopen.agent.continuity_guardian.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssueType,
    StateSnapshot,
    StateTimeline,
)
from penshot.neopen.agent.continuity_guardian.continuity_windows import (
    iter_continuity_windows,
    summarize_window,
)
from penshot.neopen.agent.continuity_guardian.prompt_style_guardian import (
    PromptStyleGuardian,
)
from penshot.neopen.agent.model_adapter.model_adapter_factory import get_adapter
from penshot.neopen.agent.prompt_converter.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.neopen.agent.prompt_converter_agent import PromptConverterAgent
from penshot.neopen.agent.script_parser.script_parser_models import ParsedScript
from penshot.neopen.agent.script_parser_agent import build_contract_from_parsed
from penshot.neopen.agent.video_splitter.llm_video_splitter import LLMVideoSplitter
from penshot.neopen.agent.video_splitter.video_splitter_models import VideoFragment
from penshot.neopen.constants import (
    ACTION_SYNONYM_GROUPS_ZH,
    HOLDING_VERBS_ZH,
    get_action_synonym_groups,
    get_holding_verbs,
    get_prop_object_pattern_template,
)
from penshot.neopen.prompts.prompt_template_manager import PromptTemplateManager
from penshot.neopen.shot_config import ShotConfig


# ============================ 快照 ============================


def test_get_snapshot_at_time_returns_nearest_snapshot():
    timeline = StateTimeline()
    for index, timestamp in enumerate([0.0, 10.0, 20.0]):
        timeline.add_snapshot(
            StateSnapshot(timestamp=timestamp, snapshot_id=f"snapshot_{index}")
        )

    assert timeline.get_snapshot_at_time(4.0).snapshot_id == "snapshot_0"
    assert timeline.get_snapshot_at_time(6.0).snapshot_id == "snapshot_1"
    assert (
        timeline.get_snapshot_at_time(15.0).snapshot_id == "snapshot_1"
    )  # 距离相同取较早
    assert timeline.get_snapshot_at_time(19.0).snapshot_id == "snapshot_2"


def test_take_snapshot_records_fragment_reference():
    checker = ContinuityGuardianChecker()
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id="frag_001", prompt="a", duration=2),
            AIVideoPrompt(fragment_id="frag_002", prompt="b", duration=2),
        ]
    )

    snapshot = checker.take_snapshot({"instructions": instructions})

    assert snapshot.references["fragment_id"] == "frag_002"
    assert snapshot.global_state["fragment_count"] == 2
    assert checker.timeline.get_latest_snapshot() is snapshot


# ===================== 动作/道具关键词误报 =====================


def _shot(shot_id, description, character="小明", scene_id="scene_001"):
    return SimpleNamespace(
        id=shot_id,
        description=description,
        main_character=character,
        scene_id=scene_id,
        shot_type="medium_shot",
        is_transition=False,
    )


def test_continuity_word_lists_fall_back_to_default_language():
    """未配置语言时回退 zh，新增语言只需扩展 constants.continuity 的映射"""
    assert get_action_synonym_groups("en") == ACTION_SYNONYM_GROUPS_ZH
    assert get_holding_verbs("unknown") == HOLDING_VERBS_ZH
    assert "{verbs}" in get_prop_object_pattern_template("unknown")


def test_action_synonyms_do_not_raise_action_break():
    checker = ContinuityGuardianChecker()
    shots = SimpleNamespace(
        shots=[_shot("s1", "小明向前走"), _shot("s2", "小明继续步行")]
    )
    result = ContinuityCheckResult()
    checker.check_action_continuity({"shot_sequence": shots}, result)

    assert result.issues_by_type.get(ContinuityIssueType.ACTION_BREAK.value, []) == []


def test_action_change_still_reports_break():
    checker = ContinuityGuardianChecker()
    shots = SimpleNamespace(
        shots=[_shot("s1", "小明向前走"), _shot("s2", "小明转身跑开")]
    )
    result = ContinuityCheckResult()
    checker.check_action_continuity({"shot_sequence": shots}, result)

    assert result.issues_by_type.get(ContinuityIssueType.ACTION_BREAK.value)


def test_non_adjacent_action_progression_not_reported():
    """跨越多镜头的正常动作推进不判为动作断裂（正视->拾起->迈步）"""
    checker = ContinuityGuardianChecker()
    shots = SimpleNamespace(
        shots=[
            _shot("s1", "林晚低头看着那张白纸"),
            _shot("s2", "站台管理员转身走回值班室", character="站台管理员"),
            _shot("s3", "林晚将纸条紧紧握在手心"),
            _shot("s4", "信号灯在空旷的站台上闪烁", character=None),
            _shot("s5", "林晚迈步走上列车"),
        ]
    )
    result = ContinuityCheckResult()
    checker.check_action_continuity({"shot_sequence": shots}, result)

    assert result.issues_by_type.get(ContinuityIssueType.ACTION_BREAK.value, []) == []


def test_adjacent_different_character_actions_not_reported():
    """相邻镜头属于不同角色时，动作差异不构成同一角色的断裂"""
    checker = ContinuityGuardianChecker()
    shots = SimpleNamespace(
        shots=[
            _shot("s1", "林晚向前走"),
            _shot("s2", "站台管理员转身跑开", character="站台管理员"),
        ]
    )
    result = ContinuityCheckResult()
    checker.check_action_continuity({"shot_sequence": shots}, result)

    assert result.issues_by_type.get(ContinuityIssueType.ACTION_BREAK.value, []) == []


def test_fix_fragments_continuity_preserves_existing_notes():
    """修复连续性时保留分割阶段写入的 location/main_character，不再整体清空"""
    splitter = object.__new__(LLMVideoSplitter)
    fragment = VideoFragment(
        id="frag_001",
        shot_id="shot_001",
        duration=3.0,
        continuity_notes={
            "main_character": "林晚",
            "location": "场景scene_001",
            "main_action": "望向隧道深处",
        },
    )
    shot = SimpleNamespace(scene_id="scene_001")

    splitter._fix_fragments_continuity([fragment], shot)

    assert fragment.continuity_notes["main_character"] == "林晚"
    assert fragment.continuity_notes["location"] == "场景scene_001"
    assert fragment.continuity_notes["main_action"] == "望向隧道深处"
    assert fragment.continuity_notes["continuity_check"] == "passed"


def test_style_check_runs_alongside_character_check():
    checker = ContinuityGuardianChecker()
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="f1",
                prompt="a",
                duration=2,
                main_character="小明",
                style="cinematic",
            ),
            AIVideoPrompt(fragment_id="f2", prompt="b", duration=2, style="anime"),
            AIVideoPrompt(fragment_id="f3", prompt="c", duration=2, style="realistic"),
        ]
    )
    context = {
        "parsed_script": SimpleNamespace(
            characters=[SimpleNamespace(name="小明")], scenes=[]
        ),
        "shot_sequence": SimpleNamespace(
            shots=[_shot("s1", "小明坐下", character="小明")]
        ),
        "instructions": instructions,
    }
    result = ContinuityCheckResult()

    checker.check_character_continuity(context, result)
    checker.check_style_continuity(context, result)

    assert result.issues_by_type.get(ContinuityIssueType.STYLE_INCONSISTENT.value)


def test_style_sudden_change_between_adjacent_fragments():
    checker = ContinuityGuardianChecker()
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id="f1", prompt="a", duration=2, style="cinematic"),
            AIVideoPrompt(fragment_id="f2", prompt="b", duration=2, style="anime"),
        ]
    )
    result = ContinuityCheckResult()

    checker.check_style_continuity({"instructions": instructions}, result)

    assert result.issues_by_type.get(ContinuityIssueType.STYLE_SUDDEN_CHANGE.value)


def test_same_garment_color_drift_is_reported():
    checker = ContinuityGuardianChecker()
    result = ContinuityCheckResult()

    checker._check_character_appearance_continuity(
        "小明", "medium shot, wearing a red raincoat", 0, "f1", result
    )
    checker._check_character_appearance_continuity(
        "小明", "medium shot, wearing a blue raincoat", 1, "f2", result
    )

    assert result.issues_by_type.get(ContinuityIssueType.COLOR_INCONSISTENT.value)


def _prop_script(contents):
    elements = [
        SimpleNamespace(
            character="小明", content=content, sequence=index, id=f"elem_{index}"
        )
        for index, content in enumerate(contents, start=1)
    ]
    scene = SimpleNamespace(id="scene_001", location="街道", elements=elements)
    return SimpleNamespace(scenes=[scene], characters=[])


def test_prop_verb_change_without_object_change_is_ignored():
    checker = ContinuityGuardianChecker()
    parsed = _prop_script(["他拿起照片", "他握着照片"])
    result = ContinuityCheckResult()
    checker.check_prop_continuity({"parsed_script": parsed}, result)

    assert result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value, []) == []


def test_prop_object_change_is_reported():
    checker = ContinuityGuardianChecker()
    parsed = _prop_script(["他拿起照片", "他握着钥匙"])
    result = ContinuityCheckResult()
    checker.check_prop_continuity({"parsed_script": parsed}, result)

    issues = result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value)
    assert issues
    assert issues[0].auto_fixable is False


def test_prop_put_down_then_pick_up_is_not_reported():
    """放下道具后再拿别的东西，不是“持有道具变化”（真实剧本误报回归）"""
    checker = ContinuityGuardianChecker()
    parsed = _prop_script(
        [
            "陈默提着一份餐盒爬上六楼",
            "他把餐盒放在鞋柜上",
            "陈默后退半步，手一抖碰倒了茶几上的玻璃杯",
        ]
    )
    result = ContinuityCheckResult()
    checker.check_prop_continuity({"parsed_script": parsed}, result)

    assert result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value, []) == []


def test_structured_prop_put_down_is_not_reported():
    """结构化 prop_object 放下后同样需清空持有状态"""
    checker = ContinuityGuardianChecker()
    elements = [
        SimpleNamespace(
            id="elem_001",
            character="陈默",
            sequence=1,
            content="外卖员陈默提着一份已经凉透的餐盒爬上六楼",
            prop_object="餐盒",
        ),
        SimpleNamespace(
            id="elem_002",
            character="陈默",
            sequence=2,
            content="他把餐盒放在鞋柜上，轻声喊了一句",
            prop_object="餐盒",
        ),
        SimpleNamespace(
            id="elem_003",
            character="陈默",
            sequence=3,
            content="只见那人手里还攥着一个已经停止录制的手机",
            prop_object="手机",
        ),
    ]
    parsed = SimpleNamespace(
        scenes=[SimpleNamespace(id="scene_002", elements=elements)]
    )
    result = ContinuityCheckResult()
    checker.check_prop_continuity({"parsed_script": parsed}, result)

    assert result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value, []) == []


def test_dialogue_prop_and_taken_off_clothing_not_reported():
    """台词话题里的道具、脱下的衣物不是“持有道具变化”（真实剧本误报回归）"""

    def _elem(elem_id, elem_type, content, prop, sequence):
        return SimpleNamespace(
            id=elem_id,
            type=elem_type,
            character="陈阳",
            sequence=sequence,
            content=content,
            prop_object=prop,
        )

    checker = ContinuityGuardianChecker()
    elements = [
        _elem(
            "elem_003",
            ElementType.ACTION,
            "陈阳骑着电动车冲进雨幕，后座外卖箱里露出一角蓝色封面的书",
            "《飞鸟集》",
            1,
        ),
        _elem(
            "elem_004",
            ElementType.DIALOGUE,
            "对不起！这书……是你的？",
            "《飞鸟集》",
            2,
        ),
        _elem(
            "elem_007",
            ElementType.ACTION,
            "陈阳从雨衣里掏出干毛巾裹住书",
            "干毛巾",
            3,
        ),
        _elem(
            "elem_010",
            ElementType.ACTION,
            "陈阳脱下雨衣罩在她头上，两人并肩跑向屋檐",
            "黄色雨衣",
            4,
        ),
    ]
    parsed = SimpleNamespace(
        scenes=[SimpleNamespace(id="scene_001", elements=elements)]
    )
    result = ContinuityCheckResult()
    checker.check_prop_continuity({"parsed_script": parsed}, result)

    assert result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value, []) == []


# ===================== 契约主链与结构化锚点 ======================


def _fragment(fragment_id, start_time, duration):
    return SimpleNamespace(id=fragment_id, start_time=start_time, duration=duration)


def _contract_with_style():
    contract = GlobalConsistencyContract(script_id="S", task_id="T")
    contract.register_scene(
        SceneContract(
            scene_num=1,
            location="咖啡店",
            time_of_day="day",
            characters_in_scene=["小明"],
        )
    )
    contract.set_style_anchor("lighting", "soft lighting")
    contract.set_style_anchor("palette", "warm palette")
    return contract


def test_check_with_contract_runs_all_checks_and_registers_anchors():
    checker = ContinuityGuardianChecker()
    contract = _contract_with_style()

    context = {
        "shot_sequence": SimpleNamespace(
            shots=[_shot("s1", "小明坐着"), _shot("s2", "小明看向门口")]
        ),
        # 首尾不相接：验证六项基础检查（时间连续）仍然执行
        "fragment_sequence": SimpleNamespace(
            fragments=[
                _fragment("frag_001", 0.0, 2.0),
                _fragment("frag_002", 5.0, 2.0),
            ]
        ),
        "instructions": AIVideoInstructions(
            fragments=[AIVideoPrompt(fragment_id="frag_001", prompt="a", duration=2)]
        ),
    }

    result = checker.check_with_contract(context, contract)

    assert "style" in {
        a["anchor_type"] for a in checker.timeline.continuity_anchors.values()
    }
    assert result.issues_by_type.get(ContinuityIssueType.TIME_GAP.value)
    # 片段缺失风格且契约存在风格锚点时应被提示
    assert result.issues_by_type.get(ContinuityIssueType.STYLE_INCONSISTENT.value)


def test_contract_captures_scene_weather_and_props():
    parsed = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                id="scene_001",
                location="图书馆",
                time_of_day="night",
                weather="rainy",
                elements=[SimpleNamespace(character="小明", content="翻书")],
            )
        ],
        characters=[],
        global_metadata=SimpleNamespace(
            key_props=[
                SimpleNamespace(
                    name="借阅卡",
                    description="泛黄的借阅卡",
                    color=None,
                    appears_in=["scene_001"],
                )
            ],
            character_outfits=[],
            continuity_notes="",
            audio_atmosphere="neutral",
        ),
    )

    contract = build_contract_from_parsed(parsed, script_id="SN_SCENE")

    scene = contract.scenes[1]
    assert scene.weather == "rainy"
    assert scene.props_in_scene == {"借阅卡": "泛黄的借阅卡"}


def test_scene_anchors_detect_unknown_scene_and_time_conflict():
    contract = GlobalConsistencyContract(script_id="S", task_id="T")
    contract.register_scene(
        SceneContract(
            scene_num=1,
            location="咖啡店",
            time_of_day="day",
            characters_in_scene=["小明"],
        )
    )
    contract.register_scene(
        SceneContract(
            scene_num=2,
            location="咖啡店",
            time_of_day="night",
            characters_in_scene=["小明"],
        )
    )
    unknown_shot = _shot("s_unknown", "小明推门", scene_id="scene_009")

    result = ContinuityGuardianChecker().check_with_contract(
        {"shot_sequence": SimpleNamespace(shots=[unknown_shot])}, contract
    )

    descriptions = [issue.description for issue in result.issues]
    assert any("scene_009" in text for text in descriptions)
    assert any("时间不一致" in text for text in descriptions)


def test_character_anchor_detects_first_fragment_conflict():
    contract = GlobalConsistencyContract(script_id="S", task_id="T")
    contract.characters["小明"] = CharacterContract(
        name="小明", appearance_anchors={"clothing": "红色雨衣"}
    )
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="medium shot, wearing a blue coat",
                duration=2,
                main_character="小明",
            )
        ]
    )

    result = ContinuityGuardianChecker().check_with_contract(
        {"instructions": instructions}, contract
    )

    assert result.issues_by_type.get(
        ContinuityIssueType.CHARACTER_APPEARANCE_CHANGE.value
    )


def test_time_reverse_is_reported():
    checker = ContinuityGuardianChecker()
    result = ContinuityCheckResult()
    fragments = SimpleNamespace(
        fragments=[
            _fragment("frag_001", 5.0, 2.0),
            _fragment("frag_002", 4.0, 2.0),
        ]
    )

    checker.check_time_continuity({"fragment_sequence": fragments}, result)

    assert result.issues_by_type.get(ContinuityIssueType.TIME_REVERSE.value)


def _window_scene(index, characters=(), location=None):
    return SimpleNamespace(
        id=f"scene_{index:03d}",
        location=location or f"地点{index}",
        elements=[SimpleNamespace(character=name) for name in characters],
    )


def test_continuity_windows_empty_script_has_no_windows():
    assert list(iter_continuity_windows([])) == []


def test_continuity_windows_stop_at_thirty_scenes():
    scenes = [_window_scene(index) for index in range(1, 31)]

    windows = list(iter_continuity_windows(scenes))

    assert [(window.start, window.end) for window in windows] == [(0, 30)]
    assert windows[0].scenes == tuple(scenes)


def test_continuity_windows_overlap_three_scenes_after_threshold():
    scenes = [_window_scene(index) for index in range(1, 32)]

    windows = list(iter_continuity_windows(scenes))

    assert [(window.start, window.end) for window in windows] == [
        (0, 30),
        (27, 31),
    ]
    assert windows[0].scenes[-3:] == windows[1].scenes[:3]


def test_continuity_windows_cover_long_script_in_order():
    scenes = [_window_scene(index) for index in range(1, 62)]

    windows = list(iter_continuity_windows(scenes))
    covered_ids = {scene.id for window in windows for scene in window.scenes}

    assert [(window.start, window.end) for window in windows] == [
        (0, 30),
        (27, 57),
        (54, 61),
    ]
    assert covered_ids == {scene.id for scene in scenes}
    assert all(
        previous.scenes[-3:] == current.scenes[:3]
        for previous, current in pairwise(windows)
    )


def test_continuity_window_summary_deduplicates_characters():
    window = next(
        iter_continuity_windows(
            [
                _window_scene(1, ["小明", "小红"], location="街道"),
                _window_scene(2, ["小明"], location="室内"),
                _window_scene(3, location="车站"),
            ]
        )
    )

    assert summarize_window(window) == {
        "characters": ["小明", "小红"],
        "first_location": "街道",
        "last_location": "车站",
        "first_scene_id": "scene_001",
    }


def test_continuity_window_flags_main_character_disappearing():
    scenes = [_window_scene(index, ["小明", "小红"]) for index in range(1, 54)] + [
        _window_scene(index, ["小红"]) for index in range(54, 62)
    ]
    result = ContinuityCheckResult()

    ContinuityGuardianChecker()._check_window_transitions(
        {"parsed_script": SimpleNamespace(scenes=scenes)}, result
    )

    issues = result.issues_by_type.get(ContinuityIssueType.CHARACTER_MISSING.value, [])
    assert len(issues) == 1
    assert "小明" in issues[0].description
    assert issues[0].scene_id == "scene_055"


def test_continuity_window_ignores_single_window_guest_character():
    scenes = [_window_scene(1, ["客串", "小红"])] + [
        _window_scene(index, ["小红"]) for index in range(2, 32)
    ]
    result = ContinuityCheckResult()

    ContinuityGuardianChecker()._check_window_transitions(
        {"parsed_script": SimpleNamespace(scenes=scenes)}, result
    )

    assert result.total_issues == 0


def test_continuity_window_check_skips_short_scripts():
    scenes = [_window_scene(index, ["小明"]) for index in range(1, 16)]
    scenes += [_window_scene(index, ["小红"]) for index in range(16, 31)]
    result = ContinuityCheckResult()

    ContinuityGuardianChecker()._check_window_transitions(
        {"parsed_script": SimpleNamespace(scenes=scenes)}, result
    )

    assert result.total_issues == 0


# ============================ seed ============================


def test_video_prompt_carries_seed_and_adapter_consumes_it():
    prompt = AIVideoPrompt(fragment_id="frag_001", prompt="a", duration=2, seed=42)
    assert prompt.seed == 42
    assert get_adapter("runway_gen4").build_model_config(prompt)["seed"] == 42


def test_prompt_converter_derives_stable_seed_from_script():
    agent = PromptConverterAgent(llm=None, config=ShotConfig(enable_llm=False))
    parsed_script = ParsedScript(title="同一剧本")
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id=f"frag_{i}", prompt="a", duration=2)
            for i in range(3)
        ]
    )

    agent._apply_video_seed(instructions, parsed_script)
    seeds = {fragment.seed for fragment in instructions.fragments}

    assert len(seeds) == 1 and None not in seeds

    second_batch = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_x", prompt="a", duration=2)]
    )
    agent._apply_video_seed(second_batch, ParsedScript(title="同一剧本"))
    assert second_batch.fragments[0].seed in seeds


def test_explicit_video_seed_overrides_derivation():
    agent = PromptConverterAgent(
        llm=None, config=ShotConfig(enable_llm=False, video_seed=7)
    )
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_1", prompt="a", duration=2)]
    )

    agent._apply_video_seed(instructions, ParsedScript(title="任意剧本"))

    assert instructions.fragments[0].seed == 7


# ========================= 风格守护 =========================


class _KnowledgeWithoutStyleApi:
    pass


def test_style_guardian_falls_back_to_anchor_and_detects_drift():
    guardian = PromptStyleGuardian(_KnowledgeWithoutStyleApi(), None)
    profile = guardian.initialize_style(
        SimpleNamespace(genre="drama"),
        {"lighting": "soft lighting", "palette": "warm palette"},
    )

    assert profile.keywords
    assert guardian.detect_style_drift(["soft lighting, warm palette scene"]) == []
    drift = guardian.detect_style_drift(["dark cold neon alley"])
    assert drift and drift[0]["fragment_index"] == 0


# ==================== 跨剧本模板迁移（显式） ====================


@pytest.fixture
def template_manager(tmp_path):
    return PromptTemplateManager(
        embedding_model=MockEmbedding(embed_dim=8),
        script_id="script_a",
        storage_dir=str(tmp_path),
        min_similarity_score=0.0,
    )


def _write_cache(manager, script_id, prompts, legacy=False):
    entries = [
        {
            "prompt": prompt,
            "hash": manager._generate_template_hash(prompt),
            "metadata": {"schema_version": "legacy" if legacy else "0.4.7"},
            "added_at": "2026-11-20T10:00:00",
        }
        for prompt in prompts
    ]
    with open(manager._get_cache_path(script_id), "w", encoding="utf-8") as fh:
        json.dump(entries, fh, ensure_ascii=False)


def test_import_templates_from_global_copies_active_only(template_manager):
    _write_cache(template_manager, "script_b", ["模板甲", "模板乙"])
    _write_cache(template_manager, "script_c", ["旧模板"], legacy=True)

    imported = template_manager.import_templates_from_global("script_target")

    assert imported == 2
    target_cache = template_manager._caches["script_target"]
    assert {entry["prompt"] for entry in target_cache} == {"模板甲", "模板乙"}
    assert all(
        entry["metadata"]["imported_from"] == "script_b" for entry in target_cache
    )

    # 再次导入不重复
    assert template_manager.import_templates_from_global("script_target") == 0
