"""Deterministic Noisy-OR fraud risk aggregator (EvidenceStore-only, zero file I/O)."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from src.evidence_store import EvidenceStore, FraudAssessment
from src.fraud.signals import (
    ESTIMATE_BEFORE_INCIDENT_WEIGHT,
    FraudSignal,
    evaluate_all_signals,
)

# Thresholds (Option B expert priors, set while CLM-SYN-004 was known):
# - Score < FRAUD_WATCH_THRESHOLD (0.20): low risk / clean
# - FRAUD_WATCH_THRESHOLD <= Score < FRAUD_REVIEW_THRESHOLD (0.50): watch band
# - Score >= FRAUD_REVIEW_THRESHOLD (0.50): fraud_review (triggers Clause C-04)
# Reasoning: a single date anomaly alone (weight 0.35) is a watch signal;
# fraud review needs a corroborating discrepancy.
FRAUD_WATCH_THRESHOLD = 0.20
FRAUD_REVIEW_THRESHOLD = 0.50


class FraudAggregationResult(BaseModel):
    """Detailed fraud aggregation output keeping structured FraudSignal objects."""

    model_config = ConfigDict(extra="forbid")

    assessment: FraudAssessment
    structured_signals: list[FraudSignal] = Field(default_factory=list)
    not_evaluated: list[str] = Field(default_factory=list)


def combine_noisy_or(weights: Sequence[float]) -> float:
    """Combine independent signal weights in [0, 1] using Noisy-OR.

    Formula: score = 1 - product(1 - weight_i) for all weight_i in weights.
    Properties: bounded in [0.0, 1.0], score = 0.0 when weights is empty,
    and strictly non-decreasing (monotonic) when adding any signal weight >= 0.
    """
    complement_product = 1.0
    for weight in weights:
        if not (0.0 <= weight <= 1.0):
            raise ValueError(f"Signal weight must be in [0, 1], got: {weight}")
        complement_product *= 1.0 - weight
    return round(1.0 - complement_product, 6)


def serialize_signal(signal: FraudSignal) -> str:
    """Serialize a FraudSignal into the EvidenceStore schema string format."""
    cited = ", ".join(signal.evidence_ids)
    return f"{signal.code}: {signal.description} [{cited}]"


def classify_risk_band(score: float, not_evaluated: Sequence[str] = ()) -> str:
    """Classify a numeric score into low, watch, high, or unknown risk bands."""
    if score >= FRAUD_REVIEW_THRESHOLD:
        return "high"
    has_missing_core = any(
        item.startswith(("AMOUNT_MISMATCH:", "ESTIMATE_BEFORE_INCIDENT:"))
        for item in not_evaluated
    )
    if score < FRAUD_WATCH_THRESHOLD and has_missing_core:
        return "unknown"
    if score >= FRAUD_WATCH_THRESHOLD:
        return "watch"
    return "low"


def aggregate_fraud_detailed(
    store: EvidenceStore,
    *,
    estimate_before_incident_weight: float = ESTIMATE_BEFORE_INCIDENT_WEIGHT,
) -> FraudAggregationResult:
    """Evaluate all signals and combine them via Noisy-OR, keeping structured signals."""
    evaluation = evaluate_all_signals(
        store,
        estimate_before_incident_weight=estimate_before_incident_weight,
    )
    score = combine_noisy_or([sig.weight for sig in evaluation.signals])
    assessment = FraudAssessment(
        score=score,
        signals=[serialize_signal(sig) for sig in evaluation.signals],
    )
    return FraudAggregationResult(
        assessment=assessment,
        structured_signals=evaluation.signals,
        not_evaluated=evaluation.not_evaluated,
    )


def aggregate_fraud(store: EvidenceStore) -> FraudAssessment:
    """Aggregate explainable fraud signals from an EvidenceStore into a FraudAssessment."""
    return aggregate_fraud_detailed(store).assessment
