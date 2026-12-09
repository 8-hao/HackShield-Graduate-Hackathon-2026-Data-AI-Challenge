"""Deterministic citation validator and Decision output model.

This module operates strictly on an in-memory EvidenceStore and parsed Clause
objects (zero raw file access).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from enum import Enum
from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.contract.clauses import (
    DEFAULT_SYNTHETIC_CONTRACT_PATH,
    Clause,
    load_contract_clauses,
)
from src.contract.retrieval import RetrievedClause, retrieve_clauses
from src.errors import ErrorState
from src.evidence_builder import DEFAULT_DATA_DIR, DEFAULT_SAMPLE_CLAIM_DIR, extract_claim_to_store
from src.evidence_store import EvidenceStore, has_evidence_id

EVIDENCE_ID_RE = re.compile(r"^ev-[a-z0-9-]+$")
CLAUSE_ID_RE = re.compile(r"^C-[0-9]{2}$")


class CitationKind(str, Enum):
    """Namespace classification for a citation identifier."""

    EVIDENCE = "evidence"
    CLAUSE = "clause"
    MALFORMED = "malformed"


class DecisionOutcome(str, Enum):
    """Coverage decision outcomes matching RESULTS_EXPECTATIONS.md."""

    COVERED = "covered"
    NOT_COVERED = "not_covered"
    UNDETERMINED = "undetermined"


class Route(str, Enum):
    """Triage routing destinations matching expected-results.json."""

    AUTOMATIC = "automatic"
    HUMAN_REVIEW = "human_review"
    FRAUD_REVIEW = "fraud_review"


class CitationShapeRule(NamedTuple):
    """Minimum valid citation counts required for a decision or route."""

    min_evidences: int
    min_clauses: int
    min_total: int
    description: str


DECISION_CITATION_RULES: dict[str, CitationShapeRule] = {
    "covered": CitationShapeRule(
        min_evidences=1,
        min_clauses=1,
        min_total=2,
        description="Decision 'covered' must cite at least 1 evidence and 1 contract clause.",
    ),
    "not_covered": CitationShapeRule(
        min_evidences=1,
        min_clauses=1,
        min_total=2,
        description="Decision 'not_covered' must cite at least 1 evidence and 1 contract clause.",
    ),
    "human_review": CitationShapeRule(
        min_evidences=0,
        min_clauses=0,
        min_total=1,
        description="Route 'human_review' must cite at least 1 evidence or contract clause.",
    ),
    "fraud_review": CitationShapeRule(
        min_evidences=0,
        min_clauses=0,
        min_total=1,
        description="Route 'fraud_review' must cite at least 1 evidence or contract clause.",
    ),
}


class Decision(BaseModel):
    """Validated arbiter decision output matching RESULTS_EXPECTATIONS.md."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str | None = None
    decision: DecisionOutcome
    route: Route
    fraud_score: float = Field(..., ge=0.0, le=1.0)
    fraud_signals: list[str] = Field(default_factory=list)
    eligible_amount_eur: float | None = Field(default=None, ge=0.0)
    citations: list[str]
    confidence: float = Field(..., ge=0.0, le=1.0)
    needs_human_review: bool
    explanation: str = Field(..., min_length=1)

    @field_validator("explanation")
    @classmethod
    def _reject_blank_explanation(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("explanation must not be empty or whitespace")
        return value

    @model_validator(mode="after")
    def _validate_route_and_human_review(self) -> Decision:
        if self.route is Route.AUTOMATIC and self.needs_human_review is not False:
            raise ValueError("route='automatic' requires needs_human_review=False")
        if (
            self.route in (Route.HUMAN_REVIEW, Route.FRAUD_REVIEW)
            and self.needs_human_review is not True
        ):
            raise ValueError(f"route='{self.route.value}' requires needs_human_review=True")
        return self


class CitationCheckResult(BaseModel):
    """Structured result returned by validate_citations (never raises on bad input)."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    error_state: ErrorState | None = None
    unknown_evidence_ids: list[str] = Field(default_factory=list)
    unknown_clause_ids: list[str] = Field(default_factory=list)
    malformed: list[str] = Field(default_factory=list)
    duplicates: list[str] = Field(default_factory=list)
    unsupported_clause_ids: list[str] = Field(default_factory=list)
    messages: list[str] = Field(default_factory=list)


def classify_citation(raw: str) -> CitationKind:
    """Classify a citation string into the evidence or clause namespace."""
    if EVIDENCE_ID_RE.match(raw):
        return CitationKind.EVIDENCE
    if CLAUSE_ID_RE.match(raw):
        return CitationKind.CLAUSE
    return CitationKind.MALFORMED


def validate_citations(
    citations: Any,
    store: EvidenceStore,
    clauses: Sequence[Clause],
    *,
    decision: DecisionOutcome | str | None = None,
    route: Route | str | None = None,
    retrieved_clauses: Sequence[RetrievedClause] | None = None,
) -> CitationCheckResult:
    """Validate citation IDs against an EvidenceStore and parsed contract clauses.

    Never raises on malformed or missing citations; returns CitationCheckResult
    with `error_state = ErrorState.CITATION_INVALID` on any failure.

    Support-check limitations (honest deterministic boundary):
    This function verifies structural relevance by checking that every cited
    contract clause appears in the deterministic `retrieved_clauses` candidate
    set for `store`. It does NOT perform semantic entailment verification on
    free-text `explanation` prose (for example, it cannot detect if a natural-
    language explanation misquotes a valid evidence without NLI/human audit).
    """
    if not isinstance(citations, Sequence) or isinstance(citations, (str, bytes)):
        return CitationCheckResult(
            ok=False,
            error_state=ErrorState.CITATION_INVALID,
            messages=["Citations must be a sequence of citation ID strings."],
        )

    if len(citations) == 0:
        return CitationCheckResult(
            ok=False,
            error_state=ErrorState.CITATION_INVALID,
            messages=["Citation list must not be empty."],
        )

    known_clause_ids = {clause.clause_id for clause in clauses}
    seen: set[str] = set()
    duplicates: list[str] = []
    malformed: list[str] = []
    unknown_evidence_ids: list[str] = []
    unknown_clause_ids: list[str] = []
    valid_evidence_ids: list[str] = []
    valid_clause_ids: list[str] = []
    messages: list[str] = []

    for item in citations:
        if not isinstance(item, str):
            raw_repr = repr(item)
            malformed.append(raw_repr)
            messages.append(f"Malformed non-string citation: {raw_repr}")
            continue

        if item in seen:
            if item not in duplicates:
                duplicates.append(item)
            continue
        seen.add(item)

        kind = classify_citation(item)
        if kind is CitationKind.EVIDENCE:
            if has_evidence_id(store, item):
                valid_evidence_ids.append(item)
            else:
                unknown_evidence_ids.append(item)
                messages.append(f"Evidence ID not found in EvidenceStore: '{item}'")
        elif kind is CitationKind.CLAUSE:
            if item in known_clause_ids:
                valid_clause_ids.append(item)
            else:
                unknown_clause_ids.append(item)
                messages.append(f"Clause ID not found in contract: '{item}'")
        else:
            malformed.append(item)
            messages.append(
                f"Malformed citation ID '{item}' (expected ^ev-[a-z0-9-]+$ or ^C-[0-9]{{2}}$)"
            )

    if duplicates:
        messages.append(f"Duplicate citation ID(s): {', '.join(duplicates)}")

    # Deterministic partial support check: every cited clause must be in the retrieved candidate set
    effective_retrieved = (
        list(retrieved_clauses)
        if retrieved_clauses is not None
        else retrieve_clauses(store, clauses)
    )
    retrieved_clause_ids = {rc.clause.clause_id for rc in effective_retrieved}
    unsupported_clause_ids: list[str] = []
    for clause_id in valid_clause_ids:
        if clause_id not in retrieved_clause_ids:
            unsupported_clause_ids.append(clause_id)
            messages.append(
                f"Unsupported clause citation '{clause_id}': not in retrieved candidate clauses for this EvidenceStore"
            )

    # Decision-shape rules
    decision_key = decision.value if isinstance(decision, DecisionOutcome) else decision
    route_key = route.value if isinstance(route, Route) else route

    active_rule: CitationShapeRule | None = None
    if decision_key in ("covered", "not_covered"):
        active_rule = DECISION_CITATION_RULES[str(decision_key)]
    elif route_key in ("human_review", "fraud_review"):
        active_rule = DECISION_CITATION_RULES[str(route_key)]

    if active_rule is not None:
        supported_clauses_count = len(valid_clause_ids) - len(unsupported_clause_ids)
        total_valid = len(valid_evidence_ids) + supported_clauses_count
        if (
            len(valid_evidence_ids) < active_rule.min_evidences
            or supported_clauses_count < active_rule.min_clauses
            or total_valid < active_rule.min_total
        ):
            messages.append(active_rule.description)

    is_ok = (
        not unknown_evidence_ids
        and not unknown_clause_ids
        and not malformed
        and not duplicates
        and not unsupported_clause_ids
        and not messages
    )

    return CitationCheckResult(
        ok=is_ok,
        error_state=None if is_ok else ErrorState.CITATION_INVALID,
        unknown_evidence_ids=unknown_evidence_ids,
        unknown_clause_ids=unknown_clause_ids,
        malformed=malformed,
        duplicates=duplicates,
        unsupported_clause_ids=unsupported_clause_ids,
        messages=messages,
    )


def validate_decision_citations(
    decision: Decision,
    store: EvidenceStore,
    clauses: Sequence[Clause],
    *,
    retrieved_clauses: Sequence[RetrievedClause] | None = None,
) -> CitationCheckResult:
    """Validate citations on a Decision model against an EvidenceStore and clauses."""
    return validate_citations(
        decision.citations,
        store,
        clauses,
        decision=decision.decision,
        route=decision.route,
        retrieved_clauses=retrieved_clauses,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.citations",
        description=(
            "Validate citation IDs against an extracted EvidenceStore and contract clauses."
        ),
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=str(DEFAULT_SAMPLE_CLAIM_DIR),
        help="Path to a claim folder (default: data/sample-claim).",
    )
    parser.add_argument(
        "--claim-id",
        dest="claim_id",
        default=None,
        help="Synthetic claim ID (e.g. CLM-SYN-001) from data/synthetic-dataset/claims.json.",
    )
    parser.add_argument(
        "--contract",
        dest="contract_path",
        default=str(DEFAULT_SYNTHETIC_CONTRACT_PATH),
        help=f"Path to contract markdown file (default: {DEFAULT_SYNTHETIC_CONTRACT_PATH}).",
    )
    parser.add_argument(
        "--citations",
        nargs="+",
        required=True,
        help="Citation IDs to validate (evidence IDs and/or clause IDs).",
    )
    parser.add_argument(
        "--decision",
        choices=[d.value for d in DecisionOutcome],
        default=None,
        help="Optional decision outcome to enforce decision-shape citation rules.",
    )
    parser.add_argument(
        "--route",
        choices=[r.value for r in Route],
        default=None,
        help="Optional route to enforce route citation rules.",
    )
    args = parser.parse_args(argv)

    store, errors = extract_claim_to_store(
        args.target,
        claim_id=args.claim_id,
        data_dir=DEFAULT_DATA_DIR,
    )
    if store is None:
        print("Extraction failed:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    clauses = load_contract_clauses(args.contract_path)
    result = validate_citations(
        args.citations,
        store,
        clauses,
        decision=args.decision,
        route=args.route,
    )
    print(result.model_dump_json(indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
