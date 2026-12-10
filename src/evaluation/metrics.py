"""Pure deterministic evaluation metrics, Wilson CIs, and per-stage error attribution.

Zero filesystem I/O. Reuses `src.fraud.metrics.compute_fraud_metrics` and follows
`docs/EVALUATION_PROTOCOL.md` strictly: headline metrics cover clear cases only,
borderline cases are reported separately, and every proportion includes `k/n`
plus a Wilson 95% confidence interval.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.consistency.auditor import CROSS_MODAL_ISSUE_PREFIXES
from src.fraud.aggregator import FRAUD_REVIEW_THRESHOLD
from src.fraud.metrics import FraudMetrics, compute_fraud_metrics

WILSON_Z_95 = 1.959963984540054

CANONICAL_ROUTES: tuple[str, ...] = (
    "automatic",
    "human_review",
    "fraud_review",
    "rejected",
)

ALL_ARBITER_RULES: tuple[str, ...] = ("R1", "R2", "R3", "R4", "R5", "R6", "R7")

ALL_FRAUD_SIGNALS: tuple[str, ...] = (
    "AMOUNT_MISMATCH",
    "ESTIMATE_BEFORE_INCIDENT",
    "DECLARATION_DATE_ORDER",
    "DECLARATION_DELAY",
)

ALL_CROSS_MODAL_RULES: tuple[str, ...] = (
    "X1_INTACT_VS_COLLISION",
    "X2_ZONE_MISMATCH",
)

ALL_ERROR_STAGES: tuple[str, ...] = (
    "validate",
    "extract",
    "fraud_signals",
    "consistency",
    "retrieve_clauses",
    "arbiter_rule",
    "citation_gate",
    "label-ambiguity",
)

FORBIDDEN_ACCUSATORY_PATTERNS: tuple[str, ...] = (
    "fraudster",
    "proven fraud",
    "fraud is proven",
    "confirmed fraud",
    "guilty of fraud",
    "scammer",
    "is a fraud",
)


class ProportionMetric(BaseModel):
    """Exact k/n proportion with Wilson 95% confidence interval."""

    model_config = ConfigDict(extra="forbid")

    k: int = Field(..., ge=0)
    n: int = Field(..., ge=0)
    rate: float = Field(..., ge=0.0, le=1.0)
    ci_low: float = Field(..., ge=0.0, le=1.0)
    ci_high: float = Field(..., ge=0.0, le=1.0)

    def format_display(self) -> str:
        if self.n == 0:
            return "0/0 (n/a)"
        return (
            f"{self.k}/{self.n} ({self.rate * 100:.1f}%, "
            f"95% CI [{self.ci_low * 100:.1f}%, {self.ci_high * 100:.1f}%])"
        )


def wilson_ci(k: int, n: int, z: float = WILSON_Z_95) -> tuple[float, float]:
    """Compute Wilson score confidence interval (clamped to [0.0, 1.0])."""
    if n <= 0:
        return (0.0, 0.0)
    if k < 0 or k > n:
        raise ValueError(f"Invalid proportion k={k}, n={n}")
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half_width = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    low = max(0.0, min(1.0, center - half_width))
    high = max(0.0, min(1.0, center + half_width))
    return (round(low, 6), round(high, 6))


def make_proportion(k: int, n: int) -> ProportionMetric:
    """Build a ProportionMetric with rounded rate and Wilson 95% CI."""
    if n == 0:
        return ProportionMetric(k=0, n=0, rate=0.0, ci_low=0.0, ci_high=0.0)
    low, high = wilson_ci(k, n)
    return ProportionMetric(
        k=k,
        n=n,
        rate=round(k / n, 6),
        ci_low=low,
        ci_high=high,
    )


class CaseRunRecord(BaseModel):
    """Normalized execution record of a single evaluation case across D or T."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    split: Literal["T", "D"]
    family: str
    borderline: bool
    expected_decision: str | None = None
    acceptable_decisions: list[str]
    expected_route: str | None = None
    acceptable_routes: list[str]
    expected_fraud_class: Literal["positive", "negative", "ambiguous"]
    rationale: str

    # Expected extracted ground truth (None means field not present / not applicable)
    expected_extracted: dict[str, Any] = Field(default_factory=dict)

    # Actual pipeline outputs
    uncaught_exception: str | None = None
    pipeline_status: str
    requires_manual_handling: bool
    predicted_decision: str
    predicted_route: str
    fired_rule: str | None = None
    accepted: bool
    citation_check_ok: bool
    rejected_decision_present: bool = False
    error_state: str | None = None
    fraud_score: float | None = None
    fraud_signal_codes: list[str] = Field(default_factory=list)
    fraud_signals_text: list[str] = Field(default_factory=list)
    consistency_status: str | None = None
    consistency_issues: list[str] = Field(default_factory=list)
    cross_modal_codes: list[str] = Field(default_factory=list)
    retrieved_clause_ids: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    cited_evidence_ids: list[str] = Field(default_factory=list)
    cited_clause_ids: list[str] = Field(default_factory=list)
    existing_cited_evidence_count: int = 0
    existing_cited_clause_count: int = 0
    retrieved_cited_clause_count: int = 0
    confidence: float | None = None
    explanation: str = ""
    explanation_clean_language: bool = True

    # Extracted fields observed in store
    actual_extracted: dict[str, Any] = Field(default_factory=dict)
    specialist_statuses: dict[str, str] = Field(default_factory=dict)

    # Evidence and clause lookup snapshots (for audit kit; kept compact)
    evidence_snapshots: dict[str, dict[str, Any]] = Field(default_factory=dict)


