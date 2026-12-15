"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: test_language_context.py
@Description: 语言上下文与按语言配置工厂的可移植性契约测试
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/12/14
"""

from __future__ import annotations

from penshot.agents.common.prompts.prompt_load_manager import get_prompt_manager
from penshot.config.agents.keyword_config import get_keyword_config
from penshot.config.agents.script_parser_config import get_script_parser_config
from penshot.config.agents.temporal_planner_config import get_planner_config
from penshot.core.domain.shot_language import (
    ShotLanguage,
    get_language,
    reset_language,
    set_language,
    use_language,
)


def test_use_language_scopes_without_leaking():
    """上下文语言退出后必须恢复，不污染后续请求"""
    baseline = get_language()

    with use_language(ShotLanguage.EN):
        assert get_language() == ShotLanguage.EN

    assert get_language() == baseline


def test_set_language_does_not_change_process_default():
    """set_language 只写当前上下文，不改写进程默认语言"""
    baseline = get_language()
    set_language(ShotLanguage.EN)
    try:
        assert get_language() == ShotLanguage.EN
        reset_language()
        assert get_language() == baseline
    finally:
        set_language(baseline)


def test_language_specific_configs_are_isolated():
    """不同语言必须各自持有配置实例，互不覆盖"""
    with use_language(ShotLanguage.ZH):
        zh_config = get_keyword_config()
        zh_parser = get_script_parser_config()
        zh_planner = get_planner_config()

    with use_language(ShotLanguage.EN):
        en_config = get_keyword_config()
        en_parser = get_script_parser_config()
        en_planner = get_planner_config()

    assert zh_config is not en_config
    assert zh_parser is not en_parser
    assert zh_planner is not en_planner

    # 同一语言重复获取必须复用缓存实例
    with use_language(ShotLanguage.EN):
        assert get_keyword_config() is en_config
        assert get_script_parser_config() is en_parser
        assert get_planner_config() is en_planner


def test_prompt_manager_is_per_language():
    """提示词模板管理器按语言缓存，不再导入期快照语言"""
    with use_language(ShotLanguage.ZH):
        zh_manager = get_prompt_manager()

    with use_language(ShotLanguage.EN):
        en_manager = get_prompt_manager()

    assert zh_manager is not en_manager
    assert zh_manager.prompt_dir.name == ShotLanguage.ZH.value
    assert en_manager.prompt_dir.name == ShotLanguage.EN.value
