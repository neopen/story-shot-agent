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

from penshot.neopen.agent.model_adapter.capability_registry import (
    all_capabilities,
    get_capability,
    list_model_names,
    register_model,
)
from penshot.neopen.agent.model_adapter.model_adapter_factory import (
    adapt_instructions,
    get_adapter,
    resolve_model_name,
)
from penshot.neopen.agent.model_adapter.first_frame_builder import (
    build_first_frame_prompt,
    build_motion_prompt,
    build_package_references,
    split_static_motion,
)
from penshot.neopen.agent.model_adapter.image_to_video import (
    apply_image_to_video_routing,
    collect_plan_scene_violations,
    has_critical_text,
    should_use_image_to_video,
)
from penshot.neopen.agent.model_adapter.quality_gate import apply_quality_gate
from penshot.neopen.agent.model_adapter.model_models import (
    AdaptedPromptPackage,
    AestheticBias,
    ModelCapability,
    PROMPT_SCHEMA_VERSION,
    PromptOverride,
    PromptReference,
    RouteDecision,
    RouteMode,
    RoutePlan,
    apply_overrides,
)

__all__ = [
    "ModelCapability",
    "AdaptedPromptPackage",
    "PROMPT_SCHEMA_VERSION",
    "PromptOverride",
    "PromptReference",
    "RouteDecision",
    "RoutePlan",
    "RouteMode",
    "AestheticBias",
    "apply_overrides",
    "register_model",
    "get_capability",
    "list_model_names",
    "all_capabilities",
    "get_adapter",
    "resolve_model_name",
    "adapt_instructions",
    "build_first_frame_prompt",
    "build_motion_prompt",
    "build_package_references",
    "split_static_motion",
    "apply_quality_gate",
    "apply_image_to_video_routing",
    "collect_plan_scene_violations",
    "has_critical_text",
    "should_use_image_to_video",
]
