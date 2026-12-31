# Shared Contracts 契约包占位

本目录的 `schemas/`、`profiles/`、`publication-community.json` 等文件由构建期同步生成，
不提交到仓库。请运行：

```bash
python scripts/sync_contracts_bundle.py --version 0.4.0
```

或通过 `PENSHOT_CONTRACTS_DIR` 指向已有的契约包目录。
