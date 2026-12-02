# 资源领域 Schema 字段说明

> 领域：`resource`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`resource-spec.md`](../../specs/resource/resource-spec.md)  
> 说明：本文件依据当前仓库中的 JSON Schema 逐项整理；字段类型、必填性和约束以对应 JSON 文件为准。

## 1. 目录职责

`schemas/resource/` 存放 HelpenX Shared Contracts 的资源领域机器可验证数据结构。本文档逐文件解释 Schema 属性，便于开发者阅读和实现。

协议语义、参与方职责、交互行为和业务规则以对应领域 Spec 为准；本 README 不重复定义这些规则。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 | `$id` |
|---|---|---|---|
| `resource-artifact.schema.json` | 资源产物 | 描述由任务、执行或智能体产生的资源产物及其关联关系。 | `https://contracts.helpenx.com/schemas/resource/resource-artifact.schema.json` |
| `resource-metadata.schema.json` | 资源元数据 | 描述资源的基本属性、业务归属、完整性信息和创建时间。 | `https://contracts.helpenx.com/schemas/resource/resource-metadata.schema.json` |
| `resource-reference.schema.json` | 资源引用 | 用于跨组件引用资源的标准化结构，不包含实际资源内容或访问凭据。 | `https://contracts.helpenx.com/schemas/resource/resource-reference.schema.json` |

## 3. 字段级说明

下表中的“必填”表示该属性是否出现在当前对象的 `required` 列表中。对于嵌套属性，按其直接父对象的 `required` 列表判断。`$ref` 字段的内部结构由引用目标定义。

### 3.1 `resource-artifact.schema.json`

- **Schema 标题**：资源产物
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/resource/resource-artifact.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`artifact_id`, `artifact_type`, `resource`, `created_at`

**用途说明：** 描述由任务、执行或智能体产生的资源产物及其关联关系。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `artifact_id` | 一次产物关联记录的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `artifact_type` | 资源在当前任务或执行上下文中的用途类别。 | `string` | 是 | 枚举：`INPUT`（输入产物）；`OUTPUT`（输出产物）；`INTERMEDIATE`（中间产物）；`PREVIEW`（预览产物）；`REPORT`（报告）；`LOG`（日志）；`OTHER`（其他） |
| `resource` | 该产物所关联的资源引用。 | `$ref`：`resource-reference.schema.json` | 是 | 引用：`resource-reference.schema.json` |
| `display_name` | 用于界面或报告展示的可读名称。 | `string` | 否 | 最大长度：`512` |
| `description` | 对对象或资源的补充描述。 | `string` | 否 | 最大长度：`2048` |
| `role` | 资源或产物在当前上下文中的具体角色说明。 | `string` | 否 | 最大长度：`128` |
| `task_id` | 逻辑任务的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `execution_id` | 一次实际执行尝试的唯一标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `agent_id` | Agent 定义或实例的标识。 | `$ref`：`../common/identifier.schema.json` | 否 | 引用：`../common/identifier.schema.json` |
| `created_at` | 对象或记录创建时间。 | `string` | 是 | 格式：`date-time` |
| `metadata` | 与当前对象相关的扩展元数据。 | `object` | 否 | 未额外声明字段级约束 |

### 3.2 `resource-metadata.schema.json`

- **Schema 标题**：资源元数据
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/resource/resource-metadata.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`resource_id`, `resource_type`, `created_at`

**用途说明：** 描述资源的基本属性、业务归属、完整性信息和创建时间。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `resource_id` | 资源的稳定标识，不代表资源位置或访问权限。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `resource_type` | 资源的逻辑类别。 | `string` | 是 | 枚举：`FILE`（通用文件）；`IMAGE`（图像）；`VIDEO`（视频）；`AUDIO`（音频）；`DOCUMENT`（文档）；`DATASET`（数据集）；`MODEL`（模型资源）；`ARCHIVE`（归档文件）；`OTHER`（其他） |
| `resource_version` | 资源内容版本标识。 | `string` | 否 | 最小长度：`1`；最大长度：`128` |
| `display_name` | 用于界面或报告展示的可读名称。 | `string` | 否 | 最小长度：`1`；最大长度：`512` |
| `description` | 对对象或资源的补充描述。 | `string` | 否 | 最大长度：`4096` |
| `file_name` | 资源原始或展示用文件名。 | `string` | 否 | 最大长度：`512` |
| `media_type` | 资源的媒体类型，通常使用 MIME 类型表达。 | `string` | 否 | 最小长度：`1`；最大长度：`256` |
| `size_bytes` | 资源内容大小，单位为字节。 | `integer` | 否 | 最小值：`0` |
| `checksum` | 用于校验资源内容完整性的摘要信息。 | `$ref`：`resource-reference.schema.json#/properties/checksum` | 否 | 引用：`resource-reference.schema.json#/properties/checksum` |
| `owner` | 负责该对象或状态权威管理的主体。 | `$ref`：`../common/actor-reference.schema.json` | 否 | 引用：`../common/actor-reference.schema.json` |
| `created_at` | 对象或记录创建时间。 | `string` | 是 | 格式：`date-time` |
| `updated_at` | 对象或记录最后更新时间。 | `string` | 否 | 格式：`date-time` |
| `metadata` | 与当前对象相关的扩展元数据。 | `object` | 否 | 未额外声明字段级约束 |

