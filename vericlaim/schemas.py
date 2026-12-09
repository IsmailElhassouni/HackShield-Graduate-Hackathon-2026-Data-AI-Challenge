"""Typed data contracts shared by every stage of the pipeline.

The EvidenceStore model mirrors contracts/evidence-store.schema.json and is
additionally validated against that JSON schema (see validator.py).
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ErrorState(str, Enum):
    """Minimal error states required by ARCHITECTURE.md."""

    INVALID_INPUT = "invalid_input"
    LOW_QUALITY = "low_quality"
    EXTRACTION_FAILED = "extraction_failed"
    CITATION_INVALID = "citation_invalid"
    NEEDS_HUMAN_REVIEW = "needs_human_review"


class Decision(str, Enum):
    COVERED = "covered"
    NOT_COVERED = "not_covered"
    UNDETERMINED = "undetermined"


class Route(str, Enum):
    AUTOMATIC = "automatic"
    HUMAN_REVIEW = "human_review"
    FRAUD_REVIEW = "fraud_review"


SourceType = Literal["form", "image", "pdf", "audio", "contract"]


class Evidence(BaseModel):
    evidence_id: str = Field(pattern=r"^ev-[a-z0-9-]+$")
    source_type: SourceType
    source_ref: str = ""
    claim: str
    confidence: float = Field(ge=0, le=1)
    attributes: dict[str, Any] = Field(default_factory=dict)


class FraudSignal(BaseModel):
    """One explainable contribution to the fraud-risk score."""

    code: str
    description: str
    weight: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)


class FraudBlock(BaseModel):
    score: float = Field(ge=0, le=1)
    signals: list[str] = Field(default_factory=list)
    # Extensions (allowed: the JSON schema does not forbid extra properties).
    risk_band: Literal["low", "medium", "high", "unknown"] | None = None
    details: list[FraudSignal] = Field(default_factory=list)


class ConsistencyBlock(BaseModel):
    status: Literal["consistent", "ambiguous", "inconsistent"]
    issues: list[str] = Field(default_factory=list)
    material_codes: list[str] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)


class EvidenceStore(BaseModel):
    """The only object the arbiter is allowed to read."""

    claim_id: str
    domain: Literal["auto"] = "auto"
    evidences: list[Evidence] = Field(default_factory=list)
    fraud: FraudBlock = FraudBlock(score=0.0, signals=[])
    consistency: ConsistencyBlock = ConsistencyBlock(status="consistent", issues=[])

    def ids(self) -> set[str]:
        return {e.evidence_id for e in self.evidences}

    def clause_ids(self) -> set[str]:
        return {
            e.attributes["clause_id"]
            for e in self.evidences
            if e.source_type == "contract" and "clause_id" in e.attributes
        }

    def get(self, evidence_id: str) -> Evidence | None:
        return next((e for e in self.evidences if e.evidence_id == evidence_id), None)

    def by_kind(self, kind: str) -> list[Evidence]:
        return [e for e in self.evidences if e.attributes.get("kind") == kind]

    def first(self, kind: str) -> Evidence | None:
        found = self.by_kind(kind)
        return found[0] if found else None


class StageResult(BaseModel):
    """Trace of one orchestrator stage (observable even when it fails)."""

    stage: str
    status: Literal["ok", "partial", "failed", "skipped"]
    duration_ms: float
    error_state: ErrorState | None = None
    message: str = ""


class ClaimDecision(BaseModel):
    """Final output; every citation must resolve in the EvidenceStore."""

    claim_id: str
    decision: Decision
    route: Route
    fraud_score: float = Field(ge=0, le=1)
    fraud_risk: Literal["low", "medium", "high", "unknown"]
    fraud_signals: list[str] = Field(default_factory=list)
    eligible_amount_eur: float | None = None
    citations: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    needs_human_review: bool
    error_states: list[ErrorState] = Field(default_factory=list)
    explanation: str
    reasoning: list[str] = Field(default_factory=list)

    @field_validator("citations")
    @classmethod
    def _no_empty_citation(cls, v: list[str]) -> list[str]:
        if any(not c.strip() for c in v):
            raise ValueError("empty citation")
        return v
