"""Deterministic decision and routing evaluation metrics (zero file I/O)."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from src.arbiter.gate import ArbiterOutcome


class DecisionMetrics(BaseModel):
    """Aggregate decision accuracy, routing accuracy, review rate, and citation safety."""

    model_config = ConfigDict(extra="forbid")

    total: int = Field(..., ge=0)
    decision_accuracy: float = Field(..., ge=0.0, le=1.0)
    routing_accuracy: float = Field(..., ge=0.0, le=1.0)
    human_review_rate: float = Field(..., ge=0.0, le=1.0)
    invalid_citation_rate: float = Field(..., ge=0.0, le=1.0)


def compute_decision_metrics(
    evaluated: Sequence[tuple[ArbiterOutcome, str, str]],
) -> DecisionMetrics:
    """Compute decision & routing metrics over (outcome, expected_decision, expected_route).

    `invalid_citation_rate` measures the fraction of outcomes where the arbiter
    draft was rejected for invalid citations (or where no valid decision exists);
    on healthy runs this must be 0.0.
    """
    total = len(evaluated)
    if total == 0:
        return DecisionMetrics(
            total=0,
            decision_accuracy=0.0,
            routing_accuracy=0.0,
            human_review_rate=0.0,
            invalid_citation_rate=0.0,
        )

    decision_correct = 0
    route_correct = 0
    human_review_count = 0
    invalid_citation_count = 0

    for outcome, expected_decision, expected_route in evaluated:
        if not outcome.accepted or not outcome.citation_check.ok or outcome.decision is None:
            invalid_citation_count += 1

        if outcome.decision is not None:
            if outcome.decision.decision.value == expected_decision:
                decision_correct += 1
            if outcome.decision.route.value == expected_route:
                route_correct += 1
            if outcome.decision.needs_human_review:
                human_review_count += 1

    return DecisionMetrics(
        total=total,
        decision_accuracy=round(decision_correct / total, 6),
        routing_accuracy=round(route_correct / total, 6),
        human_review_rate=round(human_review_count / total, 6),
        invalid_citation_rate=round(invalid_citation_count / total, 6),
    )
