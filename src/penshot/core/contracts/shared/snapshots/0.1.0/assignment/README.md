# 执行授权领域 Schema 字段说明

> 领域：`assignment`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`specs/assignment/assignment-spec.md`](../../specs/assignment/assignment-spec.md)

## 1. 文件清单

| Schema 文件 | 用途 |
|---|---|
| `assignment.schema.json` | NeoFlow 下发的执行授权 |
| `assignment-acknowledgement.schema.json` | NeoTask 的接受或拒绝 |
| `lease.schema.json` | 与授权绑定的时间租约和 FencingToken |

## 2. `assignment.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `assignment_id` | string（identifier） | 是 | 执行授权唯一标识 |
| `contract_version` | string | 是 | 数据遵循的契约版本 |
| `workflow_run_id` | string（identifier） | 是 | 工作流运行实例 |
| `node_id` | string（identifier） | 是 | 工作流节点定义 |
| `node_execution_id` | string（identifier） | 是 | 节点执行实例，也是 FencingToken 作用域 |
| `task_id` | string（identifier） | 是 | 逻辑任务 |
| `execution_id` | string（identifier） | 是 | 执行实例 |
| `agent_id` | string（identifier） | 是 | 目标 Agent |
| `agent_version` | string | 是 | 目标 Agent 版本 |
| `capability_requirements` | array<能力要求> | 否 | 目标实例必须满足的能力 |
| `target` | object | 是 | 目标 Worker / Worker 实例 / NeoTask Instance |
| `lease` | 租约 | 是 | 与授权绑定的租约 |
| `priority` | integer 0-100 | 否 | 调度优先级 |
| `attempt` | integer ≥1 | 是 | 执行尝试次数 |
| `dispatched_at` | date-time | 是 | 下发时间 |
| `accept_deadline_at` | date-time | 是 | 接受截止时间 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

`target` 必填 `worker_id`、`worker_instance_id`；`neotask_instance_id` 可选。

## 3. `assignment-acknowledgement.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `assignment_id` | string（identifier） | 是 | 对应授权 |
| `acknowledged_at` | date-time | 是 | 确认时间 |
| `status` | enum `ACCEPTED` / `REJECTED` | 是 | 接受或拒绝 |
| `worker_instance_id` | string（identifier） | 是 | 确认的 Worker 实例 |
| `fencing_token` | integer ≥1 | 是 | 确认的授权代际 |
| `rejection_code` | string | 拒绝时必填 | 稳定拒绝码 |
| `rejection_message` | string | 否 | 可读拒绝说明 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

## 4. `lease.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `lease_id` | string（identifier） | 是 | 租约标识 |
| `assignment_id` | string（identifier） | 是 | 绑定的授权 |
| `fencing_token` | integer ≥1 | 是 | 单调递增执行代际 |
| `lease_status` | enum `ACTIVE` / `EXPIRED` / `REVOKED` | 是 | 租约状态 |
| `owner` | object | 是 | 租约持有者；必填 `worker_id`、`worker_instance_id` |
| `issued_at` | date-time | 是 | 签发时间 |
| `expires_at` | date-time | 是 | 到期时间 |
| `renew_count` | integer ≥0 | 是 | 续租次数 |

## 5. 约束

1. 同一 `node_execution_id` 的 FencingToken 必须单调递增。
2. 过期或撤销的 租约 不得继续用于执行或提交结果。
3. Acknowledgement 不等同于执行完成。
4. 重复投递和重复 ACK 必须具备幂等行为。
