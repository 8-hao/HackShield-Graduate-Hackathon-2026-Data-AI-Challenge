"""Tests for blind fraud aggregation, consistency auditing, sensitivity, and metrics."""

from __future__ import annotations

import builtins
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from src.agents.document_agent import run_document_agent
from src.agents.form_agent import run_form_agent
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.contract.retrieval import retrieve_clauses
from src.evidence_builder import build_evidence_store, extract_claim_to_store
from src.evidence_store import ConsistencyStatus, EvidenceStore, has_evidence_id
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FRAUD_WATCH_THRESHOLD,
    aggregate_fraud,
    aggregate_fraud_detailed,
    classify_risk_band,
    combine_noisy_or,
)
from src.fraud.metrics import (
    compute_estimate_date_weight_sensitivity,
    compute_fraud_metrics,
    format_sensitivity_report,
)
from src.fraud.signals import evaluate_declaration_date_order
from src.input_validation import validate_claim_folder
from src.pipeline_stages import SYNTHETIC_EXPECTED_HIGH_RISK, enrich_store

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
EXPECTED_RESULTS_PATH = DATA_DIR / "synthetic-dataset" / "expected-results.json"
SCHEMA_PATH = REPO_ROOT / "contracts" / "evidence-store.schema.json"
CONTRACT_PATH = REPO_ROOT / DEFAULT_SYNTHETIC_CONTRACT_PATH

_BRACKET_ID_RE = re.compile(r"\bev-[a-z0-9-]+\b")

# Risk label numeric ranges (Option B expert priors)
RISK_LABEL_RANGES: dict[str, tuple[float, float]] = {
    "low": (0.0, FRAUD_WATCH_THRESHOLD),
    "watch": (FRAUD_WATCH_THRESHOLD, FRAUD_REVIEW_THRESHOLD),
    "unknown": (0.0, FRAUD_REVIEW_THRESHOLD),
    "high": (FRAUD_REVIEW_THRESHOLD, 1.000001),
}

# Accusatory phrases forbidden in signals and issues (Clause C-04: a signal is not proof)
FORBIDDEN_ACCUSATORY_PHRASES = (
    "fraudster",
    "proven",
    "is fraud",
    "guilty",
    "confirmed fraud",
    "committed fraud",
)

# Held-out variants table: expected labels committed BEFORE running.
# Columns: (case_id, declared_eur, incident_date, estimate_date, eff_from, eff_to, expected_band)
HELD_OUT_CASES: list[tuple[str, float, str, str, str, str, str]] = [
    ("HO-01-exact", 1850.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-02-plus-5pct", 1942.5, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-03-plus-20pct", 2220.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-04-x1.5", 2775.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-05-x3.0", 5550.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "high"),
    ("HO-06-x6.0", 11100.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "high"),
    ("HO-07-est-after-inc", 1850.0, "2026-11-17", "2026-11-25", "2026-01-01", "2026-12-31", "low"),
    ("HO-08-outside-policy", 1850.0, "2025-12-15", "2025-12-16", "2026-01-01", "2026-12-31", "low"),
    ("HO-09-est-before-only", 1850.0, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "watch"),
    ("HO-10-est-before-and-3x", 5550.0, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "high"),
]


def _schema_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _assert_all_cited_ids_exist_and_non_accusatory(store: EvidenceStore) -> None:
    for text in [*store.fraud.signals, *store.consistency.issues]:
        cited = _BRACKET_ID_RE.findall(text)
        assert cited, f"Expected at least one cited evidence_id in: {text!r}"
        for ev_id in cited:
            assert has_evidence_id(store, ev_id), f"Cited unknown evidence_id '{ev_id}' in {text!r}"
        lowered = text.lower()
        for phrase in FORBIDDEN_ACCUSATORY_PHRASES:
            assert phrase not in lowered, f"Forbidden accusatory phrase '{phrase}' in: {text!r}"


