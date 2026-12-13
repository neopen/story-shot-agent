"""社区版原生顺序流水线。

只串联社区核心 Stage，不依赖 LangGraph、任务队列、记忆层或工件落盘。
插件增强与连续性检查作为可选步骤接入，未配置插件时不产生额外开销。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuitySeverity,
)
from penshot.agents.script_parser.agent import build_contract_from_parsed
from penshot.core.contracts import FilmPlan
from penshot.engine.community.workflow.workflow_film_plan import (
    create_film_plan,
    upsert_fragment_sequence,
    upsert_instructions,
    upsert_parsed_script,
    upsert_quality_report,
    upsert_shot_sequence,
)
from penshot.engine.ports.knowledge import script_namespace
from penshot.engine.ports.memory import NoOpMemory
from penshot.logger import warning

from .continuity import build_continuity_state, build_cross_window_issues
from .engine import CommunityEngine

if TYPE_CHECKING:
    from penshot.core.domain.planning import SceneRange
    from penshot.engine.ports.knowledge import KnowledgePort
    from penshot.engine.ports.memory import MemoryPort
    from penshot.plugins import FilmPlanPhase, PluginRegistry


# 连续性严重程度到 FilmPlan Issue 严重程度的映射
_SEVERITY_TO_ISSUE = {
    ContinuitySeverity.CRITICAL: "ERROR",
    ContinuitySeverity.ERROR: "ERROR",
    ContinuitySeverity.MAJOR: "ERROR",
    ContinuitySeverity.MODERATE: "WARNING",
    ContinuitySeverity.WARNING: "WARNING",
    ContinuitySeverity.MINOR: "INFO",
    ContinuitySeverity.INFO: "INFO",
}

# 每类问题对连续性得分的扣减，沿用质量审查的权重口径
_SEVERITY_PENALTY = {"ERROR": 25.0, "WARNING": 10.0, "INFO": 0.0}


class CommunityPlanningError(RuntimeError):
    """社区版流水线某个 Stage 未返回可用结果。"""


def _id_text(value: object) -> str:
    """兼容 RootModel 类型与普通字符串的 ID 取值。"""
    return str(getattr(value, "root", value))


def _build_continuity_states(
    plan: FilmPlan, contract: object
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """按镜���持久化角色/场景的外观锚点，供下一片段提示词直接引用。

    锚点与提示词后缀同源（``GlobalConsistencyContract.appearance_anchors``），
    因此写回 continuity 后，下游或下一片段可直接读取同一份外观描述。
    """
    contract_characters = getattr(contract, "characters", {}) or {}
    scenes_by_id = {_id_text(scene.scene_id): scene for scene in plan.scenes}
    character_names = {
        _id_text(character.character_id): str(
            getattr(character, "name", "") or _id_text(character.character_id)
        )
        for character in plan.characters
    }

    character_states: list[dict[str, object]] = []
    scene_states: list[dict[str, object]] = []
    for shot in plan.shots:
        shot_id = _id_text(shot.shot_id)
        scene = scenes_by_id.get(_id_text(getattr(shot, "scene_id", "")))
        if scene is not None:
            scene_states.append(
                {
                    "scene_id": _id_text(scene.scene_id),
                    "shot_id": shot_id,
                    "time_of_day": str(getattr(scene, "time_of_day", "") or "")[:128],
                    "lighting": str(getattr(scene, "atmosphere", "") or "")[:512],
                    "prop_ids": [],
                }
            )
        for character_id in getattr(shot, "character_ids", []) or []:
            key = _id_text(character_id)
            name = character_names.get(key, key)
            char_contract = contract_characters.get(key) or contract_characters.get(
                name
            )
            anchors = getattr(char_contract, "appearance_anchors", {}) or {}
            appearance = "; ".join(
                f"{anchor_key}: {value}"
                for anchor_key, value in anchors.items()
                if value
            )
            if not appearance:
                source = next(
                    (
                        character
                        for character in plan.characters
                        if _id_text(character.character_id) == key
                    ),
                    None,
                )
                appearance = str(getattr(source, "description", "") or "")
            character_states.append(
                {
                    "character_id": key,
                    "shot_id": shot_id,
                    "appearance": (appearance or name)[:4096],
                    "prop_ids": [],
                }
            )
    return character_states, scene_states


def apply_continuity_result(
    plan: FilmPlan,
    result: ContinuityCheckResult,
    *,
    character_states: list[dict[str, object]] | None = None,
    scene_states: list[dict[str, object]] | None = None,
) -> FilmPlan:
    """把连续性检查结果写入 FilmPlan 的 continuity 段。"""
    valid_scene_ids = {_id_text(scene.scene_id) for scene in plan.scenes}
    valid_shot_ids = {_id_text(shot.shot_id) for shot in plan.shots}

    issues = []
    penalty = 0.0
    for issue in result.issues:
        severity = _SEVERITY_TO_ISSUE.get(issue.severity, "WARNING")
        code = issue.type.value.upper()
        penalty += _SEVERITY_PENALTY[severity]
        issues.append(
            {
                "code": code,
                "severity": severity,
                "message": issue.description[:2048] or code,
                "scene_ids": [_id_text(issue.scene_id)]
                if _id_text(issue.scene_id) in valid_scene_ids
                else [],
                "shot_ids": [_id_text(issue.shot_id)]
                if _id_text(issue.shot_id) in valid_shot_ids
                else [],
            }
        )

    continuity = type(plan.continuity).model_validate(
        {
            **plan.continuity.model_dump(),
            "score": max(0.0, 100.0 - penalty),
            "issues": issues,
            "character_states": (
                character_states
                if character_states is not None
                else plan.continuity.character_states
            ),
            "scene_states": (
                scene_states
                if scene_states is not None
                else plan.continuity.scene_states
            ),
        }
    )
    return plan.model_copy(update={"continuity": continuity})


def _prefix_sequence(sequence, field: str, prefix: str):
    """给镜头或片段 ID 加窗口前缀，避免跨块冲突。"""
    if not prefix:
        return sequence
    items = [
        item.model_copy(update={"id": f"{prefix}{item.id}"})
        for item in getattr(sequence, field)
    ]
    return sequence.model_copy(update={field: items})


def _attach_window(plan: FilmPlan, window: dict[str, object]) -> FilmPlan:
    """把窗口元数据写入公共 extensions 命名空间。"""
    extensions = dict(plan.extensions)
    extensions["penshot.window"] = window
    return plan.model_copy(update={"extensions": extensions})


def _attach_continuity_state(plan: FilmPlan, state: dict[str, object]) -> FilmPlan:
    """把跨块连续性上下文写回 FilmPlan，供下一块读取。"""
    extensions = dict(plan.extensions)
    extensions["penshot.continuity"] = state
    return plan.model_copy(update={"extensions": extensions})


def _slice_scene_text(script: str, scenes) -> str | None:
    """按场景行范围截取窗口原文；行号缺失时返回 None。"""
    spans = [(scene.line_start, scene.line_end) for scene in scenes]
    if not spans or any(start is None or end is None for start, end in spans):
        return None
    lines = script.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = min(int(start) for start, _ in spans)
    last = max(int(end) for _, end in spans)
    if first < 0 or last > len(lines) or first >= last:
        return None
    return "\n".join(lines[first:last]).strip()


def _enhance_sync(
    registry: PluginRegistry,
    plan: FilmPlan,
    phase: FilmPlanPhase,
    task_id: str | None,
    script_id: str,
) -> FilmPlan:
    """在同步上下文中执行插件增强。"""
    coro = registry.enhance_film_plan(plan, phase, task_id=task_id, script_id=script_id)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class NativeCommunityPipeline:
    """按固定顺序执行社区核心 Stage 的同步流水线。"""

    def __init__(
        self,
        script_id: str,
        task_id: str | None = None,
        engine: CommunityEngine | None = None,
        plugin_registry: PluginRegistry | None = None,
        knowledge_port: KnowledgePort | None = None,
        memory_port: MemoryPort | None = None,
    ) -> None:
        self.script_id = script_id
        self.task_id = task_id
        self.engine = engine or CommunityEngine(plugin_registry=plugin_registry)
        self.plugin_registry = plugin_registry
        self.knowledge = knowledge_port
        self.memory = memory_port or NoOpMemory()
        self.script_parser = self.engine.create_script_parser()
        self.shot_segmenter = self.engine.create_shot_segmenter()
        self.video_splitter = self.engine.create_video_splitter()
        self.prompt_converter = self.engine.create_prompt_converter()
        self.quality_auditor = self.engine.create_quality_auditor()
        self.continuity_checker = self.engine.create_continuity_checker()

    def run(
        self,
        script: str,
        scene_range: SceneRange | None = None,
        continuity_context: Mapping[str, object] | None = None,
        language: str | None = None,
        asset_manifest: Mapping[str, object] | None = None,
    ) -> FilmPlan:
        """执行一次完整规划并返回 FilmPlan，可按场景范围规划窗口。"""
        if not script or not script.strip():
            raise ValueError("script 不能为空")

        # 跨运行连续性上下文：显式入参优先，其次从记忆端口召回
        if not getattr(self.memory, "is_noop", False):
            continuity_context = self._recall_continuity_context(continuity_context)

        plan = create_film_plan(self.script_id, script, self.task_id)
        if language:
            plan = plan.model_copy(
                update={"script": plan.script.model_copy(update={"language": language})}
            )
        plan = self._enhance(plan, "before")

        parsed = self.script_parser.process(script)
        if parsed is None:
            raise CommunityPlanningError("剧本解析未返回结构化结果")
        window: dict[str, object] | None = None
        window_text: str | None = None
        if scene_range is not None:
            parsed, window, window_text = self._select_window(
                parsed, script, scene_range
            )
            if window_text:
                plan = plan.model_copy(
                    update={
                        "script": plan.script.model_copy(
                            update={"content": window_text}
                        )
                    }
                )
        plan = upsert_parsed_script(plan, parsed)

        # [知识积累] 剧本解析完成 → 角色档案 + 场景词汇
        self._knowledge_store(
            [
                {
                    "document_id": f"{self.script_id}_char_{getattr(c, 'character_id', i)}",
                    "text": str(getattr(c, "name", "")),
                    "metadata": {
                        "kind": "character",
                        "script_id": self.script_id,
                        "role": str(getattr(c, "role_type", "")),
                        "desc": str(getattr(c, "description", ""))[:500],
                    },
                }
                for i, c in enumerate(getattr(parsed, "characters", []))
            ],
            namespace=script_namespace(self.script_id, "characters"),
        )

        shots = self.shot_segmenter.process(parsed)
        if shots is None:
            raise CommunityPlanningError("分镜生成未返回镜头序列")
        if scene_range is not None:
            shots = _prefix_sequence(shots, "shots", scene_range.id_prefix)
        plan = upsert_shot_sequence(plan, shots)

        fragments = self.video_splitter.process(shots, parsed)
        if fragments is None:
            raise CommunityPlanningError("视频分割未返回片段序列")
        if scene_range is not None:
            fragments = _prefix_sequence(fragments, "fragments", scene_range.id_prefix)
        plan = upsert_fragment_sequence(plan, fragments)

        instructions = self.prompt_converter.process(fragments, parsed)
        if instructions is None:
            raise CommunityPlanningError("提示词转换未返回指令集")
        if asset_manifest:
            # 下游回填的资产清单透传到指令集，供调用方按 asset_ref 落地
            instructions.asset_manifest = dict(asset_manifest)
        plan = upsert_instructions(plan, instructions)

        # [知识积累] Prompt 生成完成 → 高质量 Prompt 片段
        self._knowledge_store(
            [
                {
                    "document_id": f"{self.script_id}_prompt_{getattr(f, 'fragment_id', i)}",
                    "text": str(getattr(f, "prompt", ""))[:2000],
                    "metadata": {
                        "kind": "prompt_fragment",
                        "script_id": self.script_id,
                        "shot_type": str(getattr(f, "shot_type", "")),
                        "duration": getattr(f, "duration", 0),
                    },
                }
                for i, f in enumerate(getattr(instructions, "fragments", []))
                if getattr(f, "prompt", None)
            ],
            namespace=script_namespace(self.script_id, "prompt_fragments"),
        )

        report = self.quality_auditor.qa_process(instructions)
        if report is not None:
            plan = upsert_quality_report(plan, report)

        contract = build_contract_from_parsed(parsed, script_id=self.script_id)
        continuity = self.continuity_checker.check_with_contract(
            {
                "parsed_script": parsed,
                "shot_sequence": shots,
                "fragment_sequence": fragments,
                "instructions": instructions,
            },
            contract,
        )
        continuity_state: dict[str, object] | None = None
        character_states: list[dict[str, object]] | None = None
        scene_states: list[dict[str, object]] | None = None
        if continuity is not None and window is not None:
            total_scenes = int(
                (continuity_context or {}).get("total_scenes") or window["total_scenes"]
            )
            continuity_state, merged, current = build_continuity_state(
                continuity_context, contract, total_scenes
            )
            cross_issues = build_cross_window_issues(
                merged,
                current,
                total_scenes,
                {issue.description for issue in continuity.issues},
            )
            if cross_issues:
                continuity.issues.extend(cross_issues)
                continuity.total_issues = len(continuity.issues)

        if continuity is not None:
            character_states, scene_states = _build_continuity_states(plan, contract)
            plan = apply_continuity_result(
                plan,
                continuity,
                character_states=character_states,
                scene_states=scene_states,
            )

        # 连续性锚点写入记忆端口（仅为后续跨运行召回，不进入 FilmPlan）
        if not getattr(self.memory, "is_noop", False):
            self._store_continuity_memory(
                continuity_state, character_states, scene_states
            )

        # [知识积累] 最终返回前 → 规划摘要
        self._knowledge_store(
            [
                {
                    "document_id": f"{self.script_id}_plan_summary",
                    "text": str(plan.script.content)[:1000],
                    "metadata": {
                        "kind": "plan_summary",
                        "script_id": self.script_id,
                        "num_scenes": len(plan.scenes),
                        "num_shots": len(plan.shots),
                        "continuity_score": getattr(
                            getattr(plan, "continuity", None), "score", None
                        ),
                        "issue_count": len(
                            getattr(getattr(plan, "continuity", None), "issues", [])
                        ),
                    },
                }
            ],
            namespace=script_namespace(self.script_id, "plan_summaries"),
        )

        if window is not None:
            plan = _attach_window(plan, window)
        if continuity_state is not None:
            plan = _attach_continuity_state(plan, continuity_state)

        return self._enhance(plan, "after")

    def _recall_continuity_context(
        self, continuity_context: Mapping[str, object] | None
    ) -> Mapping[str, object] | None:
        """召回上次窗口规划遗留的连续性上下文；显式入参优先。"""
        if continuity_context is not None:
            return continuity_context
        try:
            saved = self.memory.get(
                "continuity:context",
                level="long_term",
                script_id=self.script_id,
                default=None,
            )
        except Exception as e:
            warning(f"召回连续性记忆失败: {e}")
            return continuity_context
        return saved if isinstance(saved, Mapping) else continuity_context

    def _store_continuity_memory(
        self,
        continuity_state: dict[str, object] | None,
        character_states: list[dict[str, object]] | None,
        scene_states: list[dict[str, object]] | None,
    ) -> None:
        """把连续性锚点写入记忆端口；失败不影响规划结果。"""
        try:
            if continuity_state is not None:
                self.memory.add(
                    "continuity:context",
                    continuity_state,
                    level="long_term",
                    script_id=self.script_id,
                )
            if character_states is not None:
                self.memory.add(
                    "continuity:characters",
                    character_states,
                    level="long_term",
                    script_id=self.script_id,
                )
            if scene_states is not None:
                self.memory.add(
                    "continuity:scenes",
                    scene_states,
                    level="long_term",
                    script_id=self.script_id,
                )
        except Exception as e:
            warning(f"写入连续性记忆失败: {e}")

    @staticmethod
    def _select_window(parsed, script: str, scene_range: SceneRange):
        """按解析后的场景索引截取窗口，并返回窗口元数据与原文。"""
        total = len(parsed.scenes)
        end = scene_range.end_index if scene_range.end_index is not None else total
        if (
            scene_range.start_index >= total
            or end > total
            or end <= scene_range.start_index
        ):
            raise CommunityPlanningError(
                f"场景范围越界: [{scene_range.start_index}, {end}) / 共 {total} 个场景"
            )
        scenes = parsed.scenes[scene_range.start_index : end]
        if not any(scene.has_heading for scene in scenes):
            raise CommunityPlanningError(
                "窗口规划要求显式场景标题；当前剧本无法可靠切分，请改为整本规划"
            )
        for offset, scene in enumerate(scenes):
            if not scene.has_heading and scene_range.start_index + offset != 0:
                raise CommunityPlanningError(
                    f"场景 {scene.id} 缺少显式标题，无法参与窗口规划"
                )

        window_text = _slice_scene_text(script, scenes)
        window = {
            "start_index": scene_range.start_index,
            "end_index": end,
            "total_scenes": total,
            "scene_ids": [scene.id for scene in scenes],
            "id_prefix": scene_range.id_prefix,
            "source_digest": scene_range.source_digest,
            "content_scope": "window" if window_text else "full",
        }
        return parsed.model_copy(update={"scenes": scenes}), window, window_text

    def _enhance(self, plan: FilmPlan, phase: FilmPlanPhase) -> FilmPlan:
        """按阶段执行已激活插件增强。"""
        registry = self.plugin_registry
        if registry is None or not registry.has_enhancers(phase):
            return plan
        return _enhance_sync(registry, plan, phase, self.task_id, self.script_id)

    def _knowledge_store(
        self,
        items: list[dict[str, object]],
        *,
        namespace: str,
    ) -> None:
        """安全写入 KnowledgePort；未配置时 no-op。"""
        if self.knowledge is None or not items:
            return
        try:
            self.knowledge.store(items, namespace=namespace)
        except Exception:
            # 知识积累失败不阻断主流程
            pass
