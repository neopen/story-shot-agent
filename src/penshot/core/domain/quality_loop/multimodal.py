"""下游多模态 QA 的厂商无关结果契约；PenShot 不负责生成音视频。"""

from typing import Any

from pydantic import BaseModel, Field


class MediaEvidence(BaseModel):
    asset_ref: str
    media_type: str
    timestamp_ms: int | None = None
    source_shot_id: str | None = None
    description: str
    confidence: float = Field(default=0.5, ge=0, le=1)


class MediaQAFinding(BaseModel):
    code: str
    severity: str = "warning"
    message: str
    shot_refs: list[str] = Field(default_factory=list)
    evidence: list[MediaEvidence] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MediaQAReport(BaseModel):
    provider: str
    status: str
    findings: list[MediaQAFinding] = Field(default_factory=list)
    checked_asset_refs: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