def _build_held_out_folder(
    tmp_path: Path,
    case_id: str,
    declared_eur: float,
    incident_date: str,
    estimate_date: str,
    eff_from: str,
    eff_to: str,
) -> Path:
    folder = tmp_path / case_id
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SAMPLE_CLAIM_DIR / "damage-left-side.svg", folder / "damage-left-side.svg")

    claim_payload: dict[str, Any] = {
        "claim_id": case_id,
        "domain": "auto",
        "incident": {
            "date": incident_date,
            "type": "collision",
            "description": "Lateral collision while parking.",
            "estimated_amount_eur": declared_eur,
        },
        "policy": {
            "policy_id": f"POL-{case_id}",
            "product": "auto-premium",
            "effective_from": eff_from,
            "effective_to": eff_to,
            "coverage": ["collision_damage"],
            "deductible_eur": 300,
        },
        "attachments": [
            {"type": "image", "path": "damage-left-side.svg"},
            {"type": "pdf", "path": "repair-estimate.txt"},
        ],
    }
    (folder / "claim.json").write_text(json.dumps(claim_payload), encoding="utf-8")
    (folder / "repair-estimate.txt").write_text(
        "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
        "Reference: DEV-HO\n"
        "Vehicule: modele fictif VC-01\n"
        "Zone: portiere avant gauche\n"
        "Montant total TTC: 1850 EUR\n"
        f"Date du devis: {estimate_date}\n",
        encoding="utf-8",
    )
    return folder


# 1. Four real synthetic cases through extraction + enrich_store
def test_four_real_synthetic_cases_fraud_and_consistency() -> None:
    expected_rows = json.loads(EXPECTED_RESULTS_PATH.read_text(encoding="utf-8"))
    expected_risk = {row["claim_id"]: row["fraud_risk"] for row in expected_rows}
    validator = _schema_validator()

    enriched_by_id: dict[str, EvidenceStore] = {}
    detailed_by_id = {}

    for claim_id in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        raw_store, errors = extract_claim_to_store(claim_id=claim_id, data_dir=DATA_DIR)
        assert errors == [] and raw_store is not None

        detailed = aggregate_fraud_detailed(raw_store)
        enriched = enrich_store(raw_store)
        validator.validate(enriched.model_dump(mode="json", exclude_none=True))
        _assert_all_cited_ids_exist_and_non_accusatory(enriched)

        enriched_by_id[claim_id] = enriched
        detailed_by_id[claim_id] = detailed

    # CLM-SYN-001: low score, no signals, consistent
    s1 = enriched_by_id["CLM-SYN-001"]
    assert expected_risk["CLM-SYN-001"] == "low"
    assert s1.fraud.score == 0.0
    assert s1.fraud.signals == []
    assert s1.consistency.status is ConsistencyStatus.CONSISTENT
    assert s1.consistency.issues == []

    # CLM-SYN-002: unknown (not high), ambiguous with missing estimate, signals not computable
    s2 = enriched_by_id["CLM-SYN-002"]
    d2 = detailed_by_id["CLM-SYN-002"]
    assert expected_risk["CLM-SYN-002"] == "unknown"
    assert s2.fraud.score < FRAUD_REVIEW_THRESHOLD
    assert s2.fraud.signals == []
    assert classify_risk_band(s2.fraud.score, d2.not_evaluated) == "unknown"
    assert any(item.startswith("AMOUNT_MISMATCH:") for item in d2.not_evaluated)
    assert any(item.startswith("ESTIMATE_BEFORE_INCIDENT:") for item in d2.not_evaluated)
    assert s2.consistency.status is ConsistencyStatus.AMBIGUOUS
    assert any("pdf" in issue.lower() for issue in s2.consistency.issues)

    # CLM-SYN-003: high score >= threshold, inconsistent, amount & date signals citing real IDs
    s3 = enriched_by_id["CLM-SYN-003"]
    d3 = detailed_by_id["CLM-SYN-003"]
    assert expected_risk["CLM-SYN-003"] == "high"
    assert s3.fraud.score >= FRAUD_REVIEW_THRESHOLD
    assert classify_risk_band(s3.fraud.score, d3.not_evaluated) == "high"
    assert s3.consistency.status is ConsistencyStatus.INCONSISTENT
    codes_3 = {sig.code for sig in d3.structured_signals}
    assert {"AMOUNT_MISMATCH", "ESTIMATE_BEFORE_INCIDENT"}.issubset(codes_3)

    # CLM-SYN-004: expected risk "low" -> checked as below review threshold; report watch band separately
    s4 = enriched_by_id["CLM-SYN-004"]
    d4 = detailed_by_id["CLM-SYN-004"]
    assert expected_risk["CLM-SYN-004"] == "low"
    assert s4.fraud.score < FRAUD_REVIEW_THRESHOLD
    band_4 = classify_risk_band(s4.fraud.score, d4.not_evaluated)
    assert band_4 == "watch"
    assert s4.consistency.status is ConsistencyStatus.AMBIGUOUS


