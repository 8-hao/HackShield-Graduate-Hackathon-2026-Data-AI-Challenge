"""Deterministic EvidenceStore-only consistency auditor (zero raw file I/O)."""

from __future__ import annotations

import datetime
import re
from typing import Any

from src.evidence_store import (
    ConsistencyReport,
    ConsistencyStatus,
    Evidence,
    EvidenceStore,
    has_evidence_id,
)
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FraudAggregationResult,
    aggregate_fraud_detailed,
)

BUILDER_PLACEHOLDER_ISSUE = "Consistency checks not run yet."
_BRACKET_EVIDENCE_RE = re.compile(r"\[ev-[a-z0-9-]+(?:,\s*ev-[a-z0-9-]+)*\]")


def _parse_iso_date(raw: Any) -> datetime.date | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _format_cited_ids(store: EvidenceStore, candidate_ids: list[str]) -> str:
    valid = [ev_id for ev_id in dict.fromkeys(candidate_ids) if has_evidence_id(store, ev_id)]
    if not valid and store.evidences:
        valid = [store.evidences[0].evidence_id]
    return f"[{', '.join(valid)}]" if valid else ""


def _ensure_bracket_citation(issue: str, store: EvidenceStore, fallback_ids: list[str]) -> str:
    if _BRACKET_EVIDENCE_RE.search(issue):
        return issue
    suffix = _format_cited_ids(store, fallback_ids)
    return f"{issue} {suffix}".strip() if suffix else issue


def audit_consistency(
    store: EvidenceStore,
    *,
    fraud_result: FraudAggregationResult | None = None,
) -> ConsistencyReport:
    """Audit cross-modality consistency strictly from an EvidenceStore.

    Preserves readable agent failure issues already recorded in
    `store.consistency.issues` (filtering out only the builder placeholder).

    TODO(tasks 10/11): An `inconsistent` consistency status must route to
    human_review or fraud_review even when `fraud.score < FRAUD_REVIEW_THRESHOLD`
    (for example, when the incident date falls outside the policy effective period).
    """
    by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in store.evidences}
    effective_fraud = fraud_result if fraud_result is not None else aggregate_fraud_detailed(store)

    issues: list[str] = []
    has_inconsistency = False
    has_ambiguity = False

    # 1. Preserve prior agent issues (e.g. low_quality / extraction_failed) from builder
    for prior_issue in store.consistency.issues:
        if prior_issue.strip() == BUILDER_PLACEHOLDER_ISSUE:
            continue
        cited_prior = _ensure_bracket_citation(
            prior_issue,
            store,
            ["ev-form-attachments-declared", "ev-form-incident-date"],
        )
        issues.append(cited_prior)
        lowered = prior_issue.lower()
        if "low_quality" in lowered or "extraction_failed" in lowered:
            has_ambiguity = True

    # 2. Check material fraud contradictions above the review threshold
    if effective_fraud.assessment.score >= FRAUD_REVIEW_THRESHOLD:
        has_inconsistency = True
        cited_ids: list[str] = []
        for sig in effective_fraud.structured_signals:
            cited_ids.extend(sig.evidence_ids)
        citation_tag = _format_cited_ids(store, cited_ids)
        codes = ", ".join(sig.code for sig in effective_fraud.structured_signals)
        issues.append(
            f"Material contradictions require review (score {effective_fraud.assessment.score:.2f} "
            f">= {FRAUD_REVIEW_THRESHOLD:.2f}; signals: {codes}) {citation_tag}".strip()
        )

    # 3. Check incident date against policy effective_from / effective_to when present
    incident_ev = by_id.get("ev-form-incident-date")
    policy_ev = by_id.get("ev-form-policy-id")
    if incident_ev is not None and policy_ev is not None and policy_ev.attributes:
        incident_date = _parse_iso_date(
            incident_ev.attributes.get("date") if incident_ev.attributes else None
        )
        eff_from = _parse_iso_date(policy_ev.attributes.get("effective_from"))
        eff_to = _parse_iso_date(policy_ev.attributes.get("effective_to"))
        if incident_date is not None and eff_from is not None and eff_to is not None:
            if not (eff_from <= incident_date <= eff_to):
                has_inconsistency = True
                tag = _format_cited_ids(store, ["ev-form-incident-date", "ev-form-policy-id"])
                issues.append(
                    f"Declared incident date ({incident_date.isoformat()}) falls outside policy "
                    f"effective period ({eff_from.isoformat()} to {eff_to.isoformat()}) {tag}".strip()
                )

    # 4. Check missing evidence / incomplete attachments (per Clause C-03 -> ambiguous)
    inv_ev = by_id.get("ev-form-attachments-declared")
    if inv_ev is not None and inv_ev.attributes:
        declared_types = inv_ev.attributes.get("declared_types", [])
        missing_files = inv_ev.attributes.get("missing_files", [])
        inv_tag = _format_cited_ids(store, ["ev-form-attachments-declared"])

        if missing_files:
            has_ambiguity = True
            issues.append(
                f"Declared attachment(s) missing on disk: {', '.join(missing_files)} {inv_tag}".strip()
            )
        if isinstance(declared_types, list) and "pdf" not in declared_types:
            has_ambiguity = True
            issues.append(
                f"No repair estimate (pdf) attachment declared; amount/date checks not evaluated {inv_tag}".strip()
            )
        if isinstance(declared_types, list) and "image" not in declared_types:
            has_ambiguity = True
            issues.append(f"No damage image attachment declared {inv_tag}".strip())

        if (
            isinstance(declared_types, list)
            and "pdf" in declared_types
            and not missing_files
            and "ev-pdf-estimate-amount" not in by_id
        ):
            has_ambiguity = True
            issues.append(
                f"Repair estimate amount could not be extracted from declared pdf {inv_tag}".strip()
            )

    if has_inconsistency:
        status = ConsistencyStatus.INCONSISTENT
    elif has_ambiguity:
        status = ConsistencyStatus.AMBIGUOUS
    else:
        status = ConsistencyStatus.CONSISTENT

    return ConsistencyReport(status=status, issues=issues)
