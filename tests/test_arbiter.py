"""Tests for the blind arbiter, citation gate, routing rules, metrics, and blindness proofs."""

from __future__ import annotations

import ast
import builtins
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from src.arbiter import gate as gate_module
from src.arbiter.arbiter import ArbiterDraft, arbitrate
from src.arbiter.gate import ArbiterOutcome, arbitrate_validated
from src.arbiter.metrics import compute_decision_metrics
from src.citations import (
    CitationCheckResult,
    Decision,
    DecisionOutcome,
    Route,
    validate_decision_citations,
)
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.contract.retrieval import retrieve_clauses
from src.errors import ErrorState
from src.evidence_builder import extract_claim_to_store
from src.evidence_store import EvidenceStore, has_evidence_id
from src.pipeline_stages import enrich_store

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
EXPECTED_RESULTS_PATH = DATA_DIR / "synthetic-dataset" / "expected-results.json"
CONTRACT_PATH = REPO_ROOT / DEFAULT_SYNTHETIC_CONTRACT_PATH

FORBIDDEN_ACCUSATORY_PHRASES = (
    "fraudster",
    "proven fraud",
    "is fraud",
    "guilty",
    "confirmed fraud",
    "committed fraud",
)

# Held-out variants with expected (decision, route) committed BEFORE running.
HELD_OUT_ARBITER_CASES: list[tuple[str, float, str, str, str, str, str, str]] = [
    ("HO-01-exact", 1850.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "covered", "automatic"),
    ("HO-02-plus-5pct", 1942.5, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "covered", "automatic"),
    ("HO-03-plus-20pct", 2220.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "covered", "automatic"),
    ("HO-04-x1.5", 2775.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "human_review"),
    ("HO-05-x3.0", 5550.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "fraud_review"),
    ("HO-06-x6.0", 11100.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "undetermined", "fraud_review"),
    ("HO-07-est-after-inc", 1850.0, "2026-11-17", "2026-11-25", "2026-01-01", "2026-12-31", "covered", "automatic"),
    ("HO-08-outside-policy", 1850.0, "2025-12-15", "2025-12-16", "2026-01-01", "2026-12-31", "undetermined", "human_review"),
    ("HO-09-est-before-only", 1850.0, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "undetermined", "human_review"),
    ("HO-10-est-before-and-3x", 5550.0, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "undetermined", "fraud_review"),
]


def _run_pipeline_on_folder(folder: Path) -> tuple[EvidenceStore, list[Any], ArbiterOutcome]:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, errors = extract_claim_to_store(folder, data_dir=DATA_DIR)
    assert errors == [] and raw_store is not None
    enriched = enrich_store(raw_store)
    retrieved = retrieve_clauses(enriched, clauses)
    outcome = arbitrate_validated(enriched, retrieved, clauses)
    return enriched, retrieved, outcome


def _run_pipeline_on_synthetic(claim_id: str) -> tuple[EvidenceStore, list[Any], ArbiterOutcome]:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, errors = extract_claim_to_store(claim_id=claim_id, data_dir=DATA_DIR)
    assert errors == [] and raw_store is not None
    enriched = enrich_store(raw_store)
    retrieved = retrieve_clauses(enriched, clauses)
    outcome = arbitrate_validated(enriched, retrieved, clauses)
    return enriched, retrieved, outcome


def _assert_clean_decision(outcome: ArbiterOutcome, store: EvidenceStore, clause_ids: set[str]) -> None:
    assert outcome.decision is not None
    dec = outcome.decision
    for cid in dec.citations:
        if cid.startswith("ev-"):
            assert has_evidence_id(store, cid), f"Unknown evidence cited: {cid}"
        else:
            assert cid in clause_ids, f"Unknown clause cited: {cid}"
    lowered = dec.explanation.lower()
    for phrase in FORBIDDEN_ACCUSATORY_PHRASES:
        assert phrase not in lowered, f"Accusatory phrase '{phrase}' in explanation: {dec.explanation}"


