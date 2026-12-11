"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: json_parser_tool.py
@Description: JSON响应解析工具模块，提供从LLM响应中提取和解析JSON数据的功能，支持处理Markdown代码块中的JSON
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/12/18
"""

import json
import re
from typing import Any

from penshot.logger import debug, error, info, warning
from penshot.utils.log_utils import print_log_exception


class JsonResponseParser:
    """
    JSON响应解析器
    负责从LLM响应中提取和解析JSON数据，处理各种格式的响应
    """

    @staticmethod
    def extract_json(response: str | Any) -> dict[str, Any] | None:
        """
        从LLM响应中提取JSON数据
        支持直接JSON响应和Markdown代码块中的JSON

        Args:
            response: LLM响应，可以是字符串或带有content属性的对象

        Returns:
            解析后的JSON字典

        Raises:
            json.JSONDecodeError: 当无法解析JSON时抛出
        """
        # 处理可能的响应对象
        if hasattr(response, "content"):
            response_text = response.content
        else:
            response_text = str(response)

        # 确保response_text是字符串
        response_text = str(response_text).strip()

        # 检查响应是否为空
        if not response_text:
            raise json.JSONDecodeError("LLM响应为空", "", 0)

        # 尝试直接解析JSON
        try:
            result = json.loads(response_text)
            return result
        except json.JSONDecodeError:
            info("直接解析失败，尝试从Markdown代码块中提取JSON")
            # 尝试从Markdown代码块中提取JSON
            try:
                result = JsonResponseParser._extract_from_markdown_codeblock(
                    response_text
                )
                debug("成功从Markdown代码块中提取JSON")
                return result
            except json.JSONDecodeError:
                warning("从代码块提取失败，尝试清理和修复响应文本")
                # 尝试清理和修复响应文本
                cleaned_text = JsonResponseParser._clean_response_text(response_text)
                try:
                    result = json.loads(cleaned_text)
                    debug("成功清理后解析JSON响应")
                    return result
                except json.JSONDecodeError as exc:
                    # 兜底修复字符串值内未转义的英文双引号后再试一次
                    repaired = JsonResponseParser.repair_unescaped_quotes_in_strings(
                        cleaned_text
                    )
                    if repaired != cleaned_text:
                        try:
                            result = json.loads(repaired)
                            debug("成功修复字符串内未转义引号后解析JSON响应")
                            return result
                        except json.JSONDecodeError:
                            pass
                    error(f"所有Json解析尝试都失败: {cleaned_text}")
                    # 尝试从文本中提取JSON
                    json_match = re.search(r"\{.*\}", response_text, re.DOTALL)
                    if json_match:
                        try:
                            return json.loads(json_match.group())
                        except json.JSONDecodeError as inner:
                            raise JsonResponseParser._describe_error(
                                inner, cleaned_text
                            ) from inner
                    raise JsonResponseParser._describe_error(exc, cleaned_text) from exc

    @staticmethod
    def _is_incomplete_json(text: str) -> bool:
        """
        判断文本中的 JSON 是否不完整（括号或字符串未闭合）
        通常由 LLM 输出被 max_tokens 截断导致

        Args:
            text: 待检查的文本

        Returns:
            如果 JSON 不完整则返回 True
        """
        object_depth = 0
        array_depth = 0
        in_string = False
        escaped = False

        for char in text:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue

            if char == '"':
                in_string = True
            elif char == "{":
                object_depth += 1
            elif char == "}":
                object_depth -= 1
            elif char == "[":
                array_depth += 1
            elif char == "]":
                array_depth -= 1

        return in_string or object_depth != 0 or array_depth != 0

    @staticmethod
    def _describe_error(exc: json.JSONDecodeError, text: str) -> json.JSONDecodeError:
        """
        为解析错误补充可读的诊断信息

        Args:
            exc: 原始解析错误
            text: 解析失败的文本

        Returns:
            补充诊断信息后的 JSONDecodeError
        """
        if JsonResponseParser._is_incomplete_json(text):
            return json.JSONDecodeError(
                f"JSON 响应不完整（疑似被 max_tokens 截断，可关闭思考模式或增大 max_tokens）: {exc.msg}",
                exc.doc,
                exc.pos,
            )
        return exc

    @staticmethod
    def _extract_from_markdown_codeblock(text: str) -> dict[str, Any]:
        """
        从Markdown代码块中提取JSON数据

        Args:
            text: 包含Markdown代码块的文本

        Returns:
            解析后的JSON字典

        Raises:
            json.JSONDecodeError: 当无法解析提取的内容为JSON时抛出
        """
        # 匹配可能的Markdown代码块，支持json标记和无标记
        json_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
        if json_match:
            json_content = json_match.group(1)
            # 尝试清理和解析提取的内容
            json_content = json_content.strip()
            return json.loads(json_content)
        else:
            # 如果没有找到代码块，尝试提取第一个{到最后一个}之间的内容
            if "{" in text and "}" in text:
                start_idx = text.find("{")
                end_idx = text.rfind("}") + 1
                potential_json = text[start_idx:end_idx]
                return json.loads(potential_json)
            raise json.JSONDecodeError("未找到Markdown代码块或JSON内容", text, 0)

    @staticmethod
    def _clean_response_text(text: str) -> str:
        """
        清理响应文本，移除可能干扰JSON解析的内容

        Args:
            text: 需要清理的文本

        Returns:
            清理后的文本
        """
        # 移除可能的前缀
        if text.startswith(("response:", "输出:", "result:", "答案:", "回复:")):
            text = ":".join(text.split(":", 1)[1]).strip()

        # 移除可能的注释前缀
        lines = text.split("\n")
        cleaned_lines = []
        for line in lines:
            # 跳过空行
            if not line.strip():
                continue
            # 跳过以注释符号开头的行（除非在JSON字符串内部）
            stripped = line.strip()
            if not (stripped.startswith(("//", "#", "/*"))):
                cleaned_lines.append(line)

        cleaned_text = "\n".join(cleaned_lines)

        # 尝试提取第一个{到最后一个}之间的内容
        if "{" in cleaned_text and "}" in cleaned_text:
            start_idx = cleaned_text.find("{")
            end_idx = cleaned_text.rfind("}") + 1
            cleaned_text = cleaned_text[start_idx:end_idx]

        return cleaned_text

    @staticmethod
    def repair_unescaped_quotes_in_strings(text: str) -> str:
        """修复 JSON 字符串值内部未转义的英文双引号。

        LLM 有时会在字符串值里直接输出英文双引号（例如引用台词或提示文字），
        破坏 JSON 结构。此方法用状态机识别字符串，把字符串内部「后面不是
        结构字符（, } ] :）的裸双引号」转义为 \\"，用作标准解析失败后的兜底。
        """
        out: list[str] = []
        i = 0
        n = len(text)
        in_string = False
        while i < n:
            ch = text[i]
            if not in_string:
                out.append(ch)
                if ch == '"':
                    in_string = True
                i += 1
                continue
            if ch == "\\":
                out.append(ch)
                if i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if ch == '"':
                j = i + 1
                while j < n and text[j] in " \t\r\n":
                    j += 1
                if j < n and text[j] in "},]:":
                    out.append(ch)
                    in_string = False
                else:
                    out.append('\\"')
                i += 1
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    @classmethod
    def parse_with_fallback(
        cls, response: str | Any, fallback_value: Any = None
    ) -> dict[str, Any]:
        """
        解析JSON响应，失败时返回fallback值而不是抛出异常

        Args:
            response: LLM响应
            fallback_value: 解析失败时返回的值，默认为空字典

        Returns:
            解析后的JSON字典或fallback值
        """
        try:
            return cls.extract_json(response)
        except Exception as e:
            warning(f"JSON解析失败: {e!s}")
            print_log_exception()
            # debug(f"原始响应文本: {str(response)[:200]}...")  # 记录部分原始响应用于调试
            debug(f"原始响应文本: {response!s}")  # 记录部分原始响应用于调试
            return fallback_value if fallback_value is not None else {}

    @classmethod
    def validate_json_structure(
        cls, json_data: dict[str, Any], required_fields: list | None = None
    ) -> bool:
        """
        验证解析后的JSON数据是否包含必要的字段

        Args:
            json_data: 解析后的JSON数据
            required_fields: 需要验证的字段列表

        Returns:
            如果包含所有必要字段则返回True，否则返回False
        """
        if required_fields is None:
            required_fields = []

        for field in required_fields:
            if field not in json_data:
                warning(f"JSON验证失败：缺少必要字段 '{field}'")
                return False

        return True


# 全局实例，方便直接导入使用
json_parser = JsonResponseParser()


# 便捷函数，便于直接调用
def parse_json_response(
    response: str | Any, fallback_value: Any = None
) -> dict[str, Any]:
    """
    便捷函数：从LLM响应中解析JSON

    Args:
        response: LLM响应
        fallback_value: 解析失败时返回的值

    Returns:
        解析后的JSON字典或fallback值
    """
    return json_parser.parse_with_fallback(response, fallback_value)


def extract_json_from_markdown(text: str) -> dict[str, Any] | None:
    """
    便捷函数：从Markdown文本中提取JSON

    Args:
        text: 包含可能JSON的Markdown文本

    Returns:
        解析后的JSON字典或None
    """
    try:
        return json_parser._extract_from_markdown_codeblock(text)
    except Exception:
        return None