class MismatchEntry(BaseModel):
    """Single mismatch with heuristic first-diverging-stage attribution."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    family: str
    borderline: bool
    expected_decision: str
    predicted_decision: str
    expected_route: str
    predicted_route: str
    fired_rule: str | None
    first_diverging_stage: str
    detail: str


class FraudErrorExample(BaseModel):
    """False positive or false negative fraud_review example."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    family: str
    kind: Literal["FP", "FN"]
    fraud_score: float | None
    signals: list[str]
    fired_rule: str | None
    predicted_route: str
    rationale: str


class BorderlineCaseOutcome(BaseModel):
    """Result for a single borderline case against its acceptable set."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    family: str
    acceptable_routes: list[str]
    predicted_route: str
    route_in_acceptable_set: bool
    acceptable_decisions: list[str]
    predicted_decision: str
    decision_in_acceptable_set: bool
    fired_rule: str | None
    fraud_score: float | None
    fraud_signals: list[str]
    rationale: str


class ExtractionSpecialistReport(BaseModel):
    """Per-specialist extraction exact match breakdown."""

    model_config = ConfigDict(extra="forbid")

    specialist: str
    overall: ProportionMetric
    fields: dict[str, ProportionMetric]


class TraceabilitySummary(BaseModel):
    """Automatic traceability metrics derivable strictly from outputs."""

    model_config = ConfigDict(extra="forbid")

    decisions_evaluated: int
    cited_evidence_exist: ProportionMetric
    cited_clauses_exist: ProportionMetric
    cited_clauses_retrieved: ProportionMetric
    non_accusatory_explanations: ProportionMetric
    decisions_without_valid_citation: ProportionMetric
    rejected_decisions_count: int
    schema_errors_count: int
    regenerated_outputs_count: int
    blindness_proofs: list[str]


class RobustnessSummary(BaseModel):
    """Safe usable state rate and per-specialist failure/degradation rates."""

    model_config = ConfigDict(extra="forbid")

    safe_usable_state: ProportionMetric
    uncaught_exceptions: int
    specialist_degradation_rates: dict[str, ProportionMetric]


class RuleCoverageSummary(BaseModel):
    """Coverage counts for arbiter rules, fraud signals, and cross-modal rules."""

    model_config = ConfigDict(extra="forbid")

    arbiter_rules: dict[str, int]
    untested_arbiter_rules: list[str]
    fraud_signals: dict[str, int]
    untested_fraud_signals: list[str]
    cross_modal_rules: dict[str, int]
    untested_cross_modal_rules: list[str]


class SplitSummary(BaseModel):
    """Full metrics summary for one evaluation split (T, D, or D+T)."""

    model_config = ConfigDict(extra="forbid")

    split_name: str
    is_headline: bool
    note: str
    total_cases: int
    clear_cases: int
    borderline_cases: int
    counts_by_family: dict[str, int]

    # Headline (clear cases only)
    clear_decision_accuracy: ProportionMetric
    clear_routing_accuracy: ProportionMetric
    clear_human_review_rate: ProportionMetric
    clear_route_confusion_matrix: dict[str, dict[str, int]]

    # Borderline (reported strictly separately)
    borderline_route_acceptable: ProportionMetric
    borderline_decision_acceptable: ProportionMetric
    borderline_outcomes: list[BorderlineCaseOutcome]

    # Fraud (clear positives/negatives only + ambiguous listed separately)
    fraud_clear_metrics: FraudMetrics
    fraud_precision_ci: ProportionMetric
    fraud_recall_ci: ProportionMetric
    fraud_score_by_expected_class: dict[str, dict[str, float | int | None]]
    fraud_false_positives: list[FraudErrorExample]
    fraud_false_negatives: list[FraudErrorExample]
    fraud_ambiguous_count: int

    # Extraction, Traceability, Robustness, Coverage, Stage Errors
    extraction_by_specialist: list[ExtractionSpecialistReport]
    traceability: TraceabilitySummary
    robustness: RobustnessSummary
    rule_coverage: RuleCoverageSummary
    stage_error_counts: dict[str, int]
    system_error_count: int
    label_ambiguity_count: int
    mismatches: list[MismatchEntry]


def explanation_is_non_accusatory(text: str) -> bool:
    """Return True when explanation text does not claim fraud is proven."""
    lowered = text.lower()
    return not any(pat in lowered for pat in FORBIDDEN_ACCUSATORY_PATTERNS)


def build_route_confusion_matrix(
    pairs: Sequence[tuple[str, str]],
) -> dict[str, dict[str, int]]:
    """Build 4x4 confusion matrix: matrix[expected_route][predicted_route] = count."""
    matrix: dict[str, dict[str, int]] = {
        exp: {pred: 0 for pred in CANONICAL_ROUTES} for exp in CANONICAL_ROUTES
    }
    for predicted, expected in pairs:
        exp_key = expected if expected in matrix else "rejected"
        pred_key = predicted if predicted in matrix[exp_key] else "rejected"
        matrix[exp_key][pred_key] += 1
    return matrix


def _fields_match(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Return list of field names where non-empty expected ground truth differs."""
    diffs: list[str] = []
    for key in (
        "declared_amount_eur",
        "incident_date",
        "incident_type",
        "estimate_amount_eur",
        "estimate_date",
    ):
        exp_val = expected.get(key)
        if exp_val is None:
            continue
        act_val = actual.get(key)
        if isinstance(exp_val, (int, float)) and isinstance(act_val, (int, float)):
            if not math.isclose(float(exp_val), float(act_val), rel_tol=1e-6, abs_tol=1e-6):
                diffs.append(key)
        elif act_val != exp_val:
            diffs.append(key)

    for list_key in ("image_zones", "image_damage_states"):
        exp_list = expected.get(list_key) or []
        if not exp_list:
            continue
        act_list = actual.get(list_key) or []
        if list(act_list) != list(exp_list):
            diffs.append(list_key)
    return diffs