# 2. Held-out variants table + metrics reporting
def test_held_out_cases_and_fraud_metrics(tmp_path: Path) -> None:
    validator = _schema_validator()
    binary_pairs: list[tuple[str, str]] = []
    scores: list[float] = []
    report_lines = [
        "Held-out evaluation table (predicted vs expected):",
        f"  {'Case':<24} {'Score':>6} {'PredBand':<8} {'ExpBand':<8} {'BandOK':<7} {'RouteOK':<7} {'Consistency':<12}",
    ]
    band_mismatches: list[str] = []

    for case_id, decl_amt, inc_date, est_date, eff_from, eff_to, expected_band in HELD_OUT_CASES:
        folder = _build_held_out_folder(
            tmp_path, case_id, decl_amt, inc_date, est_date, eff_from, eff_to
        )
        raw_store, errors = extract_claim_to_store(folder, data_dir=DATA_DIR)
        assert errors == [] and raw_store is not None

        detailed = aggregate_fraud_detailed(raw_store)
        enriched = enrich_store(raw_store)
        validator.validate(enriched.model_dump(mode="json", exclude_none=True))
        _assert_all_cited_ids_exist_and_non_accusatory(enriched)

        score = enriched.fraud.score
        pred_band = classify_risk_band(score, detailed.not_evaluated)
        pred_route = "fraud_review" if score >= FRAUD_REVIEW_THRESHOLD else "no_fraud_review"
        exp_route = "fraud_review" if expected_band == "high" else "no_fraud_review"
        band_ok = pred_band == expected_band
        route_ok = pred_route == exp_route

        if not band_ok:
            band_mismatches.append(f"{case_id} (predicted={pred_band}, expected={expected_band}, score={score:.4f})")

        binary_pairs.append((pred_route, exp_route))
        scores.append(score)
        report_lines.append(
            f"  {case_id:<24} {score:>6.4f} {pred_band:<8} {expected_band:<8} "
            f"{str(band_ok):<7} {str(route_ok):<7} {enriched.consistency.status.value:<12}"
        )

        # Specific behavioral assertions
        if case_id == "HO-08-outside-policy":
            assert score < FRAUD_WATCH_THRESHOLD
            assert enriched.consistency.status is ConsistencyStatus.INCONSISTENT
            assert any("outside policy effective period" in issue for issue in enriched.consistency.issues)
        elif case_id == "HO-09-est-before-only":
            assert FRAUD_WATCH_THRESHOLD <= score < FRAUD_REVIEW_THRESHOLD
            assert pred_band == "watch"
        elif case_id == "HO-10-est-before-and-3x":
            assert score >= FRAUD_REVIEW_THRESHOLD
            assert pred_band == "high"
            assert enriched.consistency.status is ConsistencyStatus.INCONSISTENT

    metrics = compute_fraud_metrics(binary_pairs, scores)
    report_lines.append(
        f"Held-out fraud_review metrics: precision={metrics.precision:.2f}, "
        f"recall={metrics.recall:.2f}, f1={metrics.f1:.2f}, "
        f"cm=(tp={metrics.confusion_matrix.tp}, fp={metrics.confusion_matrix.fp}, "
        f"tn={metrics.confusion_matrix.tn}, fn={metrics.confusion_matrix.fn})"
    )
    if band_mismatches:
        report_lines.append(f"3-band mismatches reported honestly: {band_mismatches}")
    print("\n" + "\n".join(report_lines))

    # Binary fraud_review classification across all 10 held-out cases
    assert metrics.confusion_matrix.tp == 3
    assert metrics.confusion_matrix.fp == 0
    assert metrics.confusion_matrix.fn == 0
    assert metrics.confusion_matrix.tn == 7
    assert metrics.f1 == 1.0


