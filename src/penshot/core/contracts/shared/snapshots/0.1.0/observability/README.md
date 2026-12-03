# 可观测性领域 Schema 字段说明

> 领域：`observability`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`observability-spec.md`](../../specs/observability/observability-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/observability/` 存放 HelpenX Shared Contracts 的可观测性领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `log-record.schema.json` | 结构化日志记录 | 描述组件运行时产生的一条结构化日志记录。 | `https://contracts.helpenx.com/schemas/observability/log-record.schema.json` |
| `metric-point.schema.json` | 指标数据点 | 描述一个时间点上的指标值，不规定指标采集和存储方式。 | `https://contracts.helpenx.com/schemas/observability/metric-point.schema.json` |
| `span-record.schema.json` | Span 操作记录 | 描述一次链路中的具体操作，包含父子关系、执行时间和诊断属性。 | `https://contracts.helpenx.com/schemas/observability/span-record.schema.json` |
| `trace-record.schema.json` | Trace 记录 | 描述一次跨组件操作链路的汇总信息，不代表工作流或任务的业务状态。 | `https://contracts.helpenx.com/schemas/observability/trace-record.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `log-record.schema.json`

- **Schema 标题**：结构化日志记录
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/observability/log-record.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`log_id`, `timestamp`, `severity`, `service_name`, `message`

**用途说明：** 描述组件运行时产生的一条结构化日志记录。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `log_id` | 日志记录唯一标识。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：日志记录唯一标识。 |
| `timestamp` | 日志产生时间，必须使用 UTC。 | `string` | 是 | 格式：`date-time`；Schema 描述：日志产生时间，必须使用 UTC。 |
| `severity` | 日志级别。 | `string` | 是 | 枚举：`TRACE`（追踪级）；`DEBUG`（调试级）；`INFO`（信息）；`WARN`（警告级）；`ERROR`（错误）；`FATAL`（致命）；Schema 描述：日志级别。 |
| `service_name` | 产生日志的服务名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：产生日志的服务名称。 |
| `message` | 日志内容。 | `string` | 是 | 最小长度：`1`；最大长度：`16384`；Schema 描述：日志内容。 |
| `logger_name` | 日志记录器名称。 | `string` | 否 | 最大长度：`512`；Schema 描述：日志记录器名称。 |
| `correlation_context` | 用于关联请求、Trace 和 Span 的上下文信息。 | `$ref`：`https://contracts.helpenx.com/schemas/common/correlation-context.schema.json` | 否 | 引用：`https://contracts.helpenx.com/schemas/common/correlation-context.schema.json` |
| `actor` | 执行或发起相关操作的参与主体引用。 | `$ref`：`https://contracts.helpenx.com/schemas/common/actor-reference.schema.json` | 否 | 引用：`https://contracts.helpenx.com/schemas/common/actor-reference.schema.json` |
| `attributes` | 日志扩展字段。不得包含凭据、密钥或未经脱敏的敏感数据。 | `object` | 否 | Schema 描述：日志扩展字段。不得包含凭据、密钥或未经脱敏的敏感数据。 |

### 3.2 `metric-point.schema.json`

- **Schema 标题**：指标数据点
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/observability/metric-point.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`metric_name`, `metric_type`, `value`, `unit`, `timestamp`, `service_name`

**用途说明：** 描述一个时间点上的指标值，不规定指标采集和存储方式。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `metric_name` | 指标名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：指标名称。 |
| `metric_type` | 指标类型。 | `string` | 是 | 枚举：`GAUGE`（瞬时值指标）；`COUNTER`（单调累计计数器）；Schema 描述：指标类型。 |
| `value` | 指标数值。 | `number` | 是 | Schema 描述：指标数值。 |
| `unit` | 指标单位，例如 ms、bytes、percent、count。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；Schema 描述：指标单位，例如 ms、bytes、percent、count。 |
| `timestamp` | 指标采集时间，必须使用 UTC。 | `string` | 是 | 格式：`date-time`；Schema 描述：指标采集时间，必须使用 UTC。 |
| `service_name` | 产生指标的服务名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：产生指标的服务名称。 |
| `attributes` | 指标维度和扩展属性。 | `object` | 否 | Schema 描述：指标维度和扩展属性。 |

### 3.3 `span-record.schema.json`

- **Schema 标题**：Span 操作记录
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/observability/span-record.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`trace_id`, `span_id`, `span_name`, `span_kind`, `span_status`, `service_name`, `started_at`, `ended_at`

**用途说明：** 描述一次链路中的具体操作，包含父子关系、执行时间和诊断属性。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `trace_id` | 所属 Trace 标识。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：所属 Trace 标识。 |
| `span_id` | 当前 Span 标识。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：当前 Span 标识。 |
| `parent_span_id` | 父 Span 标识；根 Span 不需要该字段。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：父 Span 标识；根 Span 不需要该字段。 |
| `span_name` | 操作名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：操作名称。 |
| `span_kind` | 操作类型。 | `string` | 是 | 枚举：`INTERNAL`（内部操作）；`SERVER`（服务端操作）；`CLIENT`（客户端操作）；`PRODUCER`（生产者操作）；`CONSUMER`（消费者操作）；Schema 描述：操作类型。 |
| `span_status` | Span 的诊断状态，不等同于任务或执行生命周期状态。 | `string` | 是 | 枚举：`UNSET`（未设置）；`OK`（正常）；`ERROR`（错误）；Schema 描述：Span 的诊断状态，不等同于任务或执行生命周期状态。 |
| `service_name` | 产生该 Span 的服务名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：产生该 Span 的服务名称。 |
| `started_at` | 操作开始时间，必须使用 UTC。 | `string` | 是 | 格式：`date-time`；Schema 描述：操作开始时间，必须使用 UTC。 |
| `ended_at` | 操作结束时间，必须使用 UTC。 | `string` | 是 | 格式：`date-time`；Schema 描述：操作结束时间，必须使用 UTC。 |
| `attributes` | Span 扩展属性。不得包含密码、访问令牌等敏感信息。 | `object` | 否 | Schema 描述：Span 扩展属性。不得包含密码、访问令牌等敏感信息。 |
| `events` | Span 内部发生的诊断事件，不替代 Event Contract。 | 数组，元素类型 `object` | 否 | Schema 描述：Span 内部发生的诊断事件，不替代 Event Contract。 |
| `events[].name` | 事件或属性项的名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256` |
| `events[].timestamp` | 该记录对应的时间点。 | `string` | 是 | 格式：`date-time` |
| `events[].attributes` | 附加属性集合；具体允许的键和值由使用场景约束。 | `object` | 否 | 未额外声明字段级约束 |

### 3.4 `trace-record.schema.json`

- **Schema 标题**：Trace 记录
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/observability/trace-record.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`trace_id`, `service_name`, `trace_status`, `started_at`, `span_count`, `error_count`

**用途说明：** 描述一次跨组件操作链路的汇总信息，不代表工作流或任务的业务状态。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `trace_id` | 链路唯一标识，应与关联上下文中的 trace_id 保持一致。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：链路唯一标识，应与关联上下文中的 trace_id 保持一致。 |
| `root_span_id` | 根 Span 标识。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：根 Span 标识。 |
| `service_name` | 发起或负责该链路的服务名称。 | `string` | 是 | 最小长度：`1`；最大长度：`256`；Schema 描述：发起或负责该链路的服务名称。 |
| `trace_status` | 链路汇总状态，仅用于可观测性展示和诊断。 | `string` | 是 | 枚举：`IN_PROGRESS`（进行中）；`SUCCEEDED`（成功）；`FAILED`（失败）；`CANCELLED`（已取消）；`UNKNOWN`（未知）；Schema 描述：链路汇总状态，仅用于可观测性展示和诊断。 |
| `started_at` | 链路开始时间，必须使用 UTC。 | `string` | 是 | 格式：`date-time`；Schema 描述：链路开始时间，必须使用 UTC。 |
| `ended_at` | 链路结束时间，必须使用 UTC。 | `string` | 否 | 格式：`date-time`；Schema 描述：链路结束时间，必须使用 UTC。 |
| `span_count` | 该链路包含的 Span 数量。 | `integer` | 是 | 最小值：`0`；Schema 描述：该链路包含的 Span 数量。 |
| `error_count` | 该链路中被标记为错误的 Span 数量。 | `integer` | 是 | 最小值：`0`；Schema 描述：该链路中被标记为错误的 Span 数量。 |
| `attributes` | 链路级扩展属性。 | `object` | 否 | Schema 描述：链路级扩展属性。 |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `log-record.schema.json` | `properties.correlation_context` | `https://contracts.helpenx.com/schemas/common/correlation-context.schema.json` |
| `log-record.schema.json` | `properties.actor` | `https://contracts.helpenx.com/schemas/common/actor-reference.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/observability/observability-spec.md`](../../specs/observability/observability-spec.md)：可观测性领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