### 3.3 `resource-reference.schema.json`

- **Schema 标题**：资源引用
- **根类型**：`object`
- **正式 `$id`**：`https://contracts.helpenx.com/schemas/resource/resource-reference.schema.json`
- **根对象额外属性**：禁止（`additionalProperties: false`）
- **根对象必填属性**：`resource_id`, `resource_type`

**用途说明：** 用于跨组件引用资源的标准化结构，不包含实际资源内容或访问凭据。

| 属性路径 | 中文说明 | JSON 类型 / 引用 | 必填 | 约束与取值 |
|---|---|---|---|---|
| `resource_id` | 资源的稳定标识，不代表资源位置或访问权限。 | `$ref`：`../common/identifier.schema.json` | 是 | 引用：`../common/identifier.schema.json` |
| `resource_type` | 资源的逻辑类别。 | `string` | 是 | 枚举：`FILE`（通用文件）；`IMAGE`（图像）；`VIDEO`（视频）；`AUDIO`（音频）；`DOCUMENT`（文档）；`DATASET`（数据集）；`MODEL`（模型资源）；`ARCHIVE`（归档文件）；`OTHER`（其他） |
| `resource_version` | 资源内容版本标识。 | `string` | 否 | 最小长度：`1`；最大长度：`128` |
| `media_type` | 资源的媒体类型，通常使用 MIME 类型表达。 | `string` | 否 | 最小长度：`1`；最大长度：`256` |
| `size_bytes` | 资源内容大小，单位为字节。 | `integer` | 否 | 最小值：`0` |
| `checksum` | 用于校验资源内容完整性的摘要信息。 | `object` | 否 | 不允许未声明属性 |
| `checksum.algorithm` | 计算摘要所使用的算法。 | `string` | 是 | 枚举：`SHA-256`（SHA-256 摘要算法）；`SHA-512`（SHA-512 摘要算法） |
| `checksum.value` | 字段对应的数值或摘要值，具体含义由所在对象决定。 | `string` | 是 | 最小长度：`1`；最大长度：`128`；正则表达式：`^[a-fA-F0-9]+$` |

## 4. 跨 Schema 引用关系

以下关系直接从 Schema 中的 `$ref` 提取：

| 来源 Schema | 属性位置 | 引用目标 |
|---|---|---|
| `resource-artifact.schema.json` | `properties.artifact_id` | `../common/identifier.schema.json` |
| `resource-artifact.schema.json` | `properties.resource` | `resource-reference.schema.json` |
| `resource-artifact.schema.json` | `properties.task_id` | `../common/identifier.schema.json` |
| `resource-artifact.schema.json` | `properties.execution_id` | `../common/identifier.schema.json` |
| `resource-artifact.schema.json` | `properties.agent_id` | `../common/identifier.schema.json` |
| `resource-metadata.schema.json` | `properties.resource_id` | `../common/identifier.schema.json` |
| `resource-metadata.schema.json` | `properties.checksum` | `resource-reference.schema.json#/properties/checksum` |
| `resource-metadata.schema.json` | `properties.owner` | `../common/actor-reference.schema.json` |
| `resource-reference.schema.json` | `properties.resource_id` | `../common/identifier.schema.json` |

## 5. 阅读与使用约束

1. 字段结构、类型、必填性和机器可验证约束以 JSON Schema 为准。
2. 字段中文说明用于辅助理解；若与 Schema 结构不一致，以 Schema 为准，并应修正文档。
3. `$ref` 字段必须继续阅读引用目标，不能仅凭字段名推断其内部结构。
4. 对允许额外属性的对象，应结合对应 Spec 理解扩展边界，不应将其解释为可任意传输业务数据。
5. `format: date-time` 表示日期时间格式约束；UTC 语义以 Common 规范及领域规范为准。
6. 枚举值保留英文原值，中文解释仅作为阅读辅助。

## 6. 相关规范

- [`specs/resource/resource-spec.md`](../../specs/resource/resource-spec.md)：资源领域协议语义规范。
- [`specs/README.md`](../../specs/README.md)：领域规范索引。
- [`specs/contract-registry.md`](../../specs/contract-registry.md)：契约注册表。
- [`schemas/README.md`](../README.md)：Schema 总体规范。
- [`docs/architecture/schema-authoring-standard.md`](../../docs/architecture/schema-authoring-standard.md)：Schema 编写规范。