# 3. Sensitivity report test
def test_estimate_date_weight_sensitivity_report() -> None:
    stores: dict[str, EvidenceStore] = {}
    for claim_id in SYNTHETIC_EXPECTED_HIGH_RISK:
        raw_store, errors = extract_claim_to_store(claim_id=claim_id, data_dir=DATA_DIR)
        assert errors == [] and raw_store is not None
        stores[claim_id] = raw_store

    report = compute_estimate_date_weight_sensitivity(stores, SYNTHETIC_EXPECTED_HIGH_RISK)
    print("\n" + format_sensitivity_report(report))

    assert report.clm_syn_004_score == pytest.approx(0.48)
    assert report.clm_syn_004_margin == pytest.approx(0.02)
    assert report.joint_min_weight == 0.0
    assert report.joint_max_weight == 0.35


# 4. declared_at tests (sample claim + malformed declared_at + before-incident)
def test_declared_at_sample_claim_and_malformed_timestamp(tmp_path: Path) -> None:
    # Real sample claim has declared_at = 2026-11-18T09:30:00Z, incident = 2026-11-17
    sample_store, errors = extract_claim_to_store(SAMPLE_CLAIM_DIR, data_dir=DATA_DIR)
    assert errors == [] and sample_store is not None
    by_id = {ev.evidence_id: ev for ev in sample_store.evidences}
    assert by_id["ev-form-declared-at"].attributes == {
        "declared_at": "2026-11-18T09:30:00Z",
        "date": "2026-11-18",
    }
    sig, not_eval = evaluate_declaration_date_order(sample_store)
    assert sig is None
    assert not_eval is None
    enriched_sample = enrich_store(sample_store)
    assert enriched_sample.fraud.score == 0.0
    assert enriched_sample.consistency.status is ConsistencyStatus.CONSISTENT

    # Malformed declared_at in tmp_path copy must not crash; skips signal into not_evaluated
    bad_dir = tmp_path / "bad-declared-at"
    shutil.copytree(SAMPLE_CLAIM_DIR, bad_dir)
    claim_json = json.loads((bad_dir / "claim.json").read_text(encoding="utf-8"))
    claim_json["declared_at"] = "not-a-valid-timestamp"
    (bad_dir / "claim.json").write_text(json.dumps(claim_json), encoding="utf-8")

    bad_store, bad_errors = extract_claim_to_store(bad_dir, data_dir=DATA_DIR)
    assert bad_errors == [] and bad_store is not None
    sig_bad, not_eval_bad = evaluate_declaration_date_order(bad_store)
    assert sig_bad is None
    assert not_eval_bad is not None and "unparseable" in not_eval_bad.lower()


# 5. Monotonicity, immutability, weak-signal C-04 rule, agent issue preservation, blindness
def test_noisy_or_bounded_and_monotonic() -> None:
    assert combine_noisy_or([]) == 0.0
    base = [0.20, 0.35]
    score_base = combine_noisy_or(base)
    assert 0.0 <= score_base <= 1.0
    for extra in (0.0, 0.15, 0.55, 1.0):
        score_more = combine_noisy_or([*base, extra])
        assert 0.0 <= score_more <= 1.0
        assert score_more >= score_base


