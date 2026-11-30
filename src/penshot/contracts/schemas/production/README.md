# 创作领域 Schema 字段说明

> 领域：`production`  
> 文档版本：0.6.0
> 文档状态：Draft  
> 对应规范：[`production-spec.md`](../../specs/production/production-spec.md)

## 1. 目录职责

`schemas/production/` 定义 PenShot 输出的创作领域对象，供 PenShot 自身及 PenGen、PenDub、PenClip 等下游消费。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 主要字段 |
|---|---|---|
| `script.schema.json` | 剧本 | `script_id`、`title`、`content`、`format`、`language` |
| `character.schema.json` | 角色 | `character_id`、`script_id`、`name`、`aliases`、`relationship_ids` |
| `scene.schema.json` | 场景 | `scene_id`、`script_id`、`name`、`location`、`character_ids` |
| `storyboard.schema.json` | 分镜板 | `storyboard_id`、`script_id`、`sequence_ids` |
| `shot.schema.json` | 镜头 | `shot_id`、`storyboard_id`、`sequence_id`、`scene_id`、`shot_number`、`duration_seconds`、`shot_type` |
| `prompt.schema.json` | 创作提示词 | `prompt_id`、`target_type`、`target_id`、`content` |
| `film-plan.schema.json` | 影片创作计划 | `plan_id`、`revision`、`status` 及完整创作聚合 |
| `fragment.schema.json` | 影片生成片段 | `fragment_id`、`source_shot_id`、时间、时长与切分序号 |

## 3. 关键约束

- 全部实体使用稳定字符串 ID，禁止数组下标或显示名作为身份。
- `shot_type` 枚举：`extreme_wide`、`wide`、`full`、`medium`、`medium_close_up`、`close_up`、`extreme_close_up`。
- 原始剧本必须保留；目标时长不得作为删减依据。
- 二进制素材不内嵌，使用 `../resource/resource-reference.schema.json`。
- Fragment 时长范围为 `(0, 5]` 秒，`segment_index` 必须小于 `total_segments`。
- `start_time` 与 `start_seconds` 是同一时刻的两种兼容表达；精确换算与引用规则见对应 Spec。

## 4. FilmPlan v1 字段说明

- 文件：`film-plan.schema.json`
- `$id`：`https://contracts.helpenx.com/schemas/production/film-plan.schema.json`
- 根类型：严格对象，`additionalProperties=false`。下表全部字段必填；开放对象仅限 `extensions` 与模型 `parameters`。

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `schema` | string，const | 固定 `penshot.film_plan`。 |
| `schema_version` | string，const | 固定 `1.0`。 |
| `plan_id` | `common/identifier.schema.json` | 稳定计划 ID，1–256 字符。 |
| `revision` | integer | 从 1 开始的内容修订号。 |
| `timeline_origin` | string / date-time | 时间轴原点的 ISO 8601 UTC 时间，验证器要求 `Z`。 |
| `project_id` | identifier 或 null | 可空项目 ID。 |
| `status` | string / enum | `DRAFT`、`READY`、`NEEDS_MANUAL`、`FAILED`。 |
| `script` | `script.schema.json` | 原始剧本。 |
| `storyboard` | `storyboard.schema.json` | 分镜板。 |
| `characters` | array / `character.schema.json` | 角色集合。 |
| `scenes` | array / `scene.schema.json` | 场景集合。 |
| `shots` | array / `shot.schema.json` | 源镜头集合。 |
| `fragments` | array / `fragment.schema.json` | 生成片段集合。 |
| `prompts` | array / `prompt.schema.json` | 提示词集合。 |
| `assets` | array / `resource-reference.schema.json` | 资源引用集合。 |
| `style_profile` | object | 严格风格对象，见下表。 |
| `story_analysis` | object | 严格故事分析对象，见下表。 |
| `audio_plan` | object | 严格音频计划对象，见下表。 |
| `model_route_plan` | object | 严格模型路由对象，见下表。 |
| `continuity` | object | 严格连续性快照，见下表。 |
| `quality_report` | object | 严格内联质量报告，见下表。 |
| `provenance` | object | 严格溯源对象，见下表。 |
| `extensions` | object / open | 可选扩展，键值不另设结构约束。 |

### 4.1 `style_profile`

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `style_id` | identifier | 风格身份。 |
| `name` | string | 必填，1–256 字符。 |
| `description` | string | 最多 4096 字符。 |
| `reference_asset_ids` | array / identifier | 去重的参考资源 ID。 |

### 4.2 `story_analysis`

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `logline` | string | 必填，1–2048 字符。 |
| `genres` | array / string | 去重类型名，每项 1–128 字符。 |
| `themes` | array / string | 去重主题，每项 1–256 字符。 |
| `character_arcs` | array / object | 每项必填 `character_id`（identifier）与 `arc`（1–4096 字符）。 |
| `narrative_beats` | array / object | 每项必填 `beat_id`（identifier）、`sequence`（从 0 开始的整数）、`summary`（1–2048 字符）。 |

