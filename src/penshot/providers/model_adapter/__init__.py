"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: __init__.py
@Description: 目标模型适配层（M0.4.0）公共 API
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/01
"""

from penshot.providers.model_adapter.capability_registry import (
    all_capabilities,
    get_capability,
    list_model_names,
    register_model,
)
from penshot.providers.model_adapter.first_frame_builder import (
    build_first_frame_prompt,
    build_motion_prompt,
    build_package_references,
    split_static_motion,
)
from penshot.providers.model_adapter.image_to_video import (
    apply_image_to_video_routing,
    collect_plan_scene_violations,
    has_critical_text,
    should_use_image_to_video,
)
from penshot.providers.model_adapter.default_adapter import DefaultModelAdapter
from penshot.providers.model_adapter.model_adapter_factory import (
    adapt_instructions,
    get_adapter,
    resolve_model_name,
)
from penshot.providers.model_adapter.model_models import (
    PROMPT_SCHEMA_VERSION,
    AdaptedPromptPackage,
    AestheticBias,
    ModelCapability,
    PromptOverride,
    PromptReference,
    RouteDecision,
    RouteMode,
    RoutePlan,
    apply_overrides,
)
from penshot.providers.model_adapter.quality_gate import apply_quality_gate

__all__ = [
    "PROMPT_SCHEMA_VERSION",
    "AdaptedPromptPackage",
    "AestheticBias",
    "DefaultModelAdapter",
    "ModelCapability",
    "PromptOverride",
    "PromptReference",
    "RouteDecision",
    "RouteMode",
    "RoutePlan",
    "adapt_instructions",
    "all_capabilities",
    "apply_image_to_video_routing",
    "apply_overrides",
    "apply_quality_gate",
    "build_first_frame_prompt",
    "build_motion_prompt",
    "build_package_references",
    "collect_plan_scene_violations",
    "get_adapter",
    "get_capability",
    "has_critical_text",
    "list_model_names",
    "register_model",
    "resolve_model_name",
    "should_use_image_to_video",
    "split_static_motion",
]
