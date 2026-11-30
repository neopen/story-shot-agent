# PenShot 文档

本文档站面向 PenShot Community 用户、插件开发者和贡献者。当前实现以源码、测试和 `pyproject.toml` 为准；历史分析资料只用于背景参考。

## 架构与规范

- [Community 架构规范](PENSHOT-ARCH-COMMUNITY-001.md)
- [Professional 架构规范](PENSHOT-ARCH-PRO-001.md)
- [全局架构设计规范](PenShot%20全局架构设计规范.md)
- [仓库现状审查与架构改造建议](PenShot%20仓库现状审查与架构改造建议.md)

## 使用指南

- [快速开始](../README.md#快速开始)
- [资产提示词与下游接入](api/资产交接与下游接入.md)
- [贡献指南](../CONTRIBUTING.md)
- [安全策略](../SECURITY.md)

## 安装方式

```bash
pip install penshot
```

可选能力：

```bash
pip install "penshot[llm]"
pip install "penshot[rest]"
pip install "penshot[task]"
pip install "penshot[workflow]"
pip install "penshot[redis]"
```

## 公共入口

```python
import penshot

film_plan = penshot.plan("一段短剧本")
```

`penshot.plan()` 是社区版同步规划入口。REST、MCP、CLI 和任务式 SDK 复用同一个 Application Use Case。

## 版本与兼容性

- Python 包版本遵循语义化版本。
- `FilmPlan` Schema 版本与 Python 包版本分离。
- Plugin SPI 单独维护兼容范围。
- Community 公共 API 的破坏性变更必须有明确版本号和弃用周期。

## 历史资料

`docs/testing/` 中的历史评审报告用于说明演进背景，不代表当前能力或测试结果。
