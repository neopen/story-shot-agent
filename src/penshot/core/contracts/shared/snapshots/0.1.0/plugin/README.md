# 插件领域 Schema 字段说明

> 领域：`plugin`  
> 文档版本：0.1.0  
> 文档状态：Draft  
> 对应规范：[`plugin-spec.md`](../../specs/plugin/plugin-spec.md)

## 1. 目录职责

`schemas/plugin/` 定义插件元数据、分发清单与扩展配置。生命周期、能力解析与授权由 PenShot 的 PLUGIN-001~005 规范约束。

## 2. Schema 文件清单

| 文件 | Schema 标题 | 用途 |
|---|---|---|
| `plugin-metadata.schema.json` | 插件元数据 | 身份、版本、归属与能力声明 |
| `plugin-manifest.schema.json` | 插件清单 | 入口点、兼容范围、权限与依赖 |
| `plugin-extension-config.schema.json` | 插件扩展配置 | 宿主提供给插件的只读配置 |

## 3. 关键约束

- `plugin_id` 推荐 `publisher.plugin-name`，发布后稳定。
- `plugin_version` 使用语义化版本。
- `edition` 取 `community`、`professional`、`third-party`；`professional` 表示专业版，不代表 Enterprise。Enterprise 预留组织级治理。
- `plugin-manifest.permissions` 只能从固定枚举中选择。
- Entry Points 仅用于发现，不是安全沙箱；能力存在不等于被授权使用。

## 4. 引用关系

`plugin-manifest.plugin` 引用本域 `plugin-metadata`；能力定义复用 `../capability/` 域。

## 5. 相关规范

- `specs/plugin/plugin-spec.md`
- `specs/capability/capability-spec.md`
- `specs/contract-registry.md`
