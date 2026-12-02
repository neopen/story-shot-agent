"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: shot_splitter_factory.py
@Description: 
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/26 22:14
"""
from typing import Optional

from penshot.neopen.agent.base_models import AgentMode
from penshot.neopen.agent.prompt_converter.base_prompt_converter import BasePromptConverter
from penshot.neopen.agent.prompt_converter.llm_prompt_converter import LLMPromptConverter
from penshot.neopen.agent.prompt_converter.template_prompt_converter import TemplatePromptConverter
from penshot.neopen.shot_config import ShotConfig


class PromptConverterFactory:
    """分镜拆分器工厂"""

    @staticmethod
    def create_converter(mode_type: AgentMode, config: Optional[ShotConfig], llm_client = None) -> BasePromptConverter:
        """创建分镜拆分器"""
        if mode_type == AgentMode.RULE:
            return TemplatePromptConverter(config)
        elif mode_type == AgentMode.LLM:
            if not llm_client:
                raise ValueError("LLM拆分器需要llm_client参数")
            return LLMPromptConverter(llm_client, config)
        else:
            raise ValueError(f"未知的拆分器类型: {mode_type}")

# 使用工厂
# converter = PromptConverterFactory.create_converter(AgentMode.RULE)
# converter = PromptConverterFactory.create_converter(AgentMode.LLM, llm_client=llm)
