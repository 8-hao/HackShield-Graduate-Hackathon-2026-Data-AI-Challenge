"""CLI runner for make decide and make decide-all (delegates directly to run_claim)."""

from __future__ import annotations

import argparse
import sys

from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH
from src.evidence_builder import DEFAULT_DATA_DIR, DEFAULT_SAMPLE_CLAIM_DIR
from src.orchestrator import PipelineResult, run_claim
from src.pipeline_stages import SYNTHETIC_EXPECTED_HIGH_RISK


def run_decide(
    target: str = str(DEFAULT_SAMPLE_CLAIM_DIR),
    *,
    claim_id: str | None = None,
    contract_path: str = str(DEFAULT_SYNTHETIC_CONTRACT_PATH),
) -> PipelineResult:
    """Delegate directly to the canonical run_claim orchestrator (no duplicate pipeline)."""
    if claim_id is not None:
        return run_claim(
            DEFAULT_DATA_DIR / "synthetic-dataset" / "claims.json",
            claim_id=claim_id,
            allowed_root=DEFAULT_DATA_DIR,
            clauses_path=contract_path,
        )
    return run_claim(target, clauses_path=contract_path)


def _print_single_result(result: PipelineResult) -> None:
    if result.decision is not None:
        print(result.decision.model_dump_json(indent=2, exclude_none=True))
    else:
        print("null")
    print(f"Fired rule: {result.fired_rule or 'none'}")
    check_ok = result.citation_check.ok if result.citation_check is not None else False
    print(
        f"Citation check: accepted={result.accepted}, ok={check_ok}, "
        f"error_state={result.error_state.value if result.error_state else 'none'}"
    )
    if result.messages:
        print("Messages:")
        for msg in result.messages:
            print(f"  - {msg}")


def _print_all_table(contract_path: str) -> int:
    header = (
        f"{'Claim':<12} {'Decision':<13} {'Route':<13} {'Score':>6} "
        f"{'Rule':<6} {'Accepted':<8} Citations"
    )
    print(header)
    print("-" * len(header) + "------------------")

    exit_code = 0
    for claim_id in SYNTHETIC_EXPECTED_HIGH_RISK:
        result = run_decide(claim_id=claim_id, contract_path=contract_path)
        if result.decision is None:
            print(f"{claim_id:<12} ERROR: {'; '.join(result.messages)}")
            exit_code = 1
            continue
        dec = result.decision
        cites_str = ", ".join(dec.citations)
        print(
            f"{claim_id:<12} {dec.decision.value:<13} {dec.route.value:<13} "
            f"{dec.fraud_score:>6.4f} {(result.fired_rule or 'none'):<6} "
            f"{str(result.accepted):<8} [{cites_str}]"
        )
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.decide_cli",
        description="Run the blind arbiter and citation gate via run_claim.",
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
        "--all",
        dest="run_all",
        action="store_true",
        help="Run all 4 synthetic claims and print a summary table.",
    )
    parser.add_argument(
        "--contract",
        dest="contract_path",
        default=str(DEFAULT_SYNTHETIC_CONTRACT_PATH),
        help=f"Path to contract markdown file (default: {DEFAULT_SYNTHETIC_CONTRACT_PATH}).",
    )
    args = parser.parse_args(argv)

    if args.run_all:
        return _print_all_table(args.contract_path)

    result = run_decide(
        args.target,
        claim_id=args.claim_id,
        contract_path=args.contract_path,
    )
    if result.decision is None and result.status.value == "rejected":
        print("Decision aborted due to invalid input:", file=sys.stderr)
        for msg in result.messages:
            print(f"  - {msg}", file=sys.stderr)
        return 1

    _print_single_result(result)
    return 0 if result.decision is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
