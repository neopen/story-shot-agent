"""剧本文件导入：解析上传文件与扫描目录中的剧本文档。"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass, field
from pathlib import Path

MAX_SCRIPT_FILE_BYTES = 10 * 1024 * 1024
MAX_DIRECTORY_FILES_LIMIT = 200

_EXTENSION_FORMATS = {
    ".txt": "txt",
    ".text": "txt",
    ".md": "md",
    ".markdown": "md",
    ".pdf": "pdf",
    ".docx": "docx",
}
_SUPPORTED_EXTENSIONS = tuple(_EXTENSION_FORMATS)
_LEGACY_DOC_EXTENSIONS = (".doc",)
_CANDIDATE_EXTENSIONS = frozenset((*_SUPPORTED_EXTENSIONS, *_LEGACY_DOC_EXTENSIONS))
_SKIPPED_DIR_NAMES = frozenset({"__pycache__", "node_modules", ".git", ".venv"})


class ScriptImportError(ValueError):
    """剧本文件无法导入。"""


class ScriptDirectoryNotFoundError(ScriptImportError):
    """剧本目录不存在。"""


@dataclass(frozen=True)
class ImportedScript:
    """解析后的剧本文件。"""

    filename: str
    format: str
    content: str
    char_count: int
    size_bytes: int


@dataclass(frozen=True)
class SkippedScript:
    """扫描目录时跳过的文件及原因。"""

    filename: str
    reason: str


@dataclass(frozen=True)
class DirectoryLoadResult:
    """目录批量加载结果。"""

    directory: str
    recursive: bool
    scripts: list[ImportedScript] = field(default_factory=list)
    skipped: list[SkippedScript] = field(default_factory=list)
    ignored_count: int = 0
    truncated: bool = False


def supported_extensions() -> tuple[str, ...]:
    """返回支持导入的剧本文件扩展名。"""
    return _SUPPORTED_EXTENSIONS


def _sanitize_filename(filename: str) -> str:
    normalized = str(filename or "").replace("\\", "/")
    name = normalized.rsplit("/", 1)[-1].strip()
    return name or "script"


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ScriptImportError("UTF-16 文本文件解码失败") from exc
    if b"\x00" in data:
        raise ScriptImportError("文本文件包含空字节，可能不是纯文本文件")
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ScriptImportError("无法识别文本文件编码，请转换为 UTF-8 或 GB18030")


def _extract_pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ScriptImportError(
            "PDF 解析依赖未安装，请安装 penshot[rest]（包含 pypdf）"
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ScriptImportError("PDF 已加密，无法读取文本")
        pages = [
            text.strip()
            for page in reader.pages
            if (text := (page.extract_text() or "")).strip()
        ]
    except ScriptImportError:
        raise
    except Exception as exc:
        raise ScriptImportError("PDF 解析失败，请确认文件未损坏") from exc
    if not pages:
        raise ScriptImportError("PDF 未提取到文本（可能为扫描件或空文档）")
    return "\n\n".join(pages)


def _extract_docx_text(data: bytes) -> str:
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise ScriptImportError(
            "DOCX 解析依赖未安装，请安装 penshot[rest]（包含 python-docx）"
        ) from exc
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise ScriptImportError("DOCX 解析失败，请确认文件未损坏") from exc
    blocks: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, document).text.strip()
            if text:
                blocks.append(text)
        elif tag == "tbl":
            for row in Table(child, document).rows:
                cells = [cell.text.strip() for cell in row.cells]
                line = " | ".join(cell for cell in cells if cell)
                if line:
                    blocks.append(line)
    return "\n".join(blocks)


def _normalize_content(text: str) -> str:
    normalized = (
        str(text or "")
        .replace("\x00", "")
        .replace("\ufeff", "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )
    if not normalized:
        raise ScriptImportError("文件内容为空")
    return normalized


def load_script_file_bytes(filename: str, data: bytes) -> ImportedScript:
    """按扩展名从字节内容解析剧本。

    Args:
        filename: 上传或扫描得到的文件名
        data: 文件原始字节

    Returns:
        解析后的剧本文档

    Raises:
        ScriptImportError: 扩展名不支持、文件为空或解析失败
    """
    safe_name = _sanitize_filename(filename)
    suffix = Path(safe_name).suffix.lower()
    if not data:
        raise ScriptImportError("文件内容为空")
    if len(data) > MAX_SCRIPT_FILE_BYTES:
        limit_mb = MAX_SCRIPT_FILE_BYTES // (1024 * 1024)
        raise ScriptImportError(f"文件大小超过 {limit_mb}MB 限制")
    if suffix == ".doc":
        if data.startswith(b"PK\x03\x04"):
            return _load_format("docx", safe_name, data)
        raise ScriptImportError(
            "暂不支持旧版 .doc 二进制格式，请另存为 .docx 或 PDF 后重试"
        )
    if suffix not in _EXTENSION_FORMATS:
        supported = "、".join(_SUPPORTED_EXTENSIONS)
        raise ScriptImportError(
            f"不支持的文件类型: {suffix or '无扩展名'}，支持 {supported}"
        )
    return _load_format(_EXTENSION_FORMATS[suffix], safe_name, data)


def _load_format(file_format: str, filename: str, data: bytes) -> ImportedScript:
    if file_format == "pdf":
        content = _extract_pdf_text(data)
    elif file_format == "docx":
        content = _extract_docx_text(data)
    else:
        content = _decode_text(data)
    normalized = _normalize_content(content)
    return ImportedScript(
        filename=filename,
        format=file_format,
        content=normalized,
        char_count=len(normalized),
        size_bytes=len(data),
    )


def _is_skipped_name(name: str) -> bool:
    return name.startswith(".") or name in _SKIPPED_DIR_NAMES


def _scan_directory_files(root: Path, recursive: bool) -> tuple[list[Path], int]:
    candidates: list[Path] = []
    ignored = 0

    def _collect(path: Path) -> None:
        nonlocal ignored
        if path.name.startswith(".") or path.is_symlink() or not path.is_file():
            if path.is_file() or path.is_symlink():
                ignored += 1
            return
        if path.suffix.lower() in _CANDIDATE_EXTENSIONS:
            candidates.append(path)
        else:
            ignored += 1

    if recursive:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            kept_dirs = []
            for dirname in sorted(dirnames):
                child = current / dirname
                if _is_skipped_name(dirname) or child.is_symlink():
                    continue
                kept_dirs.append(dirname)
            dirnames[:] = kept_dirs
            for filename in sorted(filenames):
                _collect(current / filename)
    else:
        try:
            entries = sorted(root.iterdir(), key=lambda item: item.name.lower())
        except OSError as exc:
            raise ScriptImportError("读取剧本目录失败") from exc
        for entry in entries:
            if entry.is_dir():
                continue
            _collect(entry)

    candidates.sort(key=lambda item: item.relative_to(root).as_posix().lower())
    return candidates, ignored


def load_scripts_from_directory(
    directory: str,
    *,
    recursive: bool = False,
    max_files: int = 50,
) -> DirectoryLoadResult:
    """扫描目录并加载支持格式的剧本文件。

    Args:
        directory: 剧本所在目录
        recursive: 是否递归扫描子目录
        max_files: 最多加载的文件数量

    Returns:
        目录加载结果，包含成功解析的剧本和跳过项

    Raises:
        ScriptDirectoryNotFoundError: 目录不存在
        ScriptImportError: 路径不是目录或无法访问
    """
    raw = Path(str(directory or "").strip()).expanduser()
    if not raw.exists():
        raise ScriptDirectoryNotFoundError(f"剧本目录不存在: {directory}")
    try:
        root = raw.resolve(strict=True)
    except OSError as exc:
        raise ScriptImportError("无法解析剧本目录路径") from exc
    if not root.is_dir():
        raise ScriptImportError(f"路径不是目录: {directory}")
    if max_files < 1 or max_files > MAX_DIRECTORY_FILES_LIMIT:
        raise ScriptImportError(f"max_files 必须在 1-{MAX_DIRECTORY_FILES_LIMIT} 之间")

    candidates, ignored = _scan_directory_files(root, recursive)
    truncated = len(candidates) > max_files
    scripts: list[ImportedScript] = []
    skipped: list[SkippedScript] = []

    for path in candidates[:max_files]:
        relative_name = path.relative_to(root).as_posix()
        try:
            size = path.stat().st_size
            if size > MAX_SCRIPT_FILE_BYTES:
                limit_mb = MAX_SCRIPT_FILE_BYTES // (1024 * 1024)
                skipped.append(
                    SkippedScript(
                        filename=relative_name,
                        reason=f"文件大小超过 {limit_mb}MB 限制",
                    )
                )
                continue
            data = path.read_bytes()
            scripts.append(load_script_file_bytes(relative_name, data))
        except ScriptImportError as exc:
            skipped.append(SkippedScript(filename=relative_name, reason=str(exc)))
        except OSError:
            skipped.append(SkippedScript(filename=relative_name, reason="读取文件失败"))

    return DirectoryLoadResult(
        directory=str(root),
        recursive=recursive,
        scripts=scripts,
        skipped=skipped,
        ignored_count=ignored,
        truncated=truncated,
    )
