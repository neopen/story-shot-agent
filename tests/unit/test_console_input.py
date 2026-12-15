"""控制台输入读取的编码兜底测试。

覆盖 Windows 控制台常见的 UTF-16LE(BOM)、UTF-8(BOM) 与异常字节场景，
保证人工审批读取不再因解码失败而中断。
"""

from penshot.utils.console_input import decode_console_bytes, read_console_line


def test_decode_utf16le_with_bom():
    """Windows 控制台输出的 UTF-16LE(BOM) 字节应正确解码"""
    raw = "APPROVE\r\n".encode("utf-16")  # 自带 BOM
    assert decode_console_bytes(raw).strip() == "APPROVE"


def test_decode_utf8_bom():
    """UTF-8 BOM 不应残留在文本开头"""
    assert decode_console_bytes(b"\xef\xbb\xbf2\n") == "2\n"


def test_decode_plain_utf8_chinese():
    """普通 UTF-8 中文不受影响"""
    assert decode_console_bytes("继续流程\n".encode()) == "继续流程\n"


def test_decode_broken_bytes_does_not_raise():
    """无法解码的字节替换为占位符而不是抛出异常"""
    decoded = decode_console_bytes(b"\xffAB")
    assert decoded.endswith("AB")


def test_read_console_line_falls_back_to_text_stream(monkeypatch):
    """stdin 没有 buffer 时（被替换或测试桩）退回文本读取"""

    class _TextOnlyStdin:
        encoding = "utf-8"

        def readline(self):
            return "6\n"

    monkeypatch.setattr("sys.stdin", _TextOnlyStdin())

    assert read_console_line() == "6\n"
