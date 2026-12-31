"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: quality_enums.py
@Description: 质量审查枚举
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/6/11 10:40
"""

from dataclasses import dataclass
from enum import Enum, unique
from typing import Optional


@unique
class SeverityLevel(str, Enum):
    """违规严重程度"""

    INFO = "info"  # 信息级别，不影响执行
    WARNING = "warning"  # 警告级别，建议修复
    MODERATE = "moderate"  # 中度问题，需要调整
    MAJOR = "major"  # 主要问题，需要重新处理
    CRITICAL = "critical"  # 严重问题，需要人工干预
    ERROR = "error"  # 错误级别，无法继续


@unique
class AuditStatus(str, Enum):
    """质量审查状态枚举"""

    PASSED = "passed"  # 完全通过
    MINOR_ISSUES = "minor_issues"  # 轻微问题（警告级别）
    MODERATE_ISSUES = "moderate_issues"  # 中度问题（需要调整）
    MAJOR_ISSUES = "major_issues"  # 主要问题（需要重新处理）
    CRITICAL_ISSUES = "critical_issues"  # 严重问题（需要人工干预）
    FAILED = "failed"  # 完全失败
    NEEDS_HUMAN = "needs_human"  # 需要人工决策

    NEEDS_REVIEW = "needs_review"  # 需要审查
    WARNING = "warning"  # 有警告


class IssueType(str, Enum):
    """问题类型枚举"""

    SCENE = "scene"  # 场景问题
    CHARACTER = "character"  # 角色问题
    WEATHER = "weather"  # 气候问题
    DIALOGUE = "dialogue"  # 对话问题
    ACTION = "action"  # 动作问题
    DURATION = "duration"  # 时长问题
    PROMPT = "prompt"  # 提示词问题
    AUDIO = "audio"  # 音频问题
    STYLE = "style"  # 风格问题
    MODEL = "model"  # 模型问题
    FRAGMENT = "fragment"  # 片段问题
    SHOT = "shot"  # 镜头问题
    CONTINUITY = "continuity"  # 连续性问题
    TRUNCATION = "truncation"  # 截断问题
    FORMAT = "format"  # 格式问题
    COMPLETENESS = "completeness"  # 完整性问题
    OTHER = "other"  # 其他问题


class IssueCode(str, Enum):
    """统一的问题编码枚举"""

    # ==================== SCENE 场景问题 ====================
    SCENE_MISSING = "SCENE_MISSING"  # 场景缺失
    SCENE_INSUFFICIENT = "SCENE_INSUFFICIENT"  # 场景数量不足
    SCENE_DESC_MISSING = "SCENE_DESC_MISSING"  # 场景描述缺失
    SCENE_LOCATION_INVALID = "SCENE_LOCATION_INVALID"  # 场景位置无效

    # ==================== CHARACTER 角色问题 ====================
    CHARACTER_MISSING = "CHARACTER_MISSING"  # 角色缺失
    CHARACTER_DESC_MISSING = "CHARACTER_DESC_MISSING"  # 角色描述缺失
    CHARACTER_INCONSISTENT = "CHARACTER_INCONSISTENT"  # 角色不一致
    CHARACTER_DUPLICATE = "CHARACTER_DUPLICATE"  # 角色重复
    CHARACTER_NOT_IN_SHOTS = "CHARACTER_NOT_IN_SHOTS"  # 角色未在镜头中出现

    # ==================== DIALOGUE 对话问题 ====================
    DIALOGUE_MISSING = "DIALOGUE_MISSING"  # 对话缺失
    DIALOGUE_CHARACTER_MISSING = "DIALOGUE_CHARACTER_MISSING"  # 对话缺少角色
    DIALOGUE_EMOTION_MISSING = "DIALOGUE_EMOTION_MISSING"  # 对话情感标注缺失

    # ==================== ACTION 动作问题 ====================
    ACTION_INSUFFICIENT = "ACTION_INSUFFICIENT"  # 动作提取不足
    ACTION_DESC_MISSING = "ACTION_DESC_MISSING"  # 动作描述缺失
    ACTION_BREAK = "ACTION_BREAK"  # 动作连续性中断

    # ==================== DURATION 时长问题 ====================
    DURATION_TOO_SHORT = "DURATION_TOO_SHORT"  # 时长过短
    DURATION_TOO_LONG = "DURATION_TOO_LONG"  # 时长过长
    DURATION_UNBALANCED = "DURATION_UNBALANCED"  # 时长分布不均
    DURATION_MISMATCH = "DURATION_MISMATCH"  # 时长不匹配

    # ==================== PROMPT 提示词问题 ====================
    PROMPT_MISSING = "PROMPT_MISSING"  # 提示词缺失
    PROMPT_EMPTY = "PROMPT_EMPTY"  # 提示词为空
    PROMPT_TOO_LONG = "PROMPT_TOO_LONG"  # 提示词过长
    PROMPT_TOO_SHORT = "PROMPT_TOO_SHORT"  # 提示词过短
    PROMPT_TRUNCATED = "PROMPT_TRUNCATED"  # 提示词被截断
    PROMPT_LOW_QUALITY = "PROMPT_LOW_QUALITY"  # 提示词质量较低
    PROMPT_NO_VISUAL = "PROMPT_NO_VISUAL"  # 缺少视觉描述
    PROMPT_NO_ACTION = "PROMPT_NO_ACTION"  # 缺少动作描述
    PROMPT_NO_EMOTION = "PROMPT_NO_EMOTION"  # 缺少情感描述

    # ==================== NEGATIVE_PROMPT 负面提示词问题 ====================
    NEGATIVE_PROMPT_MISSING = "NEGATIVE_PROMPT_MISSING"  # 缺少负面提示词
    NEGATIVE_PROMPT_INSUFFICIENT = "NEGATIVE_PROMPT_INSUFFICIENT"  # 负面提示词不足

    # ==================== AUDIO 音频问题 ====================
    AUDIO_MISSING = "AUDIO_MISSING"  # 音频提示词缺失
    AUDIO_TOO_SHORT = "AUDIO_TOO_SHORT"  # 音频提示词过短
    AUDIO_DURATION_MISMATCH = "AUDIO_DURATION_MISMATCH"  # 音频时长不匹配
    AUDIO_VOICE_INVALID = "AUDIO_VOICE_INVALID"  # 人声类型无效

    # ==================== STYLE 风格问题 ====================
    STYLE_INCONSISTENT = "STYLE_INCONSISTENT"  # 风格不一致
    STYLE_INVALID = "STYLE_INVALID"  # 无效风格

    # ==================== SHOT 镜头问题 ====================
    SHOT_MISSING = "SHOT_MISSING"  # 镜头缺失
    SHOT_INSUFFICIENT = "SHOT_INSUFFICIENT"  # 镜头数量不足
    SHOT_EXCESSIVE = "SHOT_EXCESSIVE"  # 镜头数量过多
    SHOT_DESC_MISSING = "SHOT_DESC_MISSING"  # 镜头描述缺失
    SHOT_DESC_TOO_SHORT = "SHOT_DESC_TOO_SHORT"  # 镜头描述过短
    SHOT_TYPE_UNIFORM = "SHOT_TYPE_UNIFORM"  # 镜头类型单一
    SHOT_TYPE_INVALID = "SHOT_TYPE_INVALID"  # 镜头类型无效
    SHOT_TYPE_MISMATCH = "SHOT_TYPE_MISMATCH"  # 镜头类型与内容不匹配
    SHOT_REPETITIVE = "SHOT_REPETITIVE"  # 镜头类型重复连续
    SHOT_TRANSITION_ABRUPT = "SHOT_TRANSITION_ABRUPT"  # 镜头切换突兀
    SHOT_MISSING_CHARACTER = "SHOT_MISSING_CHARACTER"  # 缺少主要角色标识

    # ==================== FRAGMENT 片段问题 ====================
    FRAGMENT_MISSING = "FRAGMENT_MISSING"  # 片段缺失
    FRAGMENT_INSUFFICIENT = "FRAGMENT_INSUFFICIENT"  # 片段数量不足
    FRAGMENT_EXCESSIVE = "FRAGMENT_EXCESSIVE"  # 片段数量过多
    FRAGMENT_DESC_MISSING = "FRAGMENT_DESC_MISSING"  # 片段描述缺失
    FRAGMENT_DESC_TOO_SHORT = "FRAGMENT_DESC_TOO_SHORT"  # 片段描述过短
    FRAGMENT_OVERLAP = "FRAGMENT_OVERLAP"  # 片段时间重叠
    FRAGMENT_GAP = "FRAGMENT_GAP"  # 片段时间间隔
    FRAGMENT_NO_ELEMENTS = "FRAGMENT_NO_ELEMENTS"  # 未关联剧本元素
    FRAGMENT_ELEMENT_MISMATCH = "FRAGMENT_ELEMENT_MISMATCH"  # 元素关联错误
    FRAGMENT_NO_CONTINUITY = "FRAGMENT_NO_CONTINUITY"  # 缺少连续性注释

    # ==================== CONTINUITY 连续性问题 ====================
    CONTINUITY_BROKEN = "CONTINUITY_BROKEN"  # 连续性被破坏
    TIME_GAP = "TIME_GAP"  # 时间间隔
    TIME_OVERLAP = "TIME_OVERLAP"  # 时间重叠
    EMOTION_INCONSISTENT = "EMOTION_INCONSISTENT"  # 情感不一致
    COLOR_INCONSISTENT = "COLOR_INCONSISTENT"  # 色彩不一致
    LIGHTING_INCONSISTENT = "LIGHTING_INCONSISTENT"  # 光照不一致

    # ==================== TRUNCATION 截断问题 ====================
    TEXT_TRUNCATED = "TEXT_TRUNCATED"  # 文本被截断
    PROMPT_INCOMPLETE = "PROMPT_INCOMPLETE"  # 提示词不完整

    # ==================== FORMAT 格式问题 ====================
    ID_FORMAT_INVALID = "ID_FORMAT_INVALID"  # ID格式无效
    TIMESTAMP_INVALID = "TIMESTAMP_INVALID"  # 时间戳无效
    DATA_TYPE_ERROR = "DATA_TYPE_ERROR"  # 数据类型错误

    # ==================== COMPLETENESS 完整性问题 ====================
    CONTENT_INCOMPLETE = "CONTENT_INCOMPLETE"  # 内容不完整
    METADATA_MISSING = "METADATA_MISSING"  # 元数据缺失

    # ==================== MODEL 模型问题 ====================
    MODEL_UNSUPPORTED = "MODEL_UNSUPPORTED"  # 不支持的模型
    MODEL_DEPRECATED = "MODEL_DEPRECATED"  # 模型已弃用

    # ==================== WEATHER 气象问题 ====================
    WEATHER_MISSING = "WEATHER_MISSING"  # 气象信息缺失
    WEATHER_INCONSISTENT = "WEATHER_INCONSISTENT"  # 气象不一致

    # ==================== OTHER 其他问题 ====================
    OTHER = "OTHER"  # 其他问题

    @property
    def category(self) -> str:
        """获取问题类别（issue_type 对应的字符串）"""
        return self.value.split("_")[0] if "_" in self.value else self.value

    @property
    def action(self) -> str:
        """获取修复动作"""
        parts = self.value.split("_")
        return parts[-1] if len(parts) > 1 else "unknown"

    @classmethod
    def from_rule_type(cls, rule: "RuleType") -> "IssueCode":
        """从 RuleType 映射到 IssueCode"""
        mapping = {
            # 场景相关
            RuleType.SCENE_MISSING: cls.SCENE_MISSING,
            RuleType.SCENE_INSUFFICIENT: cls.SCENE_INSUFFICIENT,
            RuleType.SCENE_DESC_MISSING: cls.SCENE_DESC_MISSING,
            # 角色相关
            RuleType.CHARACTER_MISSING: cls.CHARACTER_MISSING,
            RuleType.CHARACTER_INCONSISTENT: cls.CHARACTER_INCONSISTENT,
            RuleType.CHARACTER_DESC_MISSING: cls.CHARACTER_DESC_MISSING,
            RuleType.CHARACTER_DUPLICATE: cls.CHARACTER_DUPLICATE,
            # 对话相关
            RuleType.DIALOGUE_MISSING: cls.DIALOGUE_MISSING,
            # 动作相关
            RuleType.ACTION_INSUFFICIENT: cls.ACTION_INSUFFICIENT,
            RuleType.ACTION_DESC_MISSING: cls.ACTION_DESC_MISSING,
            # 时长相关
            RuleType.SHOT_DURATION_TOO_SHORT: cls.DURATION_TOO_SHORT,
            RuleType.SHOT_DURATION_TOO_LONG: cls.DURATION_TOO_LONG,
            RuleType.FRAGMENT_DURATION_TOO_SHORT: cls.DURATION_TOO_SHORT,
            RuleType.FRAGMENT_DURATION_TOO_LONG: cls.DURATION_TOO_LONG,
            RuleType.AUDIO_DURATION_MISMATCH: cls.DURATION_MISMATCH,
            # 提示词相关
            RuleType.PROMPT_MISSING: cls.PROMPT_MISSING,
            RuleType.PROMPT_EMPTY: cls.PROMPT_EMPTY,
            RuleType.PROMPT_TOO_LONG: cls.PROMPT_TOO_LONG,
            RuleType.PROMPT_TOO_SHORT: cls.PROMPT_TOO_SHORT,
            RuleType.PROMPT_TRUNCATED: cls.PROMPT_TRUNCATED,
            RuleType.PROMPT_LOW_QUALITY: cls.PROMPT_LOW_QUALITY,
            # 风格相关
            RuleType.STYLE_INCONSISTENT: cls.STYLE_INCONSISTENT,
            # 音频相关
            RuleType.AUDIO_PROMPT_MISSING: cls.AUDIO_MISSING,
            # 连续性相关
            RuleType.FRAGMENT_TIME_GAP: cls.TIME_GAP,
            RuleType.FRAGMENT_OVERLAP: cls.TIME_OVERLAP,
            RuleType.SHOT_TRANSITION_ABRUPT: cls.SHOT_TRANSITION_ABRUPT,
            RuleType.SHOT_ACTION_BREAK: cls.ACTION_BREAK,
            # 镜头相关
            RuleType.SHOT_MISSING: cls.SHOT_MISSING,
            RuleType.SHOT_INSUFFICIENT: cls.SHOT_INSUFFICIENT,
            RuleType.SHOT_DESCRIPTION_MISSING: cls.SHOT_DESC_MISSING,
            RuleType.SHOT_TYPE_UNIFORM: cls.SHOT_TYPE_UNIFORM,
            RuleType.SHOT_REPETITIVE: cls.SHOT_REPETITIVE,
            # 片段相关
            RuleType.FRAGMENT_MISSING: cls.FRAGMENT_MISSING,
            RuleType.FRAGMENT_INSUFFICIENT: cls.FRAGMENT_INSUFFICIENT,
            RuleType.FRAGMENT_DESCRIPTION_MISSING: cls.FRAGMENT_DESC_MISSING,
            RuleType.FRAGMENT_NO_ELEMENTS: cls.FRAGMENT_NO_ELEMENTS,
            # 格式相关
            RuleType.ID_FORMAT_INVALID: cls.ID_FORMAT_INVALID,
            # 完整性相关
            RuleType.COMPLETENESS_GENERAL: cls.CONTENT_INCOMPLETE,
        }
        return mapping.get(rule, cls.OTHER)


@dataclass
class Rule:
    """规则定义"""

    code: str
    description: str
    issue_type: "IssueType"


class RuleType(str, Enum):
    """规则类型枚举 - 统一管理所有审查规则"""

    # ==================== 剧本解析规则 (Parse Agent) ====================
    # 场景相关
    SCENE_MISSING = Rule("SCENE_MISSING", "场景缺失", IssueType.SCENE)
    SCENE_INSUFFICIENT = Rule("SCENE_INSUFFICIENT", "场景数量不足", IssueType.SCENE)
    SCENE_DESC_MISSING = Rule("SCENE_DESC_MISSING", "场景描述缺失", IssueType.SCENE)
    SCENE_LOCATION_INVALID = Rule(
        "SCENE_LOCATION_INVALID", "场景位置无效", IssueType.SCENE
    )
    SCENE_TRANSITION_ABRUPT = Rule(
        "SCENE_TRANSITION_ABRUPT", "场景转换突兀", IssueType.SCENE
    )

    # 角色相关
    CHARACTER_MISSING = Rule("CHARACTER_MISSING", "角色缺失", IssueType.CHARACTER)
    CHARACTER_INCONSISTENT = Rule(
        "CHARACTER_INCONSISTENT", "角色不一致", IssueType.CHARACTER
    )
    CHARACTER_DESC_MISSING = Rule(
        "CHARACTER_DESC_MISSING", "角色描述缺失", IssueType.CHARACTER
    )
    CHARACTER_DUPLICATE = Rule("CHARACTER_DUPLICATE", "角色重复", IssueType.CHARACTER)
    CHARACTER_NOT_IN_SHOTS = Rule(
        "CHARACTER_NOT_IN_SHOTS", "角色未在镜头中出现", IssueType.CHARACTER
    )
    CHARACTER_CLOTHING_INCONSISTENT = Rule(
        "CHARACTER_CLOTHING_INCONSISTENT", "角色服装不一致", IssueType.CHARACTER
    )
    CHARACTER_APPEARANCE_ERROR = Rule(
        "CHARACTER_APPEARANCE_ERROR", "角色外观错误分配", IssueType.CHARACTER
    )
    APPEARANCE_ANCHOR_POLLUTED = Rule(
        "APPEARANCE_ANCHOR_POLLUTED", "外观锚点字段污染", IssueType.CHARACTER
    )

    # 对话相关
    DIALOGUE_MISSING = Rule("DIALOGUE_MISSING", "对话缺失", IssueType.DIALOGUE)
    DIALOGUE_INSUFFICIENT = Rule(
        "DIALOGUE_INSUFFICIENT", "对话提取不足", IssueType.DIALOGUE
    )
    DIALOGUE_CHARACTER_MISSING = Rule(
        "DIALOGUE_CHARACTER_MISSING", "对话缺少角色", IssueType.DIALOGUE
    )
    DIALOGUE_EMOTION_MISSING = Rule(
        "DIALOGUE_EMOTION_MISSING", "对话情感标注缺失", IssueType.DIALOGUE
    )
    DIALOGUE_INCOMPLETE = Rule(
        "DIALOGUE_INCOMPLETE", "对话不完整被省略", IssueType.DIALOGUE
    )

    # 动作相关
    ACTION_INSUFFICIENT = Rule("ACTION_INSUFFICIENT", "动作提取不足", IssueType.ACTION)
    ACTION_DESC_MISSING = Rule("ACTION_DESC_MISSING", "动作描述缺失", IssueType.ACTION)
    ACTION_INTENSITY_DEFAULT = Rule(
        "ACTION_INTENSITY_DEFAULT", "动作强度使用默认值", IssueType.ACTION
    )
    ACTION_BREAK = Rule("ACTION_BREAK", "动作连续性中断", IssueType.CONTINUITY)
    ACTION_JUMP = Rule("ACTION_JUMP", "动作跳跃不连贯", IssueType.CONTINUITY)

    # 元素相关
    ELEMENT_DURATION_TOO_SHORT = Rule(
        "ELEMENT_DURATION_TOO_SHORT", "元素时长过短", IssueType.DURATION
    )
    ELEMENT_DURATION_TOO_LONG = Rule(
        "ELEMENT_DURATION_TOO_LONG", "元素时长过长", IssueType.DURATION
    )
    ELEMENT_SEQUENCE_WRONG = Rule(
        "ELEMENT_SEQUENCE_WRONG", "元素顺序错误", IssueType.SCENE
    )
    ELEMENT_ID_FORMAT = Rule("ELEMENT_ID_FORMAT", "元素ID格式不规范", IssueType.FORMAT)
    ELEMENT_PROP_INCONSISTENT = Rule(
        "ELEMENT_PROP_INCONSISTENT", "道具不一致", IssueType.CONTINUITY
    )

    # 情感相关
    EMOTION_MISMATCH = Rule("EMOTION_MISMATCH", "情感标注不匹配", IssueType.CHARACTER)
    EMOTION_INCONSISTENT = Rule(
        "EMOTION_INCONSISTENT", "情感前后不一致", IssueType.CONTINUITY
    )

    # 气象相关
    WEATHER_MISSING = Rule("WEATHER_MISSING", "气象信息缺失", IssueType.WEATHER)
    WEATHER_INCONSISTENT = Rule("WEATHER_INCONSISTENT", "气象不一致", IssueType.WEATHER)
    WEATHER_LOGIC_ERROR = Rule("WEATHER_LOGIC_ERROR", "气象逻辑错误", IssueType.WEATHER)

    # ==================== 分镜生成规则 (Shot Segmenter) ====================
    # 镜头基本规则
    SHOT_MISSING = Rule("SHOT_MISSING", "未能生成任何镜头", IssueType.FRAGMENT)
    SHOT_INSUFFICIENT = Rule("SHOT_INSUFFICIENT", "镜头数量不足", IssueType.FRAGMENT)
    SHOT_EXCESSIVE = Rule("SHOT_EXCESSIVE", "镜头数量过多", IssueType.FRAGMENT)

    # 镜头时长
    SHOT_DURATION_TOO_SHORT = Rule(
        "SHOT_DURATION_TOO_SHORT", "镜头时长过短", IssueType.DURATION
    )
    SHOT_DURATION_TOO_LONG = Rule(
        "SHOT_DURATION_TOO_LONG", "镜头时长过长", IssueType.DURATION
    )
    SHOT_DURATION_UNBALANCED = Rule(
        "SHOT_DURATION_UNBALANCED", "镜头时长分布不均", IssueType.DURATION
    )

    # 镜头描述
    SHOT_DESCRIPTION_MISSING = Rule(
        "SHOT_DESCRIPTION_MISSING", "镜头描述缺失", IssueType.PROMPT
    )
    SHOT_DESCRIPTION_TOO_SHORT = Rule(
        "SHOT_DESCRIPTION_TOO_SHORT", "镜头描述过短", IssueType.PROMPT
    )
    SHOT_DESCRIPTION_VAGUE = Rule(
        "SHOT_DESCRIPTION_VAGUE", "镜头描述模糊", IssueType.PROMPT
    )

    # 镜头类型
    SHOT_TYPE_UNIFORM = Rule("SHOT_TYPE_UNIFORM", "镜头类型单一", IssueType.STYLE)
    SHOT_TYPE_INVALID = Rule("SHOT_TYPE_INVALID", "无效的镜头类型", IssueType.STYLE)
    SHOT_REPETITIVE = Rule("SHOT_REPETITIVE", "镜头类型重复连续", IssueType.CONTINUITY)
    SHOT_TYPE_MISMATCH = Rule(
        "SHOT_TYPE_MISMATCH", "镜头类型与内容不匹配", IssueType.STYLE
    )
    SHOT_TYPE_PROMPT_MISMATCH = Rule(
        "SHOT_TYPE_PROMPT_MISMATCH", "景别与提示词表述不一致", IssueType.STYLE
    )
    PROMPT_SHOT_PHRASE_CONFLICT = Rule(
        "PROMPT_SHOT_PHRASE_CONFLICT", "提示词混用冲突景别短语", IssueType.PROMPT
    )
    CAMERA_MOTION_PROMPT_MISMATCH = Rule(
        "CAMERA_MOTION_PROMPT_MISMATCH", "运镜与提示词表述不一致", IssueType.STYLE
    )

    # 角色相关
    SHOT_MAIN_CHARACTER_MISSING = Rule(
        "SHOT_MAIN_CHARACTER_MISSING", "镜头缺少主要角色标识", IssueType.CHARACTER
    )

    # 镜头连续性
    SHOT_TRANSITION_ABRUPT = Rule(
        "SHOT_TRANSITION_ABRUPT", "镜头切换过于突兀", IssueType.CONTINUITY
    )
    SHOT_ACTION_BREAK = Rule(
        "SHOT_ACTION_BREAK", "动作连续性中断", IssueType.CONTINUITY
    )

    # ==================== 视频分割规则 (Video Splitter) ====================
    # 片段基本规则
    FRAGMENT_MISSING = Rule("FRAGMENT_MISSING", "未生成视频片段", IssueType.FRAGMENT)
    FRAGMENT_INSUFFICIENT = Rule(
        "FRAGMENT_INSUFFICIENT", "片段数量不足", IssueType.FRAGMENT
    )
    FRAGMENT_EXCESSIVE = Rule("FRAGMENT_EXCESSIVE", "片段数量过多", IssueType.FRAGMENT)

    # 片段时长
    FRAGMENT_DURATION_TOO_SHORT = Rule(
        "FRAGMENT_DURATION_TOO_SHORT", "片段时长过短", IssueType.DURATION
    )
    FRAGMENT_DURATION_TOO_LONG = Rule(
        "FRAGMENT_DURATION_TOO_LONG", "片段时长过长", IssueType.DURATION
    )
    FRAGMENT_DURATION_LIMIT = Rule(
        "FRAGMENT_DURATION_LIMIT", "片段时长超出限制", IssueType.DURATION
    )
    FRAGMENT_DURATION_UNBALANCED = Rule(
        "FRAGMENT_DURATION_UNBALANCED", "片段时长分布不均", IssueType.DURATION
    )

    # 片段描述
    FRAGMENT_DESCRIPTION_MISSING = Rule(
        "FRAGMENT_DESCRIPTION_MISSING", "片段描述缺失", IssueType.PROMPT
    )
    FRAGMENT_DESCRIPTION_TOO_SHORT = Rule(
        "FRAGMENT_DESCRIPTION_TOO_SHORT", "片段描述过短", IssueType.PROMPT
    )
    FRAGMENT_DESCRIPTION_VAGUE = Rule(
        "FRAGMENT_DESCRIPTION_VAGUE", "片段描述模糊", IssueType.PROMPT
    )

    # 片段连续性
    FRAGMENT_TIME_GAP = Rule(
        "FRAGMENT_TIME_GAP", "片段间存在时间间隔", IssueType.CONTINUITY
    )
    FRAGMENT_OVERLAP = Rule(
        "FRAGMENT_OVERLAP", "片段间存在时间重叠", IssueType.CONTINUITY
    )
    FRAGMENT_NO_CONTINUITY = Rule(
        "FRAGMENT_NO_CONTINUITY", "片段缺少连续性注释", IssueType.CONTINUITY
    )
    FRAGMENT_CONTINUITY_BROKEN = Rule(
        "FRAGMENT_CONTINUITY_BROKEN", "片段连续性被破坏", IssueType.CONTINUITY
    )

    # 元素关联
    FRAGMENT_NO_ELEMENTS = Rule(
        "FRAGMENT_NO_ELEMENTS", "片段未关联剧本元素", IssueType.FRAGMENT
    )
    FRAGMENT_ELEMENT_MISMATCH = Rule(
        "FRAGMENT_ELEMENT_MISMATCH", "片段元素关联错误", IssueType.FRAGMENT
    )

    # ==================== 提示词转换规则 (Prompt Converter) ====================
    # 提示词基本规则
    PROMPT_MISSING = Rule("PROMPT_MISSING", "未生成任何提示词", IssueType.PROMPT)
    PROMPT_EMPTY = Rule("PROMPT_EMPTY", "提示词为空", IssueType.PROMPT)
    PROMPT_TOO_LONG = Rule("PROMPT_TOO_LONG", "提示词过长", IssueType.PROMPT)
    PROMPT_TOO_SHORT = Rule("PROMPT_TOO_SHORT", "提示词过短", IssueType.PROMPT)
    PROMPT_TRUNCATED = Rule("PROMPT_TRUNCATED", "提示词被截断", IssueType.TRUNCATION)
    PROMPT_INCOMPLETE = Rule("PROMPT_INCOMPLETE", "提示词不完整", IssueType.TRUNCATION)

    # 提示词内容
    PROMPT_LOW_QUALITY = Rule("PROMPT_LOW_QUALITY", "提示词质量较低", IssueType.PROMPT)
    PROMPT_NO_VISUAL = Rule("PROMPT_NO_VISUAL", "提示词缺少视觉描述", IssueType.PROMPT)
    PROMPT_NO_ACTION = Rule("PROMPT_NO_ACTION", "提示词缺少动作描述", IssueType.ACTION)
    PROMPT_NO_EMOTION = Rule(
        "PROMPT_NO_EMOTION", "提示词缺少情感描述", IssueType.CHARACTER
    )
    PROMPT_NO_CAMERA = Rule("PROMPT_NO_CAMERA", "提示词缺少镜头语言", IssueType.PROMPT)
    PROMPT_NO_LIGHTING = Rule(
        "PROMPT_NO_LIGHTING", "提示词缺少光照描述", IssueType.PROMPT
    )
    PROMPT_REDUNDANT = Rule("PROMPT_REDUNDANT", "提示词冗余重复", IssueType.PROMPT)
    PROMPT_CONTRADICTORY = Rule(
        "PROMPT_CONTRADICTORY", "提示词自相矛盾", IssueType.PROMPT
    )

    # 风格相关
    STYLE_INCONSISTENT = Rule("STYLE_INCONSISTENT", "风格不一致", IssueType.STYLE)
    STYLE_INVALID = Rule("STYLE_INVALID", "无效的风格", IssueType.STYLE)
    STYLE_MISSING = Rule("STYLE_MISSING", "风格描述缺失", IssueType.STYLE)
    STYLE_LIGHTING_CONFLICT = Rule(
        "STYLE_LIGHTING_CONFLICT", "风格前缀互斥打光并存", IssueType.STYLE
    )
    NEGATIVE_PROMPT_MISSING = Rule(
        "NEGATIVE_PROMPT_MISSING", "缺少负面提示词", IssueType.PROMPT
    )
    NEGATIVE_PROMPT_INSUFFICIENT = Rule(
        "NEGATIVE_PROMPT_INSUFFICIENT", "负面提示词不足", IssueType.PROMPT
    )

    # 音频相关
    AUDIO_PROMPT_MISSING = Rule(
        "AUDIO_PROMPT_MISSING", "缺少音频提示词", IssueType.AUDIO
    )
    AUDIO_PROMPT_TOO_SHORT = Rule(
        "AUDIO_PROMPT_TOO_SHORT", "音频提示词过短", IssueType.AUDIO
    )
    AUDIO_DURATION_MISMATCH = Rule(
        "AUDIO_DURATION_MISMATCH", "音频时长与视频时长不匹配", IssueType.DURATION
    )
    AUDIO_VOICE_TYPE_INVALID = Rule(
        "AUDIO_VOICE_TYPE_INVALID", "无效的人声类型", IssueType.AUDIO
    )
    AUDIO_EMOTION_MISMATCH = Rule(
        "AUDIO_EMOTION_MISMATCH", "音频情感与画面不匹配", IssueType.AUDIO
    )
    AUDIO_BGM_MISSING = Rule("AUDIO_BGM_MISSING", "缺少背景音乐描述", IssueType.AUDIO)
    AUDIO_SFX_MISSING = Rule("AUDIO_SFX_MISSING", "缺少音效描述", IssueType.AUDIO)
    AUDIO_DIALOGUE_STRAY = Rule(
        "AUDIO_DIALOGUE_STRAY", "音频提示词含未绑定或截断对白", IssueType.AUDIO
    )
    AUDIO_DIALOGUE_CUE_MISMATCH = Rule(
        "AUDIO_DIALOGUE_CUE_MISMATCH", "对白cue与音频提示词不一致", IssueType.AUDIO
    )
    AUDIO_DIALOGUE_RATE_EXCEEDED = Rule(
        "AUDIO_DIALOGUE_RATE_EXCEEDED", "台词语速超出片段时长承载", IssueType.DURATION
    )
    PROMPT_SILHOUETTE_CONFLICT = Rule(
        "PROMPT_SILHOUETTE_CONFLICT", "剪影降级片段仍含面部或服装细节", IssueType.PROMPT
    )
    PROMPT_SCENE_ASSET_MISMATCH = Rule(
        "PROMPT_SCENE_ASSET_MISMATCH",
        "片段引用的场景资产地点或时段冲突",
        IssueType.CONTINUITY,
    )
    PROMPT_EXECUTION_READINESS_MISMATCH = Rule(
        "PROMPT_EXECUTION_READINESS_MISMATCH",
        "路由执行就绪状态与资产待生成状态不一致",
        IssueType.MODEL,
    )

    # 模型相关
    MODEL_UNSUPPORTED = Rule("MODEL_UNSUPPORTED", "不支持的模型", IssueType.MODEL)
    MODEL_DEPRECATED = Rule("MODEL_DEPRECATED", "模型已弃用", IssueType.MODEL)
    MODEL_VERSION_MISMATCH = Rule(
        "MODEL_VERSION_MISMATCH", "模型版本不匹配", IssueType.MODEL
    )

    # ==================== 通用规则 ====================
    # 格式规范
    ID_FORMAT_INVALID = Rule("ID_FORMAT_INVALID", "ID格式不规范", IssueType.FORMAT)
    TIMESTAMP_INVALID = Rule("TIMESTAMP_INVALID", "时间戳无效", IssueType.FORMAT)
    DATA_TYPE_ERROR = Rule("DATA_TYPE_ERROR", "数据类型错误", IssueType.FORMAT)
    JSON_PARSE_ERROR = Rule("JSON_PARSE_ERROR", "JSON解析错误", IssueType.FORMAT)
    FIELD_MISSING = Rule("FIELD_MISSING", "必需字段缺失", IssueType.FORMAT)

    # 一致性检查
    CONSISTENCY_GENERAL = Rule(
        "CONSISTENCY_GENERAL", "一般一致性问题", IssueType.CONTINUITY
    )
    COLOR_CONSISTENCY = Rule(
        "COLOR_CONSISTENCY", "色彩风格不一致", IssueType.CONTINUITY
    )
    LIGHTING_CONSISTENCY = Rule(
        "LIGHTING_CONSISTENCY", "光照风格不一致", IssueType.CONTINUITY
    )
    COMPOSITION_CONSISTENCY = Rule(
        "COMPOSITION_CONSISTENCY", "构图风格不一致", IssueType.CONTINUITY
    )
    PERSPECTIVE_CONSISTENCY = Rule(
        "PERSPECTIVE_CONSISTENCY", "视角不一致", IssueType.CONTINUITY
    )

    # 完整性检查
    COMPLETENESS_GENERAL = Rule(
        "COMPLETENESS_GENERAL", "内容不完整", IssueType.COMPLETENESS
    )
    METADATA_MISSING = Rule("METADATA_MISSING", "元数据缺失", IssueType.COMPLETENESS)
    REFERENCE_MISSING = Rule(
        "REFERENCE_MISSING", "引用信息缺失", IssueType.COMPLETENESS
    )
    ASSET_USAGE_MISSING = Rule(
        "ASSET_USAGE_MISSING", "路由引用资产未声明使用片段", IssueType.CONTINUITY
    )

    # 性能相关
    PERFORMANCE_SLOW = Rule("PERFORMANCE_SLOW", "处理速度过慢", IssueType.OTHER)
    RESOURCE_EXHAUSTED = Rule("RESOURCE_EXHAUSTED", "资源耗尽", IssueType.OTHER)

    def __init__(self, rule: Rule):
        self._code = rule.code
        self._description = rule.description
        self._issue_type = rule.issue_type

    @property
    def code(self) -> str:
        """获取规则代码"""
        return self._code

    @property
    def description(self) -> str:
        """获取规则描述"""
        return self._description

    @property
    def issue_type(self) -> "IssueType":
        """获取问题类型"""
        return self._issue_type

    @classmethod
    def from_code(cls, code: str) -> Optional["RuleType"]:
        """根据规则代码获取规则"""
        for rule in cls:
            if rule.code == code:
                return rule
        return None

    @classmethod
    def by_issue_type(cls, issue_type: "IssueType") -> list:
        """根据问题类型获取所有相关规则"""
        return [rule for rule in cls if rule.issue_type == issue_type]

    def __str__(self) -> str:
        return f"{self.code}: {self.description} ({self.issue_type.value})"
