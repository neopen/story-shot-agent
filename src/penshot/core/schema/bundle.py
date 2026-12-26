"""HelpenX 共享契约包加载、校验与版本化站点同步（纯标准库）。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Any

#: 版本化 Community 契约站点的默认地址
DEFAULT_BASE_URL = "https://contracts.helpenx.com"
try:
    from ._source import CONTRACT_REPOSITORY_VERSION as CONTRACT_VERSION
except ImportError:  # 构建脚本以独立模块加载时使用固定基线
    CONTRACT_VERSION = "0.4.0"
#: 默认固定并内嵌/缓存的契约版本
DEFAULT_VERSION = CONTRACT_VERSION

_ARCHIVE_PREFIX_FORMAT = "helpenx-community-contracts-{version}/"
_VERSIONS_PATH = "/versions.json"
_CACHE_MARKER_NAME = ".penshot-contracts.json"
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
_MAX_BUNDLE_BYTES = 64 * 1024 * 1024
_MAX_ARCHIVE_FILES = 2048
_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_TOP_LEVEL_FILES = frozenset(
    {"LICENSE", "README.md", "SHA256SUMS", "publication-community.json"}
)


class ContractBundleError(RuntimeError):
    """Shared Contracts 契约包加载或校验失败。"""


class _TransientFetchError(ContractBundleError):
    """可重试的瞬时下载错误。"""


@dataclass(frozen=True)
class ContractBundle:
    """经过校验的 HelpenX Community 契约包内容。

    Attributes:
        version: 契约版本，如 ``0.4.0``。
        source: 加载来源标签（显式目录、包内数据或本地缓存）。
        files: 契约包内相对路径到原始字节的不可变映射。
        archive_url: 拉取来源归档 URL；本地来源为空字符串。
        archive_sha256: 拉取归档 SHA-256；本地来源为空字符串。
    """

    version: str
    source: str
    files: Mapping[str, bytes] = field(repr=False)
    archive_url: str = ""
    archive_sha256: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "files", MappingProxyType(dict(self.files)))

    def schema_files(self) -> tuple[str, ...]:
        """返回所有 Schema 相对路径（已排序）。"""
        return tuple(
            sorted(
                name
                for name in self.files
                if name.startswith("schemas/") and name.endswith(".schema.json")
            )
        )

    def profile_files(self) -> tuple[str, ...]:
        """返回所有消费者画像相对路径（已排序）。"""
        return tuple(
            sorted(
                name
                for name in self.files
                if name.startswith("profiles/") and name.endswith(".profile.json")
            )
        )

    def get_file(self, relative: str) -> bytes:
        """按相对路径读取原始文件内容。"""
        cleaned = _safe_relative_path(relative)
        try:
            return self.files[cleaned]
        except KeyError as exc:
            raise ContractBundleError(
                f"contract bundle file not found: {relative}"
            ) from exc

    def get_json(self, relative: str) -> Any:
        """按相对路径读取并解析 JSON 文件。"""
        try:
            return json.loads(self.get_file(relative).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContractBundleError(
                f"invalid JSON in contract bundle file {relative}: {exc}"
            ) from exc

    def get_schema(self, name: str) -> dict[str, Any]:
        """按 Schema 文件名读取 JSON Schema。

        Args:
            name: 可传 ``task/task.schema.json`` 或完整
                ``schemas/task/task.schema.json``。
        """
        cleaned = _safe_relative_path(name)
        relative = cleaned if cleaned.startswith("schemas/") else f"schemas/{cleaned}"
        data = self.get_json(relative)
        if not isinstance(data, dict):
            raise ContractBundleError(
                f"contract schema must be a JSON object: {relative}"
            )
        return data

    def get_profile(self, name: str = "penshot") -> dict[str, Any]:
        """读取消费者画像定义，默认 ``penshot``。"""
        cleaned = _safe_relative_path(name)
        if cleaned.startswith("profiles/"):
            relative = cleaned
        elif cleaned.endswith(".profile.json"):
            relative = f"profiles/{cleaned}"
        else:
            relative = f"profiles/{cleaned}.profile.json"
        data = self.get_json(relative)
        if not isinstance(data, dict):
            raise ContractBundleError(
                f"contract profile must be a JSON object: {relative}"
            )
        return data


def fetch_contract_bundle(
    version: str = DEFAULT_VERSION,
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 30.0,
) -> ContractBundle:
    """从版本化契约站点拉取指定版本归档并执行完整校验。

    Args:
        version: 语义化版本，如 ``0.4.0``。
        base_url: 版本化契约站点地址。
        timeout: 单次 HTTP 请求超时时间（秒）。
    """
    resolved_base, resolved_version = _normalize_fetch_options(base_url, version)
    versions_url = f"{resolved_base}{_VERSIONS_PATH}"
    try:
        raw = _http_get(versions_url, timeout)
        document = json.loads(raw.decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ContractBundleError(
            f"fetch contracts versions from {versions_url}: {exc}"
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractBundleError(
            f"decode contracts versions from {versions_url}: {exc}"
        ) from exc
    if not isinstance(document, Mapping):
        raise ContractBundleError(
            f"invalid contracts versions document: {versions_url}"
        )
    entry = _find_site_version(document, resolved_version)
    if entry is None:
        raise ContractBundleError(
            f"contracts version {resolved_version} is not published at {resolved_base}"
        )
    expected_sha = str(entry.get("archive_sha256") or "").strip().lower()
    if not _SHA256_PATTERN.fullmatch(expected_sha):
        raise ContractBundleError(
            f"contracts version {resolved_version} at {resolved_base} has no valid archive_sha256"
        )
    raw_archive = str(entry.get("archive") or "").strip()
    if raw_archive:
        archive_url = _resolve_archive_url(resolved_base, raw_archive)
    else:
        archive_url = (
            f"{resolved_base}/v{resolved_version}/"
            f"helpenx-community-contracts-{resolved_version}.zip"
        )
    try:
        archive = _http_get(archive_url, timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ContractBundleError(
            f"fetch contracts archive from {archive_url}: {exc}"
        ) from exc
    actual_sha = _sha256_hex(archive)
    if actual_sha != expected_sha:
        raise ContractBundleError(
            f"contracts archive checksum mismatch for {archive_url}: "
            f"got {actual_sha}, want {expected_sha}"
        )
    bundle = parse_bundle_archive(resolved_version, archive)
    return ContractBundle(
        version=bundle.version,
        source=bundle.source,
        files=bundle.files,
        archive_url=archive_url,
        archive_sha256=expected_sha,
    )


def parse_bundle_archive(version: str, archive: bytes) -> ContractBundle:
    """解析并校验已下载的契约归档字节。

    Args:
        version: 请求的契约版本。
        archive: zip 归档原始字节。
    """
    resolved_version = _normalize_version(version)
    if not _VERSION_PATTERN.fullmatch(resolved_version):
        raise ContractBundleError(f"invalid contracts version {version!r}")
    if not archive:
        raise ContractBundleError("contracts archive is empty")
    if len(archive) > _MAX_ARCHIVE_BYTES:
        raise ContractBundleError(
            f"contracts archive exceeds {_MAX_ARCHIVE_BYTES} bytes"
        )
    try:
        reader = zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile as exc:
        raise ContractBundleError(f"open contracts archive: {exc}") from exc
    with reader:
        infos = reader.infolist()
        if len(infos) > _MAX_ARCHIVE_FILES:
            raise ContractBundleError(
                f"contracts archive contains too many files: {len(infos)}"
            )
        prefix = _ARCHIVE_PREFIX_FORMAT.format(version=resolved_version)
        files: dict[str, bytes] = {}
        total_declared = 0
        total_read = 0
        for info in infos:
            if info.is_dir():
                continue
            if info.file_size > _MAX_BUNDLE_BYTES:
                raise ContractBundleError(
                    f"contracts archive expands beyond {_MAX_BUNDLE_BYTES} bytes"
                )
            total_declared += info.file_size
            if total_declared > _MAX_BUNDLE_BYTES:
                raise ContractBundleError(
                    f"contracts archive expands beyond {_MAX_BUNDLE_BYTES} bytes"
                )
            name = info.filename
            if not name.startswith(prefix):
                raise ContractBundleError(
                    f"contracts archive entry outside prefix: {name}"
                )
            relative = name[len(prefix) :]
            _require_allowed_bundle_file(relative)
            if relative in files:
                raise ContractBundleError(
                    f"contracts archive contains duplicate file: {name}"
                )
            try:
                with reader.open(info) as handle:
                    data = handle.read(_MAX_BUNDLE_BYTES + 1)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise ContractBundleError(
                    f"read contracts archive entry {name}: {exc}"
                ) from exc
            if len(data) > _MAX_BUNDLE_BYTES:
                raise ContractBundleError(
                    f"contracts archive entry {name} exceeds {_MAX_BUNDLE_BYTES} bytes"
                )
            total_read += len(data)
            if total_read > _MAX_BUNDLE_BYTES:
                raise ContractBundleError(
                    f"contracts archive expands beyond {_MAX_BUNDLE_BYTES} bytes"
                )
            files[relative] = data
    _verify_bundle_files(resolved_version, files, require_manifest=True)
    return ContractBundle(
        version=resolved_version,
        source="archive",
        files=files,
        archive_sha256=_sha256_hex(archive),
    )


def write_bundle(
    output: str | Path,
    bundle: ContractBundle,
    *,
    keep: Iterable[str] = ("PLACEHOLDER.md",),
) -> None:
    """将契约包写入目标目录，保留 ``keep`` 中的顶层文件。

    Args:
        output: 输出目录。
        bundle: 已校验的契约包。
        keep: 清理目录时需要保留的顶层文件名。
    """
    if not bundle.files:
        raise ContractBundleError("contracts bundle is empty")
    target = Path(output).expanduser().resolve()
    if target.parent == target:
        raise ContractBundleError(f"refusing to write contracts into {target}")
    keep_names = set(keep)
    target.mkdir(parents=True, exist_ok=True)
    for child in target.iterdir():
        if child.name in keep_names:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    sorted_files = sorted(bundle.files.items())
    for relative, data in sorted_files:
        cleaned = _safe_relative_path(relative)
        destination = target.joinpath(*cleaned.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)


def load_contract_bundle(
    *,
    directory: str | Path | None = None,
    version: str | None = None,
    base_url: str | None = None,
    cache_dir: str | Path | None = None,
    timeout: float = 30.0,
) -> ContractBundle:
    """按优先级加载 HelpenX Shared Contracts 契约包。

    加载优先级：显式目录（参数或 ``PENSHOT_CONTRACTS_DIR``）>
    包内构建产物 > 版本化站点拉取并缓存。未内嵌契约且缓存缺失时，
    会从 ``PENSHOT_CONTRACTS_BASE_URL`` 拉取固定
    ``PENSHOT_CONTRACTS_VERSION`` 版本到本地缓存。

    Args:
        directory: 显式契约包根目录（包含 ``schemas/`` 与 ``profiles/``）。
        version: 固定契约版本，默认读取环境变量或 ``0.4.0``。
        base_url: 版本化契约站点，默认读取环境变量或官方站点。
        cache_dir: 运行期缓存根目录，最终目录为 ``<cache>/v<version>``。
        timeout: HTTP 请求超时时间（秒）。
    """
    explicit = _optional_string(directory) or _env_value("PENSHOT_CONTRACTS_DIR")
    if explicit:
        requested = _normalize_version(str(version)) if _non_empty(version) else None
        return _load_bundle_from_path(
            Path(explicit),
            source_prefix="explicit:",
            requested_version=requested,
        )
    if has_bundled_contracts():
        bundle = _load_package_bundle()
        if bundle is not None:
            return bundle
    return _load_remote_cached_bundle(
        version=_resolve_version(version),
        base_url=_resolve_base_url(base_url),
        cache_dir=_resolve_cache_dir(cache_dir),
        timeout=timeout,
    )


def has_bundled_contracts() -> bool:
    """判断安装包内是否包含构建期生成的契约包。"""
    bundle_root = _package_bundle_root()
    if bundle_root is None:
        return False
    try:
        schema_root = bundle_root.joinpath("schemas")
        return schema_root.is_dir() and any(
            relative.endswith(".schema.json")
            for relative, _ in _iter_traversable(schema_root, "schemas")
        )
    except OSError:
        return False


def _load_package_bundle() -> ContractBundle | None:
    """从安装包数据加载构建期内嵌的契约包。"""
    bundle_root = _package_bundle_root()
    if bundle_root is None:
        return None
    try:
        files = _read_traversable_bundle(bundle_root)
    except OSError as exc:
        raise ContractBundleError(
            f"read bundled contracts from package: {exc}"
        ) from exc
    if not any(
        name.startswith("schemas/") and name.endswith(".schema.json") for name in files
    ):
        return None
    return _finalize_bundle(
        files,
        source="package:penshot-contracts",
        requested_version=None,
        require_manifest=False,
    )


def _load_remote_cached_bundle(
    *,
    version: str,
    base_url: str,
    cache_dir: str | Path,
    timeout: float = 30.0,
) -> ContractBundle:
    """先读本地缓存，缺失或损坏时从版本化站点拉取并原子替换缓存。"""
    resolved_version = _normalize_version(version)
    cache_path = Path(cache_dir).expanduser().resolve() / f"v{resolved_version}"
    try:
        cached = _load_cached_bundle(cache_path, resolved_version)
    except (ContractBundleError, OSError):
        cached = None
    if cached is not None:
        return cached
    try:
        bundle = fetch_contract_bundle(
            resolved_version, base_url=base_url, timeout=timeout
        )
    except ContractBundleError as exc:
        raise ContractBundleError(
            f"load contracts from {base_url} (cache {cache_path}): {exc}"
        ) from exc
    _store_cached_bundle(cache_path, bundle)
    return _load_cached_bundle(cache_path, resolved_version)


def _load_cached_bundle(cache_path: Path, version: str) -> ContractBundle:
    """读取缓存标记并加载已校验的缓存契约目录。"""
    marker_path = cache_path / _CACHE_MARKER_NAME
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractBundleError(
            f"read contracts cache marker {marker_path}: {exc}"
        ) from exc
    if not isinstance(marker, Mapping):
        raise ContractBundleError("invalid contracts cache marker")
    if _normalize_version(str(marker.get("version") or "")) != version:
        raise ContractBundleError(
            f"contracts cache version {marker.get('version')!r} does not match {version!r}"
        )
    bundle = _load_bundle_from_path(
        cache_path,
        source_prefix="cache:",
        requested_version=version,
        require_manifest=True,
    )
    return ContractBundle(
        version=bundle.version,
        source=bundle.source,
        files=bundle.files,
        archive_url=str(marker.get("archive_url") or ""),
        archive_sha256=str(marker.get("archive_sha256") or ""),
    )


def _store_cached_bundle(cache_path: Path, bundle: ContractBundle) -> None:
    """原子写入缓存目录与元数据标记。"""
    parent = cache_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix=f".v{bundle.version}-", dir=str(parent)))
    try:
        write_bundle(temp_dir, bundle, keep=())
        marker = {
            "version": bundle.version,
            "archive_url": bundle.archive_url,
            "archive_sha256": bundle.archive_sha256,
        }
        (temp_dir / _CACHE_MARKER_NAME).write_text(
            json.dumps(marker, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        if cache_path.exists():
            if cache_path.is_dir() and not cache_path.is_symlink():
                shutil.rmtree(cache_path)
            else:
                cache_path.unlink()
        os.replace(temp_dir, cache_path)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def _load_bundle_from_path(
    path: Path,
    *,
    source_prefix: str,
    requested_version: str | None,
    require_manifest: bool = False,
) -> ContractBundle:
    """从本地目录加载契约包（显式目录或缓存）。"""
    resolved = path.expanduser().resolve()
    if not resolved.exists():
        raise ContractBundleError(f"contracts dir {resolved} does not exist")
    if not resolved.is_dir():
        raise ContractBundleError(f"contracts dir {resolved} is not a directory")
    bundle_root, schema_root = _resolve_local_bundle_root(resolved)
    files: dict[str, bytes] = {}
    for name in _TOP_LEVEL_FILES:
        candidate = bundle_root / name
        if candidate.is_file():
            files[name] = candidate.read_bytes()
    profiles_root = bundle_root / "profiles"
    if profiles_root.is_dir():
        for candidate in sorted(profiles_root.glob("*.profile.json")):
            if candidate.is_file():
                files[f"profiles/{candidate.name}"] = candidate.read_bytes()
    if schema_root.is_dir():
        resolved_schema_root = schema_root.resolve()
        for candidate in sorted(schema_root.rglob("*.json")):
            if not candidate.is_file():
                continue
            try:
                candidate.resolve().relative_to(resolved_schema_root)
            except ValueError as exc:
                raise ContractBundleError(
                    f"unsafe contracts schema path: {candidate}"
                ) from exc
            relative = f"schemas/{candidate.relative_to(schema_root).as_posix()}"
            files[relative] = candidate.read_bytes()
    return _finalize_bundle(
        files,
        source=f"{source_prefix}{resolved}",
        requested_version=requested_version,
        require_manifest=require_manifest,
    )


def _resolve_local_bundle_root(root: Path) -> tuple[Path, Path]:
    """识别契约包根目录或 ``schemas`` 目录两种显式目录形态。"""
    if (root / "schemas").is_dir():
        return root, root / "schemas"
    if root.name == "schemas" and root.is_dir():
        return root.parent, root
    if any(root.rglob("*.schema.json")):
        return root.parent, root
    raise ContractBundleError(
        f"contracts dir {root} has no schemas directory or *.schema.json"
    )


def _finalize_bundle(
    files: Mapping[str, bytes],
    *,
    source: str,
    requested_version: str | None,
    require_manifest: bool,
) -> ContractBundle:
    """校验并构造 ContractBundle 实例。"""
    if not any(
        name.startswith("schemas/") and name.endswith(".schema.json") for name in files
    ):
        raise ContractBundleError(
            f"no *.schema.json found in contracts source {source}"
        )
    manifest_version: str | None = None
    if "publication-community.json" in files:
        try:
            manifest = json.loads(files["publication-community.json"].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContractBundleError(
                f"decode publication-community.json: {exc}"
            ) from exc
        if isinstance(manifest, Mapping) and manifest.get("version") is not None:
            manifest_version = _normalize_version(str(manifest["version"]))
    version = requested_version or manifest_version or DEFAULT_VERSION
    version = _normalize_version(version)
    if not _VERSION_PATTERN.fullmatch(version):
        raise ContractBundleError(f"invalid contracts version {version!r}")
    if manifest_version is not None and manifest_version != version:
        raise ContractBundleError(
            f"contracts archive version {manifest_version!r} does not match requested {version!r}"
        )
    if require_manifest:
        _verify_bundle_files(version, dict(files), require_manifest=True)
    elif "SHA256SUMS" in files and "publication-community.json" in files:
        _verify_bundle_files(version, dict(files), require_manifest=False)
    return ContractBundle(version=version, source=source, files=files)


def _verify_bundle_files(
    version: str,
    files: Mapping[str, bytes],
    *,
    require_manifest: bool,
) -> None:
    """校验 SHA256SUMS、发布清单与版本一致性。"""
    checksums = files.get("SHA256SUMS")
    if checksums is None:
        if require_manifest:
            raise ContractBundleError("contracts archive is missing SHA256SUMS")
    else:
        try:
            lines = checksums.decode("utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise ContractBundleError(f"decode SHA256SUMS: {exc}") from exc
        for line in lines:
            if not line.strip():
                continue
            digest, separator, relative = line.partition("  ")
            if not separator:
                raise ContractBundleError(f"invalid SHA256SUMS line: {line!r}")
            cleaned = _safe_relative_path(relative)
            actual = files.get(cleaned)
            if actual is None:
                raise ContractBundleError(
                    f"contracts archive is missing checksummed file {cleaned}"
                )
            expected = digest.strip().lower()
            if not _SHA256_PATTERN.fullmatch(expected):
                raise ContractBundleError(
                    f"invalid SHA256SUMS digest for {cleaned}: {digest!r}"
                )
            if _sha256_hex(actual) != expected:
                raise ContractBundleError(
                    f"contracts file checksum mismatch for {cleaned}: "
                    f"got {_sha256_hex(actual)}, want {expected}"
                )
    manifest_raw = files.get("publication-community.json")
    if manifest_raw is None:
        if require_manifest:
            raise ContractBundleError(
                "contracts archive is missing publication-community.json"
            )
    else:
        try:
            manifest = json.loads(manifest_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContractBundleError(
                f"decode publication-community.json: {exc}"
            ) from exc
        if not isinstance(manifest, Mapping):
            raise ContractBundleError("publication-community.json must be an object")
        if str(manifest.get("version") or "") != version:
            raise ContractBundleError(
                f"contracts archive version {manifest.get('version')!r} "
                f"does not match requested {version!r}"
            )
        if require_manifest and manifest.get("view") != "community":
            raise ContractBundleError(
                f"contracts archive view {manifest.get('view')!r} is not community"
            )
    if require_manifest and "LICENSE" not in files:
        raise ContractBundleError("contracts archive is missing LICENSE")


def _read_traversable_bundle(root: Any) -> dict[str, bytes]:
    """读取包内 Traversable 资源树中的允许契约文件。"""
    files: dict[str, bytes] = {}
    for relative, node in _iter_traversable(root, ""):
        if not _is_allowed_bundle_relative(relative):
            continue
        files[relative] = node.read_bytes()
    return files


def _iter_traversable(node: Any, prefix: str) -> Iterable[tuple[str, Any]]:
    """递归遍历 importlib.resources Traversable 文件树。"""
    children = sorted(node.iterdir(), key=lambda child: child.name)
    for child in children:
        relative = f"{prefix}{child.name}"
        if child.is_dir():
            yield from _iter_traversable(child, f"{relative}/")
        elif child.is_file():
            yield relative, child


def _package_bundle_root() -> Any | None:
    """返回安装包内 ``penshot/core/schema/bundle`` 资源节点。"""
    try:
        return resources.files("penshot.core.schema").joinpath("bundle")
    except (ModuleNotFoundError, FileNotFoundError, OSError):
        return None


def _is_allowed_bundle_relative(relative: str) -> bool:
    """判断资源相对路径是否属于允许的契约包文件。"""
    try:
        cleaned = _safe_relative_path(relative)
    except ContractBundleError:
        return False
    if cleaned in _TOP_LEVEL_FILES:
        return True
    if cleaned.startswith("profiles/"):
        return cleaned.endswith(".profile.json")
    if cleaned.startswith("schemas/"):
        return cleaned.endswith(".json")
    return False


def _find_site_version(
    document: Mapping[str, Any], version: str
) -> Mapping[str, Any] | None:
    """在 versions.json 文档中查找指定版本条目。"""
    versions = document.get("versions")
    if not isinstance(versions, list):
        return None
    for entry in versions:
        if not isinstance(entry, Mapping):
            continue
        entry_version = _normalize_version(str(entry.get("version") or ""))
        if entry_version == version:
            return entry
    return None


def _normalize_fetch_options(base_url: str, version: str) -> tuple[str, str]:
    """校验并归一拉取参数。"""
    normalized_base = _normalize_base_url(base_url)
    normalized_version = _normalize_version(version)
    if not _VERSION_PATTERN.fullmatch(normalized_version):
        raise ContractBundleError(f"invalid contracts version {version!r}")
    return normalized_base, normalized_version


def _normalize_base_url(base_url: str) -> str:
    """校验契约站点地址，返回去掉尾斜杠的 URL。"""
    raw = str(base_url or "").strip()
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ContractBundleError(f"invalid contracts base URL {base_url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ContractBundleError(f"invalid contracts base URL {base_url!r}")
    return raw.rstrip("/")


def _resolve_archive_url(base_url: str, raw_archive: str) -> str:
    """解析归档 URL，并限制其保持在配置站点同源内。"""
    base = urllib.parse.urlsplit(f"{base_url}/")
    resolved = urllib.parse.urljoin(f"{base_url}/", raw_archive.strip())
    parsed = urllib.parse.urlsplit(resolved)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ContractBundleError(f"invalid contracts archive URL {raw_archive!r}")
    if parsed.netloc.lower() != base.netloc.lower():
        raise ContractBundleError(
            f"contracts archive URL {raw_archive!r} must stay on {base.netloc}"
        )
    return resolved


def _http_get(url: str, timeout: float) -> bytes:
    """GET 下载契约资源，对瞬时错误最多重试 3 次。"""
    attempts = 3
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return _http_get_once(url, timeout)
        except _TransientFetchError as exc:
            last_error = exc
        except ContractBundleError:
            raise
        if attempt < attempts:
            time.sleep(0.5 * attempt)
    raise ContractBundleError(f"fetch {url}: {last_error}")


def _http_get_once(url: str, timeout: float) -> bytes:
    """执行单次 HTTP GET 并限制响应体大小。"""
    request = urllib.request.Request(
        url, headers={"User-Agent": "penshot-contracts-sync/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise ContractBundleError(f"fetch {url}: unexpected status {status}")
            data = response.read(_MAX_ARCHIVE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        error = ContractBundleError(f"fetch {url}: unexpected status {exc.code}")
        if exc.code >= 500 or exc.code == 429:
            raise _TransientFetchError(str(error)) from exc
        raise error from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _TransientFetchError(f"fetch {url}: {exc}") from exc
    if len(data) > _MAX_ARCHIVE_BYTES:
        raise ContractBundleError(f"response exceeds {_MAX_ARCHIVE_BYTES} bytes: {url}")
    return bytes(data)


def _safe_relative_path(relative: str) -> str:
    """校验并返回安全的 POSIX 相对路径。"""
    if (
        not isinstance(relative, str)
        or not relative
        or "\\" in relative
        or "\x00" in relative
        or relative.startswith("/")
        or ":" in relative
    ):
        raise ContractBundleError(f"unsafe contracts path {relative!r}")
    cleaned = posixpath.normpath(relative)
    if cleaned != relative or cleaned in (".", "..") or cleaned.startswith("../"):
        raise ContractBundleError(f"unsafe contracts path {relative!r}")
    return cleaned


def _require_allowed_bundle_file(relative: str) -> str:
    """校验归档条目路径属于契约包允许的文件范围。"""
    cleaned = _safe_relative_path(relative)
    if cleaned in _TOP_LEVEL_FILES:
        return cleaned
    if cleaned.startswith(("profiles/", "schemas/")):
        return cleaned
    raise ContractBundleError(f"contracts archive contains unexpected file: {relative}")


def _normalize_version(version: str) -> str:
    """归一版本号字符串（去除空白与可选 ``v`` 前缀）。"""
    return str(version or "").strip().removeprefix("v")


def _resolve_version(version: str | None) -> str:
    """从参数、环境变量与默认值解析固定契约版本。"""
    if _non_empty(version):
        return _normalize_version(str(version))
    env = _env_value("PENSHOT_CONTRACTS_VERSION")
    return _normalize_version(env) if env else DEFAULT_VERSION


def _resolve_base_url(base_url: str | None) -> str:
    """从参数、环境变量与默认值解析契约站点地址。"""
    if _non_empty(base_url):
        return str(base_url).strip()
    env = _env_value("PENSHOT_CONTRACTS_BASE_URL")
    return env if env else DEFAULT_BASE_URL


def _resolve_cache_dir(cache_dir: str | Path | None) -> Path:
    """解析运行期缓存根目录。"""
    option = _non_empty(cache_dir)
    if option:
        return Path(str(option)).expanduser()
    env = _env_value("PENSHOT_CONTRACTS_CACHE_DIR")
    if env:
        return Path(env).expanduser()
    return _default_cache_root()


def _default_cache_root() -> Path:
    """返回跨平台默认用户缓存根目录。"""
    env = _env_value("XDG_CACHE_HOME")
    if env:
        return Path(env).expanduser() / "penshot" / "contracts"
    home = Path.home()
    if os.name == "nt":
        local = _env_value("LOCALAPPDATA") or _env_value("APPDATA")
        if local:
            return Path(local).expanduser() / "penshot" / "contracts"
    if os.name == "darwin":
        return home / "Library" / "Caches" / "penshot" / "contracts"
    return home / ".cache" / "penshot" / "contracts"


def _non_empty(value: Any) -> bool:
    """判断值是否非空（字符串会去掉首尾空白）。"""
    if value is None:
        return False
    return bool(str(value).strip())


def _optional_string(value: Any) -> str:
    """把可选参数归一为非空字符串，空值返回空字符串。"""
    if value is None:
        return ""
    return str(value).strip()


def _env_value(name: str) -> str:
    """读取非空环境变量值。"""
    raw = os.environ.get(name, "")
    return raw.strip() if raw and raw.strip() else ""


def _sha256_hex(data: bytes) -> str:
    """计算字节内容 SHA-256 小写十六进制摘要。"""
    return hashlib.sha256(data).hexdigest()
