"""Deterministic, EvidenceStore-only contract clause retrieval and metrics."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from src.consistency.auditor import CROSS_MODAL_ISSUE_PREFIXES
from src.contract.clauses import (
    DEFAULT_SYNTHETIC_CONTRACT_PATH,
    Clause,
    load_contract_clauses,
)
from src.evidence_builder import DEFAULT_DATA_DIR, DEFAULT_SAMPLE_CLAIM_DIR, extract_claim_to_store
from src.evidence_store import ConsistencyStatus, Evidence, EvidenceStore
from src.fraud.aggregator import FRAUD_REVIEW_THRESHOLD

_EVIDENCE_ID_MENTION_RE = re.compile(r"\bev-[a-z0-9-]+\b")


class RetrievedClause(BaseModel):
    """Candidate contract clause retrieved with explicit triggering evidences."""

    model_config = ConfigDict(extra="forbid")

    clause: Clause
    reason: str = Field(..., min_length=1)
    trigger_evidence_ids: list[str] = Field(..., min_length=1)


class CaseRetrievalMetric(BaseModel):
    """Per-claim retrieval recall and precision against expected required clauses."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    retrieved: list[str]
    required: list[str]
    extra: list[str]
    missing: list[str]
    recall: float = Field(..., ge=0.0, le=1.0)
    precision: float = Field(..., ge=0.0, le=1.0)


class RetrievalMetrics(BaseModel):
    """Aggregate retrieval metrics across a set of evaluated claims."""

    model_config = ConfigDict(extra="forbid")

    cases: list[CaseRetrievalMetric]
    overall_recall: float = Field(..., ge=0.0, le=1.0)
    overall_precision: float = Field(..., ge=0.0, le=1.0)


def _existing_ids(by_id: Mapping[str, Evidence], candidates: Sequence[str]) -> list[str]:
    result: list[str] = []
    for ev_id in candidates:
        if ev_id in by_id and ev_id not in result:
            result.append(ev_id)
    return result


def _coverage_mentions_collision(coverage_ev: Evidence | None) -> bool:
    if coverage_ev is None or not coverage_ev.attributes:
        return False
    cov_list = coverage_ev.attributes.get("coverage", [])
    if not isinstance(cov_list, list):
        return False
    return any("collision" in str(item).lower() for item in cov_list)


