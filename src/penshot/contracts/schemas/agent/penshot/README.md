# PenShot Agent 专属契约（预留）

> 领域：`agent` → 子命名空间 `penshot`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 上级约定：[`schemas/agent/README.md`](../README.md)  
> 依赖治理：[`docs/governance/schema-dependency-governance.md`](../../../docs/governance/schema-dependency-governance.md)

## 1. 目录职责

本目录只存放 **PenShot 专属**且需要跨进程、跨语言或跨版本发布的公开契约，例如：

- PenShot 对外任务请求/响应；
- PenShot 专属领域结果（如 `continuity-report`、高级分析结果）；
- PenShot 与其他 Agent 的 handoff 载荷。

跨 Agent 共享的业务产物（Script、Storyboard、Shot、Prompt、媒体资源等）**不属于本目录**，应放在中立产物域（如 `schemas/production/`），避免下游依赖 PenShot 命名空间。

## 2. internal 子目录

`internal/` 仅用于确实需要发布、但只允许 PenShot 自己引用的契约（例如跨运行时适配的内部消息）。

规则：

1. 外部组件不得 `$ref` `schemas/agent/penshot/internal/` 下的任何 Schema。
2. 需要对外暴露时，必须提升为本目录下的正式契约，而不是让外部直接引用 `internal/`。
3. 仅在同一进程内使用的 DTO 默认保留在 Agent 仓库（如 `penshot-community/src/penshot/engine/contracts/`），不进入共享契约仓库。

## 3. 命名与登记

- 文件名：`lower-kebab-case.schema.json`。
- `$id`：`https://contracts.helpenx.com/schemas/agent/penshot/<file>.schema.json`。
- 新增文件必须同步：
  - 本 README 的清单；
  - `schemas/index.json`；
  - `specs/contract-registry.md`；
  - `examples/agent/penshot/` 与 `tests/fixtures/invalid/`；
  - `scripts/validate_contracts.py` 的两个映射表。

## 4. 依赖规则

1. 本目录可以 `$ref` `common`、`engine`、`step`、`plugin`、`production`、`resource`、`error`、`event` 等中立域。
2. 任何中立域 Schema 不得 `$ref` 本目录，防止反向耦合与循环依赖。
3. 同一对象被第二个 Agent 消费时，必须上移到中立域。

## 5. 当前内容

| Schema | 用途 |
|---|---|
| `continuity-report.schema.json` | PenShot 专业版高级连续性分析报告 |
| `quality-report.schema.json` | PenShot 专业版质量评审报告（维度评分与结论分离） |
| `collaboration-plan.schema.json` | Coordinator 生成的多 Worker 协作计划 |
| `worker-task.schema.json` | Worker 任务（依赖、约束、目标 Agent） |
| `worker-result.schema.json` | Worker 执行结果（失败显式标记） |
| `collaboration-result.schema.json` | 协作汇总（部分失败标记 PARTIAL） |
| `long-script-report.schema.json` | 长剧本分段解析与跨章节统计报告 |

两份契约由 penshot-pro 实现，社区版提供的 `validate_contract` 复用同一 Schema。