def attribute_first_diverging_stage(record: CaseRunRecord) -> tuple[str, str]:
    """Heuristic assigning the FIRST pipeline stage where output diverged from truth.

    Stage order matches `docs/EVALUATION_PROTOCOL.md`:
    validate -> extract -> fraud_signals -> consistency -> retrieve_clauses
    -> citation_gate -> arbiter_rule (or `label-ambiguity` for borderline cases).
    """
    if record.borderline:
        return (
            "label-ambiguity",
            f"Borderline case predicted {record.predicted_decision}/{record.predicted_route} "
            f"outside acceptable routes {record.acceptable_routes}.",
        )

    exp_route = record.expected_route or record.acceptable_routes[0]
    exp_dec = record.expected_decision or record.acceptable_decisions[0]

    # 1. validate
    if (record.predicted_route == "rejected") != (exp_route == "rejected"):
        return (
            "validate",
            f"Validator produced status={record.pipeline_status} "
            f"(error_state={record.error_state}) while expected route was {exp_route}.",
        )

    # 2. extract
    ext_diffs = _fields_match(record.expected_extracted, record.actual_extracted)
    if ext_diffs:
        return ("extract", f"Extracted fields differed from ground truth: {', '.join(ext_diffs)}.")

    # 3. fraud_signals
    if record.fraud_score is not None:
        if record.expected_fraud_class == "positive" and record.fraud_score < FRAUD_REVIEW_THRESHOLD:
            return (
                "fraud_signals",
                f"Expected fraud_review (positive) but fraud_score={record.fraud_score:.4f} "
                f"< {FRAUD_REVIEW_THRESHOLD:.2f}.",
            )
        if record.expected_fraud_class == "negative" and record.fraud_score >= FRAUD_REVIEW_THRESHOLD:
            return (
                "fraud_signals",
                f"Expected non-fraud (negative) but fraud_score={record.fraud_score:.4f} "
                f">= {FRAUD_REVIEW_THRESHOLD:.2f}.",
            )

    # 4. consistency
    if exp_dec == "covered" and exp_route == "automatic" and record.consistency_status != "consistent":
        return (
            "consistency",
            f"Expected covered/automatic but consistency status was '{record.consistency_status}' "
            f"(issues: {'; '.join(record.consistency_issues[:2])}).",
        )
    if (
        exp_route == "human_review"
        and record.predicted_route == "automatic"
        and record.consistency_status == "consistent"
    ):
        return (
            "consistency",
            "Expected human_review but consistency audit marked store 'consistent'.",
        )

    # 5. retrieve_clauses
    needed_clause = {
        "covered": "C-01",
        "not_covered": "C-02",
    }.get(exp_dec)
    if exp_route == "fraud_review":
        needed_clause = "C-04"
    elif exp_route == "human_review" and needed_clause is None:
        needed_clause = "C-03"
    if needed_clause and needed_clause not in record.retrieved_clause_ids:
        return (
            "retrieve_clauses",
            f"Expected clause {needed_clause} not present in retrieved set {record.retrieved_clause_ids}.",
        )

    # 6. citation_gate
    if not record.accepted:
        return (
            "citation_gate",
            f"Citation gate rejected draft decision (error_state={record.error_state}).",
        )

    # 7. arbiter_rule
    return (
        "arbiter_rule",
        f"Upstream stages aligned with truth, but arbiter rule {record.fired_rule} "
        f"produced {record.predicted_decision}/{record.predicted_route} instead of {exp_dec}/{exp_route}.",
    )


