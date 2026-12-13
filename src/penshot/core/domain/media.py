"""媒体风格与模型类型的领域枚举。

这些枚举属于稳定领域词汇，供 config、sdk、agents 与 adapters 共同引用；
本模块不得依赖 agents、providers 或任何具体执行实现。
"""

from __future__ import annotations

from enum import Enum


class VideoStyle(str, Enum):
    """视频风格/场景枚举（适用于背景声）。"""

    # 逼真写实
    REALISTIC = "realistic"
    # 动漫
    ANIME = "anime"
    # 电影
    CINEMATIC = "cinematic"
    # 卡通
    CARTOON = "cartoon"
    # 风格化
    STYLIZED = "stylized"
    # 氛围/环境
    AMBIENT = "ambient"


class VideoModelType(str, Enum):
    """AI 视频模型类型枚举。"""

    RUNWAY_GEN2 = "runway_gen2"  # Runway Gen-2
    RUNWAY = "runway"
    SORA = "sora"
    VEO = "veo"
    Pika = "pika"
    MIDJOURNEY = "midjourney"
    STABLE = "stable"
    DALLE = "dalle"


class AudioModelType(str, Enum):
    """AI 音频模型类型枚举。"""

    XTTSv2 = "XTTSv2"  # 台词、旁白、人声
    AUDIOLDM_3 = "AudioLDM_3"  # 背景声、环境音、音效
    BARK = "Bark"  # 创造性语音（带语气词）
    ELEVENLABS = "ElevenLabs"  # 商业 API（如果需要）
    AZURE_TTS = "Azure_TTS"  # 商业 TTS
    OPENAI_TTS = "OpenAI_TTS"  # OpenAI TTS


__all__ = ["AudioModelType", "VideoModelType", "VideoStyle"]
