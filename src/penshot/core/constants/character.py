"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: character.py
@Description: 角色领域常量：各语言中表示“无角色/非角色”的占位词
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/10
"""

# 词表按语言分组维护：新增语言时只追加对应集合，
# 归一化逻辑（character_names.normalize_character_name）无需改动。
NON_CHARACTER_NAMES_ZH = frozenset(
    {
        "",
        "无",
        "无角色",
        "无人",
        "场景",
        "环境",
        "背景",
        "空镜",
        "空镜头",
        "画面",
        "镜头",
        "视角",
        "主观镜头",
        "旁白",
        "声音",
        "音效",
        "字幕",
        "道具",
        "物品",
        "人群",
    }
)

NON_CHARACTER_NAMES_EN = frozenset(
    {
        "none",
        "null",
        "n/a",
        "n.a.",
        "na",
        "unknown",
        "nobody",
        "no one",
        "noone",
        "not applicable",
        "-",
        "—",
        "–",
        "scene",
        "the scene",
        "empty scene",
        "empty shot",
        "establishing shot",
        "background",
        "environment",
        "narration",
        "voiceover",
        "voice-over",
        "v.o.",
        "off-screen",
        "sound",
        "sfx",
        "subtitle",
        "prop",
        "item",
        "crowd",
        "extras",
    }
)

NON_CHARACTER_NAMES = NON_CHARACTER_NAMES_ZH | NON_CHARACTER_NAMES_EN

# 纯声音角色：只以电话/画外音/旁白形式出现，没有可见画面。
# 这类角色不生成人物三视图等视觉资产，但保留对白与音色信息。
VOICE_ONLY_CHARACTER_KEYWORDS_ZH = frozenset(
    {
        "声音角色",
        "仅以电话",
        "仅以声音",
        "只有声音",
        "仅有声音",
        "只闻其声",
        "未露面",
        "不露面",
        "从未露面",
        "未出镜",
        "画外音角色",
        "电话中的声音",
        "听筒中的声音",
        "电话里的声音",
        "电话那头的声音",
    }
)

VOICE_ONLY_CHARACTER_KEYWORDS_EN = frozenset(
    {
        "voice only",
        "voice-only",
        "voice role",
        "only a voice",
        "only heard",
        "never seen",
        "off-screen",
        "off screen",
        "off-camera",
        "off camera",
        "unseen",
    }
)

VOICE_ONLY_CHARACTER_KEYWORDS = (
    VOICE_ONLY_CHARACTER_KEYWORDS_ZH | VOICE_ONLY_CHARACTER_KEYWORDS_EN
)

# 非实体角色描述：剧本里「沙发上的人影」「画外音」「人群」这类写法会被解析器
# 当成角色名。它们没有实体外观，不应要求镜头覆盖，也不应生成外观锚点。
# 采用子串匹配（人名通常不会包含这些词），用于 `is_non_entity_character`。
NON_ENTITY_CHARACTER_KEYWORDS_ZH = frozenset(
    {
        "人影",
        "身影",
        "背影",
        "剪影",
        "轮廓",
        "声音",
        "画外音",
        "旁白",
        "画外",
        "某人",
        "众人",
        "人群",
        "路人",
        "围观",
        "群众",
        "脚步声",
        "敲门声",
        "电话铃声",
        "一只手",
        "一双手",
    }
)

NON_ENTITY_CHARACTER_KEYWORDS_EN = frozenset(
    {
        "shadow",
        "silhouette",
        "figure in",
        "voice",
        "voiceover",
        "narration",
        "off-screen",
        "someone",
        "crowd",
        "passerby",
        "footsteps",
        "knock",
    }
)

NON_ENTITY_CHARACTER_KEYWORDS = (
    NON_ENTITY_CHARACTER_KEYWORDS_ZH | NON_ENTITY_CHARACTER_KEYWORDS_EN
)
