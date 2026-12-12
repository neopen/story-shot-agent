"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: ollama_client.py
@Description:
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/10 23:16
"""

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseLanguageModel

from penshot.providers.base_client import BaseClient
from penshot.providers.client_config import AIConfig


class OllamaClient(BaseClient):
    """Ollama 客户端实现"""

    def __init__(self, config: AIConfig):
        super().__init__(config)
        self.base_url = (
            self.llm_config.base_url or "http://localhost:11434"
        )  # Ollama 默认本地地址

    def check_package(self) -> bool:
        """检测 Ollama 客户端所需依赖是否已安装"""
        return self._check_packages((("langchain_ollama", "langchain-ollama"),))

    def llm_model(self) -> BaseLanguageModel:
        from langchain_ollama import ChatOllama

        return ChatOllama(
            base_url=self.base_url,
            model=self.llm_config.model_name,
            temperature=self.llm_config.temperature,
            num_predict=self.llm_config.max_tokens * 4,
            keep_alive=self.llm_config.timeout * 5,
            seed=self.llm_config.seed,
            num_thread=8,
            # response_format=json_object 时强制 Ollama 以 JSON 模式返回
            format="json" if self.llm_config.response_format == "json_object" else None,
            client_kwargs=self._get_model_kwargs(),
        )

    def _get_model_kwargs(self):
        """返回模型参数字典"""
        model_kwargs = {
            # "top_p": config.top_p,
            # "presence_penalty": config.presence_penalty,
            # "frequency_penalty": config.frequency_penalty,
        }
        return model_kwargs

    def llm_embed(self) -> Embeddings:
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(
            model=self.embed_config.model_name,
            keep_alive=self.embed_config.timeout * 5,
            num_thread=8,
            base_url=self.base_url,
        )
