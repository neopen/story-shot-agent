"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: huggingface_client.py
@Description: huggingface
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/30 18:24
"""

from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseLanguageModel

from penshot.providers.base_client import BaseClient
from penshot.providers.client_config import AIConfig
from penshot.providers.hf_runtime import configure_hf_runtime


class HuggingFaceClient(BaseClient):
    """HuggingFace LLM 客户端实现"""

    def __init__(self, config: AIConfig):
        super().__init__(config)
        # https://api-inference.huggingface.co
        # 常用中文嵌入模型
        self.MODEL_NAMES = {
            # 中文模型
            "bge-small-zh": "BAAI/bge-small-zh-v1.5",  # 推荐：中文小模型
            "bge-base-zh": "BAAI/bge-base-zh-v1.5",  # 中文基础模型
            "bge-large-zh": "BAAI/bge-large-zh-v1.5",  # 中文大模型
            "m3e-small": "moka-ai/m3e-small",  # 轻量级中文模型
            "m3e-base": "moka-ai/m3e-base",  # 基础中文模型
            "text2vec": "GanymedeNil/text2vec-large-chinese",  # 文本转向量
            # 多语言模型
            "paraphrase-multilingual": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
            "multilingual-e5": "intfloat/multilingual-e5-large",
            # 英文模型
            "all-MiniLM-L6-v2": "sentence-transformers/all-MiniLM-L6-v2",
            "all-mpnet-base-v2": "sentence-transformers/all-mpnet-base-v2",
        }

    def check_package(self) -> bool:
        """检测 HuggingFace 客户端所需依赖是否已安装"""
        return self._check_packages(
            (
                ("langchain_community", "langchain-community"),
                ("sentence_transformers", "sentence-transformers"),
            )
        )

    def llm_model(self) -> BaseLanguageModel:
        raise NotImplementedError("HuggingFace LLM model is not implemented yet.")

    def llm_embed(self) -> Embeddings:
        # HuggingFace 依赖进程级环境变量，在真正加载模型前显式初始化
        configure_hf_runtime()
        return HuggingFaceEmbeddings(**self._get_model_kwargs())

    def _get_model_kwargs(self, **kwargs):
        """创建HuggingFace嵌入模型"""

        # 默认配置
        default_kwargs = {
            "model_name": self.embed_config.model_name
            or "BAAI/bge-small-zh-v1.5",  # 模型名称
            "model_kwargs": {"device": "cpu"},  # 设备：cpu, cuda, mps
            "encode_kwargs": {
                "normalize_embeddings": True,  # 归一化嵌入向量
                "batch_size": 32,  # 批量大小
            },
            "cache_folder": "data/models",  # 模型缓存目录
            "multi_process": False,  # 是否启用多进程
        }

        # 更新配置
        default_kwargs.update(kwargs)

        return default_kwargs
