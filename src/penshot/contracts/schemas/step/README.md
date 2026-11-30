# 步骤执行领域 Schema 字段说明

> 领域：`step`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`step-spec.md`](../../specs/step/step-spec.md)

## 1. 目录职责

`schemas/step/` 定义步骤定义、步骤实例与步骤结果。调度、并发、Checkpoint 与恢复语义见 `PENSHOT-ENGINE-002`。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 |
|---|---|---|
| `step-definition.schema.json` | 步骤定义 | 不可变步骤定义与重试策略 |
| `step-instance.schema.json` | 步骤实例 | 执行中的步骤状态与尝试次数 |
| `step-result.schema.json` | 步骤结果 | 单步骤终态输出 |

## 3. 关键约束

- `step-definition.step_type`：`FUNCTION`、`LLM`、`TOOL`、`CONDITION`、`TRANSFORM`、`VALIDATION`、`SUB_AGENT`、`WAIT`、`TERMINAL`。
- `step-instance.status` 为十五态，含 `BLOCKED`、`SCHEDULED`、`RETRYING`、`COMPENSATING`、`COMPENSATED`。
- 重试共享同一 `step_instance`，`attempt_count` 递增；不得创建新逻辑步骤。
- `step-result.status` 为终态，`SUCCEEDED` 只能在状态提交成功后产生。

## 4. 引用关系

标识符引用 `../common/identifier.schema.json`；错误引用 `../error/error.schema.json`；进度与事件由 `engine` 域承载。

## 5. 相关规范

- `specs/step/step-spec.md`
- `specs/engine/engine-spec.md`
- `specs/contract-registry.md`
