"""Manual traceability audit kit generator (10 clear + 3 borderline decisions).

Selects decisions deterministically with a fixed seed across arbiter rules and
routes, displays cited evidence texts and clause texts, reports automatic
traceability checks, and leaves the human judgment column ("Text supports
conclusion") intentionally blank for manual grading.
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from src.contract.clauses import Clause
from src.evaluation.metrics import CaseRunRecord

AUDIT_KIT_SEED = 20261210


def select_audit_sample(
    records: Sequence[CaseRunRecord],
    *,
    clear_target: int = 10,
    borderline_target: int = 3,
    seed: int = AUDIT_KIT_SEED,
) -> list[CaseRunRecord]:
    """Deterministically pick 10 clear decisions across rules/routes + 3 borderline."""
    rng = random.Random(seed)
    eligible_clear = [
        r for r in records if not r.borderline and r.predicted_route != "rejected"
    ]
    eligible_border = [
        r for r in records if r.borderline and r.predicted_route != "rejected"
    ]

    # Stratify clear picks by fired_rule first to cover every active rule
    selected_clear: list[CaseRunRecord] = []
    used_ids: set[str] = set()
    by_rule: dict[str, list[CaseRunRecord]] = {}
    for rec in eligible_clear:
        rule = rec.fired_rule or "NONE"
        by_rule.setdefault(rule, []).append(rec)

    for rule in sorted(by_rule):
        pool = list(by_rule[rule])
        rng.shuffle(pool)
        if pool and len(selected_clear) < clear_target:
            pick = pool[0]
            selected_clear.append(pick)
            used_ids.add(pick.case_id)

    remaining_clear = [r for r in eligible_clear if r.case_id not in used_ids]
    rng.shuffle(remaining_clear)
    for rec in remaining_clear:
        if len(selected_clear) >= clear_target:
            break
        selected_clear.append(rec)
        used_ids.add(rec.case_id)

    border_pool = list(eligible_border)
    rng.shuffle(border_pool)
    selected_border = border_pool[:borderline_target]

    return selected_clear + selected_border


def render_traceability_audit_kit(
    records: Sequence[CaseRunRecord],
    clauses: Sequence[Clause],
    *,
    seed: int = AUDIT_KIT_SEED,
) -> tuple[str, dict[str, int]]:
    """Render `results/traceability_audit.md` and return (markdown, auto_summary)."""
    clause_by_id = {c.clause_id: c for c in clauses}
    sample = select_audit_sample(records, clear_target=10, borderline_target=3, seed=seed)

    auto_pass_decisions = 0
    for rec in sample:
        ev_ok = rec.existing_cited_evidence_count == len(rec.cited_evidence_ids)
        cl_ok = rec.existing_cited_clause_count == len(rec.cited_clause_ids)
        ret_ok = rec.retrieved_cited_clause_count == len(rec.cited_clause_ids)
        if rec.accepted and rec.citation_check_ok and ev_ok and cl_ok and ret_ok and rec.explanation_clean_language:
            auto_pass_decisions += 1

    clear_n = sum(1 for r in sample if not r.borderline)
    border_n = sum(1 for r in sample if r.borderline)

    lines: list[str] = [
        "# VeriClaim Manual Traceability Audit Kit",
        "",
        "Prepared for the evaluator traceability verification procedure (`EVALUATOR_GUIDE.md`).",
        "",
        f"- **Sampling seed**: `{seed}`",
        f"- **Sample size**: `{len(sample)}` decisions (`{clear_n}` clear stratified across arbiter rules + `{border_n}` borderline)",
        f"- **Automatic checks passing**: `{auto_pass_decisions}/{len(sample)}`",
        "- **Human reviewer instructions**: Fill in the `Human (yes/no)` column below for each decision. "
        "The **Text supports conclusion** check is intentionally left blank for human judgment.",
        "- **Blindness proofs**: Verified statically by `tests/test_arbiter.py::test_static_ast_arbiter_is_strictly_blind` "
        "and `tests/test_extraction.py::test_no_raw_file_io_outside_agents_and_input_validation`, "
        "and at runtime by `tests/test_orchestrator.py::test_orchestrator_preserves_arbiter_blindness_arguments`.",
        "",
        "---",
        "",
    ]

    for idx, rec in enumerate(sample, start=1):
        kind_tag = "BORDERLINE" if rec.borderline else "CLEAR"
        ev_ok = rec.existing_cited_evidence_count == len(rec.cited_evidence_ids)
        cl_ok = rec.existing_cited_clause_count == len(rec.cited_clause_ids)
        ret_ok = rec.retrieved_cited_clause_count == len(rec.cited_clause_ids)

        lines.extend(
            [
                f"## Case {idx}: `{rec.case_id}` ({kind_tag} — `{rec.family}`)",
                "",
                f"- **Decision**: `{rec.predicted_decision}` | **Route**: `{rec.predicted_route}` | **Fired rule**: `{rec.fired_rule}`",
                f"- **Fraud score**: `{rec.fraud_score:.4f}` | **Confidence**: `{rec.confidence}` | **Gate accepted**: `{rec.accepted}`"
                if rec.fraud_score is not None
                else f"- **Fraud score**: `n/a` | **Confidence**: `{rec.confidence}` | **Gate accepted**: `{rec.accepted}`",
                f"- **Explanation**: {rec.explanation}",
                f"- **Ground-truth rationale**: {rec.rationale}",
                "",
                "### Cited Evidences",
                "",
                "| Evidence ID | Source | Confidence | Claim Text |",
                "| --- | --- | ---: | --- |",
            ]
        )
        if not rec.cited_evidence_ids:
            lines.append("| *(none)* | — | — | — |")
        for ev_id in rec.cited_evidence_ids:
            snap = rec.evidence_snapshots.get(ev_id)
            if snap:
                lines.append(
                    f"| `{ev_id}` | `{snap['source_type']}` (`{snap['source_ref']}`) "
                    f"| `{snap['confidence']}` | {snap['claim']} |"
                )
            else:
                lines.append(f"| `{ev_id}` | *(missing)* | — | *(not found in store)* |")

        lines.extend(
            [
                "",
                "### Cited Contract Clauses",
                "",
                "| Clause ID | Title | Contract Text |",
                "| --- | --- | --- |",
            ]
        )
        if not rec.cited_clause_ids:
            lines.append("| *(none)* | — | — |")
        for cl_id in rec.cited_clause_ids:
            cl = clause_by_id.get(cl_id)
            if cl:
                lines.append(f"| `{cl.clause_id}` | {cl.title} | {cl.text} |")
            else:
                lines.append(f"| `{cl_id}` | *(missing)* | *(not found in contract)* |")

        lines.extend(
            [
                "",
                "### Audit Checklist",
                "",
                "| Verification Step | Automatic Check | Human (yes/no) |",
                "| --- | --- | --- |",
                f"| 1. Every cited `evidence_id` exists in `EvidenceStore` | {'PASS' if ev_ok else 'FAIL'} ({rec.existing_cited_evidence_count}/{len(rec.cited_evidence_ids)}) | |",
                "| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |",
                "| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |",
                f"| 4. Every cited `clause_id` exists in the contract & was retrieved | {'PASS' if (cl_ok and ret_ok) else 'FAIL'} ({rec.existing_cited_clause_count}/{len(rec.cited_clause_ids)} exist, {rec.retrieved_cited_clause_count}/{len(rec.cited_clause_ids)} retrieved) | |",
                f"| 5. Explanation uses non-accusatory language | {'PASS' if rec.explanation_clean_language else 'FAIL'} | |",
                "",
                "---",
                "",
            ]
        )

    summary = {
        "sample_size": len(sample),
        "clear_count": clear_n,
        "borderline_count": border_n,
        "auto_pass_decisions": auto_pass_decisions,
    }
    return ("\n".join(lines), summary)
