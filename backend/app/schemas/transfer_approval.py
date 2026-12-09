from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.supply_intelligence import (
    OptimizationTransfer,
    TransferOptimizationResponse,
)


class TransferProposalStatus(str, Enum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    STALE = "stale"
    SUPERSEDED = "superseded"


class TransferProposalGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str | None = Field(default=None, max_length=64)


class TransferProposalReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_review_fields(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class TransferOperatorIdentityResponse(BaseModel):
    operator_identifier: Literal["operator-01", "supervisor-01"]
    role: Literal["reviewer", "supervisor"]


class TransferProposalRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    proposal_id: str
    dataset_id: str
    optimizer_run_id: str
    source_snapshot_hash: str
    status: TransferProposalStatus
    recommendation: OptimizationTransfer
    batch_expiry_date: date
    generated_by: str
    generated_at: datetime


class TransferProposalRunRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    optimizer_run_id: str
    dataset_id: str
    source_snapshot_hash: str
    optimizer_result_hash: str
    solver_status: str
    is_synthetic: bool
    generated_by: str
    generated_at: datetime
    optimizer_response: TransferOptimizationResponse


class TransferProposalListResponse(BaseModel):
    dataset_id: str
    is_synthetic: bool
    proposals: list[TransferProposalRecord]


class TransferProposalGenerationResponse(BaseModel):
    dataset_id: str
    is_synthetic: bool
    optimizer_run: TransferProposalRunRecord
    proposals: list[TransferProposalRecord]
    already_generated: bool


class TransferProposalDetailResponse(BaseModel):
    proposal: TransferProposalRecord
    optimizer_run: TransferProposalRunRecord


class TransferProposalAuditRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    audit_id: str
    dataset_id: str
    proposal_id: str
    optimizer_run_id: str
    previous_status: TransferProposalStatus | None
    new_status: TransferProposalStatus
    operator_identifier: str
    recorded_at: datetime
    reason: str


class TransferProposalAuditResponse(BaseModel):
    proposal_id: str
    dataset_id: str
    history: list[TransferProposalAuditRecord]
