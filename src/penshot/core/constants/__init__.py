"""PenShot 领域常量统一出口。

按领域拆分模块，避免出现单一“万能常量文件”：
- ``schema``：跨节点契约版本
- ``recall``：本地模板召回与元数据约束
- ``character``：角色相关词表（如非角色占位词）
- ``appearance``：角色外观词表（按语言分组）
- ``continuity``：连续性检查词表与阈值（按语言分组）
- ``security``：敏感字段序列化掩码等安全常量
"""

from penshot.core.constants.appearance import (
    ACCESSORY_KEYWORDS,
    ACCESSORY_ONLY_KEYWORDS,
    BODY_KEYWORDS,
    EXCLUDE_KEYWORDS,
    FACE_KEYWORDS,
    GARMENT_NOUNS,
    HAIR_KEYWORDS,
    STATE_KEYWORDS,
)
from penshot.core.constants.character import (
    NON_CHARACTER_NAMES,
    NON_CHARACTER_NAMES_EN,
    NON_CHARACTER_NAMES_ZH,
)
from penshot.core.constants.continuity import (
    ACTION_SYNONYM_GROUPS,
    ACTION_SYNONYM_GROUPS_ZH,
    CONTINUITY_WINDOW_OVERLAP,
    CONTINUITY_WINDOW_SCENES,
    HOLDING_VERBS,
    HOLDING_VERBS_ZH,
    PROP_OBJECT_PATTERN_TEMPLATES,
    get_action_synonym_groups,
    get_holding_verbs,
    get_prop_object_pattern_template,
)
from penshot.core.constants.recall import (
    MAX_METADATA_LENGTH,
    PROMPT_TEMPLATE_METADATA_KEYS,
    PROMPT_TEMPLATE_METADATA_TYPE,
)
from penshot.core.constants.schema import PENSHOT_SCHEMA_VERSION
from penshot.core.constants.security import SECRET_MASK

__all__ = [
    "ACCESSORY_KEYWORDS",
    "ACCESSORY_ONLY_KEYWORDS",
    "ACTION_SYNONYM_GROUPS",
    "ACTION_SYNONYM_GROUPS_ZH",
    "BODY_KEYWORDS",
    "CONTINUITY_WINDOW_OVERLAP",
    "CONTINUITY_WINDOW_SCENES",
    "EXCLUDE_KEYWORDS",
    "FACE_KEYWORDS",
    "GARMENT_NOUNS",
    "HAIR_KEYWORDS",
    "HOLDING_VERBS",
    "HOLDING_VERBS_ZH",
    "MAX_METADATA_LENGTH",
    "NON_CHARACTER_NAMES",
    "NON_CHARACTER_NAMES_EN",
    "NON_CHARACTER_NAMES_ZH",
    "PENSHOT_SCHEMA_VERSION",
    "PROMPT_TEMPLATE_METADATA_KEYS",
    "PROMPT_TEMPLATE_METADATA_TYPE",
    "PROP_OBJECT_PATTERN_TEMPLATES",
    "SECRET_MASK",
    "STATE_KEYWORDS",
    "get_action_synonym_groups",
    "get_holding_verbs",
    "get_prop_object_pattern_template",
]
