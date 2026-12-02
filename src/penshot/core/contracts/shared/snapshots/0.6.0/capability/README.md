# 能力领域 Schema 字段说明

> 领域：`capability`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`capability-spec.md`](../../specs/capability/capability-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/capability/` 存放 HelpenX Shared Contracts 的能力领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `capability-advertisement.schema.json` | 能力声明 | Worker 实例当前提供的能力声明。 | `https://contracts.helpenx.com/schemas/capability/capability-advertisement.schema.json` |
| `capability-definition.schema.json` | 能力定义 | HelpenX 组件所支持能力的语言无关定义。 | `https://contracts.helpenx.com/schemas/capability/capability-definition.schema.json` |
| `capability-requirement.schema.json` | 能力要求 | 执行任务所需一项能力的语言无关描述。 | `https://contracts.helpenx.com/schemas/capability/capability-requirement.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `capability-advertisement.schema.json`

- **Schema 标题**：能力声明
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/capability/capability-advertisement.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`advertisement_id`, `worker_id`, `worker_instance_id`, `agent_id`, `agent_version`, `advertisement_version`, `capabilities`, `reported_at`

**用途说明：** Worker 实例当前提供的能力声明。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `advertisement_id` | 用于表达能力声明标识的信息。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_id` | Worker 逻辑实体的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `worker_instance_id` | Worker 某次运行实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `agent_version` | 执行该任务所使用的 Agent 版本。 | `string` | 是 | 最小长度：`1`；最大长度：`64` |
| `edition` | 可选产品版本标签，如 `community`、`professional`。 | `string` | 否 | 最小长度：`1`；最大长度：`64`；正则表达式：`^[a-z][a-z0-9-]*$`。仅用于元数据，不作为能力匹配输入。 |
| `advertisement_version` | 该 Worker 实例能力声明的单调递增版本。 | `integer` | 是 | 最小值：`1`；Schema 描述：该 Worker 实例能力声明的单调递增版本。 |
| `capabilities` | 当前主体声明或要求的能力集合。 | 数组，元素引用 `capability-definition.schema.json` | 是 | 最少元素数：`1` |
| `capabilities[]` | 数组中每个元素均遵循引用 Schema 的定义。 | `$ref`：`capability-definition.schema.json` | 数组元素 |  |
| `reported_at` | 用于表达上报时间的信息。 | `string` | 是 | 格式：`date-time` |
| `expires_at` | 数据或请求失效的时间点。 | `string` | 否 | 格式：`date-time` |

### 3.2 `capability-definition.schema.json`

- **Schema 标题**：能力定义
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/capability/capability-definition.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`capability_type`, `capability_version`

**用途说明：** HelpenX 组件所支持能力的语言无关定义。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `capability_type` | 稳定的逻辑能力标识。 | `string` | 是 | 最小长度：`1`；最大长度：`128`；正则表达式：`^[a-z][a-z0-9_.-]*$`；Schema 描述：稳定的逻辑能力标识。 |
| `capability_version` | 能力契约版本。 | `string` | 是 | 最小长度：`1`；最大长度：`64`；Schema 描述：能力契约版本。 |
| `display_name` | 用于界面或报告展示的可读名称。 | `string` | 否 | 最小长度：`1`；最大长度：`256` |
| `description` | 对对象或资源的补充描述。 | `string` | 否 | 最大长度：`2048` |
| `category` | 用于表达能力分类的信息。 | `string` | 否 | 最小长度：`1`；最大长度：`64` |
| `attributes` | 能力专属的描述属性。 | `object` | 否 | 允许额外属性；Schema 描述：能力专属的描述属性。 |

### 3.3 `capability-requirement.schema.json`

- **Schema 标题**：能力要求
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/capability/capability-requirement.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`capability_type`

**用途说明：** 执行任务所需一项能力的语言无关描述。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `capability_type` | 能力的逻辑类型。 | `string` | 是 | 最小长度：`1`；最大长度：`128`；正则表达式：`^[a-z][a-z0-9_.-]*$` |
| `version_constraint` | 按能力版本策略解释的版本约束表达式。 | `string` | 否 | 最小长度：`1`；最大长度：`256`；Schema 描述：按能力版本策略解释的版本约束表达式。 |
| `required_attributes` | 提供方必须满足的属性。 | `object` | 否 | 允许额外属性；Schema 描述：提供方必须满足的属性。 |
| `optional` | 该能力缺失时是否仍可保持提供方资格。 | `boolean` | 否 | Schema 描述：该能力缺失时是否仍可保持提供方资格。 |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `capability-advertisement.schema.json` | `properties.advertisement_id` | `../common/identifier.schema.json` |
| `capability-advertisement.schema.json` | `properties.worker_id` | `../common/identifier.schema.json` |
| `capability-advertisement.schema.json` | `properties.worker_instance_id` | `../common/identifier.schema.json` |
| `capability-advertisement.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `capability-advertisement.schema.json` | `properties.capabilities.items` | `capability-definition.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/capability/capability-spec.md`](../../specs/capability/capability-spec.md)：能力领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