### 4.3 `audio_plan`

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `total_duration_seconds` | number | 大于等于 0。 |
| `tracks` | array / object | 音轨数组。 |

`tracks` 每项为严格对象，必填字段如下：

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `track_id` | identifier | 音轨身份。 |
| `track_type` | string / enum | `DIALOGUE`、`MUSIC`、`AMBIENCE`、`SFX`。 |
| `start_seconds` | number | 大于等于 0。 |
| `duration_seconds` | number | 大于 0。 |
| `description` | string | 最多 2048 字符。 |
| `asset_id` | identifier 或 null | 可空音频资源引用。 |

### 4.4 `model_route_plan`

`routes` 为路由对象数组。每项必填 `target_type`、`target_id`、`provider`、`model`、`parameters`：目标类型枚举为 `SHOT`、`FRAGMENT`、`CHARACTER`、`SCENE`、`AUDIO`；`target_id` 为 identifier；`provider` 为 1–128 字符；`model` 为 1–256 字符；`parameters` 为开放对象，不得放凭据。

### 4.5 `continuity`

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `score` | number | 0–100。 |
| `character_states` | array / object | 每项必填 `character_id`、`shot_id`（identifier）、`appearance`（最多 4096 字符）、`prop_ids`（去重 identifier 数组）。 |
| `scene_states` | array / object | 每项必填 `scene_id`、`shot_id`（identifier）、`time_of_day`（最多 128 字符）、`lighting`（最多 512 字符）、`prop_ids`（去重 identifier 数组）。 |
| `issues` | array / object | 每项必填 `code`（大写字母、数字、下划线，2–64 字符）、`severity`（`INFO`/`WARNING`/`ERROR`）、`message`（1–2048 字符）、`scene_ids` 与 `shot_ids`（去重 identifier 数组）。 |

### 4.6 `quality_report`

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `report_id` | identifier | 报告身份。 |
| `script_id` | identifier | 剧本引用。 |
| `generated_at` | string / date-time | ISO 8601 UTC 时间。 |
| `overall_score` | number | 0–100。 |
| `verdict` | string / enum | `PASS`、`WARN`、`FAIL`、`INCONCLUSIVE`。 |
| `dimensions` | object | 可选键 `structure`、`completeness`、`consistency`、`efficiency`，每项为 0–100 数值。 |
| `findings` | array / object | 每项必填 `code`（2–64 字符大写代码）、`severity`（`INFO`/`WARNING`/`ERROR`）、`message`（1–2048 字符）。 |

### 4.7 `provenance`

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `source_kind` | string / enum | `SCRIPT`、`IMPORT`、`AGENT`、`MANUAL`。 |
| `producer` | string | 1–256 字符。 |
| `generated_at` | string / date-time | ISO 8601 UTC 时间。 |
| `source_script_ids` | array / identifier | 去重源剧本 ID。 |
| `input_artifact_ids` | array / identifier | 去重输入资源 ID。 |
| `tool_versions` | object | 开放键映射；每个值为 1–128 字符的版本字符串。 |

## 5. Fragment v1 字段说明

- 文件：`fragment.schema.json`
- `$id`：`https://contracts.helpenx.com/schemas/production/fragment.schema.json`
- 根类型：严格对象，`additionalProperties=false`。下表全部字段必填。

| 字段 | 类型 / 引用 | 说明与约束 |
|---|---|---|
| `schema` | string，const | 固定 `penshot.fragment`。 |
| `schema_version` | string，const | 固定 `1.0`。 |
| `fragment_id` | identifier | 片段稳定身份，1–256 字符。 |
| `shot_id` | identifier | 当前生成片段镜头身份。 |
| `scene_id` | identifier | 所属场景身份。 |
| `start_time` | string / date-time | ISO 8601 UTC 起点，与 `start_seconds` 同一时刻。 |
| `start_seconds` | number | 相对 FilmPlan 时间轴原点的偏移，大于等于 0。 |
| `duration_seconds` | number | 大于 0 且不超过 5 秒。 |
| `description` | string | 1–4096 字符。 |
| `shot_type` | `shot.schema.json#/properties/shot_type` | 复用镜头枚举。 |
| `main_character` | identifier 或 null | 可空主要角色。 |
| `source_shot_id` | identifier | 切分前源镜头身份。 |
| `segment_index` | integer | 从 1 开始的序号。 |
| `total_segments` | integer | 大于等于 1。 |
| `provenance` | object | 严格对象，见下表。 |

`provenance` 必填 `producer`（1–256 字符）、`generated_at`（ISO 8601 UTC date-time）、`source_shot_revision`（从 1 开始的整数）。

## 6. 相关规范

- `specs/production/production-spec.md`
- `specs/resource/resource-spec.md`
- `specs/contract-registry.md`
