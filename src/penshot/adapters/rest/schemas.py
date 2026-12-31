"""REST 请求与响应数据模型。"""

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.media import VideoStyle
from penshot.core.domain.shot_language import ShotLanguage
from penshot.core.domain.tasks import ProcessingStatus, TaskStatus
from penshot.harness.security.request_config import (
    sanitize_batch_config as sanitize_request_batch_config,
)
from penshot.harness.security.request_config import (
    sanitize_shot_config as sanitize_request_shot_config,
)
from penshot.harness.security.ssrf import validate_callback_url


class TaskListResponse(BaseModel):
    """任务列表响应"""

    tasks: list[dict[str, Any]]
    total: int
    page: int
    page_size: int


class CancelTaskResponse(BaseModel):
    """取消任务响应"""

    task_id: str
    status: str
    message: str
    cancelled_at: datetime


class ApprovalRequest(BaseModel):
    """人工审批请求。

    既支持社区版简化协议（intervention_id/response_type/response_payload），
    也兼容历史字段（decision/asset_edits/raw_input）。
    """

    intervention_id: str | None = Field(
        default=None, description="人工干预标识，用于阻止旧响应覆盖新干预"
    )
    comment: str | None = Field(default=None, description="人工审批意见（可选）")
    response_type: str | None = Field(
        default=None, description="简化协议响应类型，等价于 decision"
    )
    response_payload: dict[str, Any] | None = Field(
        default=None, description="简化协议响应载荷"
    )
    decision: str | None = Field(
        default=None,
        description="审批决策：CONTINUE/APPROVE/RETRY/REPAIR/ESCALATE/ABORT/EDIT_ASSET",
    )
    asset_edits: list[dict[str, Any]] = Field(
        default_factory=list, description="资产提示词编辑记录"
    )
    raw_input: str | None = Field(default=None, description="原始输入，仅用于审计")


class ApprovalStatusResponse(BaseModel):
    """人工审批上下文响应"""

    task_id: str
    status: str
    signal: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    interaction: dict[str, Any] | None = Field(
        default=None, description="共享契约 HumanInteraction 对象"
    )


class ApprovalSubmitResponse(BaseModel):
    """人工审批提交响应"""

    task_id: str
    accepted: bool
    message: str


class SyncProcessRequest(BaseModel):
    """同步处理请求"""

    script: str
    script_id: str | None = None
    language: ShotLanguage = ShotLanguage.ZH
    config: ShotConfig | None = None
    timeout: float = 300
    asset_manifest: dict[str, Any] | None = Field(
        default=None, description="下游回填的资产清单（asset_id -> asset_ref），可选"
    )

    @field_validator("config", mode="after")
    @classmethod
    def sanitize_config(cls, v: ShotConfig | None) -> ShotConfig | None:
        return sanitize_request_shot_config(v)


class ScriptDocumentResponse(BaseModel):
    """解析后的剧本文件内容。"""

    filename: str = Field(..., description="文件名或相对目录路径")
    format: str = Field(..., description="解析格式：txt/md/pdf/docx")
    content: str = Field(..., description="提取出的纯文本剧本")
    char_count: int = Field(..., description="提取文本字符数")
    size_bytes: int = Field(..., description="原始文件字节数")


class ScriptDirectoryLoadRequest(BaseModel):
    """按目录加载剧本请求。"""

    directory: str = Field(
        ..., min_length=1, description="剧本所在目录（服务器本机路径）"
    )
    recursive: bool = Field(default=False, description="是否递归扫描子目录")
    max_files: int = Field(
        default=50, ge=1, le=200, description="最多加载的剧本文件数量"
    )


class SkippedScriptFileResponse(BaseModel):
    """目录扫描中跳过的文件。"""

    filename: str = Field(..., description="相对目录路径")
    reason: str = Field(..., description="跳过原因")


class ScriptDirectoryLoadResponse(BaseModel):
    """按目录加载剧本响应。"""

    directory: str = Field(..., description="解析后的目录路径")
    recursive: bool = Field(..., description="是否递归扫描子目录")
    loaded_count: int = Field(..., description="成功加载的剧本数量")
    skipped_count: int = Field(..., description="跳过文件数量")
    ignored_count: int = Field(..., description="忽略的非剧本文件数量")
    truncated: bool = Field(..., description="是否因 max_files 限制未加载全部文件")
    scripts: list[ScriptDocumentResponse] = Field(
        default_factory=list, description="成功加载的剧本列表"
    )
    skipped: list[SkippedScriptFileResponse] = Field(
        default_factory=list, description="跳过文件列表"
    )


class ProcessRequest(BaseModel):
    """处理请求数据模型（用于 API 输入）

    Notes:
    - `config` 使用通用字典以保证可序列化并与内部 dataclass 互操作。
    - `script_id` 使用生成器作为默认值。
    """

    script: str = Field(..., min_length=1, description="原始剧本文本")
    style: VideoStyle = Field(
        default=VideoStyle.REALISTIC, min_length=1, description="视频风格"
    )
    config: ShotConfig | None = Field(
        default_factory=ShotConfig, description="处理配置（序列化形式）"
    )
    callback_url: str | None = Field(
        default=None, description="回调URL，处理完成后通知（可选）"
    )
    script_id: str | None = Field(
        default=None,
        description="剧本ID：如果是属于同一个剧本的不同请求，可以使用相同的ID，否则就是不同（可选）",
    )
    language: ShotLanguage | None = Field(
        default=ShotLanguage.ZH, description='剧本语言，例如 "zh" 或 "en"'
    )
    asset_manifest: dict[str, Any] | None = Field(
        default=None, description="下游回填的资产清单（asset_id -> asset_ref），可选"
    )

    @field_validator("language")
    def validate_language(cls, v):
        if v not in {ShotLanguage.ZH, ShotLanguage.EN}:
            raise ValueError("language must be one of: 'zh', 'en'")
        return v

    @field_validator("callback_url")
    @classmethod
    def validate_callback(cls, v: str | None) -> str | None:
        if v is not None:
            return validate_callback_url(v)
        return v

    @field_validator("config", mode="after")
    @classmethod
    def sanitize_config(cls, v: ShotConfig | None) -> ShotConfig | None:
        return sanitize_request_shot_config(v)