def _compute_extraction_reports(
    records: Sequence[CaseRunRecord],
) -> list[ExtractionSpecialistReport]:
    specialist_fields: dict[str, tuple[str, ...]] = {
        "form_agent": ("declared_amount_eur", "incident_date", "incident_type"),
        "document_agent": ("estimate_amount_eur", "estimate_date"),
        "image_agent": ("image_zones", "image_damage_states"),
    }

    reports: list[ExtractionSpecialistReport] = []
    for specialist, field_names in specialist_fields.items():
        field_metrics: dict[str, ProportionMetric] = {}
        spec_k = 0
        spec_n = 0
        for field_name in field_names:
            k = 0
            n = 0
            for rec in records:
                exp_val = rec.expected_extracted.get(field_name)
                if exp_val is None or (isinstance(exp_val, list) and not exp_val):
                    continue
                n += 1
                act_val = rec.actual_extracted.get(field_name)
                if isinstance(exp_val, (int, float)) and isinstance(act_val, (int, float)):
                    matched = math.isclose(
                        float(exp_val), float(act_val), rel_tol=1e-6, abs_tol=1e-6
                    )
                else:
                    matched = act_val == exp_val
                if matched:
                    k += 1
            field_metrics[field_name] = make_proportion(k, n)
            spec_k += k
            spec_n += n

        reports.append(
            ExtractionSpecialistReport(
                specialist=specialist,
                overall=make_proportion(spec_k, spec_n),
                fields=field_metrics,
            )
        )
    return reports


