"""Pydantic v2 models mirroring contracts/evidence-store.schema.json."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Domain(str, Enum):
    """Supported insurance claim domains."""

    AUTO = "auto"


class SourceType(str, Enum):
    """Supported evidence source modalities."""

    FORM = "form"
    IMAGE = "image"
    PDF = "pdf"
    AUDIO = "audio"
    CONTRACT = "contract"


class ConsistencyStatus(str, Enum):
    """Cross-modality consistency assessment statuses."""

    CONSISTENT = "consistent"
    AMBIGUOUS = "ambiguous"
    INCONSISTENT = "inconsistent"

 
class Evidence(BaseModel):
    """Single structured piece of evidence extracted by a specialist agent."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(..., pattern=r"^ev-[a-z0-9-]+$")
    source_type: SourceType
    source_ref: str | None = None
    claim: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    attributes: dict[str, Any] | None = None


class FraudAssessment(BaseModel):
    """Fraud risk score and explainable signals aggregated from the evidence."""

    model_config = ConfigDict(extra="forbid")

    score: float = Field(..., ge=0.0, le=1.0)
    signals: list[str]


class ConsistencyReport(BaseModel):
    """Consistency audit status and list of detected issues."""

    model_config = ConfigDict(extra="forbid")

    status: ConsistencyStatus
    issues: list[str]


class EvidenceStore(BaseModel):
    """Validated structured contract passed to the blind arbiter."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    domain: Domain
    evidences: list[Evidence]
    fraud: FraudAssessment
    consistency: ConsistencyReport


def has_evidence_id(store: EvidenceStore, evidence_id: str) -> bool:
    """Return True if evidence_id exists in store.evidences."""
    return any(evidence.evidence_id == evidence_id for evidence in store.evidences)
