"""Deterministic builder assembling specialist AgentResults into an EvidenceStore."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from src.agents.document_agent import run_document_agent
from src.agents.form_agent import run_form_agent
from src.agents.image_agent import run_image_agent
from src.agents.models import AgentResult
from src.evidence_store import (
    ConsistencyReport,
    ConsistencyStatus,
    Evidence,
    EvidenceStore,
    FraudAssessment,
)
from src.input_validation import ClaimInput, validate_claim, validate_claim_folder

DEFAULT_DATA_DIR = Path("data")
DEFAULT_SAMPLE_CLAIM_DIR = DEFAULT_DATA_DIR / "sample-claim"
DEFAULT_SYNTHETIC_DIR = DEFAULT_DATA_DIR / "synthetic-dataset"


def build_evidence_store(
    claim: ClaimInput,
    agent_results: Sequence[AgentResult],
) -> EvidenceStore:
    """Assemble specialist extraction results into a validated EvidenceStore.

    The EvidenceStore JSON schema requires `fraud` and `consistency` blocks,
    so this builder populates neutral placeholders (`fraud.score = 0.0`,
    `fraud.signals = []`, `consistency.status = "ambiguous"`). Those
    placeholders are intended to be overwritten by tasks 9 (fraud aggregator)
    and 10 (consistency auditor), while preserving any agent error issues
    recorded in `consistency.issues`.

    Raises ValueError if duplicate `evidence_id` values are encountered.
    """
    evidences: list[Evidence] = []
    seen_ids: set[str] = set()
    issues: list[str] = ["Consistency checks not run yet."]

    for result in agent_results:
        for evidence in result.evidences:
            if evidence.evidence_id in seen_ids:
                raise ValueError(f"Duplicate evidence_id detected: {evidence.evidence_id}")
            seen_ids.add(evidence.evidence_id)
            evidences.append(evidence)

        if result.error_state is not None:
            if result.messages:
                for msg in result.messages:
                    issues.append(f"{result.agent_name}: {result.error_state.value} - {msg}")
            else:
                issues.append(f"{result.agent_name}: {result.error_state.value}")

    # TODO(tasks 9 & 10): Overwrite neutral fraud and consistency placeholders once
    # the fraud aggregator and consistency auditor run, while preserving all agent
    # failure issues already recorded in consistency.issues.
    fraud = FraudAssessment(score=0.0, signals=[])
    consistency = ConsistencyReport(
        status=ConsistencyStatus.AMBIGUOUS,
        issues=issues,
    )

    return EvidenceStore(
        claim_id=claim.claim_id,
        domain=claim.domain,
        evidences=evidences,
        fraud=fraud,
        consistency=consistency,
    )


def extract_claim_to_store(
    target: str | Path = DEFAULT_SAMPLE_CLAIM_DIR,
    *,
    claim_id: str | None = None,
    data_dir: str | Path = DEFAULT_DATA_DIR,
) -> tuple[EvidenceStore | None, list[str]]:
    """Run input validation, form agent, document agent, and build an EvidenceStore."""
    data_path = Path(data_dir)

    if claim_id is not None:
        synthetic_dir = data_path / "synthetic-dataset"
        claims_file = synthetic_dir / "claims.json"
        validation = validate_claim(
            claims_file,
            claim_id=claim_id,
            allowed_root=data_path,
        )
        if not validation.ok or validation.claim is None:
            return None, validation.problems

        form_result = run_form_agent(
            validation.claim,
            validation_result=validation,
            source_ref="synthetic-dataset/claims.json",
            policy_source_ref="synthetic-dataset/policies.json",
        )
        doc_result = run_document_agent(
            validation.claim,
            base_dir=synthetic_dir,
            allowed_root=data_path,
        )
        img_result = run_image_agent(
            validation.claim,
            validation,
            base_dir=synthetic_dir,
            allowed_root=data_path,
        )
        store = build_evidence_store(validation.claim, [form_result, doc_result, img_result])
        return store, []

    folder = Path(target)
    validation = validate_claim_folder(folder)
    if not validation.ok or validation.claim is None:
        return None, validation.problems

    form_result = run_form_agent(
        validation.claim,
        validation_result=validation,
        source_ref="claim.json",
    )
    doc_result = run_document_agent(
        validation.claim,
        base_dir=folder,
        allowed_root=folder,
    )
    img_result = run_image_agent(
        validation.claim,
        validation,
        base_dir=folder,
        allowed_root=folder,
    )
    store = build_evidence_store(validation.claim, [form_result, doc_result, img_result])
    return store, []


def _build_arg_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog="python -m src.evidence_builder",
        description=(
            "Run form and document extraction agents and output an EvidenceStore as JSON. "
            "Lookup rule: pass a claim folder path (default: data/sample-claim) to read its "
            "claim.json with allowed_root set to that folder, OR pass --claim-id <ID> (e.g. "
            "CLM-SYN-003) to look up the claim in data/synthetic-dataset/claims.json "
            "(resolving policies.json) with allowed_root=data/."
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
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
        help=(
            "Synthetic claim ID (e.g. CLM-SYN-003) looked up in "
            "data/synthetic-dataset/claims.json + policies.json with allowed_root=data/."
        ),
    )
    args = parser.parse_args(argv)

    store, errors = extract_claim_to_store(args.target, claim_id=args.claim_id)
    if store is None:
        print("Extraction aborted due to invalid input:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(store.model_dump_json(indent=2, exclude_none=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
