"""Blind post-extraction pipeline stages enriching an EvidenceStore (zero file I/O)."""

from __future__ import annotations

import argparse
import sys

from src.consistency.auditor import audit_consistency
from src.evidence_builder import DEFAULT_DATA_DIR, DEFAULT_SAMPLE_CLAIM_DIR, extract_claim_to_store
from src.evidence_store import EvidenceStore
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FRAUD_WATCH_THRESHOLD,
    aggregate_fraud_detailed,
    classify_risk_band,
)
from src.fraud.metrics import (
    compute_estimate_date_weight_sensitivity,
    format_sensitivity_report,
)

SYNTHETIC_EXPECTED_HIGH_RISK: dict[str, bool] = {
    "CLM-SYN-001": False,
    "CLM-SYN-002": False,
    "CLM-SYN-003": True,
    "CLM-SYN-004": False,
}


def enrich_store(store: EvidenceStore) -> EvidenceStore:
    """Return a NEW EvidenceStore enriched with fraud and consistency results.

    Never mutates the input store, preserves all evidences and prior agent
    issues, and performs zero raw file I/O.
    """
    fraud_result = aggregate_fraud_detailed(store)
    consistency_report = audit_consistency(store, fraud_result=fraud_result)
    evidences_copy = [ev.model_copy(deep=True) for ev in store.evidences]
    return EvidenceStore(
        claim_id=store.claim_id,
        domain=store.domain,
        evidences=evidences_copy,
        fraud=fraud_result.assessment.model_copy(deep=True),
        consistency=consistency_report.model_copy(deep=True),
    )


def _format_fraud_console_output(
    store: EvidenceStore,
    enriched: EvidenceStore,
) -> str:
    detailed = aggregate_fraud_detailed(store)
    band = classify_risk_band(detailed.assessment.score, detailed.not_evaluated)

    lines = [
        f"Claim: {enriched.claim_id}",
        f"Fraud score: {enriched.fraud.score:.4f} (risk band: {band})",
        f"Thresholds: watch={FRAUD_WATCH_THRESHOLD:.2f}, fraud_review={FRAUD_REVIEW_THRESHOLD:.2f}",
    ]

    if detailed.structured_signals:
        lines.append(f"Signals ({len(detailed.structured_signals)}):")
        for sig in detailed.structured_signals:
            lines.append(
                f"  - {sig.code} (weight={sig.weight:.2f}): {sig.description} "
                f"[{', '.join(sig.evidence_ids)}]"
            )
    else:
        lines.append("Signals: none")

    if detailed.not_evaluated:
        lines.append("Not evaluated:")
        for item in detailed.not_evaluated:
            lines.append(f"  - {item}")

    lines.append(f"Consistency status: {enriched.consistency.status.value}")
    if enriched.consistency.issues:
        lines.append("Consistency issues:")
        for issue in enriched.consistency.issues:
            lines.append(f"  - {issue}")
    else:
        lines.append("Consistency issues: none")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.pipeline_stages",
        description=(
            "Run extraction + blind fraud aggregation + consistency auditing for a claim "
            "folder (default: data/sample-claim) or synthetic --claim-id."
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
        help="Synthetic claim ID (e.g. CLM-SYN-003) from data/synthetic-dataset/claims.json.",
    )
    parser.add_argument(
        "--sensitivity",
        action="store_true",
        help="Include ESTIMATE_BEFORE_INCIDENT weight sensitivity report across the 4 synthetic cases.",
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

    enriched = enrich_store(store)
    print(_format_fraud_console_output(store, enriched))

    if args.sensitivity or args.claim_id == "CLM-SYN-004":
        synthetic_stores: dict[str, EvidenceStore] = {}
        for cid in SYNTHETIC_EXPECTED_HIGH_RISK:
            syn_store, syn_errs = extract_claim_to_store(claim_id=cid, data_dir=DEFAULT_DATA_DIR)
            if syn_store is not None and not syn_errs:
                synthetic_stores[cid] = syn_store
        report = compute_estimate_date_weight_sensitivity(
            synthetic_stores,
            SYNTHETIC_EXPECTED_HIGH_RISK,
        )
        print()
        print(format_sensitivity_report(report))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