class ProcessResult(BaseModel):
    """处理结果响应模型（用于回调和最终响应）"""

    task_id: str
    script_id: str | None = None
    status: TaskStatus = Field(
        ..., description="任务状态（共享契约 TaskState 规范词表）"
    )
    success: bool = False
    data: dict[str, Any] | None = None
    message: str | None = None
    error_info: dict[str, Any] | None = Field(
        default=None, description="共享契约错误对象（失败时）"
    )
    agent_result: dict[str, Any] | None = Field(
        default=None, description="共享契约 Agent Result（成功时）"
    )
    execution_result: dict[str, Any] | None = Field(
        default=None, description="共享契约 Execution Result"
    )
    processing_time_ms: int | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None


class ErrorClassificationResponse(BaseModel):
    """共享契约错误分类。"""

    error_category: str
    severity: str
    retryable: bool
    retry_after_ms: int | None = None


class ErrorModelResponse(BaseModel):
    """共享契约错误对象。"""

    error_code: str
    error_category: str
    message: str
    occurred_at: str
    classification: ErrorClassificationResponse
    context: dict[str, Any] | None = None
    details: dict[str, Any] | None = None
    cause: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    """REST 统一错误响应。"""

    error: ErrorModelResponse
    status_code: int
    path: str | None = None


class BatchProcessResult(BaseModel):
    """批量处理结果模型（API 输出）"""

    batch_id: str
    total_tasks: int
    success_tasks: int
    failed_tasks: int
    pending_tasks: int
    processing_tasks: int
    results: list[ProcessingStatus] = Field(
        default_factory=list,
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BatchProcessRequest(BaseModel):
    """批量处理请求模型（API 输入）"""

    scripts: list[str] = Field(..., description="剧本列表")
    config: dict[str, Any] | None = Field(default_factory=dict)
    batch_id: str | None = None
    language: ShotLanguage = Field(
        default=ShotLanguage.ZH, description='剧本语言，例如 "zh" 或 "en"'
    )
    asset_manifests: list[dict[str, Any] | None] | None = Field(
        default=None,
        description="与 scripts 按下标对应的资产回填清单，可选（允许某条为 null）",
    )

    @field_validator("config", mode="after")
    @classmethod
    def sanitize_batch_config(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return sanitize_request_batch_config(v)

    @field_validator("asset_manifests")
    def validate_asset_manifests(cls, v, info):
        """确保回填清单与剧本数量一一对应"""
        scripts = info.data.get("scripts")
        if v is not None and scripts is not None and len(v) != len(scripts):
            raise ValueError("asset_manifests 长度必须与 scripts 一致")
        return v

    @field_validator("language")
    def validate_language(cls, v):
        if v not in {ShotLanguage.ZH, ShotLanguage.EN}:
            raise ValueError("language must be one of: 'zh', 'en'")
        return v

    @field_validator("scripts")
    def validate_scripts_length(cls, v):
        if not v or len(v) < 1:
            raise ValueError("scripts must contain at least 1 item")
        if len(v) > 50:
            raise ValueError("scripts contains too many items (max 50)")
        return v


class PublicConfigResponse(BaseModel):
    """对外公开的脱敏默认配置响应（排除本地路径、数据库连接串与内部客户端密钥对象）"""

    enable_llm: bool = True
    max_total_loops: int = 20
    loop_warning_issued: bool = False
    global_loop_exceeded: bool = False
    use_local_rules: bool = False
    max_shot_duration: float = 60.0
    min_shot_duration: float = 1.0
    default_shot_duration: float = 3.0
    llm_confidence: float = 0.6
    always_enhance: bool = True
    enable_enhance: bool = True
    duration_split_threshold: float = 5.5
    max_fragment_duration: float = 5.0
    min_fragment_duration: float = 1.0
    split_strategy: str = "simple"
    ai_splitter_enabled: bool = True
    video_model: str = ""
    audio_model: str = ""
    default_negative_prompt: str = ""
    default_style: str = ""
    video_seed: int | None = None
    max_prompt_length: int = 200
    min_prompt_length: int = 20
    prompt_length_max_threshold: int = 220
    prompt_length_min_threshold: int = 10
    auto_continue_on_human_intervention: bool = False
    human_intervention_mode: str = "interactive"
    human_intervention_timeout: int = 300
    workflow_timeout: int = 1800
    checkpoint_mode: str = "auto"
    max_checkpoints_per_script: int = 10
    enable_llm_cache: bool = False
    cache_ttl_seconds: int = 300
    cache_mode: str = "strict"
    cache_only_for: list[str] | None = None
    llm_task_max_tokens: int = 200000
    llm_task_max_cost: float = 0.0

    @classmethod
    def from_shot_config(cls, cfg: ShotConfig) -> "PublicConfigResponse":
        data = {
            name: getattr(cfg, name) for name in cls.model_fields if hasattr(cfg, name)
        }
        return cls(**data)
