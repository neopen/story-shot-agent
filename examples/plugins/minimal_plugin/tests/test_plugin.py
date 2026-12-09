"""模板插件的一致性测试。"""

from __future__ import annotations

from example_plugin.plugin import ExamplePlugin

from penshot.plugins import validate_plugin


def test_template_plugin_passes_conformance() -> None:
    """模板必须通过公共 SPI 一致性检查。"""
    validate_plugin(
        ExamplePlugin(),
        expected_plugin_id="example.penshot-plugin",
        granted_permissions={"storage.read", "storage.write"},
        resolve_ports=True,
    )