def retrieve_clauses(
    store: EvidenceStore,
    clauses: Sequence[Clause],
) -> list[RetrievedClause]:
    """Retrieve a candidate set of relevant contract clauses from an EvidenceStore.

    This function operates strictly on the validated EvidenceStore and parsed
    clauses (zero raw file access). Retrieval returns a *candidate set* of
    applicable clauses, not the final decision citation list: the arbiter
    decides clause priority (for example, applying the C-02 mechanical-failure
    exclusion over a C-03 missing-attachment candidate on a mechanical failure).

    A clause is never retrieved without at least one existing triggering
    evidence_id from `store`.
    """
    by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in store.evidences}
    clause_by_id: dict[str, Clause] = {c.clause_id: c for c in clauses}
    retrieved: list[RetrievedClause] = []

    incident_type_ev = by_id.get("ev-form-incident-type")
    incident_type = (
        str(incident_type_ev.attributes.get("incident_type", "")).lower()
        if incident_type_ev and incident_type_ev.attributes
        else ""
    )
    coverage_ev = by_id.get("ev-form-policy-coverage")

    # C-01: Collision damage
    # TODO(task 9/10): Checking whether incident.date falls within policy
    # effective_from..effective_to (stored in ev-form-policy-id attributes when
    # present) belongs to the consistency auditor or arbiter, not retrieval.
    if "C-01" in clause_by_id:
        is_collision = incident_type == "collision" or (
            not incident_type and _coverage_mentions_collision(coverage_ev)
        )
        if is_collision:
            triggers = _existing_ids(
                by_id,
                [
                    "ev-form-incident-type",
                    "ev-form-incident-date",
                    "ev-form-policy-id",
                    "ev-form-policy-coverage",
                ],
            )
            if triggers:
                retrieved.append(
                    RetrievedClause(
                        clause=clause_by_id["C-01"],
                        reason="Claim involves a collision incident or collision policy coverage.",
                        trigger_evidence_ids=triggers,
                    )
                )

    # C-02: Mechanical failure exclusion
    if "C-02" in clause_by_id and incident_type == "mechanical_failure":
        triggers = _existing_ids(
            by_id,
            [
                "ev-form-incident-type",
                "ev-form-incident-description",
                "ev-form-policy-coverage",
            ],
        )
        if triggers:
            retrieved.append(
                RetrievedClause(
                    clause=clause_by_id["C-02"],
                    reason="Declared incident type is mechanical_failure, which triggers the mechanical failure exclusion.",
                    trigger_evidence_ids=triggers,
                )
            )

    # C-03: Evidence requirement (candidate clause; arbiter resolves priority vs exclusions)
    if "C-03" in clause_by_id:
        c03_reasons: list[str] = []
        c03_triggers: list[str] = []
        inv_ev = by_id.get("ev-form-attachments-declared")
        if inv_ev is not None and inv_ev.attributes:
            declared_types = inv_ev.attributes.get("declared_types", [])
            missing_files = inv_ev.attributes.get("missing_files", [])
            if missing_files:
                c03_reasons.append(f"declared file(s) missing on disk: {', '.join(missing_files)}")
                c03_triggers.append("ev-form-attachments-declared")
            if isinstance(declared_types, list) and "pdf" not in declared_types:
                c03_reasons.append("no repair estimate (pdf) attachment declared")
                c03_triggers.append("ev-form-attachments-declared")
            if isinstance(declared_types, list) and "image" not in declared_types:
                c03_reasons.append("no damage image attachment declared")
                c03_triggers.append("ev-form-attachments-declared")

        if "ev-pdf-estimate-amount" not in by_id and not any(
            "no repair estimate" in r for r in c03_reasons
        ):
            c03_reasons.append("no extracted repair estimate amount evidence in store")
            c03_triggers.extend(
                _existing_ids(
                    by_id,
                    ["ev-form-attachments-declared", "ev-form-declared-amount"],
                )
            )

        if "ev-form-incident-description" not in by_id:
            c03_reasons.append("missing incident description evidence")
            c03_triggers.extend(
                _existing_ids(
                    by_id,
                    ["ev-form-attachments-declared", "ev-form-incident-date"],
                )
            )

        for issue in store.consistency.issues:
            if issue.startswith(CROSS_MODAL_ISSUE_PREFIXES):
                prefix = issue.split(":", 1)[0]
                issue_ev_ids = [
                    ev_id
                    for ev_id in _EVIDENCE_ID_MENTION_RE.findall(issue)
                    if ev_id in by_id
                ]
                if issue_ev_ids:
                    c03_reasons.append(f"cross-modal consistency check flagged {prefix}")
                    c03_triggers.extend(issue_ev_ids)

        unique_c03_triggers = _existing_ids(by_id, c03_triggers)
        if c03_reasons and unique_c03_triggers:
            retrieved.append(
                RetrievedClause(
                    clause=clause_by_id["C-03"],
                    reason=f"Evidence requirement triggered: {'; '.join(c03_reasons)}.",
                    trigger_evidence_ids=unique_c03_triggers,
                )
            )

    # C-04: Fraud review
    # Single source of truth: contradiction/mismatch detection lives in the
    # fraud aggregator (task 9) and consistency auditor (task 10). Retrieval
    # never compares raw amounts or dates directly; it triggers C-04 strictly
    # from store.fraud and store.consistency.
    if "C-04" in clause_by_id:
        c04_reasons: list[str] = []
        if store.fraud.score >= FRAUD_REVIEW_THRESHOLD:
            c04_reasons.append(
                f"fraud score {store.fraud.score:.2f} >= {FRAUD_REVIEW_THRESHOLD:.2f}"
            )
        if store.consistency.status is ConsistencyStatus.INCONSISTENT:
            c04_reasons.append("consistency status is inconsistent")

        if c04_reasons:
            mentioned: list[str] = []
            for text_item in [*store.fraud.signals, *store.consistency.issues]:
                for ev_id in _EVIDENCE_ID_MENTION_RE.findall(text_item):
                    if ev_id in by_id and ev_id not in mentioned:
                        mentioned.append(ev_id)

            c04_triggers = mentioned or _existing_ids(
                by_id,
                [
                    "ev-form-incident-date",
                    "ev-pdf-estimate-date",
                    "ev-form-declared-amount",
                    "ev-pdf-estimate-amount",
                ],
            )
            if not c04_triggers and store.evidences:
                c04_triggers = [store.evidences[0].evidence_id]

            if c04_triggers:
                retrieved.append(
                    RetrievedClause(
                        clause=clause_by_id["C-04"],
                        reason=f"Fraud review clause triggered: {'; '.join(c04_reasons)}.",
                        trigger_evidence_ids=c04_triggers,
                    )
                )

    # C-05: Deductible
    if "C-05" in clause_by_id and incident_type != "mechanical_failure":
        deductible_ev = by_id.get("ev-form-policy-deductible")
        estimate_ev = by_id.get("ev-pdf-estimate-amount")
        deductible_amount = (
            float(deductible_ev.attributes.get("amount", 0.0))
            if deductible_ev and deductible_ev.attributes
            else 0.0
        )
        if deductible_ev is not None and estimate_ev is not None and deductible_amount > 0:
            retrieved.append(
                RetrievedClause(
                    clause=clause_by_id["C-05"],
                    reason=(
                        f"Policy states a positive deductible ({deductible_amount:g} EUR) "
                        "and a repair estimate amount is available."
                    ),
                    trigger_evidence_ids=["ev-form-policy-deductible", "ev-pdf-estimate-amount"],
                )
            )

    return retrieved


