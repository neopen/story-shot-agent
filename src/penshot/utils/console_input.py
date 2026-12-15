"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: console_input.py
@Description: 控制台标准输入读取与编码兜底
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/12/15
"""

from __future__ import annotations

import codecs
import locale
import sys

#: 控制台可能出现的 BOM 与对应解码方式（UTF-16 由 BOM 自动判定字节序）
_CONSOLE_BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def decode_console_bytes(raw: bytes) -> str:
    """解码控制台原始字节

    Windows 控制台在重定向、IDE 终端或 UTF-16 代码页下会把 UTF-16LE（含
    BOM）或本地 ANSI 字节直接写入标准输入，按 UTF-8 解码会抛
    ``UnicodeDecodeError``。这里先按 BOM 判定编码，再尝试 UTF-8，最后退回
    系统首选编码，并且只替换无法解码的字符，不中断读取。

    Args:
        raw: 标准输入读到的原始字节

    Returns:
        str: 解码后的文本
    """
    for bom, encoding in _CONSOLE_BOMS:
        if raw.startswith(bom):
            return raw.decode(encoding, errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        encoding = locale.getpreferredencoding(False) or "utf-8"
        return raw.decode(encoding, errors="replace")


def read_console_line() -> str:
    """读取一行控制台输入，兼容 Windows 的多种控制台编码

    Returns:
        str: 已解码的一行文本（保留行尾换行）；输入流结束或不可读时返回空串
    """
    stream = getattr(sys.stdin, "buffer", None)
    if stream is None:
        # 被测试或被替换的 stdin 可能没有原始字节流，退回文本读取
        try:
            return sys.stdin.readline()
        except (UnicodeDecodeError, OSError, ValueError):
            return ""
    try:
        raw = stream.readline()
    except (OSError, ValueError):
        return ""
    if not raw:
        return ""
    return decode_console_bytes(raw)


__all__ = ["decode_console_bytes", "read_console_line"]
