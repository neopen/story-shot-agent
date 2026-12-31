"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: shot_language.py
@Description: 语言管理模块
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/12/18 14:10
"""

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum

logger = logging.getLogger(__name__)


class ShotLanguage(str, Enum):
    """
    语言枚举类，统一管理语言标识
    """

    ZH = "zh"  # 中文
    EN = "en"  # 英文

    @staticmethod
    def from_string(lang_str: str | None) -> "ShotLanguage":
        """从字符串解析语言枚举；空值或未识别的值统一回退为中文。"""
        if not lang_str or lang_str.isspace():
            return ShotLanguage.ZH

        # 先去除空格并转换为小写以支持'Zh', 'EN', '  en  '等输入
        lang_str = lang_str.strip().lower()

        if lang_str in ["zh", "中文"]:
            return ShotLanguage.ZH
        elif lang_str in ["en", "英文"]:
            return ShotLanguage.EN
        return ShotLanguage.ZH


# 当前上下文的语言；未显式设置时回落到环境默认语言
_language_context: ContextVar[ShotLanguage | None] = ContextVar(
    "penshot_language", default=None
)
# 环境默认语言：仅在上下文未设置时作为回落值，不随请求改写
_env_default_language: ShotLanguage | None = None


def _resolve_default_language() -> ShotLanguage:
    """解析环境默认语言，首次调用时从环境变量 LANGUAGE 初始化"""
    global _env_default_language
    if _env_default_language is None:
        try:
            lang_str = os.environ.get("LANGUAGE")
            _env_default_language = ShotLanguage.from_string(lang_str)
        except Exception as exc:
            logger.warning(
                "初始化语言设置失败，使用默认值 %s：%s", ShotLanguage.ZH.value, exc
            )
            _env_default_language = ShotLanguage.ZH
    return _env_default_language


def set_language(lang: ShotLanguage | str | None) -> bool:
    """
    设置当前上下文语言

    :param lang: 语言枚举或语言字符串，支持'zh', 'en', '中文', '英文'
    :return: 设置成功返回True，失败返回False

    只写入当前上下文，不改写进程级默认值：并发请求各自持有自己的上下文，
    不会互相覆盖语言。
    """
    if not lang:
        return False
    language = (
        lang if isinstance(lang, ShotLanguage) else ShotLanguage.from_string(lang)
    )
    _language_context.set(language)
    return True


def set_str_language(lang: str) -> bool:
    """
    从请求参数设置语言
    :param lang: 语言字符串，支持'zh', 'en', '中文', '英文'
    :return: 设置成功返回True，失败返回False
    """
    # 请求参数的优先级高于环境变量
    return set_language(lang)


def reset_language() -> None:
    """清除当前上下文的语言覆盖，回落到环境默认语言。

    用于复用线程执行新任务前复位，避免上一个任务的语言残留。
    """
    _language_context.set(None)


def get_language() -> ShotLanguage:
    """
    获取当前语言枚举
    :return: 当前语言枚举对象
    """
    language = _language_context.get()
    if language is not None:
        return language
    return _resolve_default_language() or ShotLanguage.ZH  # 默认返回中文


@contextmanager
def use_language(lang: ShotLanguage | str | None) -> Iterator[ShotLanguage]:
    """
    在上下文内临时切换语言，退出后恢复原值

    :param lang: 语言枚举或语言字符串；非法值回落到进程默认语言
    """
    language = (
        lang if isinstance(lang, ShotLanguage) else ShotLanguage.from_string(lang)
    )

    token = _language_context.set(language)
    try:
        yield language
    finally:
        _language_context.reset(token)


def is_chinese() -> bool:
    """
    判断当前语言是否为中文
    :return: 是中文返回True，否则返回False
    """
    return get_language() == ShotLanguage.ZH


def is_english() -> bool:
    """
    判断当前语言是否为英文
    :return: 是英文返回True，否则返回False
    """
    return get_language() == ShotLanguage.EN
