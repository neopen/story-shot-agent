"""基于显式剧本引用的轻量一致性审计。

只使用解析器提供的结构化角色/道具事实；不从自由文本猜测人物身份或道具状态。
所有发现默认 warning，避免把可能合理的镜头表达差异误判为硬错误。
"""

from __future__ import annotations

from penshot.core.domain.quality_loop.finding_normalization import normalize_finding
from penshot.core.domain.quality_loop.models import (
    ReviewDimension,
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.script_models import ElementType, ParsedScript
from penshot.core.domain.shot_models import ShotSequence


class BasicConsistencyAuditor:
    """检查单次分镜任务内可证明的角色归属和道具呈现一致性。"""

    def audit(
        self, parsed_script: ParsedScript, shots: ShotSequence | None
    ) -> list[SemanticFinding]:
        if shots is None:
            return []

        source: dict[str, tuple[object, object]] = {}
        for scene in parsed_script.scenes:
            for element in scene.elements:
                source[element.id] = (scene, element)

        findings: list[SemanticFinding] = []
        for shot in shots.shots:
            linked = [source[ref][1] for ref in shot.element_ids if ref in source]
            # main_character 只与显式动作主体比较；对白发声者与画面主体允许分离。
            action_actors = {
                element.character
                for element in linked
                if element.type == ElementType.ACTION and element.character
            }
            if shot.main_character and len(action_actors) == 1:
                source_actor = next(iter(action_actors))
                if shot.main_character != source_actor:
                    findings.append(
                        SemanticFinding(
                            code="CHARACTER_ACTION_OWNER_MISMATCH",
                            dimension=ReviewDimension.CONTINUITY,
                            severity=ReviewSeverity.WARNING,
                            message=(
                                f"镜头 {shot.id} 的主角为“{shot.main_character}”，"
                                f"但所引用动作的明确执行者为“{source_actor}”。"
                            ),
                            source_refs=[
                                e.id
                                for e in linked
                                if e.type == ElementType.ACTION
                                and e.character == source_actor
                            ],
                            target_refs=[shot.id],
                            evidence={
                                "script_actor": source_actor,
                                "shot_main_character": shot.main_character,
                            },
                            confidence=0.9,
                            expected="核对画面主体是否与剧本动作执行者一致；若为反应镜头，请调整来源引用或明确镜头意图。",
                        )
                    )

            for element in linked:
                prop_name = (getattr(element, "prop_object", None) or "").strip()
                if not prop_name:
                    continue
                # 只对该镜头明确引用的元素检查道具呈现；精确子串匹配，不做模糊推断。
                if prop_name.casefold() not in (shot.description or "").casefold():
                    findings.append(
                        SemanticFinding(
                            code="SCRIPT_PROP_NOT_VISIBLE_IN_LINKED_SHOT",
                            dimension=ReviewDimension.CONTINUITY,
                            severity=ReviewSeverity.WARNING,
                            message=f"剧本元素 {element.id} 明确涉及道具“{prop_name}”，但关联镜头 {shot.id} 的描述未呈现该道具。",
                            source_refs=[element.id],
                            target_refs=[shot.id],
                            evidence={
                                "prop_name": prop_name,
                                "source_character": element.character,
                            },
                            confidence=0.85,
                            expected="确认该道具是否应出现在画面中；若需要呈现，请在镜头描述中明确道具及其使用状态。",
                        )
                    )

        # 稳定去重：同一源元素、镜头、问题只保留一条。
        unique: dict[tuple[str, str, str], SemanticFinding] = {}
        for finding in findings:
            key = (
                finding.code,
                ",".join(finding.source_refs),
                ",".join(finding.target_refs),
            )
            unique.setdefault(key, normalize_finding(finding, source="rule"))
        return list(unique.values())
