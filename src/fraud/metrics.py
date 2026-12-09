"""Deterministic fraud classification metrics and threshold sensitivity analysis."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import median

from pydantic import BaseModel, ConfigDict, Field

from src.evidence_store import EvidenceStore
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FRAUD_WATCH_THRESHOLD,
    aggregate_fraud_detailed,
)
from src.fraud.signals import ESTIMATE_BEFORE_INCIDENT_WEIGHT


class ConfusionMatrix(BaseModel):
    """Binary confusion matrix for the positive fraud_review class."""

    model_config = ConfigDict(extra="forbid")

    tp: int = Field(..., ge=0)
    fp: int = Field(..., ge=0)
    tn: int = Field(..., ge=0)
    fn: int = Field(..., ge=0)


class ScoreDistribution(BaseModel):
    """Summary statistics of fraud scores across evaluated claims."""

    model_config = ConfigDict(extra="forbid")

    count: int = Field(..., ge=0)
    min_score: float | None = None
    max_score: float | None = None
    mean_score: float | None = None
    median_score: float | None = None
    above_review_threshold: int = Field(..., ge=0)
    in_watch_band: int = Field(..., ge=0)
    below_watch_threshold: int = Field(..., ge=0)


class FraudMetrics(BaseModel):
    """Precision, recall, F1, confusion matrix, and score distribution."""

    model_config = ConfigDict(extra="forbid")

    precision: float = Field(..., ge=0.0, le=1.0)
    recall: float = Field(..., ge=0.0, le=1.0)
    f1: float = Field(..., ge=0.0, le=1.0)
    confusion_matrix: ConfusionMatrix
    score_distribution: ScoreDistribution


class CaseSensitivity(BaseModel):
    """Sensitivity of one claim to varying ESTIMATE_BEFORE_INCIDENT weight."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    current_score: float = Field(..., ge=0.0, le=1.0)
    expected_high_risk: bool
    margin_to_threshold: float
    valid_weights: list[float]
    min_valid_weight: float | None = None
    max_valid_weight: float | None = None


class WeightSensitivityReport(BaseModel):
    """Sensitivity analysis across synthetic claims for ESTIMATE_BEFORE_INCIDENT."""

    model_config = ConfigDict(extra="forbid")

    parameter_name: str
    current_weight: float
    review_threshold: float
    clm_syn_004_score: float | None = None
    clm_syn_004_margin: float | None = None
    cases: list[CaseSensitivity]
    joint_valid_weights: list[float]
    joint_min_weight: float | None = None
    joint_max_weight: float | None = None


def compute_fraud_metrics(
    pairs: Sequence[tuple[str, str]],
    scores: Sequence[float] | None = None,
    *,
    positive_label: str = "fraud_review",
    review_threshold: float = FRAUD_REVIEW_THRESHOLD,
    watch_threshold: float = FRAUD_WATCH_THRESHOLD,
) -> FraudMetrics:
    """Compute precision, recall, F1, confusion matrix, and score distribution.

    Each pair is (predicted_label, expected_label).
    """
    tp = fp = tn = fn = 0
    for predicted, expected in pairs:
        pred_pos = predicted == positive_label
        exp_pos = expected == positive_label
        if pred_pos and exp_pos:
            tp += 1
        elif pred_pos and not exp_pos:
            fp += 1
        elif not pred_pos and exp_pos:
            fn += 1
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    score_list = list(scores) if scores is not None else []
    if score_list:
        dist = ScoreDistribution(
            count=len(score_list),
            min_score=min(score_list),
            max_score=max(score_list),
            mean_score=round(sum(score_list) / len(score_list), 6),
            median_score=round(float(median(score_list)), 6),
            above_review_threshold=sum(1 for s in score_list if s >= review_threshold),
            in_watch_band=sum(1 for s in score_list if watch_threshold <= s < review_threshold),
            below_watch_threshold=sum(1 for s in score_list if s < watch_threshold),
        )
    else:
        dist = ScoreDistribution(
            count=0,
            above_review_threshold=0,
            in_watch_band=0,
            below_watch_threshold=0,
        )

    return FraudMetrics(
        precision=round(precision, 6),
        recall=round(recall, 6),
        f1=round(f1, 6),
        confusion_matrix=ConfusionMatrix(tp=tp, fp=fp, tn=tn, fn=fn),
        score_distribution=dist,
    )


