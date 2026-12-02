"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: __init__.py
@Description: 规则剧本解析器 - 按规则类型拆分的可扩展解析实现
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/9/17
"""

from penshot.neopen.agent.script_parser.rule_parser.config_vocabulary import (
    RuleVocabulary,
    ensure_rule_config_loaded,
)
from penshot.neopen.agent.script_parser.rule_parser.rule_contracts import (
    EntityRule,
    LineClassifier,
    RuleRegistry,
    SceneAttributeRule,
)
from penshot.neopen.agent.script_parser.rule_parser.rule_parser_engine import (
    RuleParserEngine,
    default_engine,
    parse_with_rules,
)

__all__ = [
    "EntityRule",
    "LineClassifier",
    "RuleParserEngine",
    "RuleRegistry",
    "RuleVocabulary",
    "SceneAttributeRule",
    "default_engine",
    "ensure_rule_config_loaded",
    "parse_with_rules",
]
