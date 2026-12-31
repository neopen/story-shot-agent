"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: shot_config.py
@Description:
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/28 12:25
"""

from dataclasses import dataclass, field

from penshot.config.ai_config import AIConfig
from penshot.config.config import get_settings
from penshot.core.domain.media import AudioModelType, VideoModelType, VideoStyle


@dataclass
class ShotConfig(AIConfig):
    """用户请求的参数"""

    enable_llm: bool = True  # 开启 LLM 解析/分镜/审查，否则使用规则解析
    # prev_continuity_state: str = None        # 前一个分镜的连续性状态，用于保持连续性
    # enable_continuity_check: bool = False   # 开启连续性检查
    # 流程控制
    max_total_loops: int = 20  # 最大总循环次数
    loop_warning_issued: bool = False  # 是否已发出循环警告
    global_loop_exceeded: bool = False  # 全局循环超限标记

    # =====================剧本解析
    use_local_rules: bool = False  # 是否启用本地规则校验和补全

    # ======================镜头拆分
    max_shot_duration: float = 60.0  # 镜头允许的时长范围
    min_shot_duration: float = 1.0
    default_shot_duration: float = 3.0
    llm_confidence: float = 0.6  # LLM 输出的置信度阈值，低于该值将触发规则修正
    always_enhance: bool = True  # 是否始终进行时长增强（即使LLM置信度较高）
    enable_enhance: bool = True  # 是否启用时长增强器进行修正

    # ======================视频分割
    duration_split_threshold: float = 5.5  # 超过5秒触发分割
    max_fragment_duration: float = 5.0  # 最大分割片段时长
    min_fragment_duration: float = 1.0  # 最小片段时长
    split_strategy: str = "simple"  # 简单拆分策略
    ai_splitter_enabled: bool = True  # 是否启用AI分割器

    # ======================指令转换
    video_model: str = VideoModelType.RUNWAY_GEN2.value
    audio_model: str = AudioModelType.XTTSv2.value
    default_negative_prompt: str = (
        "blurry, distorted, low quality, cartoonish, bad anatomy"
    )
    default_style: str = VideoStyle.CINEMATIC.value
    # 视频生成随机种子；未设置时按剧本内容派生稳定值，保证同一剧本可复现
    video_seed: int | None = None
    max_prompt_length: int = 200  # 提示词最大长度（单词数）
    min_prompt_length: int = 20

    # ======================质量审查
    # enable_quality_audit: bool = True  # 是否启用质量审查
    # quality_audit_threshold: float = 0.5  # 质量审查的分数阈值，低于该值视为不合格
    prompt_length_max_threshold: int = (
        max_prompt_length + 20
    )  # 提示词长度警告阈值，超过该值将发出警告
    prompt_length_min_threshold: int = (
        min_prompt_length - 10
    )  # 提示词长度警告阈值，超过该值将发出警告

    # ======================LLM 任务级预算（对接 NeoTask 预算护栏）
    # 最多允许的任务级 LLM token 总量；0 表示不限总额，仍按 Agent 最低预算控制单次输出
    llm_task_max_tokens: int = 200000
    # 最多允许的任务级 LLM 费用；0 表示不限制费用
    llm_task_max_cost: float = 0.0

    # ======================结构化修复（阶段 2）
    # auto: 仅在配置了可用 LLM 且存在 semantic Finding 时启用；off: 始终禁用
    repair_llm_mode: str = "auto"
    repair_max_rounds: int = 3
    repair_max_actions: int = 12
    repair_max_attempts_per_finding: int = 2
    repair_max_elapsed_seconds: float = 300.0
    repair_max_tokens: int = 20000

    # ======================其他
    # enable_caching: bool = True  # 是否启用缓存机制，避免重复计算
    # cache_expiry_seconds: int = 3600  # 缓存过期时间

    # ======================扩展能力
    # 任务级能力要求，元素为 "capability_id" 或 "capability_id@version"
    required_capabilities: list[str] = field(default_factory=list)

    # ======================输出语言
    # 任务级输出语言（zh/en）；为空表示沿用当前上下文语言，不再依赖全局状态
    language: str | None = None

    # ======================人工干预配置
    auto_continue_on_human_intervention: bool = (
        False  # 是否自动继续（用于自动化测试/无控制台环境）
    )
    human_intervention_mode: str = "interactive"  # 人工干预，自动决策：auto, 控制台交互：interactive, 回调函数：callback
    human_intervention_timeout: int = 300  # 人工干预等待超时时间（秒）
    workflow_timeout: int = 1800  # 工作流总超时时间（秒），默认30分钟

    # ======================检查点配置
    checkpoint_mode: str = "auto"  # 检查点模式: auto, memory, sqlite
    # 默认检查点目录在实例化时按当前运行时配置求值，避免导入期固化路径
    checkpoint_dir: str | None = field(
        default_factory=lambda: get_settings().get_data_paths().get("data_checkpoint")
    )
    # 预留字段：当前版本仅支持本地 SQLite，此值会被请求清洗逻辑强制清空
    postgres_uri: str | None = None
    max_checkpoints_per_script: int = (
        10  # 每脚本最多保留的检查点文件数量（0 表示不清理）
    )

    def __post_init__(self):
        """配置参数验证"""
        # 时长参数验证
        if self.max_fragment_duration <= self.min_fragment_duration:
            raise ValueError(
                f"max_fragment_duration ({self.max_fragment_duration}) "
                f"必须大于 min_fragment_duration ({self.min_fragment_duration})"
            )

        if self.max_shot_duration <= self.min_shot_duration:
            raise ValueError(
                f"max_shot_duration ({self.max_shot_duration}) "
                f"必须大于 min_shot_duration ({self.min_shot_duration})"
            )

        # 提示词长度验证
        if self.max_prompt_length <= self.min_prompt_length:
            raise ValueError(
                f"max_prompt_length ({self.max_prompt_length}) "
                f"必须大于 min_prompt_length ({self.min_prompt_length})"
            )

        # 循环次数验证
        if self.max_total_loops < 1:
            raise ValueError(
                f"max_total_loops 必须 >= 1，当前为 {self.max_total_loops}"
            )
