from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DecisionToolName(str, Enum):
    GET_INVENTORY = "get_inventory"
    GET_STOCKOUT_RISKS = "get_stockout_risks"
    GET_EXPIRY_ALERTS = "get_expiry_alerts"
    GET_PROCUREMENT_RECOMMENDATIONS = "get_procurement_recommendations"
    FIND_ELIGIBLE_TRANSFERS = "find_eligible_transfers"
    RUN_GLOBAL_OPTIMIZER = "run_global_optimizer"
    RUN_CRISIS_SIMULATION = "run_crisis_simulation"


class DecisionQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=1000)
    dataset_id: str | None = Field(default=None, max_length=64)

    @field_validator("question", mode="before")
    @classmethod
    def strip_question(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class DecisionToolExecution(BaseModel):
    tool_name: DecisionToolName
    status: Literal["succeeded", "failed"]
    summary: str
    result: dict[str, Any] | None = None
    error: str | None = None


class DecisionEvidence(BaseModel):
    evidence_id: str
    tool_name: DecisionToolName
    title: str
    source_ref: str
    details: dict[str, Any]


class DecisionAction(BaseModel):
    description: str
    evidence_refs: list[str] = Field(min_length=1)
    human_review_required: bool = True


class DecisionImpact(BaseModel):
    source_tool: DecisionToolName
    comparison: str
    metric: str
    baseline_value: float
    evaluated_value: float
    change: float
    unit: str
    change_unit: str
    evidence_refs: list[str] = Field(min_length=1)


class DecisionAssistantResponse(BaseModel):
    dataset_id: str
    is_synthetic: bool
    as_of_date: str
    response_mode: Literal["deterministic_fallback"]
    answer_status: Literal[
        "answered",
        "partial",
        "insufficient_evidence",
        "unsupported_question",
    ]
    situation_summary: str
    evidence: list[DecisionEvidence] = Field(default_factory=list)
    recommended_actions: list[DecisionAction] = Field(default_factory=list)
    expected_impact: list[DecisionImpact] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    tools_used: list[DecisionToolExecution] = Field(default_factory=list)
