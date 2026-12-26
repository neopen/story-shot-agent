"""PenShot 共享契约包加载与校验测试。"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from penshot.core.schema import bundle as bundle_module
from penshot.core.schema.bundle import (
    DEFAULT_VERSION,
    ContractBundleError,
    has_bundled_contracts,
    load_contract_bundle,
    parse_bundle_archive,
    write_bundle,
)

REMOTE_SCHEMA_ID = "https://contracts.helpenx.com/schemas/test/remote.schema.json"


def _bundle_files(version: str) -> dict[str, bytes]:
    """构造最小可校验的契约包文件集合。"""
    schema = {
        "$id": REMOTE_SCHEMA_ID,
        "type": "object",
        "required": ["script_id"],
        "properties": {"script_id": {"type": "string"}},
        "additionalProperties": True,
    }
    profile = {
        "profile": "penshot",
        "contract_version": version,
        "schemas": ["schemas/test/remote.schema.json"],
    }
    manifest = {
        "name": "helpenx-shared-contracts",
        "version": version,
        "view": "community",
        "commit": "test",
        "profiles": ["penshot"],
        "schema_count": 1,
    }
    files = {
        "LICENSE": b"Apache-2.0\n",
        "README.md": b"# test bundle\n",
        "profiles/penshot.profile.json": json.dumps(profile).encode(),
        "publication-community.json": json.dumps(manifest).encode(),
        "schemas/test/remote.schema.json": json.dumps(schema).encode(),
    }
    checksum_names = (
        "README.md",
        "profiles/penshot.profile.json",
        "publication-community.json",
        "schemas/test/remote.schema.json",
    )
    files["SHA256SUMS"] = (
        "\n".join(
            f"{hashlib.sha256(files[name]).hexdigest()}  {name}"
            for name in checksum_names
        )
        + "\n"
    ).encode()
    return files


def _write_files(root: Path, files: Mapping[str, bytes]) -> None:
    """把测试契约文件写入指定目录。"""
    for name, content in files.items():
        target = root.joinpath(*name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _archive_bytes(
    version: str, files: Mapping[str, bytes], *, prefix: str | None = None
) -> bytes:
    """把测试契约文件封装为带版本前缀的 zip 归档。"""
    buffer = io.BytesIO()
    archive_prefix = prefix or f"helpenx-community-contracts-{version}/"
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(f"{archive_prefix}{name}", content)
    return buffer.getvalue()


class _BundleRequestHandler(BaseHTTPRequestHandler):
    """本地模拟 versions.json 与契约归档下载。"""

    version = ""
    archive = b""
    archive_sha256 = ""

    def do_GET(self) -> None:
        payload = self._payload()
        if payload is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _payload(self) -> bytes | None:
        if self.path == "/versions.json":
            document = {
                "latest": self.version,
                "versions": [
                    {
                        "version": self.version,
                        "tag": f"v{self.version}",
                        "archive": (
                            f"/v{self.version}/"
                            f"helpenx-community-contracts-{self.version}.zip"
                        ),
                        "archive_sha256": self.archive_sha256,
                    }
                ],
            }
            return json.dumps(document).encode()
        expected = f"/v{self.version}/helpenx-community-contracts-{self.version}.zip"
        return self.archive if self.path == expected else None

    def log_message(self, format: str, *args: object) -> None:
        """关闭测试 HTTP 服务日志输出。"""


def _start_bundle_server(
    version: str, archive: bytes, archive_sha256: str
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    """启动本地 HTTP 契约站点并返回服务与线程。"""
    handler = type(
        "_ConfiguredBundleHandler",
        (_BundleRequestHandler,),
        {
            "version": version,
            "archive": archive,
            "archive_sha256": archive_sha256,
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop_bundle_server(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    """停止本地 HTTP 契约站点。"""
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def test_parse_bundle_archive_validates_contents():
    """合法归档返回可查询 Schema 与画像的契约包。"""
    version = DEFAULT_VERSION
    archive = _archive_bytes(version, _bundle_files(version))
    bundle = parse_bundle_archive(version, archive)
    assert bundle.version == version
    assert bundle.archive_sha256 == hashlib.sha256(archive).hexdigest()
    assert bundle.schema_files() == ("schemas/test/remote.schema.json",)
    assert bundle.get_schema("test/remote.schema.json")["$id"] == REMOTE_SCHEMA_ID
    assert bundle.get_profile("penshot")["contract_version"] == version
    with pytest.raises(ContractBundleError):
        bundle.get_schema("../outside.schema.json")


def test_parse_bundle_archive_rejects_corrupted_file():
    """SHA256SUMS 与归档内容不一致时拒绝加载。"""
    version = DEFAULT_VERSION
    files = _bundle_files(version)
    files["schemas/test/remote.schema.json"] += b" "
    archive = _archive_bytes(version, files)
    with pytest.raises(ContractBundleError, match="checksum mismatch"):
        parse_bundle_archive(version, archive)


def test_parse_bundle_archive_rejects_unsafe_path():
    """归档中的路径穿越条目会被拒绝。"""
    version = DEFAULT_VERSION
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"helpenx-community-contracts-{version}/../evil.txt", b"evil")
    with pytest.raises(ContractBundleError):
        parse_bundle_archive(version, buffer.getvalue())


def test_load_contract_bundle_from_explicit_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """显式目录（参数或环境变量）优先级最高。"""
    version = DEFAULT_VERSION
    root = tmp_path / "contracts"
    _write_files(root, _bundle_files(version))

    direct = load_contract_bundle(directory=root)
    assert direct.version == version
    assert direct.source.startswith("explicit:")
    assert direct.get_profile("penshot")["contract_version"] == version

    monkeypatch.setenv("PENSHOT_CONTRACTS_DIR", str(root))
    from_env = load_contract_bundle()
    assert from_env.source.startswith("explicit:")
    assert from_env.schema_files() == direct.schema_files()


def test_remote_load_fetches_versions_and_uses_cache(tmp_path: Path):
    """无包内契约时从站点拉取，校验后缓存并可在离线时复用。"""
    version = DEFAULT_VERSION
    archive = _archive_bytes(version, _bundle_files(version))
    archive_sha = hashlib.sha256(archive).hexdigest()
    server, thread = _start_bundle_server(version, archive, archive_sha)
    base_url = f"http://127.0.0.1:{server.server_port}"
    cache_root = tmp_path / "cache"
    try:
        first = bundle_module._load_remote_cached_bundle(
            version=version,
            base_url=base_url,
            cache_dir=cache_root,
            timeout=5,
        )
    finally:
        _stop_bundle_server(server, thread)

    assert first.version == version
    assert first.source.startswith("cache:")
    assert first.get_profile("penshot")["contract_version"] == version
    cache_path = cache_root / f"v{version}"
    assert (cache_path / ".penshot-contracts.json").is_file()
    assert (cache_path / "schemas/test/remote.schema.json").is_file()

    second = bundle_module._load_remote_cached_bundle(
        version=version,
        base_url=base_url,
        cache_dir=cache_root,
        timeout=1,
    )
    assert second.source == first.source
    assert second.schema_files() == first.schema_files()


def test_remote_load_rejects_checksum_mismatch(tmp_path: Path):
    """versions.json 的归档摘要不匹配时拒绝加载。"""
    version = DEFAULT_VERSION
    archive = _archive_bytes(version, _bundle_files(version))
    server, thread = _start_bundle_server(version, archive, "0" * 64)
    try:
        with pytest.raises(ContractBundleError, match="checksum mismatch"):
            bundle_module._load_remote_cached_bundle(
                version=version,
                base_url=f"http://127.0.0.1:{server.server_port}",
                cache_dir=tmp_path / "cache",
                timeout=5,
            )
    finally:
        _stop_bundle_server(server, thread)


def test_load_contract_bundle_remote_fallback_uses_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """无包内契约时按环境变量从站点拉取并写入缓存。"""
    version = DEFAULT_VERSION
    archive = _archive_bytes(version, _bundle_files(version))
    archive_sha = hashlib.sha256(archive).hexdigest()
    server, thread = _start_bundle_server(version, archive, archive_sha)
    try:
        monkeypatch.setattr(bundle_module, "has_bundled_contracts", lambda: False)
        monkeypatch.delenv("PENSHOT_CONTRACTS_DIR", raising=False)
        monkeypatch.setenv(
            "PENSHOT_CONTRACTS_BASE_URL",
            f"http://127.0.0.1:{server.server_port}",
        )
        monkeypatch.setenv("PENSHOT_CONTRACTS_CACHE_DIR", str(tmp_path / "cache"))
        monkeypatch.setenv("PENSHOT_CONTRACTS_VERSION", version)
        bundle = load_contract_bundle(timeout=5)
    finally:
        _stop_bundle_server(server, thread)
    assert bundle.version == version
    assert bundle.source.startswith("cache:")
    assert bundle.get_profile("penshot")["contract_version"] == version


def test_write_bundle_preserves_placeholder(tmp_path: Path):
    """写入契约包保留占位文件并清理旧文件。"""
    version = DEFAULT_VERSION
    bundle = parse_bundle_archive(
        version, _archive_bytes(version, _bundle_files(version))
    )
    output = tmp_path / "bundle"
    output.mkdir()
    (output / "PLACEHOLDER.md").write_text("placeholder", encoding="utf-8")
    (output / "stale.txt").write_text("stale", encoding="utf-8")
    write_bundle(output, bundle, keep=("PLACEHOLDER.md",))
    assert (output / "PLACEHOLDER.md").is_file()
    assert not (output / "stale.txt").exists()
    assert (output / "schemas/test/remote.schema.json").is_file()


def test_bundled_contracts_load_when_generated(monkeypatch: pytest.MonkeyPatch):
    """构建期生成的包内契约可被直接加载。"""
    if not has_bundled_contracts():
        pytest.skip("bundled contracts are not generated")
    monkeypatch.delenv("PENSHOT_CONTRACTS_DIR", raising=False)
    bundle = load_contract_bundle()
    assert bundle.version == DEFAULT_VERSION
    assert bundle.source.startswith("package:")
    assert len(bundle.schema_files()) >= 1
    assert bundle.get_profile("penshot")["contract_version"] == DEFAULT_VERSION
