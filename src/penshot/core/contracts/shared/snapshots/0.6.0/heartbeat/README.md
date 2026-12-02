# 心跳领域 Schema 字段说明

> 领域：`heartbeat`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`heartbeat-spec.md`](../../specs/heartbeat/heartbeat-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/heartbeat/` 存放 HelpenX Shared Contracts 的心跳领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `heartbeat-acknowledgement.schema.json` | 心跳确认 | 对已接收心跳的确认。 | `https://contracts.helpenx.com/schemas/heartbeat/heartbeat-acknowledgement.schema.json` |
| `heartbeat.schema.json` | 心跳 | 语言无关的心跳消息。 | `https://contracts.helpenx.com/schemas/heartbeat/heartbeat.schema.json` |
| `worker-heartbeat.schema.json` | Worker 心跳 | NeoTask Worker 实例上报的心跳。 | `https://contracts.helpenx.com/schemas/heartbeat/worker-heartbeat.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `heartbeat-acknowledgement.schema.json`

- **Schema 标题**：心跳确认
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/heartbeat/heartbeat-acknowledgement.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`acknowledgement_id`, `heartbeat_id`, `worker_instance_id`, `sequence`, `acknowledgement_status`, `acknowledged_at`

**用途说明：** 对已接收心跳的确认。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `acknowledgement_id` | 心跳确认消息的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `heartbeat_id` | 一次心跳消息的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `sequence` | 同一主体或消息流中的序列号，用于识别重复或顺序。 | `integer` | 是 | 最小值：`1` |
| `acknowledgement_status` | 接收方对心跳处理结果的确认状态。 | `string` | 是 | 枚举：`RECEIVED`（已接收）；`REJECTED`（已拒绝） |
| `acknowledged_at` | 接收方生成确认结果的时间。 | `string` | 是 | 格式：`date-time` |
| `rejection_reason` | 拒绝处理的原因说明。 | `string` | 否 | 最大长度：`1024` |

### 3.2 `heartbeat.schema.json`

- **Schema 标题**：心跳
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/heartbeat/heartbeat.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`heartbeat_id`, `subject_type`, `subject_id`, `sequence`, `sent_at`

**用途说明：** 语言无关的心跳消息。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `heartbeat_id` | 一次心跳消息的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKER_INSTANCE`（Worker 实例主体） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `sequence` | 同一主体或消息流中的序列号，用于识别重复或顺序。 | `integer` | 是 | 最小值：`1` |
| `sent_at` | 发送方发出消息的时间。 | `string` | 是 | 格式：`date-time` |
| `observed_at` | 接收方观测或接收到消息的时间。 | `string` | 否 | 格式：`date-time` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |

### 3.3 `worker-heartbeat.schema.json`

- **Schema 标题**：Worker 心跳
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/heartbeat/worker-heartbeat.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`heartbeat_id`, `subject_type`, `subject_id`, `sequence`, `sent_at`, `worker_id`, `worker_instance_id`

**用途说明：** NeoTask Worker 实例上报的心跳。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `heartbeat_id` | 一次心跳消息的唯一标识。 | `$ref`：`heartbeat.schema.json#/properties/heartbeat_id` | 是 | 引用：`heartbeat.schema.json#/properties/heartbeat_id` |
| `subject_type` | 被引用或被操作对象的类型。 | `$ref`：`heartbeat.schema.json#/properties/subject_type` | 是 | 引用：`heartbeat.schema.json#/properties/subject_type` |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`heartbeat.schema.json#/properties/subject_id` | 是 | 引用：`heartbeat.schema.json#/properties/subject_id` |
| `sequence` | 同一主体或消息流中的序列号，用于识别重复或顺序。 | `$ref`：`heartbeat.schema.json#/properties/sequence` | 是 | 引用：`heartbeat.schema.json#/properties/sequence` |
| `sent_at` | 发送方发出消息的时间。 | `$ref`：`heartbeat.schema.json#/properties/sent_at` | 是 | 引用：`heartbeat.schema.json#/properties/sent_at` |
| `observed_at` | 接收方观测或接收到消息的时间。 | `$ref`：`heartbeat.schema.json#/properties/observed_at` | 否 | 引用：`heartbeat.schema.json#/properties/observed_at` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`heartbeat.schema.json#/properties/trace_context` | 否 | 引用：`heartbeat.schema.json#/properties/trace_context` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_status` | Worker 实例报告的运行状态。 | `string` | 否 | 枚举：`STARTING`（启动中）；`READY`（就绪）；`BUSY`（忙碌）；`DRAINING`（排空中）；`UNAVAILABLE`（不可用）；`STOPPED`（已停止） |
| `active_execution_count` | 当前正在执行的 执行实例 数量。 | `integer` | 否 | 最小值：`0` |
| `queued_execution_count` | 当前排队等待执行的 执行实例 数量。 | `integer` | 否 | 最小值：`0` |
| `load_summary` | 可选的运行时负载观测。 | `object` | 否 | 允许额外属性；Schema 描述：可选的运行时负载观测。 |
| `runtime_summary` | 可选的运行时健康观测。 | `object` | 否 | 允许额外属性；Schema 描述：可选的运行时健康观测。 |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `heartbeat-acknowledgement.schema.json` | `properties.acknowledgement_id` | `../common/identifier.schema.json` |
| `heartbeat-acknowledgement.schema.json` | `properties.heartbeat_id` | `../common/identifier.schema.json` |
| `heartbeat-acknowledgement.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `heartbeat.schema.json` | `properties.heartbeat_id` | `../common/identifier.schema.json` |
| `heartbeat.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `heartbeat.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `worker-heartbeat.schema.json` | `properties.heartbeat_id` | `heartbeat.schema.json#/properties/heartbeat_id` |
| `worker-heartbeat.schema.json` | `properties.subject_type` | `heartbeat.schema.json#/properties/subject_type` |
| `worker-heartbeat.schema.json` | `properties.subject_id` | `heartbeat.schema.json#/properties/subject_id` |
| `worker-heartbeat.schema.json` | `properties.sequence` | `heartbeat.schema.json#/properties/sequence` |
| `worker-heartbeat.schema.json` | `properties.sent_at` | `heartbeat.schema.json#/properties/sent_at` |
| `worker-heartbeat.schema.json` | `properties.observed_at` | `heartbeat.schema.json#/properties/observed_at` |
| `worker-heartbeat.schema.json` | `properties.trace_context` | `heartbeat.schema.json#/properties/trace_context` |
| `worker-heartbeat.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `worker-heartbeat.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `worker-heartbeat.schema.json` | `allOf[0].properties.subject_id` | `../common/identifier.schema.json` |
| `worker-heartbeat.schema.json` | `allOf[0].properties.worker_instance_id` | `../common/identifier.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/heartbeat/heartbeat-spec.md`](../../specs/heartbeat/heartbeat-spec.md)：心跳领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
