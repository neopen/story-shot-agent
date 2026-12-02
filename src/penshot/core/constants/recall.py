"""Constants for local template recall and metadata hygiene."""

MAX_METADATA_LENGTH = 256
PROMPT_TEMPLATE_METADATA_TYPE = "prompt_template"
PROMPT_TEMPLATE_MIN_SIMILARITY = 0.80
PROMPT_TEMPLATE_RECALL_TOP_K = 2
PROMPT_TEMPLATE_RECALL_MAX_INJECTED = 6
PROMPT_TEMPLATE_METADATA_KEYS = frozenset(
    {
        "type",
        "hash",
        "script_id",
        "timestamp",
        "quality_score",
        "fragment_id",
        "scene",
        "style",
        "shot_type",
        "duration",
        "task_id",
        "source",
        "schema_version",
        "audit_status",
    }
)
