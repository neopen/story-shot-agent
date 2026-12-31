"""AI 模型与缓存相关的运行时配置对象。

配置属于高层模块，只描述参数与开关；具体 LLM / Embedding 客户端的
构建由 ``penshot.providers`` 负责，避免配置层反向依赖实现层。
"""

from dataclasses import dataclass, field

from penshot.config.config_models import EmbeddingBaseConfig, LLMBaseConfig


@dataclass
class AIConfig:
    """AI 调用配置：模型参数与 LLM 缓存策略。"""

    llm: LLMBaseConfig = field(default_factory=LLMBaseConfig)
    embed: EmbeddingBaseConfig = field(default_factory=EmbeddingBaseConfig)

    # 业务开关（dataclass 字段必须使用普通默认值，不能使用 Pydantic Field）
    cinematic_knowledge: bool = True  # 注入影视领域知识
    pacing_principles: bool = True  # 启用节奏控制原则

    # ====================== LLM 缓存配置 ======================
    enable_llm_cache: bool = False  # 默认关闭，因为 LLM 输出不稳定
    cache_ttl_seconds: int = 300  # 5分钟短缓存
    cache_mode: str = "strict"  # strict: 完全相同输入; fuzzy: 相似输入
    # 指定哪些 Agent 使用缓存，如 ["video_splitter"]；为空表示全部启用
    cache_only_for: list[str] | None = None

    def has_llm_config(self) -> bool:
        """判断是否具备完整的 LLM 连接配置。"""
        return bool(self.llm and self.llm.model_name and self.llm.base_url)

    def has_embed_config(self) -> bool:
        """判断是否具备完整的 Embedding 连接配置。"""
        return bool(self.embed and self.embed.model_name and self.embed.base_url)