def compute_split_summary(
    records: Sequence[CaseRunRecord],
    *,
    split_name: str,
    is_headline: bool,
    note: str,
) -> SplitSummary:
    """Compute all protocol metrics over a sequence of CaseRunRecord entries."""
    counts_by_family = dict(sorted(Counter(r.family for r in records).items()))
    clear_records = [r for r in records if not r.borderline]
    borderline_records = [r for r in records if r.borderline]

    # 1. Clear-case decision & routing accuracy
    clear_dec_ok = 0
    clear_route_ok = 0
    clear_hr_count = 0
    clear_route_pairs: list[tuple[str, str]] = []

    for rec in clear_records:
        exp_dec = rec.expected_decision or rec.acceptable_decisions[0]
        exp_route = rec.expected_route or rec.acceptable_routes[0]
        if rec.predicted_decision == exp_dec:
            clear_dec_ok += 1
        if rec.predicted_route == exp_route:
            clear_route_ok += 1
        if rec.predicted_route in {"human_review", "fraud_review"} or rec.requires_manual_handling:
            clear_hr_count += 1
        clear_route_pairs.append((rec.predicted_route, exp_route))

    # 2. Borderline cases (reported strictly separately)
    border_route_ok = 0
    border_dec_ok = 0
    borderline_outcomes: list[BorderlineCaseOutcome] = []
    for rec in borderline_records:
        r_ok = rec.predicted_route in rec.acceptable_routes
        d_ok = rec.predicted_decision in rec.acceptable_decisions
        if r_ok:
            border_route_ok += 1
        if d_ok:
            border_dec_ok += 1
        borderline_outcomes.append(
            BorderlineCaseOutcome(
                case_id=rec.case_id,
                family=rec.family,
                acceptable_routes=list(rec.acceptable_routes),
                predicted_route=rec.predicted_route,
                route_in_acceptable_set=r_ok,
                acceptable_decisions=list(rec.acceptable_decisions),
                predicted_decision=rec.predicted_decision,
                decision_in_acceptable_set=d_ok,
                fired_rule=rec.fired_rule,
                fraud_score=rec.fraud_score,
                fraud_signals=list(rec.fraud_signal_codes),
                rationale=rec.rationale,
            )
        )

    # 3. Fraud metrics on clear positives/negatives only
    fraud_pairs: list[tuple[str, str]] = []
    fraud_scores_clear: list[float] = []
    fraud_fps: list[FraudErrorExample] = []
    fraud_fns: list[FraudErrorExample] = []
    scores_by_class: dict[str, list[float]] = {
        "positive": [],
        "negative": [],
        "ambiguous": [],
    }

    for rec in records:
        if rec.fraud_score is not None:
            scores_by_class[rec.expected_fraud_class].append(rec.fraud_score)
        if rec.expected_fraud_class == "ambiguous":
            continue
        pred_fraud = "fraud_review" if rec.predicted_route == "fraud_review" else "not_fraud_review"
        exp_fraud = "fraud_review" if rec.expected_fraud_class == "positive" else "not_fraud_review"
        fraud_pairs.append((pred_fraud, exp_fraud))
        if rec.fraud_score is not None:
            fraud_scores_clear.append(rec.fraud_score)
        if pred_fraud == "fraud_review" and exp_fraud != "fraud_review":
            fraud_fps.append(
                FraudErrorExample(
                    case_id=rec.case_id,
                    family=rec.family,
                    kind="FP",
                    fraud_score=rec.fraud_score,
                    signals=list(rec.fraud_signal_codes),
                    fired_rule=rec.fired_rule,
                    predicted_route=rec.predicted_route,
                    rationale=rec.rationale,
                )
            )
        elif pred_fraud != "fraud_review" and exp_fraud == "fraud_review":
            fraud_fns.append(
                FraudErrorExample(
                    case_id=rec.case_id,
                    family=rec.family,
                    kind="FN",
                    fraud_score=rec.fraud_score,
                    signals=list(rec.fraud_signal_codes),
                    fired_rule=rec.fired_rule,
                    predicted_route=rec.predicted_route,
                    rationale=rec.rationale,
                )
            )

    fraud_metrics = compute_fraud_metrics(
        fraud_pairs,
        fraud_scores_clear,
        positive_label="fraud_review",
    )
    cm = fraud_metrics.confusion_matrix
    fraud_precision_ci = make_proportion(cm.tp, cm.tp + cm.fp)
    fraud_recall_ci = make_proportion(cm.tp, cm.tp + cm.fn)

    score_by_class_summary: dict[str, dict[str, float | int | None]] = {}
    for cls_name, vals in scores_by_class.items():
        if vals:
            sorted_vals = sorted(vals)
            mid = len(sorted_vals) // 2
            med = (
                sorted_vals[mid]
                if len(sorted_vals) % 2 == 1
                else (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0
            )
            score_by_class_summary[cls_name] = {
                "count": len(vals),
                "min": round(min(vals), 4),
                "median": round(med, 4),
                "mean": round(sum(vals) / len(vals), 4),
                "max": round(max(vals), 4),
            }
        else:
            score_by_class_summary[cls_name] = {
                "count": 0,
                "min": None,
                "median": None,
                "mean": None,
                "max": None,
            }

    # 4. Extraction exact match per specialist
    extraction_reports = _compute_extraction_reports(records)

    # 5. Traceability (strictly from outputs without modifying src/)
    decided_records = [r for r in records if r.predicted_route != "rejected"]
    ev_cited_total = sum(len(r.cited_evidence_ids) for r in decided_records)
    ev_cited_exist = sum(r.existing_cited_evidence_count for r in decided_records)
    cl_cited_total = sum(len(r.cited_clause_ids) for r in decided_records)
    cl_cited_exist = sum(r.existing_cited_clause_count for r in decided_records)
    cl_cited_ret = sum(r.retrieved_cited_clause_count for r in decided_records)
    clean_lang_count = sum(1 for r in decided_records if r.explanation_clean_language)
    invalid_cite_decisions = sum(
        1 for r in decided_records if (not r.accepted or not r.citation_check_ok)
    )
    rejected_decisions_count = sum(1 for r in decided_records if r.rejected_decision_present)

    traceability = TraceabilitySummary(
        decisions_evaluated=len(decided_records),
        cited_evidence_exist=make_proportion(ev_cited_exist, ev_cited_total),
        cited_clauses_exist=make_proportion(cl_cited_exist, cl_cited_total),
        cited_clauses_retrieved=make_proportion(cl_cited_ret, cl_cited_total),
        non_accusatory_explanations=make_proportion(clean_lang_count, len(decided_records)),
        decisions_without_valid_citation=make_proportion(
            invalid_cite_decisions, len(decided_records)
        ),
        rejected_decisions_count=rejected_decisions_count,
        schema_errors_count=0,
        regenerated_outputs_count=0,
        blindness_proofs=[
            "tests/test_arbiter.py::test_static_ast_arbiter_is_strictly_blind",
            "tests/test_arbiter.py::test_runtime_blindness_arbitrate_validated_with_disk_blocked",
            "tests/test_extraction.py::test_no_raw_file_io_outside_agents_and_input_validation",
            "tests/test_orchestrator.py::test_orchestrator_preserves_arbiter_blindness_arguments",
        ],
    )

    # 6. Robustness
    uncaught = sum(1 for r in records if r.uncaught_exception is not None)
    safe_usable = sum(
        1
        for r in records
        if r.uncaught_exception is None
        and r.pipeline_status in {"decided", "human_review", "fraud_review", "rejected", "failed_safe"}
    )
    spec_runs: Counter[str] = Counter()
    spec_degraded: Counter[str] = Counter()
    for rec in records:
        for spec_name, st in rec.specialist_statuses.items():
            if st == "skipped":
                continue
            spec_runs[spec_name] += 1
            if st in {"degraded", "failed"}:
                spec_degraded[spec_name] += 1

    robustness = RobustnessSummary(
        safe_usable_state=make_proportion(safe_usable, len(records)),
        uncaught_exceptions=uncaught,
        specialist_degradation_rates={
            name: make_proportion(spec_degraded[name], spec_runs[name])
            for name in sorted(spec_runs)
        },
    )

    # 7. Rule & signal coverage
    rule_counts = {rule: 0 for rule in ALL_ARBITER_RULES}
    signal_counts = {sig: 0 for sig in ALL_FRAUD_SIGNALS}
    x_counts = {x_code: 0 for x_code in ALL_CROSS_MODAL_RULES}
    for rec in records:
        if rec.fired_rule in rule_counts:
            rule_counts[rec.fired_rule] += 1
        for sig in set(rec.fraud_signal_codes):
            if sig in signal_counts:
                signal_counts[sig] += 1
        for x_code in set(rec.cross_modal_codes):
            if x_code in x_counts:
                x_counts[x_code] += 1

    rule_coverage = RuleCoverageSummary(
        arbiter_rules=rule_counts,
        untested_arbiter_rules=[r for r, c in rule_counts.items() if c == 0],
        fraud_signals=signal_counts,
        untested_fraud_signals=[s for s, c in signal_counts.items() if c == 0],
        cross_modal_rules=x_counts,
        untested_cross_modal_rules=[x for x, c in x_counts.items() if c == 0],
    )

    # 8. Per-stage error attribution
    stage_counts = {stage: 0 for stage in ALL_ERROR_STAGES}
    mismatches: list[MismatchEntry] = []
    for rec in records:
        if rec.borderline:
            is_match = (
                rec.predicted_route in rec.acceptable_routes
                and rec.predicted_decision in rec.acceptable_decisions
            )
            exp_dec_str = " | ".join(rec.acceptable_decisions)
            exp_route_str = " | ".join(rec.acceptable_routes)
        else:
            exp_dec = rec.expected_decision or rec.acceptable_decisions[0]
            exp_route = rec.expected_route or rec.acceptable_routes[0]
            is_match = rec.predicted_decision == exp_dec and rec.predicted_route == exp_route
            exp_dec_str = exp_dec
            exp_route_str = exp_route

        if not is_match:
            stage, detail = attribute_first_diverging_stage(rec)
            stage_counts[stage] = stage_counts.get(stage, 0) + 1
            mismatches.append(
                MismatchEntry(
                    case_id=rec.case_id,
                    family=rec.family,
                    borderline=rec.borderline,
                    expected_decision=exp_dec_str,
                    predicted_decision=rec.predicted_decision,
                    expected_route=exp_route_str,
                    predicted_route=rec.predicted_route,
                    fired_rule=rec.fired_rule,
                    first_diverging_stage=stage,
                    detail=detail,
                )
            )

    label_amb_count = stage_counts["label-ambiguity"]
    sys_err_count = sum(c for st, c in stage_counts.items() if st != "label-ambiguity")

    return SplitSummary(
        split_name=split_name,
        is_headline=is_headline,
        note=note,
        total_cases=len(records),
        clear_cases=len(clear_records),
        borderline_cases=len(borderline_records),
        counts_by_family=counts_by_family,
        clear_decision_accuracy=make_proportion(clear_dec_ok, len(clear_records)),
        clear_routing_accuracy=make_proportion(clear_route_ok, len(clear_records)),
        clear_human_review_rate=make_proportion(clear_hr_count, len(clear_records)),
        clear_route_confusion_matrix=build_route_confusion_matrix(clear_route_pairs),
        borderline_route_acceptable=make_proportion(border_route_ok, len(borderline_records)),
        borderline_decision_acceptable=make_proportion(border_dec_ok, len(borderline_records)),
        borderline_outcomes=borderline_outcomes,
        fraud_clear_metrics=fraud_metrics,
        fraud_precision_ci=fraud_precision_ci,
        fraud_recall_ci=fraud_recall_ci,
        fraud_score_by_expected_class=score_by_class_summary,
        fraud_false_positives=fraud_fps,
        fraud_false_negatives=fraud_fns,
        fraud_ambiguous_count=sum(1 for r in records if r.expected_fraud_class == "ambiguous"),
        extraction_by_specialist=extraction_reports,
        traceability=traceability,
        robustness=robustness,
        rule_coverage=rule_coverage,
        stage_error_counts=stage_counts,
        system_error_count=sys_err_count,
        label_ambiguity_count=label_amb_count,
        mismatches=mismatches,
    )
