# 引擎执行领域 Schema 字段说明

> 领域：`engine`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`engine-spec.md`](../../specs/engine/engine-spec.md)

## 1. 目录职责

`schemas/engine/` 定义专业 Agent 内部执行引擎的公共数据结构。协议语义见对应 Spec；字段结构以 JSON Schema 为准。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 |
|---|---|---|
| `engine-descriptor.schema.json` | 引擎描述符 | 引擎自描述、契约版本与能力 |
| `engine-task-request.schema.json` | 引擎任务请求 | Application 提交任务 |
| `engine-execution.schema.json` | 引擎执行实例 | 九态执行状态 |
| `engine-execution-result.schema.json` | 引擎执行结果 | 结果、错误与产物引用 |
| `engine-execution-event.schema.json` | 引擎执行事件 | 进度、阶段与步骤事件 |

## 3. 关键约束

- `engine-execution.status` 只允许：`PENDING`、`INITIALIZING`、`RUNNING`、`WAITING`、`CANCELLING`、`CANCELLED`、`SUCCEEDED`、`FAILED`、`TIMED_OUT`。
- `engine-execution-result.status` 允许 `PARTIALLY_SUCCEEDED`，它只是业务结果状态，不是生命周期状态。
- `engine-execution-event.event_type` 必须以 `task.`、`execution.`、`step.`、`stage.`、`warning.` 开头。
- 与平台层 `execution` 域不是同一对象，禁止混用 ID 与状态。

## 4. 引用关系

- 标识符：`../common/identifier.schema.json`
- 追踪上下文：`../common/correlation-context.schema.json`
- 错误：`../error/error.schema.json`
- 产物：`../resource/resource-reference.schema.json`

## 5. 相关规范

- `specs/engine/engine-spec.md`
- `specs/contract-registry.md`
- `specs/README.md`