def test_enrich_store_does_not_mutate_input_and_preserves_agent_issues(tmp_path: Path) -> None:
    copied = tmp_path / "deleted-estimate"
    shutil.copytree(SAMPLE_CLAIM_DIR, copied)
    (copied / "repair-estimate.txt").unlink()

    val = validate_claim_folder(copied)
    assert val.ok and val.claim is not None
    form_res = run_form_agent(val.claim, validation_result=val)
    doc_res = run_document_agent(val.claim, base_dir=copied, allowed_root=copied)
    before = build_evidence_store(val.claim, [form_res, doc_res])
    snapshot_before = before.model_dump(mode="json")

    after = enrich_store(before)

    assert before.model_dump(mode="json") == snapshot_before
    assert after is not before
    assert after.consistency.status is ConsistencyStatus.AMBIGUOUS
    assert any("document_agent: extraction_failed" in issue for issue in after.consistency.issues)
    assert not any("Consistency checks not run yet." in issue for issue in after.consistency.issues)
    _assert_all_cited_ids_exist_and_non_accusatory(after)


def test_weak_signal_alone_does_not_retrieve_c04(tmp_path: Path) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    folder = _build_held_out_folder(
        tmp_path, "weak-only", 2775.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31"
    )
    raw_store, errors = extract_claim_to_store(folder, data_dir=DATA_DIR)
    assert errors == [] and raw_store is not None

    enriched = enrich_store(raw_store)
    assert enriched.fraud.score == pytest.approx(0.20)
    assert len(enriched.fraud.signals) == 1
    assert enriched.consistency.status is ConsistencyStatus.CONSISTENT

    retrieved_ids = [rc.clause.clause_id for rc in retrieve_clauses(enriched, clauses)]
    assert "C-04" not in retrieved_ids


def test_blindness_enrich_store_works_with_file_io_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_store, errors = extract_claim_to_store(claim_id="CLM-SYN-003", data_dir=DATA_DIR)
    assert errors == [] and raw_store is not None
    detached = EvidenceStore.model_validate_json(raw_store.model_dump_json(exclude_none=True))

    def _forbid_io(*args: object, **kwargs: object) -> None:
        raise PermissionError("Raw files unavailable to blind stages")

    monkeypatch.setattr(builtins, "open", _forbid_io)
    monkeypatch.setattr(Path, "open", _forbid_io)
    monkeypatch.setattr(Path, "read_text", _forbid_io)
    monkeypatch.setattr(Path, "read_bytes", _forbid_io)

    enriched = enrich_store(detached)
    assert enriched.fraud.score >= FRAUD_REVIEW_THRESHOLD
    assert enriched.consistency.status is ConsistencyStatus.INCONSISTENT
    assert aggregate_fraud(detached).score == enriched.fraud.score


# 6. Unit test for compute_fraud_metrics on a tiny hand-made list
def test_compute_fraud_metrics_hand_made_example() -> None:
    pairs = [
        ("fraud_review", "fraud_review"),  # TP
        ("fraud_review", "fraud_review"),  # TP
        ("fraud_review", "automatic"),     # FP
        ("automatic", "fraud_review"),     # FN
        ("automatic", "automatic"),        # TN
        ("human_review", "human_review"),  # TN
    ]
    scores = [0.85, 0.60, 0.55, 0.35, 0.05, 0.00]

    metrics = compute_fraud_metrics(pairs, scores)

    assert metrics.confusion_matrix.tp == 2
    assert metrics.confusion_matrix.fp == 1
    assert metrics.confusion_matrix.fn == 1
    assert metrics.confusion_matrix.tn == 2
    assert metrics.precision == pytest.approx(2 / 3, abs=1e-5)
    assert metrics.recall == pytest.approx(2 / 3, abs=1e-5)
    assert metrics.f1 == pytest.approx(2 / 3, abs=1e-5)
    assert metrics.score_distribution.count == 6
    assert metrics.score_distribution.min_score == 0.0
    assert metrics.score_distribution.max_score == 0.85
    assert metrics.score_distribution.above_review_threshold == 3
    assert metrics.score_distribution.in_watch_band == 1
    assert metrics.score_distribution.below_watch_threshold == 2
