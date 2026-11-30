# 调度领域 Schema 字段说明

> 领域：`schedule`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`specs/schedule/schedule-spec.md`](../../specs/schedule/schedule-spec.md)

## 1. 文件清单

| Schema 文件 | 用途 |
|---|---|
| `task-schedule.schema.json` | 调度定义和任务模板 |
| `task-schedule-state.schema.json` | 调度运行时状态 |
| `task-schedule-run.schema.json` | 一次调度触发与 任务 关联 |

## 2. `task-schedule.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `schedule_id` | string（identifier） | 是 | 调度标识 |
| `contract_version` | string | 是 | 契约版本 |
| `name` | string | 否 | 调度名称 |
| `schedule_type` | enum | 是 | `ONE_TIME` / `DELAYED` / `INTERVAL` / `CRON` |
| `enabled` | boolean | 是 | 是否启用 |
| `timezone` | string | 否 | IANA 时区，默认 UTC |
| `run_at` | date-time | ONE_TIME 必填 | 执行时间 |
| `delay_ms` | integer ≥0 | DELAYED 必填 | 延迟毫秒 |
| `interval_ms` | integer ≥1 | INTERVAL 必填 | 固定间隔毫秒 |
| `cron_expression` | string | CRON 必填 | Cron 表达式 |
| `starts_at` / `ends_at` | date-time | 否 | 生效窗口 |
| `max_runs` | integer ≥1 | 否 | 最大触发次数 |
| `task_template` | object | 是 | 任务模板；必填 `task_type`、`task_input`、`timeout_ms` |
| `task_template.priority` | integer 0-100 | 否 | 任务优先级 |
| `task_template.required_capabilities` | array<能力要求> | 否 | 能力要求 |
| `created_at` | date-time | 是 | 创建时间 |
| `updated_at` | date-time | 否 | 更新时间 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

## 3. `task-schedule-state.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `schedule_id` | string（identifier） | 是 | 调度标识 |
| `schedule_status` | enum | 是 | `ENABLED` / `PAUSED` / `COMPLETED` / `CANCELLED` / `FAILED` |
| `next_run_at` / `last_run_at` | date-time | 否 | 下次/最近触发时间 |
| `run_count` | integer ≥0 | 是 | 已触发次数 |
| `last_task_id` | string（identifier） | 否 | 最近创建的 任务 |
| `failure_reason` | string | 否 | 调度失败原因 |
| `updated_at` | date-time | 是 | 更新时间 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

## 4. `task-schedule-run.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `run_id` | string（identifier） | 是 | 触发标识 |
| `schedule_id` | string（identifier） | 是 | 调度标识 |
| `task_id` | string（identifier） | TRIGGERED/SUCCEEDED/FAILED 时必填 | 创建的 任务；SKIPPED 时可为空 |
| `scheduled_for` | date-time | 是 | 计划触发时间 |
| `triggered_at` | date-time | 是 | 实际触发时间 |
| `run_status` | enum | 是 | `TRIGGERED` / `SKIPPED` / `SUCCEEDED` / `FAILED` |
| `failure_reason` | string | 否 | 失败原因 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

## 5. 约束

1. 同一 Schedule 同一计划时间不得重复触发。
2. `PAUSED` 期间不产生新 任务。
3. Schedule 定义由 NeoFlow 授权，NeoTask 只执行计时和触发。
4. Cron 表达式和时区必须校验；非法值拒绝创建。
5. 单次 任务 失败不自动把 Schedule 置为 `FAILED`。
