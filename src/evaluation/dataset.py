"""Set T (pre-committed test) and Set D (development supplement) case execution.

Delegates all static label/template loading to `evaluation.io` and
`evaluation.generator` (outside `src/`), and calls `run_claim` directly without
touching raw claim files inside `src/evaluation/`.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from evaluation.generator import DATA_DIR, SAMPLE_CLAIM_DIR, materialize_case
from evaluation.io import EvalLabelsDocument
from src.citations import classify_citation
from src.consistency.auditor import CROSS_MODAL_ISSUE_PREFIXES
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, Clause
from src.contract.retrieval import retrieve_clauses
from src.evaluation.metrics import CaseRunRecord, explanation_is_non_accusatory
from src.evidence_store import Evidence, EvidenceStore, has_evidence_id
from src.orchestrator import PipelineResult, PipelineStatus, run_claim
from src.run_cli import DEGRADED_EXPECTED, run_degraded_scenarios

_SIGNAL_CODE_RE = re.compile(r"^([A-Z][A-Z0-9_]*):")
_IMG_ZONE_RE = re.compile(r"^ev-img-(\d+)-zone$")
_IMG_STATE_RE = re.compile(r"^ev-img-(\d+)-damage-state$")


def _extract_observed_fields(store: EvidenceStore | None) -> dict[str, Any]:
    if store is None:
        return {}
    by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in store.evidences}
    out: dict[str, Any] = {}

    decl_ev = by_id.get("ev-form-declared-amount")
    if decl_ev and decl_ev.attributes and isinstance(decl_ev.attributes.get("amount"), (int, float)):
        out["declared_amount_eur"] = float(decl_ev.attributes["amount"])

    inc_date_ev = by_id.get("ev-form-incident-date")
    if inc_date_ev and inc_date_ev.attributes and isinstance(inc_date_ev.attributes.get("date"), str):
        out["incident_date"] = inc_date_ev.attributes["date"]

    inc_type_ev = by_id.get("ev-form-incident-type")
    if inc_type_ev and inc_type_ev.attributes and isinstance(inc_type_ev.attributes.get("incident_type"), str):
        out["incident_type"] = inc_type_ev.attributes["incident_type"]

    est_amt_ev = by_id.get("ev-pdf-estimate-amount")
    if est_amt_ev and est_amt_ev.attributes and isinstance(est_amt_ev.attributes.get("amount"), (int, float)):
        out["estimate_amount_eur"] = float(est_amt_ev.attributes["amount"])

    est_date_ev = by_id.get("ev-pdf-estimate-date")
    if est_date_ev and est_date_ev.attributes and isinstance(est_date_ev.attributes.get("date"), str):
        out["estimate_date"] = est_date_ev.attributes["date"]

    zones_indexed: list[tuple[int, str]] = []
    states_indexed: list[tuple[int, str]] = []
    for ev_id, ev in by_id.items():
        mz = _IMG_ZONE_RE.match(ev_id)
        if mz and ev.attributes and isinstance(ev.attributes.get("canonical_zone"), str):
            zones_indexed.append((int(mz.group(1)), ev.attributes["canonical_zone"]))
        ms = _IMG_STATE_RE.match(ev_id)
        if ms and ev.attributes and isinstance(ev.attributes.get("damage_state"), str):
            states_indexed.append((int(ms.group(1)), ev.attributes["damage_state"]))

    if zones_indexed:
        out["image_zones"] = [z for _, z in sorted(zones_indexed)]
    if states_indexed:
        out["image_damage_states"] = [s for _, s in sorted(states_indexed)]
    return out


def _result_to_record(
    *,
    case_id: str,
    split: str,
    family: str,
    borderline: bool,
    expected_decision: str | None,
    acceptable_decisions: list[str],
    expected_route: str | None,
    acceptable_routes: list[str],
    expected_fraud_class: str,
    rationale: str,
    expected_extracted: dict[str, Any],
    result: PipelineResult | None,
    uncaught_exception: str | None,
    clauses: Sequence[Clause],
) -> CaseRunRecord:
    clause_id_set = {c.clause_id for c in clauses}

    if result is None:
        return CaseRunRecord(
            case_id=case_id,
            split=split,  # type: ignore[arg-type]
            family=family,
            borderline=borderline,
            expected_decision=expected_decision,
            acceptable_decisions=acceptable_decisions,
            expected_route=expected_route,
            acceptable_routes=acceptable_routes,
            expected_fraud_class=expected_fraud_class,  # type: ignore[arg-type]
            rationale=rationale,
            expected_extracted=expected_extracted,
            uncaught_exception=uncaught_exception,
            pipeline_status="exception",
            requires_manual_handling=True,
            predicted_decision="exception",
            predicted_route="rejected",
            accepted=False,
            citation_check_ok=False,
        )

    store = result.evidence_store
    dec = result.decision

    if result.status in {PipelineStatus.REJECTED, PipelineStatus.FAILED_SAFE} or dec is None:
        pred_dec = "rejected" if result.status is PipelineStatus.REJECTED else "failed_safe"
        pred_route = "rejected"
        citations: list[str] = []
        confidence = None
        explanation = "; ".join(result.messages)
    else:
        pred_dec = dec.decision.value
        pred_route = dec.route.value
        citations = list(dec.citations)
        confidence = dec.confidence
        explanation = dec.explanation

    retrieved_ids: list[str] = []
    if store is not None:
        retrieved_ids = [item.clause.clause_id for item in retrieve_clauses(store, clauses)]

    cited_ev_ids: list[str] = []
    cited_cl_ids: list[str] = []
    for cid in citations:
        ns = classify_citation(cid)
        if ns == "evidence":
            cited_ev_ids.append(cid)
        elif ns == "clause":
            cited_cl_ids.append(cid)

    existing_ev = sum(
        1 for ev_id in cited_ev_ids if store is not None and has_evidence_id(store, ev_id)
    )
    existing_cl = sum(1 for cl_id in cited_cl_ids if cl_id in clause_id_set)
    retrieved_cl = sum(1 for cl_id in cited_cl_ids if cl_id in set(retrieved_ids))

    fraud_signal_codes: list[str] = []
    fraud_signals_text: list[str] = []
    fraud_score: float | None = None
    consistency_status: str | None = None
    consistency_issues: list[str] = []
    cross_modal_codes: list[str] = []
    ev_snapshots: dict[str, dict[str, Any]] = {}

    if store is not None:
        fraud_score = store.fraud.score
        fraud_signals_text = list(store.fraud.signals)
        for sig_text in store.fraud.signals:
            m = _SIGNAL_CODE_RE.match(sig_text)
            if m:
                fraud_signal_codes.append(m.group(1))
        consistency_status = store.consistency.status.value
        consistency_issues = list(store.consistency.issues)
        for issue in consistency_issues:
            if issue.startswith(CROSS_MODAL_ISSUE_PREFIXES):
                cross_modal_codes.append(issue.split(":", 1)[0])
        cited_set = set(cited_ev_ids)
        for ev in store.evidences:
            if ev.evidence_id in cited_set:
                ev_snapshots[ev.evidence_id] = {
                    "source_type": ev.source_type.value,
                    "source_ref": ev.source_ref,
                    "claim": ev.claim,
                    "confidence": ev.confidence,
                    "attributes": ev.attributes or {},
                }

    spec_statuses: dict[str, str] = {}
    for step in result.trace:
        if step.stage.startswith("specialist:"):
            spec_statuses[step.stage] = step.status.value

    return CaseRunRecord(
        case_id=case_id,
        split=split,  # type: ignore[arg-type]
        family=family,
        borderline=borderline,
        expected_decision=expected_decision,
        acceptable_decisions=acceptable_decisions,
        expected_route=expected_route,
        acceptable_routes=acceptable_routes,
        expected_fraud_class=expected_fraud_class,  # type: ignore[arg-type]
        rationale=rationale,
        expected_extracted=expected_extracted,
        uncaught_exception=None,
        pipeline_status=result.status.value,
        requires_manual_handling=result.requires_manual_handling,
        predicted_decision=pred_dec,
        predicted_route=pred_route,
        fired_rule=result.fired_rule,
        accepted=result.accepted,
        citation_check_ok=bool(result.citation_check and result.citation_check.ok),
        rejected_decision_present=result.rejected_decision is not None,
        error_state=result.error_state.value if result.error_state else None,
        fraud_score=fraud_score,
        fraud_signal_codes=fraud_signal_codes,
        fraud_signals_text=fraud_signals_text,
        consistency_status=consistency_status,
        consistency_issues=consistency_issues,
        cross_modal_codes=cross_modal_codes,
        retrieved_clause_ids=retrieved_ids,
        citations=citations,
        cited_evidence_ids=cited_ev_ids,
        cited_clause_ids=cited_cl_ids,
        existing_cited_evidence_count=existing_ev,
        existing_cited_clause_count=existing_cl,
        retrieved_cited_clause_count=retrieved_cl,
        confidence=confidence,
        explanation=explanation,
        explanation_clean_language=explanation_is_non_accusatory(explanation),
        actual_extracted=_extract_observed_fields(store),
        specialist_statuses=spec_statuses,
        evidence_snapshots=ev_snapshots,
    )


def run_set_t(
    labels_doc: EvalLabelsDocument,
    clauses: Sequence[Clause],
    *,
    data_dir: Path = DATA_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
    verify_hashes: bool = True,
) -> list[CaseRunRecord]:
    """Materialize every Set T case, verify its pre-committed SHA-256, and run `run_claim`.

    Fails loudly with `ValueError` if any generated case hash differs from the
    hash recorded in Commit 1's `evaluation/test_labels.json`.
    """
    records: list[CaseRunRecord] = []
    with tempfile.TemporaryDirectory(prefix="vericlaim-eval-set-t-") as tmp_str:
        tmp_root = Path(tmp_str)
        for case in labels_doc.cases:
            mat = materialize_case(
                case.case_id,
                case.recipe,
                tmp_root,
                data_dir=data_dir,
            )
            if verify_hashes and mat.case_sha256 != case.case_sha256:
                raise ValueError(
                    f"Integrity check failed for {case.case_id}: "
                    f"generated SHA-256 {mat.case_sha256} != committed {case.case_sha256}. "
                    "Generator or data/ changed after Commit 1."
                )

            result: PipelineResult | None = None
            exc_text: str | None = None
            try:
                result = run_claim(
                    mat.source_path,
                    claim_id=mat.claim_id,
                    allowed_root=mat.allowed_root,
                    clauses_path=clauses_path,
                )
            except Exception as exc:  # pragma: no cover - safety net for robustness metric
                exc_text = f"{type(exc).__name__}: {exc}"

            records.append(
                _result_to_record(
                    case_id=case.case_id,
                    split="T",
                    family=case.family,
                    borderline=case.borderline,
                    expected_decision=case.expected_decision,
                    acceptable_decisions=case.acceptable_decisions,
                    expected_route=case.expected_route,
                    acceptable_routes=case.acceptable_routes,
                    expected_fraud_class=case.expected_fraud_class,
                    rationale=case.rationale,
                    expected_extracted=case.expected_extracted.model_dump(mode="json"),
                    result=result,
                    uncaught_exception=exc_text,
                    clauses=clauses,
                )
            )
    return records


def run_set_d(
    clauses: Sequence[Clause],
    *,
    data_dir: Path = DATA_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> list[CaseRunRecord]:
    """Run Set D (41 development cases — supplement only, NOT independent).

    Covers: 5 real base claims, 10 fraud/arbiter held-out variants, 13 degraded
    scenarios, and 13 cross-modal perturbations.
    """
    records: list[CaseRunRecord] = []
    syn_claims_path = data_dir / "synthetic-dataset" / "claims.json"

    # 1. Five real base claims (CLM-DEMO-001 + CLM-SYN-001..004)
    base_specs = [
        ("D-BASE-000", SAMPLE_CLAIM_DIR, None, SAMPLE_CLAIM_DIR, "undetermined", "human_review", "negative",
         "Sample claim lacks policy effective dates so Clause C-01 period cannot be verified."),
        ("D-BASE-001", syn_claims_path, "CLM-SYN-001", data_dir, "covered", "automatic", "negative",
         "Synthetic CLM-SYN-001 clean covered collision."),
        ("D-BASE-002", syn_claims_path, "CLM-SYN-002", data_dir, "undetermined", "human_review", "negative",
         "Synthetic CLM-SYN-002 missing repair estimate and intact bumper image."),
        ("D-BASE-003", syn_claims_path, "CLM-SYN-003", data_dir, "undetermined", "fraud_review", "positive",
         "Synthetic CLM-SYN-003 major amount inflation and predated estimate."),
        ("D-BASE-004", syn_claims_path, "CLM-SYN-004", data_dir, "not_covered", "automatic", "negative",
         "Synthetic CLM-SYN-004 mechanical failure excluded under Clause C-02."),
    ]
    for cid, src_p, clm_id, root_p, exp_d, exp_r, fcls, why in base_specs:
        res = run_claim(src_p, claim_id=clm_id, allowed_root=root_p, clauses_path=clauses_path)
        records.append(
            _result_to_record(
                case_id=cid, split="D", family="dev_base_claims", borderline=False,
                expected_decision=exp_d, acceptable_decisions=[exp_d],
                expected_route=exp_r, acceptable_routes=[exp_r],
                expected_fraud_class=fcls, rationale=why, expected_extracted={},
                result=res, uncaught_exception=None, clauses=clauses,
            )
        )

    # 2. Ten fraud/arbiter development variants (from tests/test_arbiter.py)
    dev_ho_rows = [
        ("D-HO-01-exact", 1850, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "covered", "automatic", "negative"),
        ("D-HO-02-plus-5pct", 1942, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "covered", "automatic", "negative"),
        ("D-HO-03-plus-20pct", 2220, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "covered", "automatic", "negative"),
        ("D-HO-04-x1.5", 2775, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "human_review", "negative"),
        ("D-HO-05-x3", 5550, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "fraud_review", "positive"),
        ("D-HO-06-x6", 11100, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "fraud_review", "positive"),
        ("D-HO-07-est-after", 1850, "2026-11-17", "2026-11-25", "2026-01-01", "2026-12-31", "covered", "automatic", "negative"),
        ("D-HO-08-outside-pol", 1850, "2025-12-10", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "human_review", "negative"),
        ("D-HO-09-before-only", 1850, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "undetermined", "human_review", "negative"),
        ("D-HO-10-before-3x", 5550, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "undetermined", "fraud_review", "positive"),
    ]
    with tempfile.TemporaryDirectory(prefix="vericlaim-eval-set-d-") as tmp_str:
        tmp_root = Path(tmp_str)
        for cid, decl, inc_d, est_d, eff_f, eff_t, exp_d, exp_r, fcls in dev_ho_rows:
            recipe = {
                "declared_amount_eur": decl,
                "incident_date": inc_d,
                "policy_effective_from": eff_f,
                "policy_effective_to": eff_t,
                "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}],
                "estimate": {"kind": "render", "amount_eur": 1850.0, "date": est_d},
            }
            mat = materialize_case(cid, recipe, tmp_root, data_dir=data_dir)
            res = run_claim(
                mat.source_path, claim_id=mat.claim_id, allowed_root=mat.allowed_root, clauses_path=clauses_path
            )
            records.append(
                _result_to_record(
                    case_id=cid, split="D", family="dev_fraud_arbiter_variants", borderline=False,
                    expected_decision=exp_d, acceptable_decisions=[exp_d],
                    expected_route=exp_r, acceptable_routes=[exp_r],
                    expected_fraud_class=fcls,
                    rationale="Development fraud/arbiter sweep variant (not independent).",
                    expected_extracted={},
                    result=res, uncaught_exception=None, clauses=clauses,
                )
            )

        # 3. Thirteen cross-modal development perturbations (from tests/test_cross_modal.py)
        dev_xm_rows: list[tuple[str, dict[str, Any], str, str, str]] = [
            ("D-XM-01-front-vs-left", {"description": "Front impact while parking.", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "human_review", "negative"),
            ("D-XM-02-rear-en", {"description": "Rear impact", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "human_review", "negative"),
            ("D-XM-03-rear-fr", {"description": "Choc arriere", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "human_review", "negative"),
            ("D-XM-04-lateral", {"description": "Lateral impact", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "covered", "automatic", "negative"),
            ("D-XM-05-lateral-droite", {"description": "Choc lateral droite", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "human_review", "negative"),
            ("D-XM-06-no-zone", {"description": "Major damage reported after an overnight incident.", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "covered", "automatic", "negative"),
            ("D-XM-07-intact-coll", {"description": "Lateral impact while parking.", "images": [{"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "human_review", "negative"),
            ("D-XM-08-two-imgs", {"description": "Lateral impact while parking.", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}, {"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "covered", "automatic", "negative"),
            ("D-XM-09-multi-zone", {"description": "Front and left side impact while parking.", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "covered", "automatic", "negative"),
            ("D-XM-10-unknown-svg", {"description": "Lateral impact while parking.", "images": [{"kind": "neutral_unknown_svg", "filename": "neutral.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "covered", "automatic", "negative"),
            ("D-XM-11-mech-intact", {"policy_id": "POL-SYN-AUTO-004", "incident_type": "mechanical_failure", "description": "Engine failure without a collision.", "images": [{"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "not_covered", "automatic", "negative"),
            ("D-XM-12-fraud-and-x2", {"declared_amount_eur": 9800, "incident_date": "2026-11-25", "description": "Front bumper impact.", "images": [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "fraud_review", "positive"),
            ("D-XM-13-turning-left", {"description": "Collision while turning left.", "images": [{"kind": "damaged_front_svg", "filename": "damaged-front.svg"}], "estimate": {"kind": "render", "amount_eur": 1850.0, "date": "2026-11-18"}}, "undetermined", "human_review", "negative"),
        ]
        for cid, recipe, exp_d, exp_r, fcls in dev_xm_rows:
            mat = materialize_case(cid, recipe, tmp_root, data_dir=data_dir)
            res = run_claim(
                mat.source_path, claim_id=mat.claim_id, allowed_root=mat.allowed_root, clauses_path=clauses_path
            )
            records.append(
                _result_to_record(
                    case_id=cid, split="D", family="dev_cross_modal_perturbations", borderline=False,
                    expected_decision=exp_d, acceptable_decisions=[exp_d],
                    expected_route=exp_r, acceptable_routes=[exp_r],
                    expected_fraud_class=fcls,
                    rationale="Development cross-modal perturbation (not independent).",
                    expected_extracted={},
                    result=res, uncaught_exception=None, clauses=clauses,
                )
            )

    # 4. Thirteen degraded scenarios (reusing src.run_cli.run_degraded_scenarios)
    degraded_entries = run_degraded_scenarios(data_dir=data_dir, clauses_path=clauses_path)
    for entry in degraded_entries:
        name = str(entry["scenario"])
        res = entry["result"]
        exp_status = str(entry["expected_status"])
        exp_route = str(entry["expected_route"]) if entry["expected_route"] else "rejected"
        if exp_status == "decided":
            exp_dec = "covered"
        elif exp_status in {"human_review", "fraud_review"}:
            exp_dec = "undetermined"
        elif exp_status == "failed_safe":
            exp_dec = "failed_safe"
        else:
            exp_dec = "rejected"
        fcls = "positive" if exp_route == "fraud_review" else "negative"
        records.append(
            _result_to_record(
                case_id=f"D-DEG-{name}",
                split="D",
                family="dev_degraded_scenarios",
                borderline=False,
                expected_decision=exp_dec,
                acceptable_decisions=[exp_dec],
                expected_route=exp_route,
                acceptable_routes=[exp_route],
                expected_fraud_class=fcls,
                rationale=str(entry["note"]),
                expected_extracted={},
                result=res,
                uncaught_exception=None,
                clauses=clauses,
            )
        )

    return records