def compute_estimate_date_weight_sensitivity(
    stores_by_claim: Mapping[str, EvidenceStore],
    expected_high_risk: Mapping[str, bool],
    *,
    step: float = 0.05,
    review_threshold: float = FRAUD_REVIEW_THRESHOLD,
) -> WeightSensitivityReport:
    """Sweep ESTIMATE_BEFORE_INCIDENT weight in [0.00, 1.00] to measure threshold margin.

    Diagnostic report only (for documenting limitations); never used to tune weights.
    """
    steps_count = int(round(1.0 / step))
    grid = [round(i * step, 2) for i in range(steps_count + 1)]

    cases: list[CaseSensitivity] = []
    joint_set: set[float] = set(grid)
    clm_004_score: float | None = None
    clm_004_margin: float | None = None

    for claim_id, store in stores_by_claim.items():
        exp_high = expected_high_risk[claim_id]
        current_res = aggregate_fraud_detailed(
            store, estimate_before_incident_weight=ESTIMATE_BEFORE_INCIDENT_WEIGHT
        )
        current_score = current_res.assessment.score
        margin = round(
            (current_score - review_threshold) if exp_high else (review_threshold - current_score),
            6,
        )

        if claim_id == "CLM-SYN-004":
            clm_004_score = current_score
            clm_004_margin = margin

        valid_for_case: list[float] = []
        for candidate_w in grid:
            score = aggregate_fraud_detailed(
                store, estimate_before_incident_weight=candidate_w
            ).assessment.score
            on_expected_side = (score >= review_threshold) if exp_high else (score < review_threshold)
            if on_expected_side:
                valid_for_case.append(candidate_w)

        joint_set &= set(valid_for_case)
        cases.append(
            CaseSensitivity(
                claim_id=claim_id,
                current_score=current_score,
                expected_high_risk=exp_high,
                margin_to_threshold=margin,
                valid_weights=valid_for_case,
                min_valid_weight=min(valid_for_case) if valid_for_case else None,
                max_valid_weight=max(valid_for_case) if valid_for_case else None,
            )
        )

    joint_sorted = sorted(joint_set)
    return WeightSensitivityReport(
        parameter_name="ESTIMATE_BEFORE_INCIDENT_WEIGHT",
        current_weight=ESTIMATE_BEFORE_INCIDENT_WEIGHT,
        review_threshold=review_threshold,
        clm_syn_004_score=clm_004_score,
        clm_syn_004_margin=clm_004_margin,
        cases=cases,
        joint_valid_weights=joint_sorted,
        joint_min_weight=min(joint_sorted) if joint_sorted else None,
        joint_max_weight=max(joint_sorted) if joint_sorted else None,
    )


def format_sensitivity_report(report: WeightSensitivityReport) -> str:
    """Format a WeightSensitivityReport for console display or evaluation logs."""
    lines = [
        f"Sensitivity report ({report.parameter_name}, current={report.current_weight:.2f}, "
        f"review_threshold={report.review_threshold:.2f}, step=0.05):"
    ]
    if report.clm_syn_004_score is not None and report.clm_syn_004_margin is not None:
        lines.append(
            f"  CLM-SYN-004 score={report.clm_syn_004_score:.2f}, "
            f"margin below threshold={report.clm_syn_004_margin:+.2f}"
        )
    for case in report.cases:
        side = ">= threshold" if case.expected_high_risk else "< threshold"
        if case.min_valid_weight is not None and case.max_valid_weight is not None:
            w_range = f"[{case.min_valid_weight:.2f}, {case.max_valid_weight:.2f}]"
        else:
            w_range = "none"
        lines.append(
            f"  {case.claim_id}: score={case.current_score:.4f} (expected {side}, "
            f"margin={case.margin_to_threshold:+.4f}), valid w range={w_range}"
        )
    if report.joint_min_weight is not None and report.joint_max_weight is not None:
        joint_range = f"[{report.joint_min_weight:.2f}, {report.joint_max_weight:.2f}]"
    else:
        joint_range = "none"
    lines.append(f"  Joint valid weight range across all cases: {joint_range}")
    return "\n".join(lines)
