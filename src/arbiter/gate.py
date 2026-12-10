"""Citation validation gate wrapping the blind arbiter with a validated fail-safe."""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from src.arbiter.arbiter import arbitrate
from src.citations import (
    CitationCheckResult,
    CitationKind,
    Decision,
    DecisionOutcome,
    Route,
    classify_citation,
    validate_decision_citations,
)
from src.contract.clauses import Clause
from src.contract.retrieval import RetrievedClause
from src.errors import ErrorState
from src.evidence_store import EvidenceStore, has_evidence_id

_EV_ID_RE = re.compile(r"\bev-[a-z0-9-]+\b")


class ArbiterOutcome(BaseModel):
    """Audited result of running the blind arbiter through the citation validator gate."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool
    decision: Decision | None = None
    fired_rule: str = Field(..., min_length=1)
    error_state: ErrorState | None = None
    messages: list[str] = Field(default_factory=list)
    citation_check: CitationCheckResult
    rejected_decision: Decision | None = None


def _collect_relevant_valid_citations(
    draft_citations: Sequence[str],
    store: EvidenceStore,
    retrieved: Sequence[RetrievedClause],
    clauses: Sequence[Clause],
) -> list[str]:
    """Keep only citations from the rejected draft (or store signals/issues) that are valid.

    Never selects an arbitrary unrelated evidence ID.
    """
    known_clause_ids = {c.clause_id for c in clauses}
    retrieved_clause_ids = {rc.clause.clause_id for rc in retrieved}
    valid: list[str] = []

    for cid in draft_citations:
        if not isinstance(cid, str) or cid in valid:
            continue
        kind = classify_citation(cid)
        if kind is CitationKind.EVIDENCE and has_evidence_id(store, cid):
            valid.append(cid)
        elif kind is CitationKind.CLAUSE and cid in known_clause_ids and cid in retrieved_clause_ids:
            valid.append(cid)

    # If no citation from the draft survived, fall back ONLY to evidence IDs
    # directly referenced in fraud signals or consistency issues (still relevant,
    # never an arbitrary first item).
    if not valid:
        for text in [*store.fraud.signals, *store.consistency.issues]:
            for ev_id in _EV_ID_RE.findall(text):
                if has_evidence_id(store, ev_id) and ev_id not in valid:
                    valid.append(ev_id)

    return valid


def _min_confidence_for_citations(citations: Sequence[str], store: EvidenceStore) -> float:
    by_id = {ev.evidence_id: ev for ev in store.evidences}
    confs = [by_id[cid].confidence for cid in citations if cid in by_id]
    return round(min(confs), 6) if confs else 1.0


def arbitrate_validated(
    store: EvidenceStore,
    retrieved: Sequence[RetrievedClause],
    clauses: Sequence[Clause],
) -> ArbiterOutcome:
    """Run the blind arbiter and enforce validate_decision_citations as a hard gate.

    If the draft fails citation validation, it is preserved in `rejected_decision`,
    `accepted` is False, `error_state` is `CITATION_INVALID`, and the gate builds
    a fail-safe `undetermined` / `human_review` decision citing ONLY relevant IDs
    that pass validation. If no relevant valid citations exist or the fallback
    fails validation, `decision` is returned as None with an explicit error
    (never a silent pass).
    """
    draft = arbitrate(store, retrieved)
    check = validate_decision_citations(
        draft.decision,
        store,
        clauses,
        retrieved_clauses=retrieved,
    )

    if check.ok:
        return ArbiterOutcome(
            accepted=True,
            decision=draft.decision,
            fired_rule=draft.fired_rule,
            error_state=None,
            messages=[],
            citation_check=check,
            rejected_decision=None,
        )

    safe_citations = _collect_relevant_valid_citations(
        draft.decision.citations,
        store,
        retrieved,
        clauses,
    )

    if not safe_citations:
        return ArbiterOutcome(
            accepted=False,
            decision=None,
            fired_rule=draft.fired_rule,
            error_state=ErrorState.CITATION_INVALID,
            messages=[
                *check.messages,
                "Fail-safe fallback could not be built: no relevant valid citations survived validation.",
            ],
            citation_check=check,
            rejected_decision=draft.decision,
        )

    fallback = Decision(
        claim_id=store.claim_id,
        decision=DecisionOutcome.UNDETERMINED,
        route=Route.HUMAN_REVIEW,
        fraud_score=store.fraud.score,
        fraud_signals=list(store.fraud.signals),
        eligible_amount_eur=None,
        citations=safe_citations,
        confidence=_min_confidence_for_citations(safe_citations, store),
        needs_human_review=True,
        explanation=(
            f"Draft decision from {draft.fired_rule} failed citation validation "
            f"({'; '.join(check.messages)}); routed to human review with validated citations only."
        ),
    )

    fallback_check = validate_decision_citations(
        fallback,
        store,
        clauses,
        retrieved_clauses=retrieved,
    )
    if not fallback_check.ok:
        return ArbiterOutcome(
            accepted=False,
            decision=None,
            fired_rule=draft.fired_rule,
            error_state=ErrorState.CITATION_INVALID,
            messages=[
                *check.messages,
                f"Fail-safe fallback failed validation: {'; '.join(fallback_check.messages)}",
            ],
            citation_check=check,
            rejected_decision=draft.decision,
        )

    return ArbiterOutcome(
        accepted=False,
        decision=fallback,
        fired_rule=draft.fired_rule,
        error_state=ErrorState.CITATION_INVALID,
        messages=list(check.messages),
        citation_check=check,
        rejected_decision=draft.decision,
    )