def compute_retrieval_metrics(
    retrieved_by_claim: Mapping[str, Sequence[str]],
    required_by_claim: Mapping[str, Sequence[str]],
) -> RetrievalMetrics:
    """Compute per-case and overall micro-averaged retrieval recall and precision."""
    cases: list[CaseRetrievalMetric] = []
    total_hits = 0
    total_required = 0
    total_retrieved = 0

    for claim_id, req_list in required_by_claim.items():
        ret_set = set(retrieved_by_claim.get(claim_id, ()))
        req_set = set(req_list)
        hits = len(ret_set & req_set)

        total_hits += hits
        total_required += len(req_set)
        total_retrieved += len(ret_set)

        recall = hits / len(req_set) if req_set else 1.0
        if ret_set:
            precision = hits / len(ret_set)
        else:
            precision = 1.0 if not req_set else 0.0

        cases.append(
            CaseRetrievalMetric(
                claim_id=claim_id,
                retrieved=sorted(ret_set),
                required=sorted(req_set),
                extra=sorted(ret_set - req_set),
                missing=sorted(req_set - ret_set),
                recall=recall,
                precision=precision,
            )
        )

    overall_recall = total_hits / total_required if total_required else 1.0
    if total_retrieved:
        overall_precision = total_hits / total_retrieved
    else:
        overall_precision = 1.0 if not total_required else 0.0

    return RetrievalMetrics(
        cases=cases,
        overall_recall=overall_recall,
        overall_precision=overall_precision,
    )


def format_retrieval_metrics(metrics: RetrievalMetrics) -> str:
    """Format RetrievalMetrics into a readable multi-line report."""
    lines = ["Retrieval metrics against expected-results.json:"]
    for case in metrics.cases:
        lines.append(
            f"  {case.claim_id}: retrieved={case.retrieved} required={case.required} "
            f"extra={case.extra} missing={case.missing} "
            f"(recall={case.recall:.2f}, precision={case.precision:.2f})"
        )
    lines.append(
        f"Overall retrieval: recall={metrics.overall_recall:.2f}, "
        f"precision={metrics.overall_precision:.2f}"
    )
    return "\n".join(lines)


def _format_retrieved_clauses(claim_id: str, retrieved: Sequence[RetrievedClause]) -> str:
    lines = [f"Claim: {claim_id}", f"Retrieved candidate clauses ({len(retrieved)}):"]
    if not retrieved:
        lines.append("  (none)")
    for item in retrieved:
        lines.append(f"  - {item.clause.clause_id} ({item.clause.title})")
        lines.append(f"    Reason: {item.reason}")
        lines.append(f"    Triggers: {', '.join(item.trigger_evidence_ids)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.contract.retrieval",
        description=(
            "Retrieve candidate contract clauses for a claim folder (default: data/sample-claim) "
            "or a synthetic --claim-id from data/synthetic-dataset/claims.json."
        ),
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=str(DEFAULT_SAMPLE_CLAIM_DIR),
        help="Path to a claim folder containing claim.json (default: data/sample-claim).",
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
    retrieved = retrieve_clauses(store, clauses)
    print(_format_retrieved_clauses(store.claim_id, retrieved))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