def _build_temp_claim_folder(
    tmp_path: Path,
    case_id: str,
    *,
    declared_eur: float = 1850.0,
    incident_date: str = "2026-11-17",
    incident_type: str = "collision",
    estimate_date: str = "2026-11-18",
    eff_from: str | None = "2026-01-01",
    eff_to: str | None = "2026-12-31",
    coverage: list[str] | None = None,
    include_image: bool = True,
) -> Path:
    folder = tmp_path / case_id
    folder.mkdir(parents=True, exist_ok=True)
    attachments: list[dict[str, str]] = []
    if include_image:
        shutil.copy2(SAMPLE_CLAIM_DIR / "damage-left-side.svg", folder / "damage-left-side.svg")
        attachments.append({"type": "image", "path": "damage-left-side.svg"})
    attachments.append({"type": "pdf", "path": "repair-estimate.txt"})

    policy: dict[str, Any] = {
        "policy_id": f"POL-{case_id}",
        "product": "auto-premium",
        "coverage": coverage if coverage is not None else ["collision_damage"],
        "deductible_eur": 300,
    }
    if eff_from is not None:
        policy["effective_from"] = eff_from
    if eff_to is not None:
        policy["effective_to"] = eff_to

    claim_payload: dict[str, Any] = {
        "claim_id": case_id,
        "domain": "auto",
        "incident": {
            "date": incident_date,
            "type": incident_type,
            "description": f"Synthetic test incident ({incident_type}).",
            "estimated_amount_eur": declared_eur,
        },
        "policy": policy,
        "attachments": attachments,
    }
    (folder / "claim.json").write_text(json.dumps(claim_payload), encoding="utf-8")
    (folder / "repair-estimate.txt").write_text(
        "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
        "Reference: DEV-TEST\n"
        "Vehicule: modele fictif VC-01\n"
        "Zone: portiere avant gauche\n"
        "Montant total TTC: 1850 EUR\n"
        f"Date du devis: {estimate_date}\n",
        encoding="utf-8",
    )
    return folder


