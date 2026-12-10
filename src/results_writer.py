"""Single writer module for all synthetic result artifacts under results/.

Uses Path.write_text exclusively (performs zero file reads). Sanitizes all
serialized output to prevent leaking absolute repository paths, home
directories, or OS usernames.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.orchestrator import PipelineResult, sanitize_message


def _write_clean_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = sanitize_message(text)
    if not cleaned.endswith("\n"):
        cleaned += "\n"
    path.write_text(cleaned, encoding="utf-8")
    return path


def _write_clean_json(path: Path, payload: Any) -> Path:
    serialized = json.dumps(payload, indent=2, ensure_ascii=False)
    return _write_clean_text(path, serialized)


def _serialize_case_record(
    result: PipelineResult,
    *,
    extra_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "claim_id": result.claim_id,
        "status": result.status.value,
        "requires_manual_handling": result.requires_manual_handling,
        "fired_rule": result.fired_rule,
        "accepted": result.accepted,
        "error_state": result.error_state.value if result.error_state else None,
        "decision": (
            result.decision.model_dump(mode="json", exclude_none=True)
            if result.decision is not None
            else None
        ),
        "citation_check": (
            result.citation_check.model_dump(mode="json")
            if result.citation_check is not None
            else None
        ),
        "rejected_decision": (
            result.rejected_decision.model_dump(mode="json", exclude_none=True)
            if result.rejected_decision is not None
            else None
        ),
        "messages": list(result.messages),
        "trace": [step.model_dump(mode="json") for step in result.trace],
    }
    if extra_metadata:
        record.update(dict(extra_metadata))
    return record


def write_synthetic_results(
    results: Sequence[PipelineResult],
    expected_by_claim: Mapping[str, Mapping[str, Any]],
    *,
    results_dir: str | Path = Path("results"),
) -> list[Path]:
    """Write example-decision.json, cases/*, summary.json, and summary.md.

    Timings are intentionally excluded from summary.json and summary.md so
    summary files stay deterministic across runs.
    """
    out_root = Path(results_dir)
    cases_dir = out_root / "cases"
    written: list[Path] = []
    summary_rows: list[dict[str, Any]] = []

    for res in results:
        cid = res.claim_id or "unknown"

        # 1. results/example-decision.json for CLM-SYN-001 (RESULTS_EXPECTATIONS.md shape)
        if cid == "CLM-SYN-001" and res.decision is not None:
            written.append(
                _write_clean_json(
                    out_root / "example-decision.json",
                    res.decision.model_dump(mode="json", exclude_none=True),
                )
            )

        # 2. results/cases/<claim_id>.json + <claim_id>.evidence-store.json
        written.append(
            _write_clean_json(cases_dir / f"{cid}.json", _serialize_case_record(res))
        )
        if res.evidence_store is not None:
            written.append(
                _write_clean_json(
                    cases_dir / f"{cid}.evidence-store.json",
                    res.evidence_store.model_dump(mode="json", exclude_none=True),
                )
            )

        exp = expected_by_claim.get(cid, {})
        exp_dec = exp.get("coverage_decision")
        exp_route = exp.get("route")
        exp_cites = list(exp.get("required_citations", []))

        actual_dec = res.decision.decision.value if res.decision is not None else None
        actual_route = res.decision.route.value if res.decision is not None else None
        actual_score = res.decision.fraud_score if res.decision is not None else None
        actual_cites = list(res.decision.citations) if res.decision is not None else []

        cites_ok = all(c in actual_cites for c in exp_cites)
        matched = (
            actual_dec == exp_dec
            and actual_route == exp_route
            and cites_ok
            and res.accepted is True
        )

        summary_rows.append(
            {
                "claim_id": cid,
                "decision": actual_dec,
                "route": actual_route,
                "fraud_score": actual_score,
                "fired_rule": res.fired_rule,
                "accepted": res.accepted,
                "requires_manual_handling": res.requires_manual_handling,
                "expected_decision": exp_dec,
                "expected_route": exp_route,
                "expected_citations": exp_cites,
                "match": matched,
            }
        )

    # 3. results/summary.json (no timings)
    written.append(_write_clean_json(out_root / "summary.json", summary_rows))

    # 4. results/summary.md (no timings)
    md_lines = [
        "# VeriClaim Synthetic Evaluation Summary",
        "",
        "All outputs are deterministic and generated from synthetic claims only.",
        "",
        "| Claim | Decision | Route | Score | Rule | Accepted | Expected Decision | Expected Route | Match |",
        "| --- | --- | --- | ---: | --- | --- | --- | --- | --- |",
    ]
    for row in summary_rows:
        score_str = f"{row['fraud_score']:.4f}" if isinstance(row["fraud_score"], (int, float)) else "n/a"
        md_lines.append(
            f"| `{row['claim_id']}` | `{row['decision']}` | `{row['route']}` | "
            f"`{score_str}` | `{row['fired_rule']}` | `{'yes' if row['accepted'] else 'no'}` | "
            f"`{row['expected_decision']}` | `{row['expected_route']}` | "
            f"**{'yes' if row['match'] else 'no'}** |"
        )
    written.append(_write_clean_text(out_root / "summary.md", "\n".join(md_lines)))
    return written


def write_degraded_results(
    entries: Sequence[Mapping[str, Any]],
    *,
    results_dir: str | Path = Path("results"),
) -> list[Path]:
    """Write degraded scenario artifacts and summary table under results/degraded/."""
    degraded_dir = Path(results_dir) / "degraded"
    written: list[Path] = []
    md_lines = [
        "# VeriClaim Degraded Scenarios Summary",
        "",
        "Each scenario runs on an isolated temporary copy of `data/` (originals untouched).",
        "",
        "| Scenario | Expected Status | Actual Status | Expected Route | Actual Route | Expected Error | Actual Error | Manual | Match | Note |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for entry in entries:
        name = str(entry["scenario"])
        res: PipelineResult = entry["result"]
        exp_status = entry["expected_status"]
        exp_route = entry["expected_route"]
        exp_error = entry["expected_error_state"]
        note = str(entry.get("note", ""))

        actual_status = res.status.value
        actual_route = res.decision.route.value if res.decision is not None else None
        actual_error = res.error_state.value if res.error_state is not None else None
        matched = (
            actual_status == exp_status
            and actual_route == exp_route
            and actual_error == exp_error
        )

        record = _serialize_case_record(
            res,
            extra_metadata={
                "scenario": name,
                "expected": {
                    "status": exp_status,
                    "route": exp_route,
                    "error_state": exp_error,
                    "note": note,
                },
                "match": matched,
            },
        )
        written.append(_write_clean_json(degraded_dir / f"{name}.json", record))
        if res.evidence_store is not None:
            written.append(
                _write_clean_json(
                    degraded_dir / f"{name}.evidence-store.json",
                    res.evidence_store.model_dump(mode="json", exclude_none=True),
                )
            )

        md_lines.append(
            f"| `{name}` | `{exp_status}` | `{actual_status}` | "
            f"`{exp_route or 'none'}` | `{actual_route or 'none'}` | "
            f"`{exp_error or 'none'}` | `{actual_error or 'none'}` | "
            f"`{'yes' if res.requires_manual_handling else 'no'}` | "
            f"**{'yes' if matched else 'no'}** | {note or '-'} |"
        )

    written.append(_write_clean_text(degraded_dir / "summary.md", "\n".join(md_lines)))
    return written


def write_bench_report(
    markdown_text: str,
    *,
    results_dir: str | Path = Path("results"),
) -> Path:
    """Write machine-dependent local CPU benchmark report to results/bench.md."""
    return _write_clean_text(Path(results_dir) / "bench.md", markdown_text)
