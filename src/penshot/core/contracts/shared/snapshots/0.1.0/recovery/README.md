# 检查点与恢复领域 Schema 字段说明

> 领域：`recovery`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`specs/recovery/recovery-spec.md`](../../specs/recovery/recovery-spec.md)

## 1. 文件清单

| Schema 文件 | 用途 |
|---|---|
| `checkpoint.schema.json` | 可恢复的执行状态引用 |
| `recovery-record.schema.json` | 恢复决策与授权代际变化记录 |

## 2. `checkpoint.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `checkpoint_id` | string（identifier） | 是 | 检查点标识 |
| `execution_id` | string（identifier） | 是 | 所属执行 |
| `assignment_id` | string（identifier） | 是 | 产生检查点的授权 |
| `fencing_token` | integer ≥1 | 是 | 检查点对应的执行代际 |
| `sequence` | integer ≥1 | 是 | 执行内单调递增序号 |
| `state_version` | integer ≥0 | 是 | 状态版本 |
| `resource` | 资源引用 | 是 | 检查点内容位置 |
| `created_at` | date-time | 是 | 创建时间 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

## 3. `recovery-record.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `recovery_id` | string（identifier） | 是 | 恢复记录标识 |
| `execution_id` | string（identifier） | 是 | 关联执行 |
| `node_execution_id` | string（identifier） | 是 | 关联节点执行 |
| `reason` | enum | 是 | 恢复原因 |
| `recovery_status` | enum | 是 | 恢复状态 |
| `previous_assignment_id` | string（identifier） | 是 | 原授权 |
| `new_assignment_id` | string（identifier） | 完成时必填 | 新授权 |
| `previous_worker_instance_id` | string（identifier） | 否 | 原 Worker 实例 |
| `new_worker_instance_id` | string（identifier） | 否 | 新 Worker 实例 |
| `checkpoint_id` | string（identifier） | 否 | 使用的检查点 |
| `previous_fencing_token` | integer ≥1 | 是 | 原执行代际 |
| `new_fencing_token` | integer ≥1 | 完成时必填 | 新执行代际 |
| `created_at` | date-time | 是 | 创建时间 |
| `completed_at` | date-time | 完成时必填 | 完成时间 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

`reason` 取值：`WORKER_UNREACHABLE`、`LEASE_EXPIRED`、`ASSIGNMENT_TIMEOUT`、`EXECUTION_TIMEOUT`、`CHECKPOINT_UNAVAILABLE`、`MANUAL`、`OTHER`。

`recovery_status` 取值：`PLANNED`、`IN_PROGRESS`、`COMPLETED`、`FAILED`、`ABORTED`。

## 4. 约束

1. 检查点 只引用状态，不内嵌完整业务数据。
2. 恢复记录不得改写既有执行结果。
3. `COMPLETED` 恢复记录必须包含新 执行授权、新 FencingToken 和完成时间。
4. 旧 FencingToken 的结果不得覆盖新代际状态。
