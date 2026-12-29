"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: base_llm_agent.py
@Description:
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/9 21:23
"""

import hashlib
import time
from abc import abstractmethod
from datetime import datetime, timedelta
from typing import Any

from penshot.agents.base.base_agent import BaseAgent
from penshot.agents.common.prompts.prompt_load_manager import get_prompt_manager
from penshot.agents.common.tools.json_parser_tool import parse_json_response
from penshot.config.ai_config import AIConfig
from penshot.core.domain.script_models import (
    GlobalMetadata,
    ParsedScript,
)
from penshot.logger import debug, warning
from penshot.providers.llm_budget import LLMBudgetExceeded


class LLMTruncationError(RuntimeError):
    """LLM 输出因 max_tokens 截断且重试后仍未完整返回。"""


class BaseLLMAgent(BaseAgent):
    AGENT_NAME = ""
    MIN_AGENT_MAX_TOKENS = 0
    TRUNCATION_RETRY_MAX_TOKENS = 16384

    def __init__(self, llm_client, config: AIConfig):
        self.llm = llm_client
        self.config = config or {}
        # self._cache = LLMCache()
        self._cache = {}
        self._cache_enabled = getattr(config, "enable_llm_cache", True)
        self.last_llm_metadata: dict[str, Any] = {}
        self._llm_usage_totals: dict[str, int] = {
            "tokens_in": 0,
            "tokens_out": 0,
            "calls": 0,
            "cache_hits": 0,
        }

    def _agent_name(self) -> str:
        return str(self.AGENT_NAME or type(self).__name__)

    def _config_llm_max_tokens(self) -> int | None:
        config = getattr(self, "config", None)
        llm_config = getattr(config, "llm", None)
        value = getattr(llm_config, "max_tokens", None)
        if isinstance(value, bool) or not isinstance(value, int):
            value = getattr(config, "max_tokens", None)
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value if value > 0 else None

    def _resolve_agent_max_tokens(self) -> int | None:
        """按 Agent 最低预算与配置值取较大者，避免解析类输出被截断。"""
        base = self._config_llm_max_tokens()
        minimum = int(self.MIN_AGENT_MAX_TOKENS or 0) or None
        if base is None:
            return minimum
        if minimum is None:
            return base
        return max(base, minimum)

    def _next_truncation_max_tokens(self, current: int | None) -> int | None:
        base = current or self._resolve_agent_max_tokens() or 4096
        return min(self.TRUNCATION_RETRY_MAX_TOKENS, max(base * 2, base + 2048))

    @staticmethod
    def _is_truncation_error(exc: Exception) -> bool:
        text = str(exc).lower()
        markers = (
            "length limit was reached",
            "finish_reason=length",
            "finish_reason': 'length'",
            "max_tokens",
            "incomplete json",
            "json 响应不完整",
            "截断",
        )
        return any(marker in text for marker in markers)

    @staticmethod
    def _compact_retry_prompt(user_prompt: Any, hint: str = "") -> Any:
        instruction = (
            "【输出过长被截断，请重试】上一次响应达到 max_tokens 上限被截断。"
            "请输出完整、合法且精炼的 JSON：省略次要修饰与重复描述，"
            "但不得丢失场景、角色、动作、关键道具和台词。"
        )
        if hint:
            instruction = f"{instruction}{hint}"
        if isinstance(user_prompt, str):
            return f"{user_prompt}\n\n{instruction}"
        return user_prompt

    def _record_llm_metadata(self, metadata: dict[str, Any]) -> None:
        self.last_llm_metadata = dict(metadata)
        usage = metadata.get("usage")
        if isinstance(usage, dict):
            self._llm_usage_totals["tokens_in"] += int(usage.get("tokens_in", 0) or 0)
            self._llm_usage_totals["tokens_out"] += int(usage.get("tokens_out", 0) or 0)
        if metadata.get("cache_hit"):
            self._llm_usage_totals["cache_hits"] += 1
        else:
            self._llm_usage_totals["calls"] += 1

    def get_llm_usage_summary(self) -> dict[str, int]:
        return dict(self._llm_usage_totals)

    def _get_prompt_template(self, key_name) -> str:
        """创建LLM提示词模板"""
        # 调用时按当前上下文语言取模板管理器，避免导入期语言快照
        return get_prompt_manager().get_name_prompt(key_name)

    # ===================== 抽象方法（子类实现） =====================
    @abstractmethod
    def _build_history_hint(self, historical_context: dict[str, Any] | None) -> str:
        """
        构建历史上下文提示（子类实现）

        Args:
            historical_context: 历史上下文

        Returns:
            格式化的历史提示字符串
        """

    def _parse_llm_response(self, ai_response: str) -> dict[str, Any]:
        """转换LLM响应，必要时需要重写该方法"""
        return parse_json_response(ai_response)

    def process(self, *args, **kwargs) -> str | None:
        pass

    def _call_llm_parse_with_retry(
        self,
        system_prompt: str,
        user_prompt,
        max_retries: int = 2,
        max_tokens: int | None = None,
    ) -> dict[str, Any] | None:
        """
        调用LLM，返回转换后的对象（支持重试与截断自动扩额）
        返回 dict
        """
        content, metadata = self._call_llm_chat_with_metadata_with_retry(
            system_prompt,
            user_prompt,
            max_retries=max_retries,
            max_tokens=max_tokens,
        )
        if metadata.get("finish_reason") == "length":
            raise LLMTruncationError(
                f"LLM 响应被截断（finish_reason=length，agent={self._agent_name()}）"
            )
        result = self._parse_llm_response(content)
        if (
            isinstance(result, dict)
            and not result.get("scenes")
            and metadata.get("truncated")
        ):
            raise LLMTruncationError(
                f"LLM 响应被截断且无法解析出结构（agent={self._agent_name()}）"
            )
        return result

    def _call_llm_chat_with_retry(
        self,
        system_prompt: str,
        user_prompt,
        max_retries: int = 2,
        max_tokens: int | None = None,
    ) -> str | None:
        """
        调用LLM，直接返回json字符串（支持重试与截断自动扩额）
        """
        content, _ = self._call_llm_chat_with_metadata_with_retry(
            system_prompt,
            user_prompt,
            max_retries=max_retries,
            max_tokens=max_tokens,
        )
        return content

    def _call_llm_chat_with_metadata_with_retry(
        self,
        system_prompt: str,
        user_prompt,
        max_retries: int = 2,
        max_tokens: int | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """调用 LLM 并在截断时提高 max_tokens、追加精简提示后重试。"""
        # 延迟导入：未启用 LLM 时无需加载 LangChain 依赖
        from penshot.providers.client_factory import llm_chat_complete_with_metadata

        budget = max_tokens or self._resolve_agent_max_tokens()
        current_prompt = user_prompt
        agent_name = self._agent_name()
        last_error: Exception | None = None
        for attempt in range(max_retries):
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": current_prompt},
            ]
            try:
                call_kwargs: dict[str, Any] = {"agent_name": agent_name}
                if budget is not None:
                    call_kwargs["max_tokens"] = budget
                content, metadata = llm_chat_complete_with_metadata(
                    self.llm, messages, **call_kwargs
                )
                self._record_llm_metadata(metadata)
                truncated = metadata.get("finish_reason") == "length"
                if truncated and attempt < max_retries - 1:
                    next_budget = self._next_truncation_max_tokens(budget)
                    warning(
                        f"{agent_name} LLM 响应被截断，max_tokens {budget} -> "
                        f"{next_budget} 后重试（第 {attempt + 2}/{max_retries} 次）"
                    )
                    budget = next_budget
                    current_prompt = self._compact_retry_prompt(user_prompt)
                    continue
                if truncated:
                    metadata["truncated"] = True
                return content, metadata
            except LLMBudgetExceeded:
                raise
            except Exception as e:
                last_error = e
                if self._is_truncation_error(e) and attempt < max_retries - 1:
                    next_budget = self._next_truncation_max_tokens(budget)
                    warning(
                        f"{agent_name} LLM 输出被截断（{e}），max_tokens "
                        f"{budget} -> {next_budget} 后重试"
                    )
                    budget = next_budget
                    current_prompt = self._compact_retry_prompt(user_prompt)
                    continue
                if attempt == max_retries - 1:
                    error_cls = (
                        LLMTruncationError
                        if self._is_truncation_error(e)
                        else RuntimeError
                    )
                    if error_cls is LLMTruncationError:
                        raise LLMTruncationError(
                            f"LLM响应被截断: {e!s}（agent={agent_name}，"
                            f"max_tokens={budget}）"
                        ) from e
                    raise RuntimeError(f"LLM调用失败: {e!s}") from e
                debug(f"{agent_name} LLM 调用失败将重试: {e!s}")
                time.sleep(1)
        raise RuntimeError(f"LLM调用失败: {last_error!s}")

    def _call_llm_with_cache(
        self,
        prompt: str,
        system_prompt: str = "",
        max_retries: int = 2,
        temperature: float = 0.1,
        force_refresh: bool = False,
        cache_key_extra: str = "",
    ) -> str:
        """
        带缓存的 LLM 调用

        Args:
            force_refresh: 强制刷新，忽略缓存
            cache_key_extra: 额外的缓存键标识（如任务ID）
        """
        # 如果缓存未启用或强制刷新，直接调用
        if not self.config.enable_llm_cache or force_refresh:
            return self._call_llm_chat_with_retry(system_prompt, prompt, max_retries)

        # 生成缓存键（包含任务信息避免跨任务污染）
        task_id = getattr(self, "task_id", "default")
        cache_key = hashlib.md5(
            f"{prompt}|{system_prompt}|{temperature}|{task_id}{cache_key_extra}".encode()
        ).hexdigest()

        # 检查缓存
        if cache_key in self._cache:
            value, timestamp, _ = self._cache[cache_key]
            if datetime.now() - timestamp < timedelta(
                seconds=self.config.cache_ttl_seconds
            ):
                return value
            del self._cache[cache_key]

        # 调用 LLM
        result = self._call_llm_chat_with_retry(system_prompt, prompt, max_retries)

        # 存入缓存
        self._cache[cache_key] = (result, datetime.now(), 1.0)
        return result

    def clear_cache(self, pattern: str | None = None):
        """清空缓存"""
        if pattern is None:
            self._cache.clear()
        else:
            keys_to_remove = [k for k in self._cache if pattern in k]
            for k in keys_to_remove:
                del self._cache[k]

    def _call_llm_with_retry(
        self, llm, prompt: str, max_retries: int = 2
    ) -> Any | None:
        """调用LLM，支持重试"""
        for attempt in range(max_retries):
            try:
                return llm.invoke(prompt)

            except Exception as e:
                if attempt == max_retries - 1:
                    raise RuntimeError(f"LLM调用失败: {e!s}") from e
                time.sleep(1)

    def _get_scene_info(self, scene_id: str, parsed_script: ParsedScript) -> str:
        """从ParsedScript获取场景信息"""
        if not parsed_script:
            return ""

        for scene in parsed_script.scenes:
            if scene.id == scene_id:
                characters = []
                for elem in scene.elements:
                    if elem.character and elem.character not in characters:
                        characters.append(elem.character)

                weather = scene.weather or "未知"
                time_of_day = scene.time_of_day or "未知"

                return f"场景{scene_id}: {scene.location}, 角色[{', '.join(characters)}], 天气{weather}, 时间{time_of_day}"
        return ""

    def _format_global_context(
        self, global_metadata: GlobalMetadata, scene_id: str | None = None
    ) -> str:
        """格式化全局上下文 - 从global_metadata获取"""
        if not global_metadata:
            return ""

        sections = []

        # 1. 关键道具
        if global_metadata.key_props:
            relevant_props = global_metadata.key_props
            if scene_id:
                relevant_props = [
                    p for p in global_metadata.key_props if scene_id in p.appears_in
                ]

            if relevant_props:
                props = []
                for prop in relevant_props:
                    color_info = f"（{prop.color}）" if prop.color else ""
                    props.append(f"  - {prop.name}{color_info}：{prop.description}")
                sections.append("【本场景关键道具】\n" + "\n".join(props))
            else:
                props = []
                for prop in global_metadata.key_props:
                    if prop.importance == "high":
                        props.append(f"⭐ {prop.name}：{prop.description}")
                    else:
                        props.append(f"📌 {prop.name}：{prop.description}")
                sections.append("【关键道具】\n" + "\n".join(props))

        # 2. 角色服装
        if global_metadata.character_outfits:
            outfits = []
            for outfit in global_metadata.character_outfits:
                color_info = f"{outfit.color}色" if outfit.color else ""
                style_info = f"、{outfit.style}" if outfit.style else ""
                material_info = f"、{outfit.material}" if outfit.material else ""
                outfits.append(
                    f"  - {outfit.character}：{color_info}{outfit.description}{style_info}{material_info}"
                )
            sections.append("【角色服装要求】\n" + "\n".join(outfits))

        # 3. 关键地点
        if global_metadata.key_locations:
            relevant_locs = global_metadata.key_locations
            if scene_id:
                relevant_locs = [
                    loc
                    for loc in global_metadata.key_locations
                    if scene_id in loc.appears_in
                ]

            if relevant_locs:
                locs = []
                for loc in relevant_locs:
                    cues = "，" + "、".join(loc.visual_cues) if loc.visual_cues else ""
                    locs.append(f"  - {loc.name}：{loc.description}{cues}")
                sections.append("【本场景地点】\n" + "\n".join(locs))
            else:
                locs = []
                for loc in global_metadata.key_locations:
                    cues = "，" + "、".join(loc.visual_cues) if loc.visual_cues else ""
                    locs.append(f"  - {loc.name}：{loc.description}{cues}")
                sections.append("【主要场景】\n" + "\n".join(locs))

        # 4. 连续性要点
        if global_metadata.continuity_notes:
            sections.append(
                f"【特别注意，连续性要求】\n{global_metadata.continuity_notes}"
            )

        return "\n\n".join(sections)

    def _format_global_metadata(
        self,
        global_metadata: GlobalMetadata,
        scene_id: str | None = None,
        format_type: str = "prompt",
    ) -> str:
        """
        统一的全局元数据格式化函数

        Args:
            global_metadata: GlobalMetadata对象
            scene_id: 当前场景ID，用于过滤相关道具
            format_type: 输出格式类型
                - "prompt": 提示词转换器使用（简洁单行）
                - "split": 视频分割器使用（中等详细）
                - "shot": 镜头分割器使用（最详细）

        Returns:
            格式化的字符串
        """
        if not global_metadata:
            return ""

        sections = []

        # === 1. 角色服装（所有格式都需要） ===
        if global_metadata.character_outfits:
            if format_type == "prompt":
                # 简洁格式：陈阳(黄色), 林小雨(浅灰)
                outfits = []
                for outfit in global_metadata.character_outfits:
                    color_info = f"({outfit.color})" if outfit.color else ""
                    outfits.append(f"{outfit.character}{color_info}")
                sections.append(f"角色服装：{', '.join(outfits)}")

            elif format_type == "split":
                # 中等格式：陈阳：黄色雨衣，林小雨：浅灰风衣
                outfits = []
                for outfit in global_metadata.character_outfits:
                    color_info = f"{outfit.color}色" if outfit.color else ""
                    outfits.append(
                        f"{outfit.character}：{color_info}{outfit.description}"
                    )
                sections.append(
                    "【角色服装要求】\n" + "\n".join(f"  - {o}" for o in outfits)
                )

            else:  # shot
                # 详细格式：包含材质、款式
                outfits = []
                for outfit in global_metadata.character_outfits:
                    details = []
                    if outfit.color:
                        details.append(f"{outfit.color}色")
                    if outfit.style:
                        details.append(outfit.style)
                    if outfit.material:
                        details.append(outfit.material)
                    detail_str = "、".join(details)
                    outfits.append(
                        f"  - {outfit.character}：{outfit.description}（{detail_str}）"
                    )
                sections.append("【角色服装统一要求】\n" + "\n".join(outfits))

        # === 2. 关键道具（根据场景过滤） ===
        if global_metadata.key_props:
            # 根据scene_id过滤相关道具
            relevant_props = global_metadata.key_props
            if scene_id:
                relevant_props = [
                    p for p in global_metadata.key_props if scene_id in p.appears_in
                ]

            if relevant_props:
                if format_type == "prompt":
                    # 简洁格式：只列名称
                    props = [p.name for p in relevant_props[:10]]
                    sections.append(f"关键道具：{', '.join(props)}")

                elif format_type == "split":
                    # 中等格式：带颜色和描述
                    props = []
                    for prop in relevant_props:
                        color_info = f"（{prop.color}）" if prop.color else ""
                        props.append(f"  - {prop.name}{color_info}：{prop.description}")
                    section_title = "【本场景相关道具】" if scene_id else "【关键道具】"
                    sections.append(f"{section_title}\n" + "\n".join(props))

                else:  # shot
                    # 详细格式：包含重要性
                    props = []
                    for prop in relevant_props:
                        color_info = f"（{prop.color}）" if prop.color else ""
                        importance = "⭐" if prop.importance == "high" else "📌"
                        props.append(
                            f"  {importance} {prop.name}{color_info}：{prop.description}"
                        )
                    sections.append("【关键道具一致性】\n" + "\n".join(props))

        # === 3. 关键地点 ===
        if global_metadata.key_locations:
            if format_type == "prompt":
                # 简洁格式：只列名称
                locs = [loc.name for loc in global_metadata.key_locations[:10]]
                sections.append(f"主要场景：{', '.join(locs)}")

            elif format_type == "split":
                # 中等格式
                locs = []
                for loc in global_metadata.key_locations:
                    cues = "，" + "、".join(loc.visual_cues) if loc.visual_cues else ""
                    locs.append(f"  - {loc.name}：{loc.description}{cues}")
                sections.append("【主要场景】\n" + "\n".join(locs))

            else:  # shot
                # 详细格式
                locs = []
                for loc in global_metadata.key_locations:
                    appears = (
                        f"[出现在: {', '.join(loc.appears_in)}]"
                        if loc.appears_in
                        else ""
                    )
                    cues = (
                        "，视觉特征：" + "、".join(loc.visual_cues)
                        if loc.visual_cues
                        else ""
                    )
                    locs.append(f"  - {loc.name}{appears}：{loc.description}{cues}")
                sections.append("【主要场景】\n" + "\n".join(locs))

        # === 4. 连续性要点 ===
        if global_metadata.continuity_notes:
            if format_type == "prompt":
                # 简洁格式：只取前50字
                notes = (
                    global_metadata.continuity_notes[:100] + "..."
                    if len(global_metadata.continuity_notes) > 50
                    else global_metadata.continuity_notes
                )
                sections.append(f"注意：{notes}")

            elif format_type == "split":
                sections.append(f"【特别注意】\n{global_metadata.continuity_notes}")

            else:  # shot
                sections.append(f"【连续性要点】\n{global_metadata.continuity_notes}")

        # 根据format_type返回不同分隔符
        if format_type == "prompt":
            return " | ".join(sections)  # 单行，用分隔符
        else:
            return "\n\n".join(sections)  # 多行，用空行分隔
