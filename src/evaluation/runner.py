"""CLI runner for `make evaluate` and `make audit-kit`.

Reads pre-committed Set T labels strictly via `evaluation.io` (outside `src/`),
verifies every generated case's SHA-256 against Commit 1, runs Set T and Set D,
and writes `results/evaluation.json`, `results/evaluation.md`, and
`results/traceability_audit.md` via `Path.write_text` with path sanitization.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path
from statistics import mean, median
from typing import Any

from evaluation.generator import DATA_DIR
from evaluation.io import DEFAULT_LABELS_JSON, REPO_ROOT, load_test_labels, sha256_file
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.evaluation.audit_kit import AUDIT_KIT_SEED, render_traceability_audit_kit
from src.evaluation.dataset import run_set_d, run_set_t
from src.evaluation.metrics import (
    ALL_ARBITER_RULES,
    ALL_CROSS_MODAL_RULES,
    ALL_ERROR_STAGES,
    ALL_FRAUD_SIGNALS,
    CANONICAL_ROUTES,
    SplitSummary,
    compute_split_summary,
)
from src.orchestrator import run_claim
from src.pipeline_stages import SYNTHETIC_EXPECTED_HIGH_RISK

DEFAULT_RESULTS_DIR = Path("results")


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[idx]


def _collect_local_bench(
    *,
    passes: int = 20,
    data_dir: Path = DATA_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> dict[str, Any]:
    """Run 1 discarded warm-up pass + N timed passes over the 4 synthetic claims."""
    claims_file = data_dir / "synthetic-dataset" / "claims.json"
    claim_ids = list(SYNTHETIC_EXPECTED_HIGH_RISK.keys())

    for cid in claim_ids:
        run_claim(claims_file, claim_id=cid, allowed_root=data_dir, clauses_path=clauses_path)

    total_durations: list[float] = []
    stage_durations: dict[str, list[float]] = {}
    for _ in range(passes):
        for cid in claim_ids:
            res = run_claim(
                claims_file,
                claim_id=cid,
                allowed_root=data_dir,
                clauses_path=clauses_path,
            )
            total_durations.append(sum(step.duration_ms for step in res.trace))
            for step in res.trace:
                stage_durations.setdefault(step.stage, []).append(step.duration_ms)

    return {
        "machine_dependent": True,
        "passes": passes,
        "total_samples": len(total_durations),
        "marginal_api_cost_eur": 0.0,
        "total_ms": {
            "mean": round(mean(total_durations), 4),
            "median": round(median(total_durations), 4),
            "p95": round(_p95(total_durations), 4),
        },
        "stages_ms": {
            stage: {
                "samples": len(vals),
                "mean": round(mean(vals), 4),
                "median": round(median(vals), 4),
                "p95": round(_p95(vals), 4),
            }
            for stage, vals in stage_durations.items()
        },
    }


def _assert_no_leaks(text: str, label: str) -> None:
    forbidden = {str(REPO_ROOT.resolve()), str(Path.home().resolve())}
    try:
        user = getpass.getuser()
        if user and len(user) >= 3:
            forbidden.add(user)
    except Exception:
        pass
    for token in forbidden:
        if token and token in text:
            raise RuntimeError(f"Refusing to write {label}: detected local path/username leak.")


def _render_confusion_table(matrix: dict[str, dict[str, int]]) -> list[str]:
    header = "| Expected \\\\ Predicted | " + " | ".join(f"`{r}`" for r in CANONICAL_ROUTES) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in CANONICAL_ROUTES) + " |"
    rows = [header, sep]
    for exp in CANONICAL_ROUTES:
        vals = " | ".join(str(matrix[exp][pred]) for pred in CANONICAL_ROUTES)
        rows.append(f"| **`{exp}`** | {vals} |")
    return rows


def _render_split_section(summary: SplitSummary, title: str) -> list[str]:
    lines: list[str] = [
        f"## {title}",
        "",
        f"> {summary.note}",
        "",
        f"- **Cases**: `{summary.total_cases}` total (`{summary.clear_cases}` clear, `{summary.borderline_cases}` borderline)",
        f"- **Decision accuracy (clear cases)**: {summary.clear_decision_accuracy.format_display()}",
        f"- **Routing accuracy (clear cases)**: {summary.clear_routing_accuracy.format_display()}",
        f"- **Human/manual review rate (clear cases)**: {summary.clear_human_review_rate.format_display()}",
        f"- **Decisions without valid citation**: {summary.traceability.decisions_without_valid_citation.format_display()} (must be 0)",
        f"- **Rejected arbiter drafts (citation gate)**: `{summary.traceability.rejected_decisions_count}`",
        f"- **Schema errors / regenerated outputs**: `{summary.traceability.schema_errors_count}` / `{summary.traceability.regenerated_outputs_count}` *(0 by design: deterministic pipeline has no regeneration step)*",
        "",
        "### Route Confusion Matrix (Clear Cases Only)",
        "",
    ]
    lines.extend(_render_confusion_table(summary.clear_route_confusion_matrix))
    lines.append("")

    # Fraud metrics
    cm = summary.fraud_clear_metrics.confusion_matrix
    lines.extend(
        [
            "### Fraud Classification (`fraud_review` Class — Clear Positives & Negatives Only)",
            "",
            f"- **Precision**: {summary.fraud_precision_ci.format_display()} (`TP={cm.tp}, FP={cm.fp}`)",
            f"- **Recall**: {summary.fraud_recall_ci.format_display()} (`TP={cm.tp}, FN={cm.fn}`)",
            f"- **F1**: `{summary.fraud_clear_metrics.f1:.4f}` | **2×2 Confusion**: `TP={cm.tp}, FP={cm.fp}, TN={cm.tn}, FN={cm.fn}`",
            f"- **Ambiguous fraud cases (excluded from clear P/R/F1)**: `{summary.fraud_ambiguous_count}`",
            "",
            "| Expected Fraud Class | Count | Min Score | Median | Mean | Max Score |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for cls_name in ("positive", "negative", "ambiguous"):
        st = summary.fraud_score_by_expected_class[cls_name]
        if st["count"]:
            lines.append(
                f"| `{cls_name}` | {st['count']} | {st['min']:.4f} | {st['median']:.4f} "
                f"| {st['mean']:.4f} | {st['max']:.4f} |"
            )
        else:
            lines.append(f"| `{cls_name}` | 0 | n/a | n/a | n/a | n/a |")
    lines.append("")

    if summary.fraud_false_positives or summary.fraud_false_negatives:
        lines.extend(
            [
                "#### Fraud False Positives & False Negatives",
                "",
                "| Case | Kind | Score | Signals | Rule | Pred Route | Rationale |",
                "| --- | --- | ---: | --- | --- | --- | --- |",
            ]
        )
        for ex in [*summary.fraud_false_positives, *summary.fraud_false_negatives]:
            sc = f"{ex.fraud_score:.4f}" if ex.fraud_score is not None else "n/a"
            sigs = ", ".join(ex.signals) if ex.signals else "none"
            lines.append(
                f"| `{ex.case_id}` | **{ex.kind}** | {sc} | `{sigs}` | `{ex.fired_rule}` "
                f"| `{ex.predicted_route}` | {ex.rationale} |"
            )
        lines.append("")
    else:
        lines.extend(["- **Fraud false positives / false negatives on clear cases**: `0` FP, `0` FN.", ""])

    # Borderline cases (separately)
    if summary.borderline_cases > 0:
        lines.extend(
            [
                "### Borderline Cases (Reported Separately — Excluded from Headline Accuracy)",
                "",
                f"- **Predicted route inside acceptable set**: {summary.borderline_route_acceptable.format_display()}",
                f"- **Predicted decision inside acceptable set**: {summary.borderline_decision_acceptable.format_display()}",
                "",
                "| Case | Family | Acceptable Routes | Predicted Route | In Set? | Rule | Score | Signals |",
                "| --- | --- | --- | --- | --- | --- | ---: | --- |",
            ]
        )
        for b in summary.borderline_outcomes:
            sc = f"{b.fraud_score:.4f}" if b.fraud_score is not None else "n/a"
            sigs = ", ".join(b.fraud_signals) if b.fraud_signals else "none"
            ok_str = "yes" if b.route_in_acceptable_set else "**NO**"
            lines.append(
                f"| `{b.case_id}` | `{b.family}` | `{', '.join(b.acceptable_routes)}` "
                f"| `{b.predicted_route}` | {ok_str} | `{b.fired_rule}` | {sc} | `{sigs}` |"
            )
        lines.append("")

    # Extraction exact match (when ground-truth fields exist)
    has_ext = any(r.overall.n > 0 for r in summary.extraction_by_specialist)
    if has_ext:
        lines.extend(
            [
                "### Extraction Exact Match (Against Generator Ground Truth)",
                "",
                "| Specialist | Field | Exact Match |",
                "| --- | --- | --- |",
            ]
        )
        for rep in summary.extraction_by_specialist:
            lines.append(
                f"| **`{rep.specialist}`** | **overall** | **{rep.overall.format_display()}** |"
            )
            for fname, metric in rep.fields.items():
                lines.append(f"| `{rep.specialist}` | `{fname}` | {metric.format_display()} |")
        lines.append("")

    # Traceability
    tr = summary.traceability
    lines.extend(
        [
            "### Traceability (Automatic Checks Derivable From Outputs)",
            "",
            f"- **Cited `evidence_id`s exist in `EvidenceStore`**: {tr.cited_evidence_exist.format_display()}",
            f"- **Cited `clause_id`s exist in contract**: {tr.cited_clauses_exist.format_display()}",
            f"- **Cited `clause_id`s were in retrieved set**: {tr.cited_clauses_retrieved.format_display()}",
            f"- **Non-accusatory explanations**: {tr.non_accusatory_explanations.format_display()}",
            f"- **Decisions without valid citation**: {tr.decisions_without_valid_citation.format_display()}",
            "",
        ]
    )

    # Robustness
    rob = summary.robustness
    lines.extend(
        [
            "### Robustness & Specialist Degradation Rate",
            "",
            f"- **Cases ending in a safe usable state (zero uncaught exceptions)**: {rob.safe_usable_state.format_display()} (`uncaught_exceptions={rob.uncaught_exceptions}`)",
            "",
            "| Specialist | Degraded / Failed Runs |",
            "| --- | --- |",
        ]
    )
    for spec_name, metric in rob.specialist_degradation_rates.items():
        lines.append(f"| `{spec_name}` | {metric.format_display()} |")
    lines.append("")

    # Per-stage error analysis
    lines.extend(
        [
            "### Per-Stage First-Divergence Error Analysis (Heuristic)",
            "",
            f"- **System errors**: `{summary.system_error_count}` | **Label-ambiguity mismatches**: `{summary.label_ambiguity_count}`",
            "",
            "| First Diverging Stage | Count |",
            "| --- | ---: |",
        ]
    )
    for stage in ALL_ERROR_STAGES:
        lines.append(f"| `{stage}` | {summary.stage_error_counts.get(stage, 0)} |")
    lines.append("")

    if summary.mismatches:
        lines.extend(
            [
                "#### Mismatch Details",
                "",
                "| Case | Family | Expected | Predicted | Rule | First Stage | Detail |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for m in summary.mismatches:
            lines.append(
                f"| `{m.case_id}` | `{m.family}` | `{m.expected_decision}/{m.expected_route}` "
                f"| `{m.predicted_decision}/{m.predicted_route}` | `{m.fired_rule}` "
                f"| `{m.first_diverging_stage}` | {m.detail} |"
            )
        lines.append("")

    # Rule & signal coverage
    cov = summary.rule_coverage
    lines.extend(
        [
            "### Rule & Signal Coverage",
            "",
            "| Category | Item | Hits |",
            "| --- | --- | ---: |",
        ]
    )
    for rule in ALL_ARBITER_RULES:
        lines.append(f"| Arbiter rule | `{rule}` | {cov.arbiter_rules[rule]} |")
    for sig in ALL_FRAUD_SIGNALS:
        lines.append(f"| Fraud signal | `{sig}` | {cov.fraud_signals[sig]} |")
    for x_code in ALL_CROSS_MODAL_RULES:
        lines.append(f"| Cross-modal rule | `{x_code}` | {cov.cross_modal_rules[x_code]} |")
    lines.append("")
    if cov.untested_arbiter_rules or cov.untested_fraud_signals or cov.untested_cross_modal_rules:
        lines.append(
            f"- **Untested items (0 hits)**: "
            f"arbiter={cov.untested_arbiter_rules or 'none'}, "
            f"fraud_signals={cov.untested_fraud_signals or 'none'}, "
            f"cross_modal={cov.untested_cross_modal_rules or 'none'}."
        )
        lines.append("")

    return lines


def render_evaluation_markdown(
    *,
    labels_sha256: str,
    labels_seed: int,
    corrections: list[dict[str, str]],
    summary_t: SplitSummary,
    summary_d: SplitSummary,
    summary_all: SplitSummary,
    bench_report: dict[str, Any],
    audit_summary: dict[str, int],
) -> str:
    """Render full `results/evaluation.md` report."""
    lines: list[str] = [
        "# VeriClaim Evaluation Report",
        "",
        "Protocol: [`docs/EVALUATION_PROTOCOL.md`](../docs/EVALUATION_PROTOCOL.md). "
        "All proportions show exact `k/n` denominators and Wilson 95% confidence intervals "
        "(with small sample sizes, intervals are intentionally wide).",
        "",
        "## Provenance & Integrity",
        "",
        f"- **Set T labels file**: `evaluation/test_labels.json` (seed `{labels_seed}`, SHA-256 `{labels_sha256[:16]}...`, every generated case SHA-256 verified before running)",
        f"- **Post-Commit-1 label corrections**: `{len(corrections)}`",
        f"- **Manual traceability audit kit**: `results/traceability_audit.md` (`{audit_summary['auto_pass_decisions']}/{audit_summary['sample_size']}` automatic checks passed; human support column left blank)",
        "- **Reproduce**:",
        "  ```bash",
        "  make test",
        "  make evaluate",
        "  make audit-kit",
        "  ```",
        "",
        "## Set T Case Counts by Family",
        "",
        "| Family | Cases |",
        "| --- | ---: |",
    ]
    for fam, count in summary_t.counts_by_family.items():
        lines.append(f"| `{fam}` | {count} |")
    lines.append(
        f"| **Total Set T** | **{summary_t.total_cases}** (`{summary_t.clear_cases}` clear, `{summary_t.borderline_cases}` borderline) |"
    )
    lines.append("")

    # Headline: Set T
    lines.extend(_render_split_section(summary_t, "Headline Results — Set T (Pre-Committed Test Set)"))
    # Supplement: Set D
    lines.extend(
        _render_split_section(
            summary_d,
            "Supplement — Set D (Development Cases, NOT Independent)",
        )
    )
    # Combined Supplement: D + T
    lines.extend(
        _render_split_section(
            summary_all,
            "Supplement — Combined D + T (Contains Development Cases, NOT Independent)",
        )
    )

    # Operational Latency & Cost (machine-dependent)
    lines.extend(
        [
            "## Operational Latency & Cost (Machine-Dependent)",
            "",
            "> **Machine-dependent numbers**: Local CPU execution time on this machine only "
            f"(1 discarded warm-up pass + `{bench_report['passes']}` passes × 4 synthetic claims = `{bench_report['total_samples']}` samples). "
            "Excluded from deterministic test comparisons.",
            "",
            f"- **Total latency per claim (ms)**: mean = `{bench_report['total_ms']['mean']:.3f} ms`, "
            f"median = `{bench_report['total_ms']['median']:.3f} ms`, "
            f"p95 = `{bench_report['total_ms']['p95']:.3f} ms`",
            "- **Marginal API cost per claim**: **0 EUR** (no LLM, vision model, or paid API is called).",
            "- **Unmeasured projection for future LLM / vision specialists**: Replacing the deterministic SVG reader or adding an LLM/vision specialist would introduce external network latency (typically hundreds of milliseconds to several seconds per claim), non-zero per-token/per-image API costs, rate limits, and stochastic failure modes requiring retries and human fallback. None of those are measured here.",
            "",
            "| Stage | Samples | Mean (ms) | Median (ms) | p95 (ms) |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for stage_name, stats in bench_report["stages_ms"].items():
        lines.append(
            f"| `{stage_name}` | {stats['samples']} | {stats['mean']:.3f} "
            f"| {stats['median']:.3f} | {stats['p95']:.3f} |"
        )
    lines.append("")

    # Limitations and unmeasured risks
    lines.extend(
        [
            "## Limitations & Unmeasured Risks",
            "",
            "1. **Small, self-authored evaluation sets**: Even with 68 Set T cases (53 clear, 15 borderline), sample sizes are small and Wilson 95% confidence intervals are wide. Because the same authors wrote both the deterministic rules and the Set T labels, Set T is only partly independent.",
            "2. **Expert-chosen fraud weights and visible development cases**: Fraud signal weights and thresholds (`0.20` watch, `0.50` review) are expert priors chosen while Set D (including `CLM-SYN-004`) was visible. `CLM-SYN-004` sits on a thin margin (`0.48` vs `0.50` review threshold).",
            "3. **No real fraud ground truth**: Fraud precision, recall, and F1 measure agreement with our synthetic contract-derived labels, not real-world insurer investigation outcomes.",
            "4. **Synthetic SVG images, not real photographs**: `image_agent` parses French text labels and red dashed SVG shapes only. Real photographs (e.g., VehiDE `.jpg`/`.png`) return `extraction_failed` and route safely to human review.",
            "5. **English and French keyword matcher limits**: Free-text zone extraction covers EN/FR keywords only and can misfire on non-zone directional phrases (e.g., `T-045`: \"Collision while turning left.\" triggers `X2_ZONE_MISMATCH` -> safe human review) or be overly lenient on overlapping phrases (e.g., \"Portiere avant gauche\").",
            "6. **Validator 0-byte attachment inconsistency**: An empty (0-byte) estimate file (`T-025`) is rejected as `invalid_input` at validation even when the form and image are valid, whereas a non-empty garbage estimate (`T-026`) reaches `human_review` via `C-03`. Both require manual handling, but the stage behavior is inconsistent.",
            "7. **Arbiter support-set export not exposed**: `src/arbiter/` does not export a machine-readable per-rule support map, so automatic traceability verifies existence, retrieval membership, blindness, and non-accusatory wording, while semantic support (\"does the text support the conclusion?\") requires the manual checklist in `results/traceability_audit.md`.",
            "8. **Zero-hit rules**: Any arbiter rule or signal with `0` hits in the coverage table above is unexercised by the evaluation set and therefore untested at scale (notably `R7`, the final fail-safe fallback, which is exercised in unit tests when estimate evidence is stripped from an otherwise consistent store).",
            "9. **No concurrency, load, or adversarial testing**: No multi-process load test, latency tail under contention, or adversarial red-teaming beyond the listed malformed/entity/traversal cases has been run.",
            "",
        ]
    )

    return "\n".join(lines)


def run_evaluation(
    *,
    labels_path: Path = DEFAULT_LABELS_JSON,
    results_dir: Path = DEFAULT_RESULTS_DIR,
    data_dir: Path = DATA_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
    bench_passes: int = 20,
    verify_hashes: bool = True,
) -> dict[str, Any]:
    """Execute full Set T + Set D evaluation, benchmark, and write reports."""
    labels_sha256 = sha256_file(labels_path)
    labels_doc = load_test_labels(labels_path)
    clauses = load_contract_clauses(clauses_path)

    records_t = run_set_t(
        labels_doc,
        clauses,
        data_dir=data_dir,
        clauses_path=clauses_path,
        verify_hashes=verify_hashes,
    )
    records_d = run_set_d(
        clauses,
        data_dir=data_dir,
        clauses_path=clauses_path,
    )
    records_all = [*records_t, *records_d]

    summary_t = compute_split_summary(
        records_t,
        split_name="Set T (Test)",
        is_headline=True,
        note=(
            "Pre-committed test cases (labels committed before harness execution; "
            "partly independent because authored by the same team)."
        ),
    )
    summary_d = compute_split_summary(
        records_d,
        split_name="Set D (Development)",
        is_headline=False,
        note="Development cases visible during rule/threshold design — sanity check only, NOT independent.",
    )
    summary_all = compute_split_summary(
        records_all,
        split_name="Combined D + T",
        is_headline=False,
        note="Combined development + test supplement — contains Set D, NOT independent.",
    )

    bench_report = _collect_local_bench(
        passes=bench_passes,
        data_dir=data_dir,
        clauses_path=clauses_path,
    )

    audit_md, audit_summary = render_traceability_audit_kit(
        records_t,
        clauses,
        seed=AUDIT_KIT_SEED,
    )

    eval_md = render_evaluation_markdown(
        labels_sha256=labels_sha256,
        labels_seed=labels_doc.seed,
        corrections=labels_doc.corrections,
        summary_t=summary_t,
        summary_d=summary_d,
        summary_all=summary_all,
        bench_report=bench_report,
        audit_summary=audit_summary,
    )

    payload: dict[str, Any] = {
        "labels_file": "evaluation/test_labels.json",
        "labels_sha256": labels_sha256,
        "seed": labels_doc.seed,
        "corrections": labels_doc.corrections,
        "headline_set_t": summary_t.model_dump(mode="json"),
        "supplement_set_d": summary_d.model_dump(mode="json"),
        "supplement_combined": summary_all.model_dump(mode="json"),
        "audit_kit_summary": audit_summary,
        "machine_dependent_bench": bench_report,
    }

    json_text = json.dumps(payload, indent=2) + "\n"
    _assert_no_leaks(json_text, "results/evaluation.json")
    _assert_no_leaks(eval_md, "results/evaluation.md")
    _assert_no_leaks(audit_md, "results/traceability_audit.md")

    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "evaluation.json").write_text(json_text, encoding="utf-8")
    (results_dir / "evaluation.md").write_text(eval_md, encoding="utf-8")
    (results_dir / "traceability_audit.md").write_text(audit_md, encoding="utf-8")

    # Verify labels file was never modified during evaluation
    after_sha256 = sha256_file(labels_path)
    if after_sha256 != labels_sha256:
        raise RuntimeError("evaluation/test_labels.json changed during evaluation!")

    return payload


def run_audit_kit_only(
    *,
    labels_path: Path = DEFAULT_LABELS_JSON,
    results_dir: Path = DEFAULT_RESULTS_DIR,
    data_dir: Path = DATA_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> dict[str, int]:
    """Run Set T and write `results/traceability_audit.md` only."""
    labels_doc = load_test_labels(labels_path)
    clauses = load_contract_clauses(clauses_path)
    records_t = run_set_t(
        labels_doc,
        clauses,
        data_dir=data_dir,
        clauses_path=clauses_path,
        verify_hashes=True,
    )
    audit_md, audit_summary = render_traceability_audit_kit(
        records_t,
        clauses,
        seed=AUDIT_KIT_SEED,
    )
    _assert_no_leaks(audit_md, "results/traceability_audit.md")
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "traceability_audit.md").write_text(audit_md, encoding="utf-8")
    return audit_summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.evaluation.runner",
        description="Run VeriClaim Set T + Set D evaluation harness or generate manual traceability audit kit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_eval = sub.add_parser("evaluate", help="Run full evaluation and write results/evaluation.{json,md}.")
    p_eval.add_argument("--bench-passes", type=int, default=20, help="Benchmark passes (default: 20).")

    sub.add_parser("audit-kit", help="Generate results/traceability_audit.md for manual human audit.")

    args = parser.parse_args(argv)

    if args.command == "evaluate":
        payload = run_evaluation(bench_passes=args.bench_passes)
        t = payload["headline_set_t"]
        d = payload["supplement_set_d"]
        print(
            f"Set T (HEADLINE): {t['total_cases']} cases "
            f"({t['clear_cases']} clear, {t['borderline_cases']} borderline)"
        )
        print(
            f"  Clear decision accuracy : {t['clear_decision_accuracy']['k']}/{t['clear_decision_accuracy']['n']} "
            f"({t['clear_decision_accuracy']['rate']*100:.1f}%, "
            f"95% CI [{t['clear_decision_accuracy']['ci_low']*100:.1f}%, {t['clear_decision_accuracy']['ci_high']*100:.1f}%])"
        )
        print(
            f"  Clear routing accuracy  : {t['clear_routing_accuracy']['k']}/{t['clear_routing_accuracy']['n']} "
            f"({t['clear_routing_accuracy']['rate']*100:.1f}%, "
            f"95% CI [{t['clear_routing_accuracy']['ci_low']*100:.1f}%, {t['clear_routing_accuracy']['ci_high']*100:.1f}%])"
        )
        print(
            f"  Borderline in acceptable: {t['borderline_route_acceptable']['k']}/{t['borderline_route_acceptable']['n']} routes, "
            f"{t['borderline_decision_acceptable']['k']}/{t['borderline_decision_acceptable']['n']} decisions"
        )
        print(
            f"  Fraud clear P / R / F1  : "
            f"{t['fraud_clear_metrics']['precision']:.3f} / "
            f"{t['fraud_clear_metrics']['recall']:.3f} / "
            f"{t['fraud_clear_metrics']['f1']:.3f}"
        )
        print(
            f"  System errors / ambig   : {t['system_error_count']} / {t['label_ambiguity_count']}"
        )
        print(
            f"Set D (supplement): {d['clear_decision_accuracy']['k']}/{d['clear_decision_accuracy']['n']} decision, "
            f"{d['clear_routing_accuracy']['k']}/{d['clear_routing_accuracy']['n']} routing"
        )
        print("Wrote results/evaluation.json, results/evaluation.md, results/traceability_audit.md")
        return 0

    if args.command == "audit-kit":
        summary = run_audit_kit_only()
        print(
            f"Wrote results/traceability_audit.md "
            f"({summary['sample_size']} decisions: {summary['clear_count']} clear + "
            f"{summary['borderline_count']} borderline; "
            f"{summary['auto_pass_decisions']}/{summary['sample_size']} auto checks passed)"
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
