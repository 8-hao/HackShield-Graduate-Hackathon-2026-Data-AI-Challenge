"""CLI commands for make run, make run-all, make degraded, and make bench.

Performs zero direct raw file reads (delegates exclusively to existing loaders
and writes via src/results_writer.py). `expected-results.json` is loaded ONLY
after `run_claim` completes, strictly for evaluation reporting.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from statistics import mean, median
from typing import Any

from src.agents.models import AgentResult
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH
from src.evidence_builder import DEFAULT_DATA_DIR, DEFAULT_SAMPLE_CLAIM_DIR
from src.evidence_store import Evidence, SourceType
from src.input_validation import (
    ClaimInput,
    ValidationResult,
    load_claim_record,
    load_expected_results,
)
from src.orchestrator import (
    DEFAULT_SPECIALISTS,
    PipelineResult,
    SpecialistContext,
    SpecialistSpec,
    StageStatus,
    run_claim,
)
from src.pipeline_stages import SYNTHETIC_EXPECTED_HIGH_RISK
from src.results_writer import (
    write_bench_report,
    write_degraded_results,
    write_synthetic_results,
)

EXPECTED_RESULTS_PATH = DEFAULT_DATA_DIR / "synthetic-dataset" / "expected-results.json"
DEFAULT_RESULTS_DIR = Path("results")

# Pre-committed expected table for all 13 degraded scenarios (base: CLM-SYN-001)
DEGRADED_EXPECTED: dict[str, dict[str, Any]] = {
    "deleted_estimate": {
        "status": "human_review",
        "route": "human_review",
        "error_state": "extraction_failed",
        "note": "Missing estimate triggers document_agent extraction_failed -> R4 human review.",
    },
    "empty_estimate": {
        "status": "rejected",
        "route": None,
        "error_state": "invalid_input",
        "note": "0-byte attachment rejected at validate; requires_manual_handling=True.",
    },
    "binary_garbage_estimate": {
        "status": "human_review",
        "route": "human_review",
        "error_state": "low_quality",
        "note": "Non-UTF-8 binary quote triggers low_quality -> R4 human review.",
    },
    "deleted_image": {
        "status": "human_review",
        "route": "human_review",
        "error_state": "needs_human_review",
        "note": "expected error_state depends on no image specialist existing; re-derive when the image agent is added.",
    },
    "estimate_date_after_incident": {
        "status": "decided",
        "route": "automatic",
        "error_state": None,
        "note": "Estimate dated after incident is normal; covered/automatic with no false alarm.",
    },
    "changed_declared_amount": {
        "status": "fraud_review",
        "route": "fraud_review",
        "error_state": "needs_human_review",
        "note": "Declared 9800 EUR vs 1850 EUR quote triggers R1 fraud_review.",
    },
    "malformed_claim_json": {
        "status": "rejected",
        "route": None,
        "error_state": "invalid_input",
        "note": "Broken JSON rejected safely with claim_id=None and target label.",
    },
    "missing_claim_folder": {
        "status": "rejected",
        "route": None,
        "error_state": "invalid_input",
        "note": "Missing folder rejected safely with claim_id=None and target label.",
    },
    "incident_outside_policy": {
        "status": "human_review",
        "route": "human_review",
        "error_state": "needs_human_review",
        "note": "Incident 2025-12-10 outside 2026 policy period -> auditor inconsistent -> R2 human_review.",
    },
    "specialist_raises_exception": {
        "status": "human_review",
        "route": "human_review",
        "error_state": "extraction_failed",
        "note": "Crashing specialist caught -> extraction_failed -> safe R4 human_review.",
    },
    "specialist_invalid_evidence": {
        "status": "human_review",
        "route": "human_review",
        "error_state": "extraction_failed",
        "note": "Bad evidence_id ValidationError caught -> extraction_failed -> safe R4 human_review.",
    },
    "duplicate_evidence_id": {
        "status": "failed_safe",
        "route": None,
        "error_state": "extraction_failed",
        "note": "Duplicate evidence_id caught at build_store -> failed_safe + manual handling.",
    },
    "all_attachments_deleted": {
        "status": "rejected",
        "route": None,
        "error_state": "invalid_input",
        "note": "All declared attachments missing on disk -> validator rejects; requires_manual_handling=True.",
    },
}


def _rewrite_clm_syn_001_json(
    claims_path: Path,
    *,
    incident_date: str | None = None,
    declared_amount: float | None = None,
) -> None:
    base = load_claim_record(claims_path, claim_id="CLM-SYN-001")
    record = {
        "claim_id": base.claim_id,
        "policy_id": base.policy_id,
        "incident": {
            "date": incident_date if incident_date is not None else base.incident.date,
            "type": base.incident.type,
            "description": base.incident.description,
        },
        "estimated_amount_eur": (
            declared_amount if declared_amount is not None else base.estimated_amount_eur
        ),
        "attachments": [att.path for att in base.attachments],
        "reported_by": base.reported_by,
    }
    claims_path.write_text(json.dumps([record], indent=2), encoding="utf-8")


def _stub_crashing_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    del claim, validation, context
    raise RuntimeError("simulated specialist crash")


def _stub_invalid_evidence_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    del claim, validation, context
    bad_ev = Evidence(
        evidence_id="BAD-ID-PATTERN",
        source_type=SourceType.IMAGE,
        source_ref="damage-left-side.svg",
        claim="Invalid ID should fail Pydantic validation.",
        confidence=0.8,
    )
    return AgentResult(agent_name="bad_image_stub", evidences=[bad_ev])


def _stub_duplicate_id_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    del claim, validation, context
    dup_ev = Evidence(
        evidence_id="ev-form-incident-date",
        source_type=SourceType.IMAGE,
        source_ref="damage-left-side.svg",
        claim="Duplicate evidence ID from a second specialist.",
        confidence=0.8,
    )
    return AgentResult(agent_name="dup_stub", evidences=[dup_ev])


def run_degraded_scenarios(
    *,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    clauses_path: str | Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> list[dict[str, Any]]:
    """Run all 13 degraded scenarios in isolated temporary copies of data/."""
    src_data = Path(data_dir)
    entries: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="vericlaim-degraded-") as tmp_root:
        tmp_base = Path(tmp_root)

        def _fresh_data_copy(name: str) -> tuple[Path, Path, Path]:
            copy_dir = tmp_base / name / "data"
            shutil.copytree(src_data, copy_dir)
            claims_file = copy_dir / "synthetic-dataset" / "claims.json"
            estimate_file = copy_dir / "sample-claim" / "repair-estimate.txt"
            return copy_dir, claims_file, estimate_file

        # 1. deleted_estimate
        d1, c1, e1 = _fresh_data_copy("deleted_estimate")
        e1.unlink()
        r1 = run_claim(c1, claim_id="CLM-SYN-001", allowed_root=d1, clauses_path=clauses_path)

        # 2. empty_estimate
        d2, c2, e2 = _fresh_data_copy("empty_estimate")
        e2.write_bytes(b"")
        r2 = run_claim(c2, claim_id="CLM-SYN-001", allowed_root=d2, clauses_path=clauses_path)

        # 3. binary_garbage_estimate
        d3, c3, e3 = _fresh_data_copy("binary_garbage_estimate")
        e3.write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\xfdgarbage")
        r3 = run_claim(c3, claim_id="CLM-SYN-001", allowed_root=d3, clauses_path=clauses_path)

        # 4. deleted_image
        d4, c4, _ = _fresh_data_copy("deleted_image")
        (d4 / "sample-claim" / "damage-left-side.svg").unlink()
        r4 = run_claim(c4, claim_id="CLM-SYN-001", allowed_root=d4, clauses_path=clauses_path)

        # 5. estimate_date_after_incident
        d5, c5, e5 = _fresh_data_copy("estimate_date_after_incident")
        e5.write_text(
            "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
            "Reference: DEV-001\n"
            "Vehicule: modele fictif VC-01\n"
            "Zone: aile avant gauche et portiere avant gauche\n"
            "Montant total TTC: 1850 EUR\n"
            "Date du devis: 2026-11-25\n",
            encoding="utf-8",
        )
        r5 = run_claim(c5, claim_id="CLM-SYN-001", allowed_root=d5, clauses_path=clauses_path)

        # 6. changed_declared_amount
        d6, c6, _ = _fresh_data_copy("changed_declared_amount")
        _rewrite_clm_syn_001_json(c6, declared_amount=9800.0)
        r6 = run_claim(c6, claim_id="CLM-SYN-001", allowed_root=d6, clauses_path=clauses_path)

        # 7. malformed_claim_json
        bad_folder = tmp_base / "malformed-claim"
        bad_folder.mkdir(parents=True, exist_ok=True)
        (bad_folder / "claim.json").write_text("{not valid json", encoding="utf-8")
        r7 = run_claim(bad_folder, clauses_path=clauses_path)

        # 8. missing_claim_folder
        r8 = run_claim(tmp_base / "missing-claim-folder", clauses_path=clauses_path)

        # 9. incident_outside_policy
        d9, c9, e9 = _fresh_data_copy("incident_outside_policy")
        _rewrite_clm_syn_001_json(c9, incident_date="2025-12-10")
        e9.write_text(
            "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
            "Reference: DEV-001\n"
            "Vehicule: modele fictif VC-01\n"
            "Zone: aile avant gauche et portiere avant gauche\n"
            "Montant total TTC: 1850 EUR\n"
            "Date du devis: 2025-12-12\n",
            encoding="utf-8",
        )
        r9 = run_claim(c9, claim_id="CLM-SYN-001", allowed_root=d9, clauses_path=clauses_path)

        # 10. specialist_raises_exception
        d10, c10, _ = _fresh_data_copy("specialist_raises_exception")
        r10 = run_claim(
            c10,
            claim_id="CLM-SYN-001",
            allowed_root=d10,
            clauses_path=clauses_path,
            specialists=(*DEFAULT_SPECIALISTS, SpecialistSpec("crashing_stub", _stub_crashing_specialist)),
        )

        # 11. specialist_invalid_evidence
        d11, c11, _ = _fresh_data_copy("specialist_invalid_evidence")
        r11 = run_claim(
            c11,
            claim_id="CLM-SYN-001",
            allowed_root=d11,
            clauses_path=clauses_path,
            specialists=(
                *DEFAULT_SPECIALISTS,
                SpecialistSpec("invalid_ev_stub", _stub_invalid_evidence_specialist),
            ),
        )

        # 12. duplicate_evidence_id
        d12, c12, _ = _fresh_data_copy("duplicate_evidence_id")
        r12 = run_claim(
            c12,
            claim_id="CLM-SYN-001",
            allowed_root=d12,
            clauses_path=clauses_path,
            specialists=(
                *DEFAULT_SPECIALISTS,
                SpecialistSpec("dup_stub", _stub_duplicate_id_specialist),
            ),
        )

        # 13. all_attachments_deleted
        d13, c13, e13 = _fresh_data_copy("all_attachments_deleted")
        e13.unlink()
        (d13 / "sample-claim" / "damage-left-side.svg").unlink()
        r13 = run_claim(c13, claim_id="CLM-SYN-001", allowed_root=d13, clauses_path=clauses_path)

        raw_map: list[tuple[str, PipelineResult]] = [
            ("deleted_estimate", r1),
            ("empty_estimate", r2),
            ("binary_garbage_estimate", r3),
            ("deleted_image", r4),
            ("estimate_date_after_incident", r5),
            ("changed_declared_amount", r6),
            ("malformed_claim_json", r7),
            ("missing_claim_folder", r8),
            ("incident_outside_policy", r9),
            ("specialist_raises_exception", r10),
            ("specialist_invalid_evidence", r11),
            ("duplicate_evidence_id", r12),
            ("all_attachments_deleted", r13),
        ]

        for name, res in raw_map:
            exp = DEGRADED_EXPECTED[name]
            entries.append(
                {
                    "scenario": name,
                    "result": res,
                    "expected_status": exp["status"],
                    "expected_route": exp["route"],
                    "expected_error_state": exp["error_state"],
                    "note": exp["note"],
                }
            )

    return entries


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[idx]


def run_benchmark(
    *,
    passes: int = 20,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    clauses_path: str | Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> str:
    """Run 1 discarded warm-up pass + N timed passes over the 4 synthetic claims."""
    claims_file = Path(data_dir) / "synthetic-dataset" / "claims.json"
    claim_ids = list(SYNTHETIC_EXPECTED_HIGH_RISK.keys())

    # 1 discarded warm-up pass
    for cid in claim_ids:
        run_claim(claims_file, claim_id=cid, allowed_root=data_dir, clauses_path=clauses_path)

    total_durations: list[float] = []
    stage_durations: dict[str, list[float]] = {}
    specialist_runs: dict[str, int] = {}
    specialist_failures: dict[str, int] = {}

    for _ in range(passes):
        for cid in claim_ids:
            res = run_claim(
                claims_file,
                claim_id=cid,
                allowed_root=data_dir,
                clauses_path=clauses_path,
            )
            claim_total = sum(step.duration_ms for step in res.trace)
            total_durations.append(claim_total)
            for step in res.trace:
                stage_durations.setdefault(step.stage, []).append(step.duration_ms)
                if step.stage.startswith("specialist:"):
                    specialist_runs[step.stage] = specialist_runs.get(step.stage, 0) + 1
                    if step.status in (StageStatus.FAILED, StageStatus.DEGRADED):
                        specialist_failures[step.stage] = specialist_failures.get(step.stage, 0) + 1

    sample_count = len(total_durations)
    lines = [
        "# VeriClaim Local CPU Benchmark",
        "",
        "> **Machine-dependent numbers**: Timings below measure local CPU execution on this machine only after 1 discarded warm-up pass. Do not treat them as hardware-independent SLA figures.",
        "",
        f"- **Passes (`N`)**: `{passes}` (plus 1 discarded warm-up pass)",
        f"- **Total samples**: `{sample_count}` (`{passes}` passes × `{len(claim_ids)}` synthetic cases)",
        f"- **Total latency per claim (ms)**: mean = `{mean(total_durations):.3f} ms`, median = `{median(total_durations):.3f} ms`, p95 = `{_p95(total_durations):.3f} ms`",
        "- **Marginal API cost per claim**: **0 EUR** (no LLM or paid API is called; local CPU time on this machine only).",
        "",
        "## Per-Stage Latency (ms, machine-dependent)",
        "",
        "| Stage | Samples | Mean (ms) | Median (ms) | p95 (ms) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for stage, vals in stage_durations.items():
        lines.append(
            f"| `{stage}` | {len(vals)} | {mean(vals):.3f} | {median(vals):.3f} | {_p95(vals):.3f} |"
        )

    lines.extend(
        [
            "",
            "## Specialist Failure / Degradation Rate",
            "",
            "| Specialist | Runs | Failures/Degradations | Rate |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for spec_stage, count in specialist_runs.items():
        fails = specialist_failures.get(spec_stage, 0)
        rate = fails / count if count else 0.0
        lines.append(f"| `{spec_stage}` | {count} | {fails} | {rate:.2%} |")

    return "\n".join(lines)


def _print_pipeline_result(res: PipelineResult) -> None:
    print(f"Claim ID: {res.claim_id or '<unparsed>'}")
    print(f"Status: {res.status.value} (requires_manual_handling={res.requires_manual_handling})")
    print(f"Fired rule: {res.fired_rule or 'none'} | Accepted: {res.accepted}")
    print(f"Error state: {res.error_state.value if res.error_state else 'none'}")
    if res.decision is not None:
        print(
            f"Decision: {res.decision.decision.value} | Route: {res.decision.route.value} | "
            f"Fraud score: {res.decision.fraud_score:.4f} | Confidence: {res.decision.confidence:.2f}"
        )
        print(f"Citations: {res.decision.citations}")
        print(f"Explanation: {res.decision.explanation}")
    if res.messages:
        print("Messages:")
        for msg in res.messages:
            print(f"  - {msg}")
    print("\nStage Trace:")
    print(f"  {'Stage':<26} {'Status':<10} {'Time(ms)':>9} {'Items':>6} Messages")
    for step in res.trace:
        msgs = "; ".join(step.messages) if step.messages else "-"
        print(
            f"  {step.stage:<26} {step.status.value:<10} {step.duration_ms:>9.3f} "
            f"{step.items_produced:>6} {msgs}"
        )


def _print_degraded_table(entries: list[Mapping[str, Any]]) -> None:
    print(
        f"{'Scenario':<30} {'ExpStatus':<13} {'ActStatus':<13} {'ActRoute':<13} "
        f"{'ErrorState':<19} {'Manual':<6} {'Match':<5} Message"
    )
    print("-" * 125)
    for entry in entries:
        res: PipelineResult = entry["result"]
        act_status = res.status.value
        act_route = res.decision.route.value if res.decision is not None else "none"
        act_err = res.error_state.value if res.error_state is not None else "none"
        matched = (
            act_status == entry["expected_status"]
            and (res.decision.route.value if res.decision is not None else None) == entry["expected_route"]
            and (res.error_state.value if res.error_state is not None else None) == entry["expected_error_state"]
        )
        msg = (
            res.decision.explanation
            if res.decision is not None
            else ("; ".join(res.messages) if res.messages else "-")
        )
        short_msg = (msg[:68] + "...") if len(msg) > 71 else msg
        print(
            f"{entry['scenario']:<30} {entry['expected_status']:<13} {act_status:<13} "
            f"{act_route:<13} {act_err:<19} {str(res.requires_manual_handling):<6} "
            f"{str(matched):<5} {short_msg}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.run_cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run full orchestrator on one claim and print trace.")
    p_run.add_argument("target", nargs="?", default=str(DEFAULT_SAMPLE_CLAIM_DIR))
    p_run.add_argument("--claim-id", dest="claim_id", default=None)

    sub.add_parser("run-all", help="Run all 4 synthetic claims and write results/ files.")
    sub.add_parser("degraded", help="Run all 13 degraded scenarios and write results/degraded/.")

    p_bench = sub.add_parser("bench", help="Benchmark 4 synthetic claims and write results/bench.md.")
    p_bench.add_argument("-n", "--passes", type=int, default=20)

    args = parser.parse_args(argv)

    if args.command == "run":
        if args.claim_id:
            res = run_claim(
                DEFAULT_DATA_DIR / "synthetic-dataset" / "claims.json",
                claim_id=args.claim_id,
                allowed_root=DEFAULT_DATA_DIR,
            )
        else:
            res = run_claim(args.target)
        _print_pipeline_result(res)
        return 0

    if args.command == "run-all":
        claims_file = DEFAULT_DATA_DIR / "synthetic-dataset" / "claims.json"
        results = [
            run_claim(claims_file, claim_id=cid, allowed_root=DEFAULT_DATA_DIR)
            for cid in SYNTHETIC_EXPECTED_HIGH_RISK
        ]
        # Post-hoc evaluation lookup ONLY after run_claim completes
        expected = load_expected_results(EXPECTED_RESULTS_PATH)
        written = write_synthetic_results(results, expected, results_dir=DEFAULT_RESULTS_DIR)
        for res in results:
            dec = res.decision.decision.value if res.decision else "none"
            route = res.decision.route.value if res.decision else "none"
            print(
                f"{res.claim_id}: status={res.status.value}, decision={dec}, "
                f"route={route}, rule={res.fired_rule}, accepted={res.accepted}"
            )
        print(f"\nWrote {len(written)} result files under {DEFAULT_RESULTS_DIR}/")
        return 0

    if args.command == "degraded":
        entries = run_degraded_scenarios()
        written = write_degraded_results(entries, results_dir=DEFAULT_RESULTS_DIR)
        _print_degraded_table(entries)
        print(f"\nWrote {len(written)} degraded result files under {DEFAULT_RESULTS_DIR}/degraded/")
        return 0

    if args.command == "bench":
        report_md = run_benchmark(passes=args.passes)
        out_path = write_bench_report(report_md, results_dir=DEFAULT_RESULTS_DIR)
        print(report_md)
        print(f"\nSaved benchmark report to {out_path}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
