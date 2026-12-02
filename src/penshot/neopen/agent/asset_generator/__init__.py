"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: __init__.py
@Description: 资产锚点生成层公共 API（M0.4.2）
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/05
"""

from penshot.neopen.agent.asset_generator.asset_generator_agent import (
    AssetGeneratorAgent,
    backfill_outfits,
    backfill_usage,
)
from penshot.neopen.agent.asset_generator.asset_models import (
    ASSET_SCHEMA_VERSION,
    AssetBinding,
    AssetConsistency,
    AssetGenerationReport,
    AssetManifest,
    AssetPlanDocument,
    AssetPromptEdit,
    AssetSpec,
    AssetStatus,
    AssetType,
    AssetUsage,
)
from penshot.neopen.agent.asset_generator.character_sheet_generator import (
    build_character_sheet_specs,
)
from penshot.neopen.agent.asset_generator.execution_adapter import (
    AssetExecutionAdapter,
    ImageClientExecutionAdapter,
)
from penshot.neopen.agent.asset_generator.prop_scene_asset_generator import (
    build_prop_specs,
    build_scene_specs,
)

__all__ = [
    "ASSET_SCHEMA_VERSION",
    "AssetBinding",
    "AssetConsistency",
    "AssetExecutionAdapter",
    "AssetGeneratorAgent",
    "AssetGenerationReport",
    "AssetManifest",
    "AssetPlanDocument",
    "AssetPromptEdit",
    "AssetSpec",
    "AssetStatus",
    "AssetType",
    "AssetUsage",
    "ImageClientExecutionAdapter",
    "backfill_outfits",
    "backfill_usage",
    "build_character_sheet_specs",
    "build_prop_specs",
    "build_scene_specs",
]
