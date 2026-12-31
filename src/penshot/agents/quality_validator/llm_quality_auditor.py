"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: llm_quality_auditor.py
@Description: LLM深度审查器 - 只负责LLM审查逻辑
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/27 0:00
"""

import hashlib
import json
import re
import time
from typing import Any

from penshot.agents.base.base_llm_agent import BaseLLMAgent
from penshot.agents.quality_validator.base_quality_auditor import BaseQualityAuditor
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_loop.finding_codes import (
    FINDING_CODES,
    UNCLASSIFIED_CODE,
    normalize_code,
)
from penshot.core.domain.quality_loop.finding_normalization import (
    normalize_finding,
    project_finding_to_violation,
    spec_for_code,
)
from penshot.core.domain.quality_loop.models import SemanticFinding
from penshot.core.domain.quality_models import (
    AuditStatus,
    QualityAuditReport,
)
from penshot.logger import debug, error, info
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.utils.log_utils import print_log_exception

_STYLE_PREFIX_RE = re.compile(r"^\s*\[Style:[^\]]*\]\s*", re.IGNORECASE)
_LIGHTING_CUE_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:sunlight|sunlit|sunshine|golden\s+hour|sunset|sunrise|daylight|"
    r"overcast|cloudy|backlight|rim\s+light|side\s+light|key\s+light|"
    r"fill\s+light|soft\s+light|warm\s+light|cool\s+light|dim\s+light|"
    r"lit|lighting|lights?|illuminated|illuminating|shadows?|glow|glowing|"
    r"amber\s+light|dusk)\b"
    r"|光线|光照|阳光|日光|夕阳光|夕阳|夕照|余晖|逆光|侧光|顶光|暖光|冷光|"
    r"昏暗|散光|光束|天光|漫射光|阴影|灯光|暖金色|金色时刻"
    r")"
)


def _prompt_has_lighting_cue(prompt: str) -> bool:
    """判断视频提示词正文是否已包含可见光照描述（忽略通用风格前缀）。"""
    body = _STYLE_PREFIX_RE.sub("", str(prompt or ""), count=1)
    return bool(_LIGHTING_CUE_RE.search(body))


class LLMQualityAuditor(BaseQualityAuditor, BaseLLMAgent):
    """LLM深度审查器 - 只负责LLM审查，不合并结果"""

    AGENT_NAME = "quality_auditor"
    MIN_AGENT_MAX_TOKENS = 4096

    def __init__(self, llm_client, config: ShotConfig | None):
        BaseQualityAuditor.__init__(self, config)
        BaseLLMAgent.__init__(self, llm_client, config)
        self.llm_client = llm_client
        self.last_llm_result = None
        self.last_audit_time = 0
        self.last_content_signature: str | None = None

    # llm_quality_auditor.py - 修改 audit 和 _call_llm_audit 方法

    def audit(
        self,
        instructions: AIVideoInstructions,
        historical_context: dict[str, Any] | None = None,
    ) -> QualityAuditReport:
        """执行LLM深度审查"""
        info(f"执行LLM深度审查，片段数: {len(instructions.fragments)}")

        signature = self._content_signature(instructions)
        if self._should_run_llm_audit(instructions, signature):
            try:
                # 将历史上下文传递给 LLM 调用
                llm_result = self._call_llm_audit(instructions, historical_context)
                validated_result = self._validate_llm_result(llm_result, instructions)
                self.last_llm_result = validated_result
                self.last_audit_time = time.time()
                self.last_content_signature = signature
                return self._convert_to_report(validated_result, instructions)
            except LLMBudgetExceeded:
                raise
            except Exception as e:
                error(f"LLM审查失败: {e!s}")
                print_log_exception()
                return self._create_error_report(instructions, str(e))
        else:
            info("使用缓存的LLM审查结果")
            return self._convert_to_report(self.last_llm_result, instructions)

    def _call_llm_audit(
        self,
        instructions: AIVideoInstructions,
        historical_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """调用LLM进行审查"""
        fragments_data = []
        for i, frag in enumerate(instructions.fragments):
            audio = getattr(frag, "audio", None)
            cues = getattr(audio, "dialogue_cues", None) if audio is not None else None
            fragments_data.append(
                {
                    "id": frag.fragment_id,
                    "duration": frag.duration,
                    "prompt": frag.prompt,
                    "model": frag.model,
                    "index": i,
                    "audio_prompt": str(getattr(audio, "prompt", "") or ""),
                    "dialogue_cues": [
                        str(getattr(cue, "text", "") or "") for cue in (cues or [])
                    ],
                }
            )

        source_context = (historical_context or {}).get("finding_audit_context") or {}
        user_prompt = self._build_audit_prompt(instructions, source_context)

        # 构建历史上下文提示
        history_hint = self._build_history_hint(historical_context)

        # 如果有历史上下文，将其整合到提示词中
        if history_hint:
            user_prompt = f"{user_prompt}\n\n{history_hint}"

        system_prompt = self._get_prompt_template("quality_auditor_system")

        debug("调用LLM进行质量审查")

        try:
            response = self._call_llm_parse_with_retry(
                system_prompt, user_prompt, max_retries=2
            )

            if isinstance(response, str):
                try:
                    result = json.loads(response)
                except json.JSONDecodeError:
                    result = self._extract_json_from_text(response)
            else:
                result = response

            return self._normalize_llm_result(
                result, fragments_data, source_context=source_context
            )

        except LLMBudgetExceeded:
            raise
        except Exception as e:
            error(f"LLM审查调用失败: {e!s}")
            return {
                "status": AuditStatus.WARNING,
                "summary": "LLM审查执行失败",
                "issues": [],
                "fragments_checked": [f["id"] for f in fragments_data],
                "quality_score": 0,
                "timestamp": time.time(),
            }

    def _build_history_hint(self, historical_context: dict[str, Any] | None) -> str:
        """构建历史上下文提示"""
        if not historical_context:
            return ""

        hints = []

        # 1. 历史审计结果
        historical_audit_results = historical_context.get("historical_audit_results")
        if historical_audit_results and isinstance(historical_audit_results, list):
            issue_stats = {}
            for result in historical_audit_results[-20:]:
                status = (
                    result.get("status")
                    if isinstance(result, dict)
                    else getattr(result, "status", None)
                )
                if status in ["failed", "critical"]:
                    violations = (
                        result.get("violations", [])
                        if isinstance(result, dict)
                        else getattr(result, "violations", [])
                    )
                    for v in violations:
                        issue_type = self._extract_issue_type(v)
                        issue_stats[issue_type] = issue_stats.get(issue_type, 0) + 1

            if issue_stats:
                sorted_issues = sorted(
                    issue_stats.items(), key=lambda x: x[1], reverse=True
                )
                top_issues = [f"{t}({c}次)" for t, c in sorted_issues[:3]]
                hints.append(
                    f"【历史常见问题】{', '.join(top_issues)}，请重点关注这些问题类型。"
                )

        # 2. 成功修复模式
        successful_repair_patterns = historical_context.get(
            "successful_repair_patterns"
        )
        if successful_repair_patterns and isinstance(successful_repair_patterns, list):
            successful_issue_types = set()
            for pattern in successful_repair_patterns[:10]:
                if isinstance(pattern, dict):
                    issue_types = pattern.get("issue_types", [])
                    successful_issue_types.update(issue_types)

            if successful_issue_types:
                hints.append(
                    f"【历史成功修复】以下问题类型有成功修复经验: {', '.join(list(successful_issue_types)[:5])}，可参考历史修复策略。"
                )

        # 3. 历史质量趋势
        if historical_audit_results and len(historical_audit_results) >= 5:
            recent_scores = []
            for r in historical_audit_results[-5:]:
                if isinstance(r, dict):
                    score = r.get("score", 0)
                else:
                    score = getattr(r, "score", 0)
                recent_scores.append(score)
            avg_score = sum(recent_scores) / len(recent_scores)
            if avg_score < 70:
                hints.append(
                    f"【质量趋势】近期审查平均分数偏低({avg_score:.0f}分)，建议严格审查。"
                )
            elif avg_score > 85:
                hints.append(
                    f"【质量趋势】近期审查质量良好({avg_score:.0f}分)，保持标准。"
                )

        # 4. 契约一致性警告（Validator 产物）：深度审查必须采信并标记为问题
        contract_violations = historical_context.get("contract_violations")
        if contract_violations and isinstance(contract_violations, list):
            violation_lines = [
                f"- {item.get('message')}"
                for item in contract_violations[:10]
                if isinstance(item, dict) and item.get("message")
            ]
            if violation_lines:
                hints.append(
                    "【契约一致性警告】以下镜头/片段未通过一致性契约校验，"
                    "审查时必须标记为问题并给出修复建议：\n"
                    + "\n".join(violation_lines)
                )

        if not hints:
            return ""

        return "\n".join(["", "=" * 40, "【历史审查参考】", *hints, "=" * 40, ""])

    @staticmethod
    def _content_signature(instructions: AIVideoInstructions) -> str:
        """片段内容指纹：修复重跑后提示词/负面提示词/对白 cue 变化都必须触发复审"""
        payload = "\n".join(
            "|".join(
                [
                    frag.fragment_id,
                    str(frag.duration),
                    frag.prompt,
                    frag.negative_prompt,
                    json.dumps(
                        [
                            cue.model_dump(mode="json")
                            for cue in (frag.audio.dialogue_cues if frag.audio else [])
                        ],
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ]
            )
            for frag in instructions.fragments
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _should_run_llm_audit(
        self, instructions: AIVideoInstructions, signature: str
    ) -> bool:
        """判断是否应该执行LLM审查"""
        if self.last_llm_result is None:
            return True
        if time.time() - self.last_audit_time > 300:
            return True
        if signature != self.last_content_signature:
            return True
        return len(instructions.fragments) != len(
            self.last_llm_result.get("fragments_checked", [])
        )

    def _build_audit_prompt(
        self,
        instructions: AIVideoInstructions,
        source_context: dict[str, Any] | None = None,
    ) -> str:
        """构建审查提示词：片段 + 源剧本依据 + 本阶段可选问题码。"""
        source_context = source_context or {}
        fragment_sources = source_context.get("fragments") or {}
        fragments_list = []
        for i, frag in enumerate(instructions.fragments):
            linked = (fragment_sources.get(frag.fragment_id) or {}).get(
                "element_ids", []
            ) or []
            link_text = (
                f" | 关联元素: {', '.join(str(ref) for ref in linked)}"
                if linked
                else ""
            )
            cue_text = self._format_dialogue_cues(frag)
            audio = getattr(frag, "audio", None)
            audio_prompt = str(getattr(audio, "prompt", "") or "").strip()
            audio_text = f" | 音频提示: {audio_prompt}" if audio_prompt else ""
            fragments_list.append(
                f"  {i + 1}. [{frag.fragment_id}] {frag.duration}秒: "
                f"{frag.prompt or ''}{link_text}{cue_text}{audio_text}"
            )

        prompt_template = self._get_prompt_template("quality_auditor_user")
        return prompt_template.format(
            title=instructions.project_info.get("title", "未命名项目"),
            fragment_count=len(instructions.fragments),
            total_duration=instructions.project_info.get("total_duration", 0.0),
            fragments_list="\n".join(fragments_list),
            source_context=self._format_source_context(source_context),
            code_catalog=self._format_code_catalog(),
        )

    @staticmethod
    def _format_dialogue_cues(fragment: AIVideoPrompt) -> str:
        audio = getattr(fragment, "audio", None)
        cues = getattr(audio, "dialogue_cues", None) if audio is not None else None
        if not cues:
            return ""
        rendered = [
            f"{getattr(cue, 'speaker_id', '') or getattr(cue, 'speaker', '')}: "
            f"{str(getattr(cue, 'text', ''))[:80]}"
            for cue in cues[:6]
        ]
        return f" | 对白cue: {' / '.join(rendered)}"

    @staticmethod
    def _format_source_context(source_context: dict[str, Any]) -> str:
        lines: list[str] = []
        summaries = source_context.get("scene_summaries") or {}
        if summaries:
            lines.append("【场景摘要】")
            for scene_id, info in list(summaries.items())[:30]:
                lines.append(
                    f"  - [{scene_id}] {info.get('location', '')} "
                    f"{info.get('time_of_day', '')} {info.get('weather', '')} "
                    f"{str(info.get('description', ''))[:160]}"
                )
        elements = source_context.get("elements") or {}
        if elements:
            lines.append("【源剧本元素】")
            for element_id, info in list(elements.items())[:80]:
                lines.append(
                    f"  - [{element_id}] {info.get('type', '')} "
                    f"{info.get('character', '')}: {str(info.get('content', ''))[:200]}"
                )
        anchors = source_context.get("character_anchors") or {}
        if anchors:
            lines.append("【角色外观锚点】")
            for name, anchor in list(anchors.items())[:30]:
                lines.append(f"  - {name}: {str(anchor)[:160]}")
        styles = source_context.get("style_constraints") or []
        if styles:
            lines.append("【全局风格约束】")
            lines.extend(f"  - {item}" for item in list(styles)[:20])
        return (
            "\n".join(lines)
            if lines
            else "  （未提供源剧本结构化上下文；无依据时 source_refs 留空，不得编造。）"
        )

    @staticmethod
    def _format_code_catalog() -> str:
        specs = [
            spec
            for spec in FINDING_CODES.values()
            if spec.stage == "convert_prompt"
            and spec.repair_kind in {"rule", "semantic"}
            and spec.code != UNCLASSIFIED_CODE
        ]
        return "\n".join(
            f"  - {spec.code}: {spec.description}"
            for spec in sorted(specs, key=lambda item: item.code)
        )

    def _validate_llm_result(
        self, llm_result: dict, instructions: AIVideoInstructions
    ) -> dict:
        """验证 LLM 结果：只保留目标片段仍存在的 Finding。

        结构化 Finding 的证据与目标已由归一化校验；按 IssueType 的旧启发式
        会把服装、语速、截断等问题误判为误报，因此不再二次过滤。
        """
        validated_issues = [
            issue
            for issue in llm_result.get("issues", [])
            if any(
                self._find_fragment(instructions, str(ref)) is not None
                for ref in (issue.get("target_refs") or [])
            )
        ]
        llm_result["issues"] = validated_issues
        llm_result["false_positives_filtered"] = 0
        return llm_result

    def _find_fragment(
        self, instructions: AIVideoInstructions, fragment_id: str
    ) -> AIVideoPrompt | None:
        """查找片段"""
        if not fragment_id or fragment_id == "unknown":
            return None
        for frag in instructions.fragments:
            if frag.fragment_id == fragment_id:
                return frag
        return None

    def _normalize_llm_result(
        self,
        result: dict,
        fragments_data: list[dict],
        *,
        source_context: dict[str, Any] | None = None,
    ) -> dict:
        """按结构化 Finding 契约归一化 LLM 输出；未知码归入 UNCLASSIFIED。"""
        fragment_prompts: dict[str, str] = {}
        video_prompts: dict[str, str] = {}
        for item in fragments_data or []:
            if item.get("id") is None:
                continue
            fragment_id = str(item["id"])
            video_prompt = str(item.get("prompt") or "")
            video_prompts[fragment_id] = video_prompt
            parts = [
                video_prompt,
                str(item.get("audio_prompt") or ""),
                *[str(cue) for cue in (item.get("dialogue_cues") or [])],
            ]
            fragment_prompts[fragment_id] = "\n".join(part for part in parts if part)
        fragment_ids = set(fragment_prompts)
        source_context = source_context or {}
        elements = source_context.get("elements") or {}
        known_source_ids = set(elements)
        for scene_id in source_context.get("scenes") or []:
            known_source_ids.add(str(scene_id))

        normalized: dict[str, Any] = {
            "status": self._normalize_status(result.get("status", "NEEDS_REVIEW")),
            "summary": result.get("summary", "LLM审查完成"),
            "issues": [],
            "fragments_checked": [f["id"] for f in fragments_data],
            "quality_score": result.get("quality_score", 80.0),
            "timestamp": time.time(),
            "normalization": {"dropped": [], "unclassified": 0},
        }

        raw_issues = result.get("issues", [])
        if not isinstance(raw_issues, list):
            return normalized

        dropped: list[dict[str, Any]] = normalized["normalization"]["dropped"]
        for index, raw in enumerate(raw_issues, start=1):
            if not isinstance(raw, dict):
                continue
            raw_code = str(raw.get("code") or "").strip()
            code = normalize_code(raw_code)
            spec = spec_for_code(code)
            if code == UNCLASSIFIED_CODE:
                normalized["normalization"]["unclassified"] += 1

            target_refs = [
                str(ref).strip()
                for ref in (raw.get("target_refs") or [])
                if str(ref).strip()
            ]
            if fragment_ids:
                target_refs = [ref for ref in target_refs if ref in fragment_ids]
            if not target_refs:
                dropped.append(
                    {"index": index, "code": code, "reason": "unresolved_target_refs"}
                )
                continue

            source_refs = [
                str(ref).strip()
                for ref in (raw.get("source_refs") or [])
                if str(ref).strip()
            ]
            if source_refs and any(ref not in known_source_ids for ref in source_refs):
                dropped.append(
                    {"index": index, "code": code, "reason": "invalid_source_refs"}
                )
                continue

            evidence = (
                raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {}
            )
            if not self._evidence_is_verbatim(
                evidence, target_refs, source_refs, fragment_prompts, elements
            ):
                dropped.append(
                    {"index": index, "code": code, "reason": "evidence_not_verbatim"}
                )
                continue

            if code == "PROMPT_NO_LIGHTING":
                target_texts = [
                    video_prompts[ref] for ref in target_refs if ref in video_prompts
                ]
                if target_texts and all(
                    _prompt_has_lighting_cue(text) for text in target_texts
                ):
                    dropped.append(
                        {"index": index, "code": code, "reason": "lighting_present"}
                    )
                    continue

            expected = str(raw.get("expected") or "").strip()
            if spec.repair_kind == "semantic" and not expected:
                dropped.append(
                    {"index": index, "code": code, "reason": "missing_expected"}
                )
                continue

            message = str(
                raw.get("message") or raw.get("description") or spec.description
            ).strip()
            bounded_evidence = {
                str(key): str(value)[:400]
                for key, value in evidence.items()
                if value is not None
            }
            finding = normalize_finding(
                {
                    "code": code,
                    "message": (message or spec.description)[:1000],
                    "severity": raw.get("severity"),
                    "target_refs": target_refs,
                    "source_refs": source_refs,
                    "evidence": bounded_evidence,
                    "expected": (expected or spec.description)[:1000],
                    "confidence": raw.get("confidence", 0.8),
                },
                finding_id=f"llm:{index}",
                source="llm_audit",
            )
            normalized["issues"].append(finding.model_dump(mode="json"))
        return normalized

    @staticmethod
    def _normalize_evidence_text(text: str) -> str:
        """证据比对忽略大小写、空白、标点与引号排版差异，保留文字内容本身。"""
        return re.sub(r"[\W_]+", "", str(text or "").lower())

    @classmethod
    def _evidence_excerpt_matches(cls, excerpt: str, texts: list[str]) -> bool:
        raw = str(excerpt or "").strip()
        if not raw:
            return True
        normalized_excerpt = cls._normalize_evidence_text(raw)
        if not normalized_excerpt:
            # 只有省略号/标点的证据不构成可验证摘录，也视为未编造
            return True
        normalized_texts = [cls._normalize_evidence_text(text) for text in texts]
        if any(normalized_excerpt in text for text in normalized_texts):
            return True
        segments = [
            cls._normalize_evidence_text(part)
            for part in re.split(r"…|\.{3,}", raw)
            if cls._normalize_evidence_text(part)
        ]
        if len(segments) > 1:
            return any(
                all(segment in text for segment in segments)
                for text in normalized_texts
            )
        return False

    @classmethod
    def _evidence_is_verbatim(
        cls,
        evidence: dict[str, Any],
        target_refs: list[str],
        source_refs: list[str],
        fragment_prompts: dict[str, str],
        elements: dict[str, dict[str, Any]],
    ) -> bool:
        target_excerpt = str(evidence.get("target_excerpt") or "").strip()
        if target_excerpt and fragment_prompts:
            target_texts = [
                fragment_prompts[ref] for ref in target_refs if ref in fragment_prompts
            ]
            if target_texts and not cls._evidence_excerpt_matches(
                target_excerpt, target_texts
            ):
                return False
        source_excerpt = str(evidence.get("source_excerpt") or "").strip()
        if source_excerpt and elements:
            source_texts = [
                str((elements.get(ref) or {}).get("content") or "")
                for ref in source_refs
            ]
            source_texts = [text for text in source_texts if text]
            if source_texts and not cls._evidence_excerpt_matches(
                source_excerpt, source_texts
            ):
                return False
        return True

    def _normalize_status(self, status: str) -> str:
        if not status:
            return AuditStatus.NEEDS_REVIEW.value
        status_upper = status.upper()
        for status_enum in AuditStatus:
            if status_enum.name == status_upper:
                return status_enum.value
        return AuditStatus.NEEDS_REVIEW.value

    def _convert_to_report(
        self, llm_result: dict, instructions: AIVideoInstructions
    ) -> QualityAuditReport:
        """转换为报告格式：Finding 作为内部契约，BasicViolation 作为报告投影。"""
        report = QualityAuditReport(
            project_info={
                "title": instructions.project_info.get("title", "未命名项目"),
                "fragment_count": len(instructions.fragments),
                "total_duration": instructions.project_info.get("total_duration", 0.0),
            },
            status=llm_result.get("status", AuditStatus.NEEDS_REVIEW),
            checks=[],
            violations=[],
        )

        for issue in llm_result.get("issues", []):
            finding = SemanticFinding.model_validate(issue)
            report.violations.append(project_finding_to_violation(finding))
        report.metadata["llm_findings"] = list(llm_result.get("issues", []))
        if "normalization" in llm_result:
            report.metadata["finding_normalization"] = llm_result["normalization"]

        report.score = llm_result.get("quality_score", 80.0)
        return report

    def _create_error_report(
        self, instructions: AIVideoInstructions, error_msg: str
    ) -> QualityAuditReport:
        """创建错误报告"""
        return QualityAuditReport(
            project_info={
                "title": instructions.project_info.get("title", "未命名项目"),
                "fragment_count": len(instructions.fragments),
                "total_duration": instructions.project_info.get("total_duration", 0.0),
            },
            status=AuditStatus.WARNING,
            checks=[],
            violations=[],
        )

    def _extract_json_from_text(self, text: str) -> dict:
        """从文本中提取JSON"""
        json_pattern = r"\{[^{}]*\}"
        matches = re.findall(json_pattern, text)
        for match in matches:
            try:
                return json.loads(match)
            except (json.JSONDecodeError, TypeError):
                continue
