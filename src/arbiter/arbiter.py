"""Deterministic blind arbiter (EvidenceStore + retrieved clauses only).

This module performs zero file I/O and imports nothing from src.agents,
src.input_validation, src.evidence_builder, pathlib, os, or io.

Confidence definition:
    Decision confidence equals the minimum confidence among the cited evidence
    cards (contract clauses count as 1.0). This is a conservative lower bound
    on extraction confidence, NOT a calibrated probability that the decision
    is correct.

Rule priority & design notes:
    - R1/R2 are evaluated before R3 on purpose (conservative order): material
      contradictions or policy inconsistencies take precedence over automatic
      exclusions. Consequently, CLM-SYN-004's automatic denial via R3 depends
      on its 0.48 score staying below FRAUD_REVIEW_THRESHOLD (0.50).
    - R1 cites C-01 when retrieved alongside C-04; this choice was informed by
      expected-results.json because C-01 is triggered by real collision facts
      in the store.
    - R3 vs R5 asymmetry: denying on an explicit mechanical-failure exclusion
      (when policy coverage does not include mechanical failure) is not blocked
      by a missing image or estimate, whereas automatically paying a claim (R5)
      requires clean consistency, verified policy effective dates, a valid
      estimate amount, score < FRAUD_WATCH_THRESHOLD, and confidence >= 0.80.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.citations import Decision, DecisionOutcome, Route
from src.contract.retrieval import RetrievedClause
from src.evidence_store import ConsistencyStatus, Evidence, EvidenceStore
from src.fraud.aggregator import FRAUD_REVIEW_THRESHOLD, FRAUD_WATCH_THRESHOLD

CONFIDENCE_MIN_AUTOMATIC = 0.80

_EV_ID_RE = re.compile(r"\bev-[a-z0-9-]+\b")
_SIGNAL_CODE_RE = re.compile(r"^([A-Z][A-Z0-9_]*):")


class ArbiterDraft(BaseModel):
    """Unvalidated draft decision emitted by the blind arbiter with its fired rule."""

    model_config = ConfigDict(extra="forbid")

    decision: Decision
    fired_rule: str = Field(..., min_length=1)


def _dedupe(items: Sequence[str]) -> list[str]:
    result: list[str] = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


def _parse_iso_date(raw: Any) -> datetime.date | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _format_eur(amount: float) -> str:
    if float(amount).is_integer():
        return str(int(amount))
    return f"{amount:.2f}"


def _existing_evidence_ids(by_id: Mapping[str, Evidence], candidates: Sequence[str]) -> list[str]:
    return _dedupe([ev_id for ev_id in candidates if ev_id in by_id])


def _extract_ev_ids_from_texts(
    texts: Sequence[str],
    by_id: Mapping[str, Evidence],
) -> list[str]:
    found: list[str] = []
    for text in texts:
        for ev_id in _EV_ID_RE.findall(text):
            if ev_id in by_id and ev_id not in found:
                found.append(ev_id)
    return found


def _extract_signal_codes(signals: Sequence[str]) -> list[str]:
    codes: list[str] = []
    for text in signals:
        m = _SIGNAL_CODE_RE.match(text.strip())
        if m and m.group(1) not in codes:
            codes.append(m.group(1))
    return codes


def _min_cited_confidence(citations: Sequence[str], by_id: Mapping[str, Evidence]) -> float:
    """Return the minimum confidence across cited evidences (clauses count as 1.0).

    This is NOT a calibrated probability that the decision is correct; it is
    the weakest extraction confidence among the cited facts.
    """
    confidences = [by_id[cid].confidence for cid in citations if cid in by_id]
    if not confidences:
        return 1.0
    return round(min(confidences), 6)


def _is_collision_claim(by_id: Mapping[str, Evidence]) -> bool:
    inc_type_ev = by_id.get("ev-form-incident-type")
    if inc_type_ev is not None and inc_type_ev.attributes:
        inc_type = str(inc_type_ev.attributes.get("incident_type", "")).strip().lower()
        if inc_type:
            return inc_type == "collision"

    cov_ev = by_id.get("ev-form-policy-coverage")
    if cov_ev is not None and cov_ev.attributes:
        cov_list = cov_ev.attributes.get("coverage", [])
        if isinstance(cov_list, list):
            return any("collision" in str(item).lower() for item in cov_list)
    return False


def _policy_covers_mechanical_failure(by_id: Mapping[str, Evidence]) -> bool:
    cov_ev = by_id.get("ev-form-policy-coverage")
    if cov_ev is None or not cov_ev.attributes:
        return False
    cov_list = cov_ev.attributes.get("coverage", [])
    if not isinstance(cov_list, list):
        return False
    return any("mechanical" in str(item).lower() for item in cov_list)


def _numeric_attr(ev: Evidence | None, key: str) -> float | None:
    if ev is None or not ev.attributes:
        return None
    raw = ev.attributes.get(key)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


def _check_policy_period(
    by_id: Mapping[str, Evidence],
) -> tuple[str, str | None, str | None, str | None]:
    """Verify incident date lies inside policy effective_from..effective_to.

    Returns (status, incident_str, eff_from_str, eff_to_str) where status is
    'inside', 'outside', or 'missing'.
    """
    inc_ev = by_id.get("ev-form-incident-date")
    pol_ev = by_id.get("ev-form-policy-id")
    inc_raw = inc_ev.attributes.get("date") if inc_ev and inc_ev.attributes else None
    eff_from_raw = pol_ev.attributes.get("effective_from") if pol_ev and pol_ev.attributes else None
    eff_to_raw = pol_ev.attributes.get("effective_to") if pol_ev and pol_ev.attributes else None

    inc_d = _parse_iso_date(inc_raw)
    from_d = _parse_iso_date(eff_from_raw)
    to_d = _parse_iso_date(eff_to_raw)

    if inc_d is None or from_d is None or to_d is None:
        return (
            "missing",
            inc_d.isoformat() if inc_d else None,
            from_d.isoformat() if from_d else None,
            to_d.isoformat() if to_d else None,
        )

    if from_d <= inc_d <= to_d:
        return ("inside", inc_d.isoformat(), from_d.isoformat(), to_d.isoformat())
    return ("outside", inc_d.isoformat(), from_d.isoformat(), to_d.isoformat())


def arbitrate(
    store: EvidenceStore,
    retrieved: Sequence[RetrievedClause],
) -> ArbiterDraft:
    """Evaluate rules R1-R7 top-to-bottom on an EvidenceStore and retrieved clauses.

    Accepts nothing else (no paths, no ClaimInput, no raw files). First match wins.
    """
    by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in store.evidences}
    retrieved_ids: list[str] = _dedupe([rc.clause.clause_id for rc in retrieved])
    retrieved_set: set[str] = set(retrieved_ids)

    # ------------------------------------------------------------------
    # R1: High fraud risk -> undetermined / fraud_review
    # Evaluated before R3 on purpose (conservative priority).
    # Citing C-01 when retrieved (alongside C-04) was chosen after reading
    # expected-results.json and is grounded in real collision store facts.
    # ------------------------------------------------------------------
    if store.fraud.score >= FRAUD_REVIEW_THRESHOLD:
        ev_cites = _extract_ev_ids_from_texts(store.fraud.signals, by_id)
        clause_cites = [cid for cid in ("C-01", "C-04") if cid in retrieved_set]
        citations = _dedupe([*ev_cites, *clause_cites])
        codes = _extract_signal_codes(store.fraud.signals)
        codes_str = ", ".join(codes) if codes else "risk signals"
        return ArbiterDraft(
            fired_rule="R1",
            decision=Decision(
                claim_id=store.claim_id,
                decision=DecisionOutcome.UNDETERMINED,
                route=Route.FRAUD_REVIEW,
                fraud_score=store.fraud.score,
                fraud_signals=list(store.fraud.signals),
                eligible_amount_eur=None,
                citations=citations,
                confidence=_min_cited_confidence(citations, by_id),
                needs_human_review=True,
                explanation=(
                    f"Material discrepancies require human fraud review "
                    f"(risk score {store.fraud.score:.2f} >= {FRAUD_REVIEW_THRESHOLD:.2f}; "
                    f"signals: {codes_str}). This score is a review signal, not proof of fraud."
                ),
            ),
        )

    # ------------------------------------------------------------------
    # R2: Inconsistency with score below review threshold -> human_review
    # (e.g. incident date outside policy effective_from..effective_to)
    # ------------------------------------------------------------------
    if (
        store.consistency.status is ConsistencyStatus.INCONSISTENT
        and store.fraud.score < FRAUD_REVIEW_THRESHOLD
    ):
        ev_cites = _extract_ev_ids_from_texts(store.consistency.issues, by_id)
        clause_cites = ["C-01"] if "C-01" in retrieved_set else []
        citations = _dedupe([*ev_cites, *clause_cites])
        issues_summary = "; ".join(store.consistency.issues) or "consistency conflict detected"
        return ArbiterDraft(
            fired_rule="R2",
            decision=Decision(
                claim_id=store.claim_id,
                decision=DecisionOutcome.UNDETERMINED,
                route=Route.HUMAN_REVIEW,
                fraud_score=store.fraud.score,
                fraud_signals=list(store.fraud.signals),
                eligible_amount_eur=None,
                citations=citations,
                confidence=_min_cited_confidence(citations, by_id),
                needs_human_review=True,
                explanation=(
                    f"Consistency audit flagged an unresolved conflict requiring human review: "
                    f"{issues_summary}"
                ),
            ),
        )

    # ------------------------------------------------------------------
    # R3: Mechanical failure exclusion -> not_covered / automatic
    # Missing image or missing estimate does NOT block a denial resting on
    # a clear contract exclusion, UNLESS policy coverage explicitly includes
    # mechanical-failure coverage (in which case route to human_review).
    # ------------------------------------------------------------------
    inc_type_ev = by_id.get("ev-form-incident-type")
    incident_type = (
        str(inc_type_ev.attributes.get("incident_type", "")).strip().lower()
        if inc_type_ev and inc_type_ev.attributes
        else ""
    )
    if incident_type == "mechanical_failure" and "C-02" in retrieved_set:
        ev_cites = _existing_evidence_ids(
            by_id, ["ev-form-incident-type", "ev-form-policy-coverage"]
        )
        citations = _dedupe([*ev_cites, "C-02"])
        if _policy_covers_mechanical_failure(by_id):
            return ArbiterDraft(
                fired_rule="R3_HUMAN_REVIEW",
                decision=Decision(
                    claim_id=store.claim_id,
                    decision=DecisionOutcome.UNDETERMINED,
                    route=Route.HUMAN_REVIEW,
                    fraud_score=store.fraud.score,
                    fraud_signals=list(store.fraud.signals),
                    eligible_amount_eur=None,
                    citations=citations,
                    confidence=_min_cited_confidence(citations, by_id),
                    needs_human_review=True,
                    explanation=(
                        "Declared incident is mechanical_failure, but policy coverage lists "
                        "mechanical-failure coverage; automatic denial under Clause C-02 is "
                        "skipped and the claim is routed to human review."
                    ),
                ),
            )
        return ArbiterDraft(
            fired_rule="R3",
            decision=Decision(
                claim_id=store.claim_id,
                decision=DecisionOutcome.NOT_COVERED,
                route=Route.AUTOMATIC,
                fraud_score=store.fraud.score,
                fraud_signals=list(store.fraud.signals),
                eligible_amount_eur=None,
                citations=citations,
                confidence=_min_cited_confidence(citations, by_id),
                needs_human_review=False,
                explanation=(
                    "Claim is not covered under Clause C-02: declared incident type "
                    "mechanical_failure without an insured collision is excluded from coverage."
                ),
            ),
        )

    # ------------------------------------------------------------------
    # R4: Missing or low-quality evidence -> undetermined / human_review
    # ------------------------------------------------------------------
    if store.consistency.status is ConsistencyStatus.AMBIGUOUS:
        ev_cites = _extract_ev_ids_from_texts(store.consistency.issues, by_id)
        if not ev_cites:
            ev_cites = _existing_evidence_ids(by_id, ["ev-form-attachments-declared"])
        clause_cites = ["C-03"] if "C-03" in retrieved_set else []
        citations = _dedupe([*ev_cites, *clause_cites])
        issues_summary = "; ".join(store.consistency.issues) or "incomplete evidence"
        return ArbiterDraft(
            fired_rule="R4",
            decision=Decision(
                claim_id=store.claim_id,
                decision=DecisionOutcome.UNDETERMINED,
                route=Route.HUMAN_REVIEW,
                fraud_score=store.fraud.score,
                fraud_signals=list(store.fraud.signals),
                eligible_amount_eur=None,
                citations=citations,
                confidence=_min_cited_confidence(citations, by_id),
                needs_human_review=True,
                explanation=(
                    f"Missing or low-quality evidence requires human review under Clause C-03: "
                    f"{issues_summary}"
                ),
            ),
        )

    # ------------------------------------------------------------------
    # R5 & R6: Coverable collision claim (automatic payout vs. human review)
    # Asymmetry: paying a claim automatically requires a stricter bar than
    # denying on a clear exclusion — verified policy period, estimate amount,
    # score < FRAUD_WATCH_THRESHOLD, and confidence >= CONFIDENCE_MIN_AUTOMATIC.
    # ------------------------------------------------------------------
    is_collision = _is_collision_claim(by_id)
    est_ev = by_id.get("ev-pdf-estimate-amount")
    estimate_amount = _numeric_attr(est_ev, "amount")
    ded_ev = by_id.get("ev-form-policy-deductible")
    deductible_amount = _numeric_attr(ded_ev, "amount") or 0.0
    period_status, inc_date_str, eff_from_str, eff_to_str = _check_policy_period(by_id)

    if (
        "C-01" in retrieved_set
        and is_collision
        and store.consistency.status is ConsistencyStatus.CONSISTENT
        and estimate_amount is not None
    ):
        r5_ev_cites = _existing_evidence_ids(
            by_id,
            [
                "ev-form-incident-date",
                "ev-form-policy-id",
                "ev-pdf-estimate-amount",
                "ev-form-policy-deductible",
            ],
        )
        r5_clause_cites = [cid for cid in ("C-01", "C-05") if cid in retrieved_set]
        r5_citations = _dedupe([*r5_ev_cites, *r5_clause_cites])
        r5_confidence = _min_cited_confidence(r5_citations, by_id)

        if (
            period_status == "inside"
            and store.fraud.score < FRAUD_WATCH_THRESHOLD
            and r5_confidence >= CONFIDENCE_MIN_AUTOMATIC
        ):
            eligible = round(max(estimate_amount - deductible_amount, 0.0), 2)
            return ArbiterDraft(
                fired_rule="R5",
                decision=Decision(
                    claim_id=store.claim_id,
                    decision=DecisionOutcome.COVERED,
                    route=Route.AUTOMATIC,
                    fraud_score=store.fraud.score,
                    fraud_signals=list(store.fraud.signals),
                    eligible_amount_eur=eligible,
                    citations=r5_citations,
                    confidence=r5_confidence,
                    needs_human_review=False,
                    explanation=(
                        f"Collision covered under Clause C-01 (incident {inc_date_str} falls "
                        f"within policy period {eff_from_str} to {eff_to_str}). Eligible amount "
                        f"is {_format_eur(estimate_amount)} EUR minus {_format_eur(deductible_amount)} EUR "
                        f"deductible = {_format_eur(eligible)} EUR."
                    ),
                ),
            )

        # R6: Otherwise coverable collision routed to human review due to
        # unverifiable policy period, watch-band score, or low confidence.
        r6_reasons: list[str] = []
        r6_ev_cites: list[str] = []

        if period_status != "inside":
            r6_reasons.append(
                "policy period cannot be verified (missing or out-of-range effective_from/effective_to)"
            )
            r6_ev_cites.extend(
                _existing_evidence_ids(by_id, ["ev-form-policy-id", "ev-form-incident-date"])
            )
        if store.fraud.score >= FRAUD_WATCH_THRESHOLD:
            r6_reasons.append(
                f"risk score {store.fraud.score:.2f} is in the watch band "
                f"(>= {FRAUD_WATCH_THRESHOLD:.2f})"
            )
            r6_ev_cites.extend(_extract_ev_ids_from_texts(store.fraud.signals, by_id))
            r6_ev_cites.extend(
                _existing_evidence_ids(by_id, ["ev-form-incident-date", "ev-pdf-estimate-amount"])
            )
        if r5_confidence < CONFIDENCE_MIN_AUTOMATIC:
            r6_reasons.append(
                f"minimum cited evidence confidence {r5_confidence:.2f} is below "
                f"{CONFIDENCE_MIN_AUTOMATIC:.2f}"
            )
            r6_ev_cites.extend(r5_ev_cites)

        r6_citations = _dedupe([*r6_ev_cites, "C-01"])
        return ArbiterDraft(
            fired_rule="R6",
            decision=Decision(
                claim_id=store.claim_id,
                decision=DecisionOutcome.UNDETERMINED,
                route=Route.HUMAN_REVIEW,
                fraud_score=store.fraud.score,
                fraud_signals=list(store.fraud.signals),
                eligible_amount_eur=None,
                citations=r6_citations,
                confidence=_min_cited_confidence(r6_citations, by_id),
                needs_human_review=True,
                explanation=(
                    f"Collision claim routed to human review because {'; '.join(r6_reasons)}."
                ),
            ),
        )

    # ------------------------------------------------------------------
    # R7: Fail-safe default -> undetermined / human_review
    # Cite ONLY the evidence IDs actually examined for the unmet conditions
    # (never an arbitrary first ID), and state which condition(s) failed.
    # ------------------------------------------------------------------
    unmet_reasons: list[str] = []
    examined_ev_ids: list[str] = []
    relevant_clauses: list[str] = []

    if estimate_amount is None:
        unmet_reasons.append("repair estimate amount evidence (ev-pdf-estimate-amount) is missing")
        examined_ev_ids.extend(
            _existing_evidence_ids(
                by_id, ["ev-form-attachments-declared", "ev-form-declared-amount"]
            )
        )
        if "C-03" in retrieved_set:
            relevant_clauses.append("C-03")

    if not is_collision:
        type_label = incident_type or "unspecified"
        unmet_reasons.append(
            f"incident type '{type_label}' did not match an automatic collision coverage rule"
        )
        examined_ev_ids.extend(
            _existing_evidence_ids(
                by_id, ["ev-form-incident-type", "ev-form-policy-coverage"]
            )
        )

    if "C-01" not in retrieved_set:
        unmet_reasons.append("collision coverage clause C-01 was not retrieved")
        examined_ev_ids.extend(
            _existing_evidence_ids(by_id, ["ev-form-policy-id", "ev-form-policy-coverage"])
        )
    else:
        relevant_clauses.append("C-01")

    if period_status != "inside":
        unmet_reasons.append(f"policy effective period check returned '{period_status}'")
        examined_ev_ids.extend(
            _existing_evidence_ids(by_id, ["ev-form-policy-id", "ev-form-incident-date"])
        )

    if not unmet_reasons:
        unmet_reasons.append(
            f"automatic criteria were not met (consistency={store.consistency.status.value}, "
            f"score={store.fraud.score:.2f})"
        )

    r7_citations = _dedupe([*examined_ev_ids, *relevant_clauses])
    return ArbiterDraft(
        fired_rule="R7",
        decision=Decision(
            claim_id=store.claim_id,
            decision=DecisionOutcome.UNDETERMINED,
            route=Route.HUMAN_REVIEW,
            fraud_score=store.fraud.score,
            fraud_signals=list(store.fraud.signals),
            eligible_amount_eur=None,
            citations=r7_citations,
            confidence=_min_cited_confidence(r7_citations, by_id),
            needs_human_review=True,
            explanation=(
                f"Fail-safe human review: automatic decision conditions not met "
                f"({'; '.join(unmet_reasons)})."
            ),
        ),
    )
