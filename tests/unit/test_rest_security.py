"""REST 安全加固回归测试。"""

from __future__ import annotations

from unittest.mock import Mock

from fastapi.testclient import TestClient

from penshot.adapters.rest.application import create_app
from penshot.config.config import Settings, use_settings
from penshot.config.config_models import APIConfig


def test_wildcard_cors_does_not_allow_credentials(monkeypatch) -> None:
    """通配来源必须关闭凭证，避免任意站点携带会话访问服务端。"""
    monkeypatch.setenv("APP_CORS", "*")
    client = TestClient(create_app(task_factory=object()))

    response = client.options(
        "/api/v1/storyboard",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.headers.get("access-control-allow-origin") == "*"
    assert response.headers.get("access-control-allow-credentials") != "true"


def test_explicit_cors_origins_read_from_settings(monkeypatch) -> None:
    """未设置 APP_CORS 时使用 Settings 中的来源清单并允许凭证。"""
    monkeypatch.delenv("APP_CORS", raising=False)
    settings = Settings(
        api=APIConfig(cors_origins=["http://a.example", "http://b.example"])
    )
    with use_settings(settings):
        client = TestClient(create_app(task_factory=object()))
        response = client.options(
            "/api/v1/storyboard",
            headers={
                "Origin": "http://a.example",
                "Access-Control-Request-Method": "POST",
            },
        )

    assert response.headers.get("access-control-allow-origin") == "http://a.example"
    assert response.headers.get("access-control-allow-credentials") == "true"


def test_internal_error_response_does_not_leak_exception_message() -> None:
    """500 响应只返回通用文案，内部异常仅写入日志。"""
    factory = Mock()
    factory.submit.side_effect = RuntimeError("secret-token-123")
    client = TestClient(create_app(task_factory=factory), raise_server_exceptions=False)

    response = client.post("/api/v1/storyboard", json={"script": "测试剧本内容"})

    assert response.status_code == 500
    assert "secret-token-123" not in response.text
    assert "内部服务器错误" in response.json()["error"]["message"]


def test_full_jump_exception_handler_does_not_leak_message() -> None:
    """未处理异常由全局处理器兜底时同样脱敏。"""
    app = create_app(task_factory=object())

    @app.get("/__boom__")
    def boom() -> None:
        raise RuntimeError("db-password-leak")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/__boom__")

    assert response.status_code == 500
    assert "db-password-leak" not in response.text
    assert response.json()["error"]["message"] == "内部服务器错误"
