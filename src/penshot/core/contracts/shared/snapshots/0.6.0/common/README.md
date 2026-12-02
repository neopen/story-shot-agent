# 公共基础领域 Schema 字段说明

> 领域：`common`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`common-spec.md`](../../specs/common/common-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/common/` 存放 HelpenX Shared Contracts 的公共基础领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `actor-reference.schema.json` | 参与者引用 | 对参与 HelpenX 操作的参与者的引用。 | `https://contracts.helpenx.com/schemas/common/actor-reference.schema.json` |
| `contract-metadata.schema.json` | 契约元数据 | 用于标识契约规范版本的元数据。 | `https://contracts.helpenx.com/schemas/common/contract-metadata.schema.json` |
| `correlation-context.schema.json` | 关联上下文 | 用于关联和分布式追踪的上下文。 | `https://contracts.helpenx.com/schemas/common/correlation-context.schema.json` |
| `identifier.schema.json` | 标识符 | 在 HelpenX 契约中通用的不透明稳定标识符。 | `https://contracts.helpenx.com/schemas/common/identifier.schema.json` |
| `message-metadata.schema.json` | 消息元数据 | 跨组件消息的通用元数据。 | `https://contracts.helpenx.com/schemas/common/message-metadata.schema.json` |

本次归档中的 Common 目录实际包含 5 个 Schema，未发现旧 README 曾列出的 `error-info.schema.json`。本说明以实际文件为准，不将缺失文件登记为当前契约。
## 3. 字段级说明


下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `actor-reference.schema.json`

- **Schema 标题**：参与者引用
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/common/actor-reference.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`actor_id`, `actor_type`

**用途说明：** 对参与 HelpenX 操作的参与者的引用。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `actor_id` | 参与主体的标识。 | `$ref`：`./identifier.schema.json` | 是 | 引用：`./identifier.schema.json` |
| `actor_type` | 参与主体的类型。 | `string` | 是 | 枚举：`USER`（用户主体）；`SERVICE`（服务主体）；`WORKER`（Worker 主体）；`AGENT`（Agent 主体）；`SYSTEM`（系统主体） |
| `display_name` | 用于界面或报告展示的可读名称。 | `string` | 否 | 最大长度：`256` |

### 3.2 `contract-metadata.schema.json`

- **Schema 标题**：契约元数据
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/common/contract-metadata.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`contract_version`

**用途说明：** 用于标识契约规范版本的元数据。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `contract_version` | Shared Contracts 规范版本。 | `string` | 是 | 最小长度：`1`；最大长度：`32`；Schema 描述：Shared Contracts 规范版本。 |

### 3.3 `correlation-context.schema.json`

- **Schema 标题**：关联上下文
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/common/correlation-context.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`trace_id`

**用途说明：** 用于关联和分布式追踪的上下文。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `trace_id` | 分布式追踪链路的唯一标识。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `span_id` | 分布式追踪链路中某个操作片段的标识。 | `string` | 否 | 最小长度：`1`；最大长度：`128` |
| `parent_span_id` | 当前 Span 的父级 Span 标识。 | `string` | 否 | 最小长度：`1`；最大长度：`128` |

### 3.4 `identifier.schema.json`

- **Schema 标题**：标识符
- **根类型**：`string`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/common/identifier.schema.json`
- **根对象额外属性**：不适用
- **根对象必填属性**：无或根类型不是对象

**用途说明：** 在 HelpenX 契约中通用的不透明稳定标识符。

该 Schema 根节点为标量类型，不包含 JSON 对象属性。

| 根约束 | 值 | 中文说明 |
|---|---|---|
| `type` | `string` | 根数据类型 |
| `minLength` | `1` | 最小字符串长度 |
| `maxLength` | `256` | 最大字符串长度 |

### 3.5 `message-metadata.schema.json`

- **Schema 标题**：消息元数据
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/common/message-metadata.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`message_id`, `message_type`, `created_at`, `source`

**用途说明：** 跨组件消息的通用元数据。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `message_id` | 消息的唯一标识，用于识别和去重消息。 | `$ref`：`./identifier.schema.json` | 是 | 引用：`./identifier.schema.json` |
| `message_type` | 消息类型标识。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `created_at` | 对象或记录创建时间。 | `string` | 是 | 格式：`date-time` |
| `occurred_at` | 事件或行为实际发生时间。 | `string` | 否 | 格式：`date-time` |
| `source` | 用于表达 source 的信息。 | `string` | 是 | 最小长度：`1`；最大长度：`128` |
| `correlation_id` | 用于关联同一业务处理上下文中的多个请求或消息。 | `$ref`：`./identifier.schema.json` | 否 | 引用：`./identifier.schema.json` |
| `causation_id` | 直接导致当前事件产生的前序消息或事件标识。 | `$ref`：`./identifier.schema.json` | 否 | 引用：`./identifier.schema.json` |
| `trace_context` | 跨服务传播的追踪关联上下文。 | `$ref`：`./correlation-context.schema.json` | 否 | 引用：`./correlation-context.schema.json` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `actor-reference.schema.json` | `properties.actor_id` | `./identifier.schema.json` |
| `message-metadata.schema.json` | `properties.message_id` | `./identifier.schema.json` |
| `message-metadata.schema.json` | `properties.correlation_id` | `./identifier.schema.json` |
| `message-metadata.schema.json` | `properties.causation_id` | `./identifier.schema.json` |
| `message-metadata.schema.json` | `properties.trace_context` | `./correlation-context.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/common/common-spec.md`](../../specs/common/common-spec.md)：公共基础领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
