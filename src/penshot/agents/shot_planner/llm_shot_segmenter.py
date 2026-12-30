"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: llm_shot_segmenter.py
@Description: 基于LLM的镜头生成器
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/26 17:35
"""

import json
import re
from typing import Any

from penshot.agents.base.base_llm_agent import BaseLLMAgent
from penshot.agents.common.tools.json_parser_tool import JsonResponseParser
from penshot.agents.shot_planner.base_shot_segmenter import BaseShotSegmenter
from penshot.agents.shot_planner.rule_shot_segmenter import RuleShotSegmenter
from penshot.agents.shot_planner.transition_shots import insert_transition_shots
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.character_names import optional_character_name
from penshot.core.domain.quality_models import QualityRepairParams
from penshot.core.domain.script_models import (
    GlobalMetadata,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import (
    ShotInfo,
    ShotSequence,
    ShotType,
)
from penshot.logger import debug, error, info, warning
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.utils.log_utils import print_log_exception


def _normalize_confidence(value: Any, default: float = 0.8) -> float:
    """把 LLM 返回的置信度收敛到 0.0-1.0 区间

    提示词要求 0.0-1.0，但模型偶尔按 10 分制输出（如 8.8、9.0）。若原样交给
    ShotInfo 会触发 le=1.0 校验失败，导致整批镜头被丢弃；因此在解析边界统一换算。
    """
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return default
    if confidence > 1.0:
        confidence = confidence / 10.0 if confidence <= 10.0 else 1.0
    return min(1.0, max(0.0, confidence))


class LLMShotSegmenter(BaseShotSegmenter, BaseLLMAgent):
    """基于LLM的分镜拆分器"""

    AGENT_NAME = "shot_planner"
    MIN_AGENT_MAX_TOKENS = 4096

    def __init__(self, llm_client, config: ShotConfig):
        BaseShotSegmenter.__init__(self, config)
        BaseLLMAgent.__init__(self, llm_client, config)
        self.llm_client = llm_client
        self.current_repair_params = None
        self.current_historical_context = None

        # 初始化提示词
        self._init_prompts()

    def _init_prompts(self):
        """初始化提示词模板"""
        # 系统提示词
        self.system_prompt = self._get_prompt_template("shot_segmenter_system")

        # 用户提示词模板
        self.user_prompt_template = self._get_prompt_template("shot_segmenter_user")

    # llm_shot_segmenter.py - 修改 split 方法

    def split(
        self,
        parsed_script: ParsedScript,
        repair_params: QualityRepairParams | None,
        historical_context: dict[str, Any] | None,
    ) -> ShotSequence:
        """使用LLM拆分剧本"""
        info(f"使用LLM拆分分镜，剧本: {parsed_script.title}")

        # 保存历史上下文
        self.current_historical_context = historical_context

        # 如果有修复参数，保存到实例
        if repair_params:
            self.current_repair_params = repair_params

        all_shots = []
        current_time = 0.0

        # 设置剧本引用
        script_ref = {
            "title": parsed_script.title or "未命名剧本",
            "total_elements": parsed_script.stats.get("total_elements", 0),
            "original_duration": parsed_script.stats.get("total_duration", 0.0),
        }

        # 为每个场景调用LLM
        for scene_idx, scene in enumerate(parsed_script.scenes):
            try:
                scene_shots = self._split_scene_with_llm(
                    scene,
                    current_time,
                    len(all_shots),
                    parsed_script.global_metadata,
                    historical_context,  # 传递历史上下文
                )
                all_shots.extend(scene_shots)

                if scene_shots:
                    current_time = scene_shots[-1].start_time + scene_shots[-1].duration

            except LLMBudgetExceeded:
                raise
            except Exception as e:
                error(f"场景{scene.id}分镜失败: {e!s}")
                print_log_exception()
                rule_splitter = RuleShotSegmenter(self.config)
                fallback_shots = rule_splitter.split_scene(
                    scene, current_time, len(all_shots)
                )
                all_shots.extend(fallback_shots)

        shot_sequence = ShotSequence(script_reference=script_ref, shots=all_shots)

        shot_sequence = self._post_process(shot_sequence)

        if self.current_repair_params and self.current_repair_params.fix_needed:
            shot_sequence = self._apply_repair_params(shot_sequence, parsed_script)

        return shot_sequence

    def _split_scene_with_llm(
        self,
        scene: SceneInfo,
        start_time: float,
        shot_offset: int,
        global_metadata: GlobalMetadata,
        historical_context: dict[str, Any] | None = None,
    ) -> list[ShotInfo]:
        """使用LLM拆分单个场景"""

        global_context = self._format_global_metadata(
            global_metadata, scene_id=scene.id, format_type="shot"
        )

        elements_list = "\n".join(
            [
                f"  {i + 1}. [{elem.id}][{elem.type.value}] {elem.character or '场景'}, {elem.emotion}: {elem.content} (预估时长: {elem.duration}秒)"
                for i, elem in enumerate(scene.elements)
            ]
        )

        # 构建修复提示
        repair_hint = ""
        if (
            self.current_repair_params
            and self.current_repair_params.fix_needed
            and self.current_repair_params.issue_types
        ):
            repair_hint = f"""
                【重要：修复要求】
                之前的分镜存在以下问题：
                - 问题类型: {", ".join(self.current_repair_params.issue_types)}
                - 修复建议: {json.dumps(self.current_repair_params.suggestions, ensure_ascii=False) if self.current_repair_params.suggestions else "无"}
            
                请根据上述建议调整分镜生成策略，避免再次出现相同问题。
            """

        # 构建历史上下文提示
        history_hint = self._build_history_hint(historical_context)

        # 准备用户提示词
        user_prompt = self.user_prompt_template.format(
            scene_id=scene.id,
            location=scene.location,
            time_of_day=scene.time_of_day or "未指定",
            description=scene.description or "无描述",
            weather=scene.weather or "无",
            elements_count=len(scene.elements),
            elements_list=elements_list,
            global_context=global_context,
            repair_hint=repair_hint,
            history_hint=history_hint,
        )

        debug(f"场景{scene.id}分镜提示词长度: {len(user_prompt)}字符")

        response = self._call_llm_chat_with_retry(self.system_prompt, user_prompt)
        shots_data = self._parse_ai_response(response, scene, start_time, shot_offset)

        return shots_data

    def _build_history_hint(self, historical_context: dict[str, Any] | None) -> str:
        """构建历史上下文提示"""
        if not historical_context:
            return ""

        hints = []

        # 1. 常见问题模式
        common_hint = self._get_common_issues_hint(historical_context, "分镜问题")
        if common_hint:
            hints.append(common_hint)

        # 2. 历史统计信息
        historical_stats = historical_context.get("historical_stats")
        if historical_stats and isinstance(historical_stats, dict):
            avg_shot_count = historical_stats.get("shot_count", 0)
            avg_duration = historical_stats.get("avg_duration", 0)

            if avg_shot_count > 0:
                hints.append(
                    f"历史分镜统计: 平均镜头数={avg_shot_count:.0f}, 平均时长={avg_duration:.1f}秒"
                )

            if avg_shot_count < 5:
                hints.append("历史数据表明镜头数量偏少，建议增加镜头数量丰富画面。")
            if avg_duration > 4.0:
                hints.append("历史数据表明镜头时长偏长，建议控制每个镜头在3-5秒。")

        # 3. 历史问题模式
        issues_hint = self._get_historical_issues_hint(historical_context, "分镜问题")
        if issues_hint:
            hints.append(issues_hint)

        if not hints:
            return ""

        return "\n".join(
            ["", "【历史分镜参考信息】", *[f"  - {hint}" for hint in hints], ""]
        )

    def _parse_ai_response(
        self, response: str, scene: SceneInfo, start_time: float, shot_offset: int
    ) -> list[ShotInfo]:
        """解析LLM响应并构建镜头列表"""
        shots = []
        scene_id = scene.id

        try:
            # 尝试解析JSON
            # 清理响应：移除markdown代码块标记
            cleaned_response = response.strip()
            if cleaned_response.startswith("```json"):
                cleaned_response = cleaned_response[7:]
            elif cleaned_response.startswith("```"):
                cleaned_response = cleaned_response[3:]
            cleaned_response = cleaned_response.removesuffix("```")
            cleaned_response = cleaned_response.strip()

            # 解析JSON
            shots_data = json.loads(cleaned_response)

            # 如果返回的是单个镜头对象，转换为列表
            if isinstance(shots_data, dict):
                shots_data = [shots_data]

            element_id_mode = self._detect_element_id_mode(
                scene,
                [
                    item.get("element_ids", [])
                    for item in shots_data
                    if isinstance(item, dict)
                ],
            )

            current_time = start_time

            for i, shot_data in enumerate(shots_data):
                shot_id = self._generate_shot_id(shot_offset + i)

                # 获取shot_type
                shot_type_str = shot_data.get("shot_type", "medium_shot")
                try:
                    shot_type = ShotType(shot_type_str)
                except ValueError:
                    warning(f"未知的镜头类型: {shot_type_str}, 使用默认值medium_shot")
                    shot_type = ShotType.MEDIUM_SHOT

                # 获取时长
                duration = shot_data.get("duration", 3.0)
                if duration < 0.5:
                    duration = 1.0
                elif duration > 8.0:
                    duration = 5.0

                shot = ShotInfo(
                    id=shot_id,
                    scene_id=scene_id,
                    description=shot_data.get("description", ""),
                    start_time=round(current_time, 2),
                    duration=round(duration, 2),
                    emotion=shot_data.get("emotion", "neutral"),
                    shot_type=shot_type,
                    main_character=optional_character_name(
                        shot_data.get("main_character")
                    ),
                    element_ids=self._normalize_element_ids(
                        scene, shot_data.get("element_ids", []), element_id_mode
                    ),
                    confidence=_normalize_confidence(shot_data.get("confidence", 0.8)),
                )

                shots.append(shot)
                current_time += shot.duration

            debug(f"场景{scene_id}生成{len(shots)}个镜头")

        except json.JSONDecodeError as e:
            error(f"解析LLM响应JSON失败: {e}")
            error(f"原始响应: {response[:500]}...")
            # 兜底：修复字符串值内未转义的英文双引号后重试
            repaired = JsonResponseParser.repair_unescaped_quotes_in_strings(
                cleaned_response
            )
            if repaired != cleaned_response:
                try:
                    shots_data = json.loads(repaired)
                    return self._parse_ai_response(
                        json.dumps(shots_data), scene, start_time, shot_offset
                    )
                except json.JSONDecodeError:
                    pass
            # 尝试从文本中提取JSON
            shots_data = self._extract_json_from_text(response)
            if shots_data:
                return self._parse_ai_response(
                    json.dumps(shots_data), scene, start_time, shot_offset
                )

        except Exception as e:
            error(f"解析镜头数据异常: {e}")
            print_log_exception()

        return shots

    def _normalize_element_ids(
        self, scene: SceneInfo, raw_ids: Any, mode: str = "global"
    ) -> list[str]:
        """将LLM返回的元素ID对齐到剧本解析产出的真实元素ID

        场景提示中的元素按序号排列，LLM 容易按场景重新从 elem_001 编号，
        导致第二场景起 element_ids 指向第一场景的元素。mode 由整批镜头判定：
        global 保留真实ID；local 按场景序号映射；strict 仅保留真实存在的ID。
        """
        if not isinstance(raw_ids, list) or not scene.elements:
            return []

        scene_ids = [elem.id for elem in scene.elements]
        valid_ids = set(scene_ids)
        texts: list[str] = []
        for raw in raw_ids:
            if isinstance(raw, str):
                texts.append(raw.strip())
            else:
                warning(f"场景{scene.id}元素ID类型非法，已忽略: {raw!r}")

        if not texts:
            return []

        if mode == "local":
            remapped: list[str] = []
            dropped: list[str] = []
            for text in texts:
                index = self._element_index(text, len(scene_ids))
                if index is None:
                    dropped.append(text)
                else:
                    remapped.append(scene_ids[index - 1])
            if dropped:
                warning(f"场景{scene.id}存在无法解析的元素ID，已丢弃: {dropped}")
            return list(dict.fromkeys(remapped))

        kept = [text for text in texts if text in valid_ids]
        dropped = [text for text in texts if text not in valid_ids]
        if dropped:
            warning(f"场景{scene.id}存在无法解析的元素ID，已丢弃: {dropped}")
        return list(dict.fromkeys(kept))

    def _detect_element_id_mode(self, scene: SceneInfo, raw_id_lists: list[Any]) -> str:
        """按整批镜头判定元素ID语义：global（真实ID）/ local（场景内重编号）/ strict"""
        texts: list[str] = []
        for raw_ids in raw_id_lists:
            if isinstance(raw_ids, list):
                texts.extend(item.strip() for item in raw_ids if isinstance(item, str))
        if not texts or not scene.elements:
            return "global"

        valid_ids = {elem.id for elem in scene.elements}
        if all(text in valid_ids for text in texts):
            return "global"
        if all(
            self._element_index(text, len(scene.elements)) is not None for text in texts
        ):
            warning(f"场景{scene.id}元素ID按场景序号重新编号，已按场景元素顺序重映射")
            return "local"
        return "strict"

    @staticmethod
    def _element_index(text: str, size: int) -> int | None:
        match = re.fullmatch(r"elem[_-]?(\d+)", text, re.IGNORECASE)
        if not match:
            return None
        index = int(match.group(1))
        return index if 1 <= index <= size else None

    def _extract_json_from_text(self, text: str) -> list[dict] | None:
        """从文本中提取JSON数据"""
        # 尝试匹配JSON数组
        json_pattern = r"\[\s*\{.*?\}\s*\]"
        match = re.search(json_pattern, text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        # 尝试匹配JSON对象
        json_pattern = r'\{\s*".*?"\s*:.*?\}'
        match = re.search(json_pattern, text, re.DOTALL)
        if match:
            try:
                return [json.loads(match.group())]
            except json.JSONDecodeError:
                pass

        return None

    def _apply_repair_params(
        self, shot_sequence: ShotSequence, parsed_script: ParsedScript
    ) -> ShotSequence:
        """应用修复参数调整分镜"""
        if not self.current_repair_params:
            return shot_sequence

        info(f"应用修复参数调整分镜，问题码: {self.current_repair_params.issue_codes}")

        # 根据问题码进行确定性调整
        issue_types = {
            str(code).strip().upper()
            for code in (self.current_repair_params.issue_codes or [])
        }

        if "SHOT_INSUFFICIENT" in issue_types:
            # 镜头不足：增加更多镜头
            shot_sequence = self._add_more_shots(shot_sequence, parsed_script)

        if "SHOT_DURATION_TOO_LONG" in issue_types:
            # 时长过长：拆分长镜头
            shot_sequence = self._split_long_shots(shot_sequence)

        if "SHOT_TYPE_UNIFORM" in issue_types:
            # 镜头类型单一：调整类型
            shot_sequence = self._diversify_shot_types(shot_sequence)

        if "SHOT_REPETITIVE" in issue_types:
            # 重复镜头：调整相邻镜头
            shot_sequence = self._fix_repetitive_shots(shot_sequence)

        if "SHOT_DESCRIPTION_MISSING" in issue_types:
            # 描述缺失：补充描述
            shot_sequence = self._enhance_descriptions(shot_sequence, parsed_script)

        if "SCENE_JUMP" in issue_types:
            # 场景跳转：在突兀的场景边界插入过渡镜头
            shot_sequence = self._insert_transition_shots(shot_sequence)

        return shot_sequence

    def _insert_transition_shots(self, shot_sequence: ShotSequence) -> ShotSequence:
        """在缺乏视觉提示的场景边界插入过渡镜头"""
        return insert_transition_shots(shot_sequence)

    def _add_more_shots(
        self, shot_sequence: ShotSequence, parsed_script: ParsedScript
    ) -> ShotSequence:
        """增加更多镜头"""
        new_shots = []
        for shot in shot_sequence.shots:
            new_shots.append(shot)
            # 对于重要镜头，添加特写
            if shot.main_character and shot.duration > 3.0:
                closeup = ShotInfo(
                    id=f"{shot.id}_cu",
                    scene_id=shot.scene_id,
                    description=f"{shot.main_character}的特写镜头，展现面部表情和情绪",
                    start_time=shot.start_time + shot.duration,
                    duration=min(2.0, shot.duration * 0.5),
                    emotion=shot.emotion,
                    shot_type=ShotType.CLOSE_UP,
                    main_character=shot.main_character,
                    element_ids=shot.element_ids,
                    confidence=0.7,
                )
                new_shots.append(closeup)
                info(f"增加特写镜头: {closeup.id}")

        shot_sequence.shots = new_shots
        info(f"增加镜头后总数: {len(new_shots)}个")
        return shot_sequence

    def _split_long_shots(self, shot_sequence: ShotSequence) -> ShotSequence:
        """拆分过长的镜头"""
        new_shots = []
        for shot in shot_sequence.shots:
            if shot.duration > 5.0:
                # 拆分成两个镜头
                half_duration = shot.duration / 2
                shot1 = shot
                shot1.duration = round(half_duration, 2)
                new_shots.append(shot1)

                shot2 = ShotInfo(
                    id=f"{shot.id}_2",
                    scene_id=shot.scene_id,
                    description=f"{shot.description}（继续）",
                    start_time=shot.start_time + half_duration,
                    duration=round(half_duration, 2),
                    emotion=shot.emotion,
                    shot_type=shot.shot_type,
                    main_character=shot.main_character,
                    element_ids=shot.element_ids,
                    confidence=shot.confidence * 0.9,
                )
                new_shots.append(shot2)
                info(
                    f"拆分镜头: {shot.id} {shot.duration}s -> {half_duration:.1f}s + {half_duration:.1f}s"
                )
            else:
                new_shots.append(shot)
        shot_sequence.shots = new_shots
        return shot_sequence

    def _diversify_shot_types(self, shot_sequence: ShotSequence) -> ShotSequence:
        """多样化镜头类型"""
        shot_types = [
            ShotType.WIDE_SHOT,  # 远景
            ShotType.MEDIUM_SHOT,  # 中景
            ShotType.CLOSE_UP,  # 特写
            ShotType.LONG_SHOT,  # 长焦
            ShotType.EXTREME_CLOSE_UP,  # 极特写
        ]

        for i, shot in enumerate(shot_sequence.shots):
            # 根据位置分配不同类型
            type_index = i % len(shot_types)
            old_type = shot.shot_type
            shot.shot_type = shot_types[type_index]
            if old_type != shot.shot_type:
                info(
                    f"调整镜头类型: {shot.id} {old_type.value} -> {shot.shot_type.value}"
                )

        return shot_sequence

    def _fix_repetitive_shots(self, shot_sequence: ShotSequence) -> ShotSequence:
        """修复相邻重复镜头，避免修复后与前后镜头再次撞型。"""
        shot_types = [
            ShotType.WIDE_SHOT,
            ShotType.LONG_SHOT,
            ShotType.MEDIUM_SHOT,
            ShotType.CLOSE_UP,
            ShotType.EXTREME_CLOSE_UP,
            ShotType.OVER_SHOULDER,
            ShotType.POV,
            ShotType.TWO_SHOT,
        ]
        shots = shot_sequence.shots
        for index in range(1, len(shots)):
            prev = shots[index - 1]
            current = shots[index]
            if prev.shot_type != current.shot_type:
                continue
            left_type = shots[index - 2].shot_type if index >= 2 else None
            candidates = [
                candidate
                for candidate in shot_types
                if candidate != prev.shot_type
                and candidate != left_type
                and candidate != current.shot_type
            ] or [
                candidate
                for candidate in shot_types
                if candidate != prev.shot_type and candidate != current.shot_type
            ]
            if not candidates:
                continue
            new_type = candidates[index % len(candidates)]
            old_type = prev.shot_type
            prev.shot_type = new_type
            info(f"修复重复镜头: {prev.id} {old_type.value} -> {new_type.value}")
        return shot_sequence

    def _enhance_descriptions(
        self, shot_sequence: ShotSequence, parsed_script: ParsedScript
    ) -> ShotSequence:
        """增强镜头描述"""
        for shot in shot_sequence.shots:
            if not shot.description or len(shot.description.strip()) < 15:
                # 根据镜头类型生成默认描述
                type_desc = {
                    ShotType.WIDE_SHOT: "广阔的视角展现场景全貌",
                    ShotType.MEDIUM_SHOT: "中景镜头，清晰展现人物动作和表情",
                    ShotType.CLOSE_UP: "特写镜头，聚焦细节和情感",
                    ShotType.LONG_SHOT: "长焦镜头，营造空间感",
                    ShotType.EXTREME_CLOSE_UP: "极特写，强调关键细节",
                }

                default_desc = type_desc.get(shot.shot_type, "镜头画面")

                if shot.main_character:
                    shot.description = f"{shot.main_character}的{default_desc}"
                else:
                    shot.description = default_desc

                info(f"补充描述: {shot.id} -> {shot.description[:50]}...")

        return shot_sequence
