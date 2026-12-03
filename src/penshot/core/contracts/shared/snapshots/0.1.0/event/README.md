# 事件领域 Schema 字段说明

> 领域：`event`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`event-spec.md`](../../specs/event/event-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/event/` 存放 HelpenX Shared Contracts 的事件领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `event-producer.schema.json` | 事件生产者 | 标识事件的生成方。 | `https://contracts.helpenx.com/schemas/event/event-producer.schema.json` |
| `event-subject.schema.json` | 事件主体 | 标识与事件关联的主体。 | `https://contracts.helpenx.com/schemas/event/event-subject.schema.json` |
| `event.schema.json` | HelpenX 事件 | 语言无关的事件信封。 | `https://contracts.helpenx.com/schemas/event/event.schema.json` |
| `event-delivery.schema.json` | 事件投递 | 向消费者订阅投递事件的一次尝试。 | `https://contracts.helpenx.com/schemas/event/event-delivery.schema.json` |
| `event-acknowledgement.schema.json` | 事件确认 | 消费者对一次投递尝试的 ACK。 | `https://contracts.helpenx.com/schemas/event/event-acknowledgement.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `event-producer.schema.json`

- **Schema 标题**：事件生产者
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/event/event-producer.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`producer_id`, `producer_type`

**用途说明：** 标识事件的生成方。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `producer_id` | 事件生产者的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `producer_type` | 事件生产者的主体类型。 | `string` | 是 | 枚举：`PLATFORM`（含义以领域规范为准）；`GATEWAY`（含义以领域规范为准）；`API`（含义以领域规范为准）；`NEOFLOW`（NeoFlow（工作流控制面））；`NEOTASK`（NeoTask（任务执行服务））；`AGENT_RUNTIME`（含义以领域规范为准）；`AGENT`（Agent 主体）；`SYSTEM`（系统主体） |
| `producer_name` | 事件生产者的名称。 | `string` | 否 | 最大长度：`256` |
| `producer_version` | 用于表达生产者版本的信息。 | `string` | 否 | 最大长度：`128` |

### 3.2 `event-subject.schema.json`

- **Schema 标题**：事件主体
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/event/event-subject.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`subject_type`, `subject_id`

**用途说明：** 标识与事件关联的主体。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `subject_type` | 被引用或被操作对象的类型。 | `string` | 是 | 枚举：`WORKFLOW`（工作流定义）；`WORKFLOW_RUN`（工作流运行实例）；`WORKFLOW_NODE`（工作流节点）；`TASK`（逻辑任务）；`EXECUTION`（执行实例）；`WORKER`（Worker 主体）；`WORKER_INSTANCE`（Worker 实例主体）；`AGENT`（Agent 主体）；`RESOURCE`（资源主体）；`CONTROL`（控制对象）；`SYSTEM`（系统主体） |
| `subject_id` | 被引用或被操作对象的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `workflow_id` | 工作流定义的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `workflow_run_id` | 一次工作流运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `node_id` | 工作流节点的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `resource_id` | 资源的稳定标识，不代表资源位置或访问权限。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `control_id` | 一次控制操作的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |

### 3.3 `event.schema.json`

- **Schema 标题**：HelpenX 事件
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/event/event.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`event_id`, `contract_version`, `event_type`, `event_version`, `producer`, `subject`, `occurred_at`, `payload`

**用途说明：** 语言无关的事件信封。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `event_id` | 事件的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `contract_version` | 发送数据所遵循的契约版本。 | `string` | 是 | 最小长度：`1` |
| `event_type` | 事件的语义类型标识。 | `string` | 是 | 最小长度：`1`；最大长度：`256` |
| `event_version` | 该事件类型对应的数据结构或语义版本。 | `string` | 是 | 最小长度：`1`；最大长度：`64` |
| `producer` | 产生并发布事件的主体信息。 | `$ref`：`event-producer.schema.json` | 是 | 引用：`event-producer.schema.json` |
| `subject` | 事件所描述或影响的业务对象信息。 | `$ref`：`event-subject.schema.json` | 是 | 引用：`event-subject.schema.json` |
| `occurred_at` | 事件或行为实际发生时间。 | `string` | 是 | 格式：`date-time` |
| `published_at` | 事件被发布或交付的时间。 | `string` | 否 | 格式：`date-time` |
| `sequence` | 同一主体或消息流中的序列号，用于识别重复或顺序。 | `integer` | 否 | 最小值：`1` |
| `correlation_id` | 用于关联同一业务处理上下文中的多个请求或消息。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `causation_id` | 直接导致当前事件产生的前序消息或事件标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`../common/correlation-context.schema.json` | 否 | 引用：`../common/correlation-context.schema.json` |
| `payload` | 事件类型专属的数据载荷，其结构由 event_type 对应的契约定义。 | `object` | 是 | 未额外声明字段级约束 |

### 3.4 `event-delivery.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `delivery_id` | string（identifier） | 是 | 投递尝试标识 |
| `event_id` | string（identifier） | 是 | 事件标识 |
| `subscription_id` | string（identifier） | 是 | 订阅标识 |
| `consumer_id` | string（identifier） | 是 | 消费者标识 |
| `attempt` | integer ≥1 | 是 | 投递尝试次数 |
| `delivered_at` | date-time | 是 | 投递时间 |
| `redelivery_reason` | string | 否 | 重投原因 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

### 3.5 `event-acknowledgement.schema.json`

| 属性 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `acknowledgement_id` | string（identifier） | 是 | ACK 标识 |
| `delivery_id` | string（identifier） | 是 | 对应投递 |
| `event_id` | string（identifier） | 是 | 事件标识 |
| `subscription_id` | string（identifier） | 是 | 订阅标识 |
| `consumer_id` | string（identifier） | 是 | 消费者标识 |
| `acknowledgement_status` | enum | 是 | `ACCEPTED` / `RETRY` / `DEAD_LETTER` |
| `attempt` | integer ≥1 | 是 | 对应投递尝试 |
| `acknowledged_at` | date-time | 是 | ACK 时间 |
| `error` | string | 否 | 处理错误 |
| `trace_context` | 关联上下文 | 否 | 追踪上下文 |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `event-producer.schema.json` | `properties.producer_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.subject_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.workflow_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.workflow_run_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.node_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.resource_id` | `../common/identifier.schema.json` |
| `event-subject.schema.json` | `properties.control_id` | `../common/identifier.schema.json` |
| `event.schema.json` | `properties.event_id` | `../common/identifier.schema.json` |
| `event.schema.json` | `properties.producer` | `event-producer.schema.json` |
| `event.schema.json` | `properties.subject` | `event-subject.schema.json` |
| `event.schema.json` | `properties.correlation_id` | `../common/identifier.schema.json` |
| `event.schema.json` | `properties.causation_id` | `../common/identifier.schema.json` |
| `event.schema.json` | `properties.trace_context` | `../common/correlation-context.schema.json` |
| `event-delivery.schema.json` | `properties.event_id` 等标识字段 | `../common/identifier.schema.json` |
| `event-acknowledgement.schema.json` | `properties.event_id` 等标识字段 | `../common/identifier.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/event/event-spec.md`](../../specs/event/event-spec.md)：事件领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