# 1. Static AST blindness proof on src/arbiter/
def test_static_ast_arbiter_is_strictly_blind() -> None:
    arbiter_dir = REPO_ROOT / "src" / "arbiter"
    py_files = sorted(arbiter_dir.rglob("*.py"))
    assert py_files, "Expected modules under src/arbiter/"

    forbidden_modules = (
        "src.agents",
        "src.input_validation",
        "src.evidence_builder",
        "pathlib",
        "os",
        "io",
    )
    forbidden_calls = {"open", "read_text", "read_bytes"}

    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        rel = py_file.relative_to(REPO_ROOT)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for bad in forbidden_modules:
                        if alias.name == bad or alias.name.startswith(bad + "."):
                            violations.append(f"{rel}: imports forbidden module '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                for bad in forbidden_modules:
                    if mod == bad or mod.startswith(bad + "."):
                        violations.append(f"{rel}: imports from forbidden module '{mod}'")
                for alias in node.names:
                    if alias.name in {"Path", "open"}:
                        violations.append(f"{rel}: imports forbidden symbol '{alias.name}'")
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in forbidden_calls:
                    violations.append(f"{rel}: calls forbidden builtin '{node.func.id}'")
                elif isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_calls:
                    violations.append(f"{rel}: calls forbidden method '{node.func.attr}'")

    assert violations == [], f"AST blindness violations in src/arbiter/: {violations}"


# 2. Runtime blindness proof (JSON-deserialized store + disk I/O blocked)
def test_runtime_blindness_arbitrate_validated_with_disk_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, errors = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert errors == [] and raw_store is not None
    enriched = enrich_store(raw_store)
    retrieved = retrieve_clauses(enriched, clauses)

    detached = EvidenceStore.model_validate_json(enriched.model_dump_json(exclude_none=True))

    def _forbid_io(*args: object, **kwargs: object) -> None:
        raise PermissionError("Raw files are unavailable to the blind arbiter")

    monkeypatch.setattr(builtins, "open", _forbid_io)
    monkeypatch.setattr(Path, "open", _forbid_io)
    monkeypatch.setattr(Path, "read_text", _forbid_io)
    monkeypatch.setattr(Path, "read_bytes", _forbid_io)

    outcome = arbitrate_validated(detached, retrieved, clauses)
    assert outcome.accepted is True
    assert outcome.decision is not None
    assert outcome.decision.decision is DecisionOutcome.COVERED
    assert outcome.decision.route is Route.AUTOMATIC
    assert outcome.decision.eligible_amount_eur == 1550.0


# 3. Store with estimate evidence removed can NEVER produce "covered"
def test_removed_estimate_evidence_cannot_produce_covered() -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, _ = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert raw_store is not None
    enriched = enrich_store(raw_store)

    # Strip ev-pdf-estimate-amount while keeping consistency=consistent to test R5/R7 directly
    stripped_evidences = [
        ev for ev in enriched.evidences if ev.evidence_id != "ev-pdf-estimate-amount"
    ]
    stripped_store = enriched.model_copy(update={"evidences": stripped_evidences})
    retrieved = retrieve_clauses(stripped_store, clauses)

    outcome = arbitrate_validated(stripped_store, retrieved, clauses)
    assert outcome.accepted is True
    assert outcome.decision is not None
    assert outcome.decision.decision is DecisionOutcome.UNDETERMINED
    assert outcome.decision.route is Route.HUMAN_REVIEW
    assert outcome.fired_rule == "R7"
    assert "ev-pdf-estimate-amount" in outcome.decision.explanation
    assert "ev-form-attachments-declared" in outcome.decision.citations


# 4. The 4 real synthetic cases compared with expected-results.json
def test_four_real_synthetic_cases_match_expected_results() -> None:
    expected_rows = json.loads(EXPECTED_RESULTS_PATH.read_text(encoding="utf-8"))
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    clause_ids = {c.clause_id for c in clauses}

    evaluated: list[tuple[ArbiterOutcome, str, str]] = []

    for row in expected_rows:
        claim_id = row["claim_id"]
        store, _retrieved, outcome = _run_pipeline_on_synthetic(claim_id)
        _assert_clean_decision(outcome, store, clause_ids)

        assert outcome.accepted is True
        assert outcome.error_state is None
        assert outcome.decision is not None
        dec = outcome.decision

        assert dec.decision.value == row["coverage_decision"], f"{claim_id} decision mismatch"
        assert dec.route.value == row["route"], f"{claim_id} route mismatch"
        expected_human = row["route"] != "automatic"
        assert dec.needs_human_review is expected_human

        for req_clause in row["required_citations"]:
            assert req_clause in dec.citations, (
                f"{claim_id}: missing required clause {req_clause} in {dec.citations}"
            )

        if claim_id == "CLM-SYN-001":
            assert dec.eligible_amount_eur == 1550.0
            assert outcome.fired_rule == "R5"
        elif claim_id == "CLM-SYN-002":
            assert outcome.fired_rule == "R4"
        elif claim_id == "CLM-SYN-003":
            assert outcome.fired_rule == "R1"
        elif claim_id == "CLM-SYN-004":
            assert outcome.fired_rule == "R3"

        evaluated.append((outcome, row["coverage_decision"], row["route"]))

    metrics = compute_decision_metrics(evaluated)
    assert metrics.decision_accuracy == 1.0
    assert metrics.routing_accuracy == 1.0
    assert metrics.invalid_citation_rate == 0.0


# 5. Sample claim (missing effective dates -> R6 human_review) vs effective dates present (-> R5)
def test_sample_claim_missing_policy_period_routes_to_r6_and_with_dates_to_r5(
    tmp_path: Path,
) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    clause_ids = {c.clause_id for c in clauses}

    # Real sample claim CLM-DEMO-001 has no effective_from/effective_to -> R6 human_review
    demo_store, _, demo_outcome = _run_pipeline_on_folder(SAMPLE_CLAIM_DIR)
    _assert_clean_decision(demo_outcome, demo_store, clause_ids)
    assert demo_outcome.accepted is True
    assert demo_outcome.fired_rule == "R6"
    assert demo_outcome.decision is not None
    assert demo_outcome.decision.decision is DecisionOutcome.UNDETERMINED
    assert demo_outcome.decision.route is Route.HUMAN_REVIEW
    assert "policy period cannot be verified" in demo_outcome.decision.explanation.lower()
    assert "ev-form-policy-id" in demo_outcome.decision.citations
    assert "ev-form-incident-date" in demo_outcome.decision.citations

    # Adding valid effective_from/effective_to covering 2026-11-17 -> R5 covered/automatic
    with_dates = _build_temp_claim_folder(
        tmp_path,
        "CLM-DEMO-DATES",
        declared_eur=1850.0,
        incident_date="2026-11-17",
        estimate_date="2026-11-18",
        eff_from="2026-01-01",
        eff_to="2026-12-31",
    )
    dated_store, _, dated_outcome = _run_pipeline_on_folder(with_dates)
    _assert_clean_decision(dated_outcome, dated_store, clause_ids)
    assert dated_outcome.accepted is True
    assert dated_outcome.fired_rule == "R5"
    assert dated_outcome.decision is not None
    assert dated_outcome.decision.decision is DecisionOutcome.COVERED
    assert dated_outcome.decision.route is Route.AUTOMATIC
    assert dated_outcome.decision.eligible_amount_eur == 1550.0


# 6. R3 edge cases: policy covering mechanical_failure -> human_review; high fraud -> R1
def test_r3_mechanical_failure_covered_by_policy_routes_to_human_review(tmp_path: Path) -> None:
    folder = _build_temp_claim_folder(
        tmp_path,
        "CLM-MECH-COVERED",
        declared_eur=1850.0,
        incident_date="2026-11-17",
        incident_type="mechanical_failure",
        estimate_date="2026-11-18",
        coverage=["third_party_liability", "mechanical_failure"],
        include_image=False,
    )
    store, _, outcome = _run_pipeline_on_folder(folder)
    assert outcome.accepted is True
    assert outcome.decision is not None
    assert outcome.decision.decision is DecisionOutcome.UNDETERMINED
    assert outcome.decision.route is Route.HUMAN_REVIEW
    assert "mechanical-failure coverage" in outcome.decision.explanation.lower()
    assert "ev-form-policy-coverage" in outcome.decision.citations
    assert "ev-form-incident-type" in outcome.decision.citations
    assert "C-02" in outcome.decision.citations


def test_mechanical_failure_with_high_fraud_score_goes_to_r1_not_r3(tmp_path: Path) -> None:
    folder = _build_temp_claim_folder(
        tmp_path,
        "CLM-MECH-HIGH-FRAUD",
        declared_eur=9800.0,
        incident_date="2026-11-25",
        incident_type="mechanical_failure",
        estimate_date="2026-11-18",
        coverage=["third_party_liability"],
        include_image=False,
    )
    store, _, outcome = _run_pipeline_on_folder(folder)
    assert outcome.accepted is True
    assert outcome.fired_rule == "R1"
    assert outcome.decision is not None
    assert outcome.decision.decision is DecisionOutcome.UNDETERMINED
    assert outcome.decision.route is Route.FRAUD_REVIEW
    assert "C-04" in outcome.decision.citations


# 7. The 10 held-out variants with expected routes committed before running
def test_ten_held_out_variants_routing_and_metrics(tmp_path: Path) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    clause_ids = {c.clause_id for c in clauses}

    evaluated: list[tuple[ArbiterOutcome, str, str]] = []
    lines = [
        "Held-out arbiter table (predicted vs expected):",
        f"  {'Case':<24} {'Rule':<5} {'PredDec':<13} {'ExpDec':<13} {'PredRoute':<13} {'ExpRoute':<13} {'Match':<5}",
    ]

    for (
        case_id,
        decl_amt,
        inc_date,
        est_date,
        eff_from,
        eff_to,
        exp_dec,
        exp_route,
    ) in HELD_OUT_ARBITER_CASES:
        folder = _build_temp_claim_folder(
            tmp_path,
            case_id,
            declared_eur=decl_amt,
            incident_date=inc_date,
            estimate_date=est_date,
            eff_from=eff_from,
            eff_to=eff_to,
        )
        store, _, outcome = _run_pipeline_on_folder(folder)
        _assert_clean_decision(outcome, store, clause_ids)
        assert outcome.accepted is True and outcome.decision is not None

        pred_dec = outcome.decision.decision.value
        pred_route = outcome.decision.route.value
        matched = pred_dec == exp_dec and pred_route == exp_route
        lines.append(
            f"  {case_id:<24} {outcome.fired_rule:<5} {pred_dec:<13} {exp_dec:<13} "
            f"{pred_route:<13} {exp_route:<13} {str(matched):<5}"
        )
        evaluated.append((outcome, exp_dec, exp_route))

    metrics = compute_decision_metrics(evaluated)
    lines.append(
        f"Held-out metrics: decision_accuracy={metrics.decision_accuracy:.2f}, "
        f"routing_accuracy={metrics.routing_accuracy:.2f}, "
        f"human_review_rate={metrics.human_review_rate:.2f}, "
        f"invalid_citation_rate={metrics.invalid_citation_rate:.2f}"
    )
    print("\n" + "\n".join(lines))

    assert metrics.decision_accuracy == 1.0
    assert metrics.routing_accuracy == 1.0
    assert metrics.invalid_citation_rate == 0.0


# 8. Perturbations: deleted estimate, empty/garbage estimate, deleted image, outside policy period
def test_perturbations_all_route_to_human_review_with_cited_reason(tmp_path: Path) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    clause_ids = {c.clause_id for c in clauses}

    # (a) Deleted estimate
    p_del_est = _build_temp_claim_folder(tmp_path, "PERT-DEL-EST")
    (p_del_est / "repair-estimate.txt").unlink()
    s1, _, o1 = _run_pipeline_on_folder(p_del_est)
    _assert_clean_decision(o1, s1, clause_ids)
    assert o1.accepted is True and o1.decision is not None
    assert o1.decision.route is Route.HUMAN_REVIEW
    assert o1.fired_rule == "R4"

    # (b) Empty estimate (using document_agent directly via extract_claim_to_store bypass:
    # write binary/garbage so validation accepts the file and document_agent flags low_quality)
    p_garbage = _build_temp_claim_folder(tmp_path, "PERT-GARBAGE")
    (p_garbage / "repair-estimate.txt").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe")
    s2, _, o2 = _run_pipeline_on_folder(p_garbage)
    _assert_clean_decision(o2, s2, clause_ids)
    assert o2.accepted is True and o2.decision is not None
    assert o2.decision.route is Route.HUMAN_REVIEW
    assert "low_quality" in o2.decision.explanation.lower()

    # (c) Deleted image
    p_del_img = _build_temp_claim_folder(tmp_path, "PERT-DEL-IMG")
    (p_del_img / "damage-left-side.svg").unlink()
    s3, _, o3 = _run_pipeline_on_folder(p_del_img)
    _assert_clean_decision(o3, s3, clause_ids)
    assert o3.accepted is True and o3.decision is not None
    assert o3.decision.route is Route.HUMAN_REVIEW
    assert "damage-left-side.svg" in o3.decision.explanation

    # (d) Incident outside policy period
    p_outside = _build_temp_claim_folder(
        tmp_path,
        "PERT-OUTSIDE",
        incident_date="2025-12-10",
        estimate_date="2025-12-12",
        eff_from="2026-01-01",
        eff_to="2026-12-31",
    )
    s4, _, o4 = _run_pipeline_on_folder(p_outside)
    _assert_clean_decision(o4, s4, clause_ids)
    assert o4.accepted is True and o4.decision is not None
    assert o4.decision.route is Route.HUMAN_REVIEW
    assert o4.fired_rule == "R2"
    assert "outside policy effective period" in o4.decision.explanation.lower()


# 9. Invalid citation gate tests (with valid survivor + with zero valid survivors)
def test_gate_rejects_invented_citations_and_returns_validated_failsafe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, _ = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert raw_store is not None
    enriched = enrich_store(raw_store)
    retrieved = retrieve_clauses(enriched, clauses)

    bad_draft = ArbiterDraft(
        fired_rule="R5",
        decision=Decision(
            claim_id="CLM-SYN-001",
            decision=DecisionOutcome.COVERED,
            route=Route.AUTOMATIC,
            fraud_score=0.0,
            eligible_amount_eur=1550.0,
            citations=["ev-form-incident-date", "ev-fake", "C-99"],
            confidence=0.9,
            needs_human_review=False,
            explanation="Bad draft citing invented evidence and clause.",
        ),
    )
    monkeypatch.setattr(gate_module, "arbitrate", lambda store, ret: bad_draft)

    outcome = arbitrate_validated(enriched, retrieved, clauses)
    assert outcome.accepted is False
    assert outcome.error_state is ErrorState.CITATION_INVALID
    assert outcome.rejected_decision == bad_draft.decision
    assert outcome.decision is not None
    assert outcome.decision.decision is DecisionOutcome.UNDETERMINED
    assert outcome.decision.route is Route.HUMAN_REVIEW
    assert outcome.decision.citations == ["ev-form-incident-date"]

    # Fallback itself must pass citation validation
    recheck = validate_decision_citations(
        outcome.decision, enriched, clauses, retrieved_clauses=retrieved
    )
    assert recheck.ok is True


def test_gate_returns_decision_none_when_no_relevant_valid_citations_survive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, _ = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert raw_store is not None
    enriched = enrich_store(raw_store)
    retrieved = retrieve_clauses(enriched, clauses)

    all_fake_draft = ArbiterDraft(
        fired_rule="R5",
        decision=Decision(
            claim_id="CLM-SYN-001",
            decision=DecisionOutcome.COVERED,
            route=Route.AUTOMATIC,
            fraud_score=0.0,
            eligible_amount_eur=1550.0,
            citations=["ev-fake", "C-99"],
            confidence=0.9,
            needs_human_review=False,
            explanation="Bad draft with zero valid citations.",
        ),
    )
    monkeypatch.setattr(gate_module, "arbitrate", lambda store, ret: all_fake_draft)

    outcome = arbitrate_validated(enriched, retrieved, clauses)
    assert outcome.accepted is False
    assert outcome.error_state is ErrorState.CITATION_INVALID
    assert outcome.rejected_decision == all_fake_draft.decision
    assert outcome.decision is None
    assert any("no relevant valid citations" in msg.lower() for msg in outcome.messages)


# 10. Unit test for compute_decision_metrics on a tiny hand-made list
def test_compute_decision_metrics_hand_made_list() -> None:
    ok_check = CitationCheckResult(ok=True)
    bad_check = CitationCheckResult(
        ok=False, error_state=ErrorState.CITATION_INVALID, messages=["bad"]
    )

    o1 = ArbiterOutcome(
        accepted=True,
        fired_rule="R5",
        citation_check=ok_check,
        decision=Decision(
            decision=DecisionOutcome.COVERED,
            route=Route.AUTOMATIC,
            fraud_score=0.0,
            citations=["ev-form-incident-date", "C-01"],
            confidence=0.9,
            needs_human_review=False,
            explanation="Covered.",
        ),
    )
    o2 = ArbiterOutcome(
        accepted=True,
        fired_rule="R4",
        citation_check=ok_check,
        decision=Decision(
            decision=DecisionOutcome.UNDETERMINED,
            route=Route.HUMAN_REVIEW,
            fraud_score=0.0,
            citations=["ev-form-attachments-declared", "C-03"],
            confidence=1.0,
            needs_human_review=True,
            explanation="Missing doc.",
        ),
    )
    o3 = ArbiterOutcome(
        accepted=False,
        fired_rule="R5",
        error_state=ErrorState.CITATION_INVALID,
        citation_check=bad_check,
        decision=Decision(
            decision=DecisionOutcome.UNDETERMINED,
            route=Route.HUMAN_REVIEW,
            fraud_score=0.0,
            citations=["ev-form-incident-date"],
            confidence=1.0,
            needs_human_review=True,
            explanation="Fallback.",
        ),
    )

    metrics = compute_decision_metrics(
        [
            (o1, "covered", "automatic"),       # both correct
            (o2, "undetermined", "human_review"),  # both correct, human review
            (o3, "covered", "automatic"),       # both wrong, human review, invalid citation
        ]
    )

    assert metrics.total == 3
    assert metrics.decision_accuracy == pytest.approx(2 / 3, abs=1e-5)
    assert metrics.routing_accuracy == pytest.approx(2 / 3, abs=1e-5)
    assert metrics.human_review_rate == pytest.approx(2 / 3, abs=1e-5)
    assert metrics.invalid_citation_rate == pytest.approx(1 / 3, abs=1e-5)
