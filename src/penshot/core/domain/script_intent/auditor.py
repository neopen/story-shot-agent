"""确定性剧本忠实度审计。

本审计只检查可由结构化数据证明的覆盖、引用和顺序问题；
剧情语义是否被改写、是否存在合理的隐含镜头，需要后续语义评审器处理。
"""

from collections import Counter, defaultdict

from penshot.core.domain.script_intent.models import (
    FidelityIssue,
    FidelityReport,
    IssueSeverity,
    ScriptIntent,
)
from penshot.core.domain.shot_models import ShotSequence


class ScriptFidelityAuditor:
    """基于 ScriptIntent 与 ShotSequence 执行基础忠实度检查。"""

    def audit(self, intent: ScriptIntent, shots: ShotSequence | None) -> FidelityReport:
        if shots is None:
            return FidelityReport(
                status="blocked",
                score=0,
                source_event_count=len(intent.events),
                source_dialogue_count=len(intent.dialogues),
                event_coverage=0 if intent.events else 1,
                dialogue_coverage=0 if intent.dialogues else 1,
                issues=[
                    FidelityIssue(
                        issue_id="fidelity:missing-shot-sequence",
                        code="SHOT_SEQUENCE_MISSING",
                        severity=IssueSeverity.BLOCKING,
                        message="缺少镜头序列，无法验证剧本覆盖情况。",
                        source_refs=intent.source_element_ids,
                    )
                ],
                limitations=["本报告不判断镜头表达的语义等价性。"],
            )

        shot_by_element: dict[str, list[str]] = defaultdict(list)
        ordered_refs: list[tuple[int, str, str]] = []
        issues: list[FidelityIssue] = []
        known_source_ids = set(intent.source_element_ids)
        shot_ids = [shot.id for shot in shots.shots]
        duplicate_shot_ids = sorted(
            shot_id for shot_id, count in Counter(shot_ids).items() if count > 1
        )
        for duplicate_id in duplicate_shot_ids:
            issues.append(
                FidelityIssue(
                    issue_id=f"fidelity:duplicate-shot-id:{duplicate_id}",
                    code="DUPLICATE_SHOT_ID",
                    severity=IssueSeverity.BLOCKING,
                    message=f"镜头 ID 重复：{duplicate_id}。下游资产绑定与修复定位可能产生歧义。",
                    output_refs=[duplicate_id],
                    repair_hint="为每个镜头分配唯一且稳定的 shot_id，并同步更新引用。",
                )
            )

        for shot in shots.shots:
            if not shot.element_ids:
                issues.append(
                    FidelityIssue(
                        issue_id=f"fidelity:untraceable-shot:{shot.id}",
                        code="SHOT_WITHOUT_SOURCE_TRACE",
                        severity=IssueSeverity.WARNING,
                        message=f"镜头 {shot.id} 未关联任何原剧本元素，无法证明其剧情来源。",
                        output_refs=[shot.id],
                        repair_hint="补充 element_ids 来源引用；若为纯转场/氛围镜头，应明确标记其用途与依据。",
                    )
                )

        represented_scenes = {shot.scene_id for shot in shots.shots if shot.scene_id}
        missing_scenes = [
            scene_id
            for scene_id in intent.scene_order
            if scene_id not in represented_scenes
        ]
        for scene_id in missing_scenes:
            issues.append(
                FidelityIssue(
                    issue_id=f"fidelity:missing-scene:{scene_id}",
                    code="SCRIPT_SCENE_NOT_COVERED",
                    severity=IssueSeverity.BLOCKING,
                    message=f"原剧本场景未出现在镜头计划中：{scene_id}",
                    source_refs=[scene_id],
                    repair_hint="补齐该场景的镜头，或在显式的场景合并/省略策略中记录依据。",
                )
            )

        for shot_index, shot in enumerate(shots.shots):
            for element_id in shot.element_ids:
                shot_by_element[element_id].append(shot.id)
                ordered_refs.append((shot_index, element_id, shot.id))
                if element_id not in known_source_ids:
                    issues.append(
                        FidelityIssue(
                            issue_id=f"fidelity:unknown-ref:{shot.id}:{element_id}",
                            code="UNKNOWN_SOURCE_ELEMENT_REFERENCE",
                            severity=IssueSeverity.WARNING,
                            message=f"镜头 {shot.id} 引用了不存在于当前剧本基线中的元素 {element_id}。",
                            output_refs=[shot.id],
                            evidence={"element_id": element_id},
                            repair_hint="检查是否使用了旧版剧本或失效的元素 ID。",
                        )
                    )

        missing_events = [
            e for e in intent.events if not shot_by_element.get(e.source_element_id)
        ]
        missing_dialogues = [
            d for d in intent.dialogues if not shot_by_element.get(d.source_element_id)
        ]
        for event in missing_events:
            issues.append(
                FidelityIssue(
                    issue_id=f"fidelity:missing-event:{event.source_element_id}",
                    code="SCRIPT_EVENT_NOT_COVERED",
                    severity=IssueSeverity.BLOCKING,
                    message=f"剧本事件未被任何镜头引用：{event.content}",
                    source_refs=[event.source_element_id],
                    repair_hint="补充承载该事件的镜头，或由明确的叙事压缩策略记录其等价覆盖依据。",
                )
            )
        for dialogue in missing_dialogues:
            issues.append(
                FidelityIssue(
                    issue_id=f"fidelity:missing-dialogue:{dialogue.source_element_id}",
                    code="SCRIPT_DIALOGUE_NOT_COVERED",
                    severity=IssueSeverity.BLOCKING,
                    message=f"剧本对白未被任何镜头引用：{dialogue.text}",
                    source_refs=[dialogue.source_element_id],
                    repair_hint="补充对白承载镜头，并保留原文及说话人来源。",
                )
            )

        # 若后续镜头先引用了更靠后的原文元素，说明结构化引用顺序可能倒置。
        source_order = {
            element_id: index
            for index, element_id in enumerate(intent.source_element_ids)
        }
        previous_source_order = -1
        previous_ref: tuple[str, str] | None = None
        for _, element_id, shot_id in ordered_refs:
            current_order = source_order.get(element_id)
            if current_order is None:
                continue
            if current_order < previous_source_order:
                prev_shot, prev_element = previous_ref or ("", "")
                issues.append(
                    FidelityIssue(
                        issue_id=f"fidelity:order:{prev_element}:{element_id}",
                        code="SOURCE_EVENT_ORDER_INVERSION",
                        severity=IssueSeverity.WARNING,
                        message="镜头引用顺序与剧本原文顺序不一致，需确认是否为有意的非线性叙事。",
                        source_refs=[prev_element, element_id],
                        output_refs=[prev_shot, shot_id],
                        evidence={
                            "previous_source_index": previous_source_order,
                            "current_source_index": current_order,
                        },
                        repair_hint="若非闪回或交叉剪辑，请恢复原文事件顺序；若为有意重排，应记录叙事依据。",
                    )
                )
            previous_source_order = current_order
            previous_ref = (shot_id, element_id)

        # 角色归属只作提示：main_character 不是完整的 speaker track，不能据此硬判对白错误。
        shot_lookup = {shot.id: shot for shot in shots.shots}
        for dialogue in intent.dialogues:
            if not dialogue.speaker:
                continue
            for shot_id in shot_by_element.get(dialogue.source_element_id, []):
                shot = shot_lookup[shot_id]
                if shot.main_character and shot.main_character != dialogue.speaker:
                    issues.append(
                        FidelityIssue(
                            issue_id=f"fidelity:speaker-review:{dialogue.source_element_id}:{shot_id}",
                            code="DIALOGUE_SPEAKER_REVIEW_REQUIRED",
                            severity=IssueSeverity.WARNING,
                            message=f"对白原文说话人为“{dialogue.speaker}”，但镜头主角为“{shot.main_character}”；需核对画面角色与声音角色是否分离。",
                            source_refs=[dialogue.source_element_id],
                            output_refs=[shot_id],
                            evidence={
                                "script_speaker": dialogue.speaker,
                                "shot_main_character": shot.main_character,
                            },
                            repair_hint="不要直接覆盖原对白说话人；分别表达画面主体、发声角色及画外音属性。",
                        )
                    )

        event_coverage = (
            1.0
            if not intent.events
            else (len(intent.events) - len(missing_events)) / len(intent.events)
        )
        dialogue_coverage = (
            1.0
            if not intent.dialogues
            else (len(intent.dialogues) - len(missing_dialogues))
            / len(intent.dialogues)
        )
        blocking = sum(issue.severity == IssueSeverity.BLOCKING for issue in issues)
        score = round((event_coverage * 0.6 + dialogue_coverage * 0.4) * 100, 2)
        return FidelityReport(
            status="blocked"
            if blocking
            else ("review_required" if issues else "passed"),
            score=score,
            source_event_count=len(intent.events),
            covered_event_count=len(intent.events) - len(missing_events),
            source_dialogue_count=len(intent.dialogues),
            covered_dialogue_count=len(intent.dialogues) - len(missing_dialogues),
            event_coverage=round(event_coverage, 4),
            dialogue_coverage=round(dialogue_coverage, 4),
            issues=issues,
            limitations=[
                "当前版本检查结构化元素引用，不等同于语义级剧情忠实度判断。",
                "对白角色不一致仅产生复核提示，因为画面主体与声音发声者可能不同。",
                "事件顺序异常可能是合法的闪回、交叉剪辑或蒙太奇，需要结合叙事计划判断。",
                "无依据新增剧情、对白改写和情绪意图偏移需要后续语义评审器。",
            ],
        )
