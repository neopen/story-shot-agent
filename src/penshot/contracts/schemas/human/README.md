# 人工介入领域 Schema 字段说明

> 领域：`human`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`specs/human/human-spec.md`](../../specs/human/human-spec.md)

## 1. 文件清单

| Schema 文件 | 用途 |
|---|---|
| `human-interaction.schema.json` | 待处理的人工介入请求 |
| `human-interaction-submission.schema.json` | 人工提交结果 |

## 2. `human-interaction.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `interaction_id` | string（identifier） | 是 | 人工介入标识 |
| `execution_id` | string（identifier） | 是 | 所属执行 |
| `assignment_id` | string（identifier） | 是 | 发起时的授权 |
| `checkpoint_id` | string（identifier） | 否 | 等待前保存的检查点 |
| `interaction_type` | enum | 是 | 交互类型 |
| `prompt` | string ≤8192 | 是 | 请求人工处理的内容 |
| `interaction_status` | enum | 是 | 当前状态 |
| `requested_at` | date-time | 是 | 请求时间 |
| `deadline_at` | date-time | 否 | 截止时间 |
| `requested_by` | 参与者引用 | 否 | 请求方 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

`interaction_type` 取值：`APPROVAL`、`INPUT`、`CHOICE`、`CONFIRMATION`、`OTHER`。

`interaction_status` 取值：`PENDING`、`SUBMITTED`、`EXPIRED`、`CANCELLED`。

## 3. `human-interaction-submission.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `interaction_id` | string（identifier） | 是 | 对应交互 |
| `submission_id` | string（identifier） | 是 | 提交标识 |
| `submitted_by` | 参与者引用 | 是 | 提交者 |
| `submission_type` | enum | 是 | 提交类型 |
| `payload` | object | 是 | 结构化提交内容 |
| `submitted_at` | date-time | 是 | 提交时间 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

`submission_type` 取值：`APPROVAL`、`INPUT`、`CHOICE`、`CANCELLATION`。

## 4. 约束

1. 只有 `PENDING` 状态的 Interaction 接受 Submission。
2. 等待人工期间不得占用 Worker。
3. 提交后恢复必须使用新的 执行授权、租约 和 FencingToken。
4. payload 不得包含长期凭证或未授权个人数据。
