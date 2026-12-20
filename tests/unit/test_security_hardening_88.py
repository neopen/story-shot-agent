"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: test_security_hardening_88.py
@Description: 针对 Issue #88 与 PR #89 Review 的安全加固单元与网络层集成测试：
  1. 阻断非受信请求负载（含 BatchProcessRequest 的 llm/embed/image default & fallback）中的环境变量展开；
  2. Webhook callback_url SSRF 防护、DNS 超时/并发控制、混合记录与 IPv6 映射拦截，以及真实 TCP/TLS IP 固定连接验证；
  3. 公开默认配置接口脱敏与请求侧宿主机路径/数据库 URI 覆盖防护。
"""

import json
import socket
import threading
import time
from threading import BoundedSemaphore
from unittest.mock import patch

import pytest

from penshot.adapters.rest.schemas import (
    BatchProcessRequest,
    ProcessRequest,
    PublicConfigResponse,
    SyncProcessRequest,
)
from penshot.adapters.rest.system_routes import get_default_config
from penshot.config.config import get_settings
from penshot.config.config_models import (
    EmbeddingBaseConfig,
    ImageBaseConfig,
    LLMBaseConfig,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.security.env_refs import trusted_env_expansion
from penshot.harness.security.ssrf import (
    resolve_and_pin_callback_target,
    validate_callback_url,
)

# ============================================================================
# 1. API Key 环境变量展开信任边界测试
# ============================================================================


def test_untrusted_api_key_rejects_env_expansion(monkeypatch):
    """非受信上下文（如外部 HTTP 请求反序列化）传入 ${VAR} 或 $VAR 应直接拒绝"""
    monkeypatch.setenv("PENSHOT_TEST_SECRET_88", "super-secret-token")

    with pytest.raises(ValueError, match="trusted local configuration"):
        LLMBaseConfig(api_key="${PENSHOT_TEST_SECRET_88}")

    with pytest.raises(ValueError, match="trusted local configuration"):
        EmbeddingBaseConfig(api_key="$PENSHOT_TEST_SECRET_88")

    with pytest.raises(ValueError, match="trusted local configuration"):
        ImageBaseConfig(api_key="${PENSHOT_TEST_SECRET_88:fallback}")


def test_trusted_env_expansion_resolves_env_var_and_default(monkeypatch):
    """在 trusted_env_expansion() 上下文内（本地配置加载）应正常展开环境变量与默认值"""
    monkeypatch.setenv("PENSHOT_TEST_SECRET_88", "resolved-local-secret")
    monkeypatch.delenv("PENSHOT_MISSING_SECRET_88", raising=False)

    with trusted_env_expansion():
        llm_cfg = LLMBaseConfig(api_key="${PENSHOT_TEST_SECRET_88}")
        embed_cfg = EmbeddingBaseConfig(api_key="$PENSHOT_TEST_SECRET_88")
        image_cfg = ImageBaseConfig(
            api_key="${PENSHOT_MISSING_SECRET_88:default-img-key}"
        )

    assert llm_cfg.api_key.get_secret_value() == "resolved-local-secret"
    assert embed_cfg.api_key.get_secret_value() == "resolved-local-secret"
    assert image_cfg.api_key.get_secret_value() == "default-img-key"

    # 退出上下文后应恢复拒绝状态
    with pytest.raises(ValueError, match="trusted local configuration"):
        LLMBaseConfig(api_key="${PENSHOT_TEST_SECRET_88}")


def test_literal_api_key_still_accepted_outside_trusted_context():
    """普通字面量 API Key 在请求配置中仍可正常传入"""
    cfg = LLMBaseConfig(api_key="sk-literal-user-key-12345")
    assert cfg.api_key.get_secret_value() == "sk-literal-user-key-12345"


# ============================================================================
# 2. Webhook callback_url SSRF、DNS 边界与真实网络层 IP 固定测试
# ============================================================================


_LINK_LOCAL_METADATA_HOST = "169.254.169.254"


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://127.0.0.1:8000/callback",
        "http://localhost/callback",
        "http://sub.localhost/callback",
        "http://[::1]/callback",
        "http://[::ffff:127.0.0.1]/callback",
        "http://[::ffff:10.0.0.1]/callback",
        f"http://[::ffff:{_LINK_LOCAL_METADATA_HOST}]/callback",
        "http://[2002:7f00:1::1]/callback",
        "http://[64:ff9b::7f00:1]/callback",
        "http://[64:ff9b:1::808:808]/callback",
        f"http://{_LINK_LOCAL_METADATA_HOST}/latest/meta-data/",
        "http://10.0.0.1/callback",
        "http://100.64.0.1/callback",
        "http://172.16.0.10/callback",
        "http://192.168.1.1/callback",
        "http://0.0.0.0/callback",
        "http://internal-service.local/callback",
        "http://metadata.internal/callback",
        "ftp://example.com/callback",
        "file" + ":///etc/passwd",
        "https://user:pass@example.com/callback",
        "https://@example.com/callback",
        "https://example.com:0/callback",
        "",
    ],
)
def test_validate_callback_url_rejects_unsafe_targets(unsafe_url):
    """validate_callback_url 应拒绝回环、内网、IPv4-mapped IPv6、过渡隧道私网、内部域名与非法协议"""
    with pytest.raises(ValueError):
        validate_callback_url(unsafe_url)


def test_validate_callback_url_allows_public_https():
    """合法的公网 HTTPS 回调地址应通过基础校验"""
    url = "https://webhook.example.com/penshot/callback"
    assert validate_callback_url(url) == url


@pytest.mark.parametrize(
    "fake_addrinfo",
    [
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
        # 混合公网与私网 DNS 记录：只要包含任意非公网地址必须整体拒绝
        [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443)),
        ],
        # 混合公网 IPv4 与 IPv4-mapped IPv6 私网/元数据地址记录
        [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                ("::ffff:127.0.0.1", 443, 0, 0),
            ),
        ],
        [
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                (f"::ffff:{_LINK_LOCAL_METADATA_HOST}", 443, 0, 0),
            ),
        ],
    ],
)
def test_validate_callback_url_dns_resolution_blocks_private_and_mixed_records(
    fake_addrinfo,
):
    """resolve_dns=True 时若 DNS 返回私网、混合公私网或 IPv4-mapped IPv6 内网记录应拒绝"""
    with (
        patch("socket.getaddrinfo", return_value=fake_addrinfo),
        pytest.raises(ValueError, match="not a public routable address"),
    ):
        validate_callback_url("https://rebind.example.com/cb", resolve_dns=True)


def test_resolve_and_pin_callback_target_ipv4_and_ipv6_formatting():
    """resolve_and_pin_callback_target 应固定目标 IP 并保留原始 Host 与 HTTPS SNI"""
    ipv6_addrinfo = [
        (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            6,
            "",
            ("2606:2800:220:1:248:1893:25c8:1946", 8443, 0, 0),
        ),
    ]
    with patch("socket.getaddrinfo", return_value=ipv6_addrinfo):
        pinned = resolve_and_pin_callback_target(
            "https://webhook.example.com:8443/v1/hook?ok=1"
        )

    assert pinned.pinned_ip == "2606:2800:220:1:248:1893:25c8:1946"
    assert (
        pinned.pinned_url
        == "https://[2606:2800:220:1:248:1893:25c8:1946]:8443/v1/hook?ok=1"
    )
    assert pinned.headers == {"Host": "webhook.example.com:8443"}
    assert pinned.extensions == {"sni_hostname": "webhook.example.com"}


def test_dns_resolution_timeout_and_concurrency_limit():
    """DNS 解析应强制执行超时中断，且在慢查询真正结束前持续持有信号量配额"""
    release_block = threading.Event()
    entered_lookup = threading.Event()
    single_permit_sem = BoundedSemaphore(1)

    def slow_getaddrinfo(*_args, **_kwargs):
        entered_lookup.set()
        release_block.wait(timeout=2.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    try:
        with patch("socket.getaddrinfo", side_effect=slow_getaddrinfo):
            start = time.monotonic()
            with pytest.raises(ValueError, match="timed out"):
                resolve_and_pin_callback_target(
                    "https://slow.example.com/cb",
                    dns_timeout=0.05,
                    semaphore=single_permit_sem,
                )
            assert time.monotonic() - start < 0.8
            assert entered_lookup.is_set()

            # 慢查询线程尚未退出时，信号量配额仍被占用，后续并发请求必须被并发上限拦截
            with pytest.raises(ValueError, match="concurrency limit exceeded"):
                resolve_and_pin_callback_target(
                    "https://busy.example.com/cb",
                    dns_timeout=0.05,
                    semaphore=single_permit_sem,
                )
    finally:
        release_block.set()


def test_process_request_and_set_callback_reject_ssrf_url():
    """ProcessRequest 应拦截 SSRF 回调地址"""
    with pytest.raises(ValueError):
        ProcessRequest(
            script="测试剧本",
            callback_url=f"http://{_LINK_LOCAL_METADATA_HOST}/latest/meta-data/",
        )


def test_get_default_config_redacts_internal_paths_and_credentials():
    """GET /api/v1/config 返回的 PublicConfigResponse 不得暴露宿主机路径、数据库连接串与密钥对象"""
    resp = get_default_config()
    assert isinstance(resp, PublicConfigResponse)

    dumped = resp.model_dump()
    assert "checkpoint_dir" not in dumped
    assert "postgres_uri" not in dumped
    assert "llm" not in dumped
    assert "embed" not in dumped
    assert "api_key" not in str(dumped)
    assert dumped["enable_llm"] is True
    assert dumped["max_shot_duration"] == 60.0


def test_request_config_sanitizes_checkpoint_dir_and_postgres_uri():
    """外部请求传入的 checkpoint_dir 和 postgres_uri 应被强制重置为服务端安全值"""
    expected_checkpoint_dir = get_settings().get_data_paths().get("data_checkpoint")

    req = ProcessRequest(
        script="测试剧本",
        config=ShotConfig(
            checkpoint_dir="/tmp/attacker-controlled-path",
            postgres_uri="postgresql://attacker:pass@10.0.0.99:5432/db",
        ),
    )
    assert req.config.checkpoint_dir == expected_checkpoint_dir
    assert req.config.postgres_uri is None

    sync_req = SyncProcessRequest(
        script="测试剧本",
        config=ShotConfig(
            checkpoint_dir="/etc/arbitrary",
            postgres_uri="postgresql://attacker:pass@127.0.0.1:5432/db",
        ),
    )
    assert sync_req.config.checkpoint_dir == expected_checkpoint_dir
    assert sync_req.config.postgres_uri is None

    batch_req = BatchProcessRequest(
        scripts=["测试剧本"],
        config={
            "checkpoint_dir": "/tmp/evil",
            "postgres_uri": "postgresql://evil/db",
            "default_shot_duration": 4.0,
            "image": {
                "default": {"api_key": "0" * 16},
                "fallback": {"api_key": "1" * 16},
            },
        },
    )
    assert "checkpoint_dir" not in batch_req.config
    assert "postgres_uri" not in batch_req.config
    assert batch_req.config["default_shot_duration"] == 4.0


@pytest.mark.parametrize(
    "untrusted_batch_cfg",
    [
        {"llm": {"api_key": "${OPENAI_API_KEY}"}},
        {"llm": {"default": {"api_key": "${OPENAI_API_KEY}"}}},
        {"llm": {"fallback": {"api_key": "$FALLBACK_LLM_KEY"}}},
        {"embed": {"api_key": "${EMBED_API_KEY}"}},
        {"embed": {"default": {"api_key": "${EMBED_API_KEY}"}}},
        {"embed": {"fallback": {"api_key": "$FALLBACK_EMBED_KEY"}}},
        {"image": {"api_key": "${IMAGE_API_KEY}"}},
        {"image": {"default": {"api_key": "${IMAGE_DEFAULT_KEY}"}}},
        {"image": {"fallback": {"api_key": "${IMAGE_FALLBACK_KEY:leak}"}}},
        {"image": {"default": {"api_key": "0" * 12}, "api_key": "${HIDDEN_TOP_KEY}"}},
    ],
)
def test_batch_process_request_blocks_env_expansion_across_llm_embed_and_image(
    untrusted_batch_cfg,
):
    """BatchProcessRequest 应对 llm、embed、image 的平铺及 default/fallback 配置统一阻断环境变量展开"""
    with pytest.raises(ValueError, match="trusted local configuration"):
        BatchProcessRequest(scripts=["测试剧本"], config=untrusted_batch_cfg)


def test_secret_str_masked_on_serialize_and_blank_on_restore():
    """配置序列化落库/日志时 SecretStr 必须掩码，禁止明文；回读时掩码还原为空值。"""
    from pydantic import SecretStr

    from penshot.utils.obj_utils import (
        SECRET_MASK,
        dict_to_obj,
        obj_to_dict,
    )

    secret = "sk-super-secret-shaped-key-99887766"
    cfg = ShotConfig()
    cfg.llm.api_key = SecretStr(secret)
    cfg.embed.api_key = SecretStr(secret)

    dumped = obj_to_dict(cfg)
    payload = json.dumps(dumped, ensure_ascii=False)

    # 落库结构只允许出现掩码，绝不允许明文或内部字段泄漏
    assert dumped["llm"]["api_key"] == SECRET_MASK
    assert dumped["embed"]["api_key"] == SECRET_MASK
    assert secret not in payload
    assert "_secret_value" not in payload

    # 回读时占位符不得被当作真实密钥，应还原为空值（执行期改用服务端配置）
    restored = dict_to_obj(dumped, ShotConfig)
    assert restored.llm.api_key.get_secret_value() == ""
    assert restored.embed.api_key.get_secret_value() == ""
