"""Tests for Step 7 cross-modal consistency checks (image evidence vs. form evidence).

Pre-committed expected tables are declared before execution; real data under
data/ is read-only and all perturbed cases run on isolated tmp_path copies.
"""

from __future__ import annotations

import builtins
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from src.arbiter.gate import arbitrate_validated
from src.citations import DecisionOutcome, Route
from src.consistency.auditor import (
    CROSS_MODAL_ISSUE_PREFIXES,
    X1_ISSUE_PREFIX,
    X2_ISSUE_PREFIX,
    audit_consistency,
)
from src.consistency.zones import (
    DESCRIPTION_ZONE_KEYWORDS,
    description_indicates_collision,
    extract_described_zones,
    zones_are_compatible,
)
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.contract.retrieval import compute_retrieval_metrics, retrieve_clauses
from src.evidence_store import ConsistencyStatus, EvidenceStore, has_evidence_id
from src.input_validation import load_expected_results
from src.orchestrator import PipelineStatus, run_claim

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
SYNTHETIC_DIR = DATA_DIR / "synthetic-dataset"
SYNTHETIC_CLAIMS_JSON = SYNTHETIC_DIR / "claims.json"
EXPECTED_RESULTS_JSON = SYNTHETIC_DIR / "expected-results.json"

_EV_ID_RE = re.compile(r"\bev-[a-z0-9-]+\b")
_FORBIDDEN_FRAUD_PROVEN_WORDS = (
    "fraud",
    "fraudster",
    "proven",
    "guilty",
    "scam",
    "lying",
    "fake",
)

# ---------------------------------------------------------------------------
# Pre-committed expected outcomes for the 5 real claims (written before run)
# ---------------------------------------------------------------------------
REAL_CLAIMS_EXPECTED: dict[str, dict[str, Any]] = {
    "CLM-DEMO-001": {
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R6",
        "fraud_score": 0.0,
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefixes": [],
        "confidence": 1.0,
    },
    "CLM-SYN-001": {
        "decision": DecisionOutcome.COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R5",
        "fraud_score": 0.0,
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefixes": [],
        "confidence": 0.9,
    },
    "CLM-SYN-002": {
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "fraud_score": 0.0,
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefixes": [X1_ISSUE_PREFIX],
        "confidence": 0.70,
    },
    "CLM-SYN-003": {
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.FRAUD_REVIEW,
        "fired_rule": "R1",
        "fraud_score": 0.8375,
        "consistency_status": ConsistencyStatus.INCONSISTENT,
        "x_prefixes": [],
        "confidence": 0.9,
    },
    "CLM-SYN-004": {
        "decision": DecisionOutcome.NOT_COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R3",
        "fraud_score": 0.48,
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefixes": [],
        "confidence": 1.0,
    },
}

# ---------------------------------------------------------------------------
# Pre-committed expected outcomes for perturbed scenarios (written before run)
# ---------------------------------------------------------------------------
PERTURBED_EXPECTED: dict[str, dict[str, Any]] = {
    "front_impact_vs_left_side": {
        "status": PipelineStatus.HUMAN_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefix": X2_ISSUE_PREFIX,
        "fraud_score": 0.0,
        "must_cite": ["ev-img-1-zone", "ev-form-incident-description", "C-03"],
        "confidence": 0.75,
    },
    "rear_impact_en_vs_left_side": {
        "status": PipelineStatus.HUMAN_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefix": X2_ISSUE_PREFIX,
        "fraud_score": 0.0,
        "must_cite": ["ev-img-1-zone", "ev-form-incident-description", "C-03"],
        "confidence": 0.75,
    },
    "rear_impact_fr_vs_left_side": {
        "status": PipelineStatus.HUMAN_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefix": X2_ISSUE_PREFIX,
        "fraud_score": 0.0,
        "must_cite": ["ev-img-1-zone", "ev-form-incident-description", "C-03"],
        "confidence": 0.75,
    },
    "lateral_impact_compatible": {
        "status": PipelineStatus.DECIDED,
        "decision": DecisionOutcome.COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R5",
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefix": None,
        "fraud_score": 0.0,
        "must_cite": ["C-01", "C-05"],
        "confidence": 0.9,
    },
    "choc_lateral_droite_vs_left_side": {
        "status": PipelineStatus.HUMAN_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefix": X2_ISSUE_PREFIX,
        "fraud_score": 0.0,
        "must_cite": ["ev-img-1-zone", "ev-form-incident-description", "C-03"],
        "confidence": 0.75,
    },
    "no_zone_description": {
        "status": PipelineStatus.DECIDED,
        "decision": DecisionOutcome.COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R5",
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefix": None,
        "fraud_score": 0.0,
        "must_cite": ["C-01", "C-05"],
        "confidence": 0.9,
    },
    "intact_image_on_collision": {
        "status": PipelineStatus.HUMAN_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefix": X1_ISSUE_PREFIX,
        "fraud_score": 0.0,
        "must_cite": ["ev-img-1-damage-state", "ev-form-incident-type", "C-03"],
        "confidence": 0.70,
    },
    "two_images_damaged_matching_plus_intact_other": {
        "status": PipelineStatus.DECIDED,
        "decision": DecisionOutcome.COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R5",
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefix": None,
        "fraud_score": 0.0,
        "must_cite": ["C-01", "C-05"],
        "confidence": 0.9,
    },
    "multi_zone_description_compatible": {
        "status": PipelineStatus.DECIDED,
        "decision": DecisionOutcome.COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R5",
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefix": None,
        "fraud_score": 0.0,
        "must_cite": ["C-01", "C-05"],
        "confidence": 0.9,
    },
    "unknown_damage_state_svg": {
        "status": PipelineStatus.DECIDED,
        "decision": DecisionOutcome.COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R5",
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefix": None,
        "fraud_score": 0.0,
        "must_cite": ["C-01", "C-05"],
        "confidence": 0.9,
    },
    "mechanical_failure_with_intact_image": {
        "status": PipelineStatus.DECIDED,
        "decision": DecisionOutcome.NOT_COVERED,
        "route": Route.AUTOMATIC,
        "fired_rule": "R3",
        "consistency_status": ConsistencyStatus.CONSISTENT,
        "x_prefix": None,
        "fraud_score": 0.48,
        "must_cite": ["ev-form-incident-type", "ev-form-policy-coverage", "C-02"],
        "confidence": 1.0,
    },
    "high_fraud_and_x2_together": {
        "status": PipelineStatus.FRAUD_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.FRAUD_REVIEW,
        "fired_rule": "R1",
        "consistency_status": ConsistencyStatus.INCONSISTENT,
        "x_prefix": X2_ISSUE_PREFIX,
        "fraud_score": 0.8375,
        "must_cite": ["C-04"],
        "confidence": 0.9,
    },
    "limitation_turning_left_false_positive": {
        "status": PipelineStatus.HUMAN_REVIEW,
        "decision": DecisionOutcome.UNDETERMINED,
        "route": Route.HUMAN_REVIEW,
        "fired_rule": "R4",
        "consistency_status": ConsistencyStatus.AMBIGUOUS,
        "x_prefix": X2_ISSUE_PREFIX,
        "fraud_score": 0.0,
        "must_cite": ["ev-img-1-zone", "ev-form-incident-description", "C-03"],
        "confidence": 0.75,
    },
}


def _copy_data_tree(tmp_path: Path) -> tuple[Path, Path]:
    dst_data = tmp_path / "data"
    shutil.copytree(DATA_DIR, dst_data)
    return dst_data, dst_data / "synthetic-dataset" / "claims.json"


def _mutate_claim_record(
    claims_path: Path,
    claim_id: str,
    *,
    description: str | None = None,
    attachments: list[str] | None = None,
) -> None:
    records = json.loads(claims_path.read_text(encoding="utf-8"))
    for rec in records:
        if rec.get("claim_id") == claim_id:
            if description is not None:
                rec["incident"]["description"] = description
            if attachments is not None:
                rec["attachments"] = attachments
            break
    claims_path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def _assert_x_issues_valid(store: EvidenceStore) -> None:
    """Assert every X1/X2 issue cites existing evidence IDs and uses neutral wording."""
    for issue in store.consistency.issues:
        if not issue.startswith(CROSS_MODAL_ISSUE_PREFIXES):
            continue
        cited = _EV_ID_RE.findall(issue)
        assert cited, f"Cross-modal issue missing bracketed evidence ids: {issue}"
        for ev_id in cited:
            assert has_evidence_id(store, ev_id), f"Unknown evidence id {ev_id} in issue: {issue}"
        lowered = issue.lower()
        for word in _FORBIDDEN_FRAUD_PROVEN_WORDS:
            assert word not in lowered, f"Forbidden accusatory word '{word}' in issue: {issue}"


# ---------------------------------------------------------------------------
# 1. Zone vocabulary & negation unit tests
# ---------------------------------------------------------------------------
def test_keyword_table_each_term_accents_and_case() -> None:
    """Every keyword in DESCRIPTION_ZONE_KEYWORDS matches case-insensitively and with accents."""
    for zone, keywords in DESCRIPTION_ZONE_KEYWORDS.items():
        for kw in keywords:
            extracted_lower = extract_described_zones(f"Damage on {kw}.")
            extracted_upper = extract_described_zones(f"DAMAGE ON {kw.upper()}.")
            assert zone in extracted_lower, f"Keyword '{kw}' did not match zone '{zone}'"
            assert zone in extracted_upper, f"Uppercase '{kw.upper()}' did not match zone '{zone}'"

    # Accented French variants
    assert extract_described_zones("Choc arrière violent.") == {"rear"}
    assert extract_described_zones("Impact latérale sur le côté.") == {"generic_side"}
    assert extract_described_zones("Portière gauche rayée.") == {"left_side"}
    assert extract_described_zones("Côté droit enfoncé.") == {"right_side"}

    # Word-boundary safety: substrings inside unrelated words must not match
    assert extract_described_zones("Customer gave feedback inside outside alright confront avantage.") == set()

    # Specificity rule: generic_side superseded by left_side / right_side
    assert extract_described_zones("Choc lateral droite") == {"right_side"}
    assert extract_described_zones("Choc lateral gauche") == {"left_side"}
    assert extract_described_zones("Lateral impact while parking.") == {"generic_side"}

    # Known limitation (b): overlapping phrase matches both front_bumper and left_side (lenient)
    assert extract_described_zones("Portiere avant gauche") == {"front_bumper", "left_side"}
    assert zones_are_compatible({"front_bumper", "left_side"}, "left_side") is True
    assert zones_are_compatible({"front_bumper", "left_side"}, "front_bumper") is True

    # Known limitation (a): non-zone directional word extracts left_side
    assert extract_described_zones("Collision while turning left.") == {"left_side"}
    assert zones_are_compatible({"left_side"}, "front_bumper") is False


def test_real_five_descriptions_extracted_zones() -> None:
    assert extract_described_zones("Choc lateral gauche lors d'une manoeuvre de stationnement.") == {
        "left_side"
    }
    assert extract_described_zones("Lateral impact while parking.") == {"generic_side"}
    assert extract_described_zones("Front impact at low speed.") == {"front_bumper"}
    assert extract_described_zones("Major damage reported after an alleged overnight incident.") == set()
    assert extract_described_zones("Engine failure without a collision.") == set()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Engine failure without a collision.", False),
        ("Engine failure without any collision.", False),
        ("Mechanical issue, no collision involved.", False),
        ("Panne moteur sans collision.", False),
        ("Panne moteur sans aucune collision.", False),
        ("Choc lateral gauche lors d'une manoeuvre de stationnement.", True),
        ("Front impact at low speed.", True),
        ("Minor accrochage in parking lot.", True),
    ],
)
def test_collision_negation_fallback(text: str, expected: bool) -> None:
    assert description_indicates_collision(text) is expected


def test_x1_fallback_not_used_when_incident_type_present(tmp_path: Path) -> None:
    """When ev-form-incident-type is mechanical_failure, collision wording does not trigger X1."""
    dst_data, claims_path = _copy_data_tree(tmp_path)
    _mutate_claim_record(
        claims_path,
        "CLM-SYN-004",
        description="Engine failure with loud impact noise.",
        attachments=[
            "../sample-claim/repair-estimate.txt",
            "../sample-claim/damage-front-bumper.svg",
        ],
    )
    res = run_claim(claims_path, claim_id="CLM-SYN-004", allowed_root=dst_data)
    assert res.evidence_store is not None
    assert not any(issue.startswith(X1_ISSUE_PREFIX) for issue in res.evidence_store.consistency.issues)
    assert res.decision is not None
    assert res.decision.decision is DecisionOutcome.NOT_COVERED
    assert res.fired_rule == "R3"


# ---------------------------------------------------------------------------
# 2. Real 5 claims + retrieval metrics check
# ---------------------------------------------------------------------------
def test_real_claims_cross_modal_and_retrieval_metrics() -> None:
    clauses = load_contract_clauses(DEFAULT_SYNTHETIC_CONTRACT_PATH)
    expected_json = load_expected_results(EXPECTED_RESULTS_JSON)

    retrieved_by_claim: dict[str, list[str]] = {}
    required_by_claim: dict[str, list[str]] = {}

    for claim_id, exp in REAL_CLAIMS_EXPECTED.items():
        if claim_id == "CLM-DEMO-001":
            res = run_claim(SAMPLE_CLAIM_DIR)
        else:
            res = run_claim(SYNTHETIC_CLAIMS_JSON, claim_id=claim_id, allowed_root=DATA_DIR)

        assert res.evidence_store is not None
        assert res.decision is not None
        assert res.accepted is True
        assert res.decision.decision is exp["decision"], claim_id
        assert res.decision.route is exp["route"], claim_id
        assert res.fired_rule == exp["fired_rule"], claim_id
        assert res.decision.fraud_score == pytest.approx(exp["fraud_score"]), claim_id
        assert res.evidence_store.consistency.status is exp["consistency_status"], claim_id
        assert res.decision.confidence == pytest.approx(exp["confidence"]), claim_id

        x_found = [
            prefix
            for prefix in CROSS_MODAL_ISSUE_PREFIXES
            if any(issue.startswith(prefix) for issue in res.evidence_store.consistency.issues)
        ]
        assert x_found == exp["x_prefixes"], claim_id
        _assert_x_issues_valid(res.evidence_store)

        if claim_id == "CLM-SYN-002":
            assert "ev-img-1-damage-state" in res.decision.citations
            assert "ev-form-incident-type" in res.decision.citations
            assert "ev-form-attachments-declared" in res.decision.citations
            assert "C-03" in res.decision.citations

        if claim_id != "CLM-DEMO-001":
            retrieved = retrieve_clauses(res.evidence_store, clauses)
            retrieved_by_claim[claim_id] = [item.clause.clause_id for item in retrieved]
            required_by_claim[claim_id] = list(expected_json[claim_id]["required_citations"])

    metrics = compute_retrieval_metrics(retrieved_by_claim, required_by_claim)
    assert metrics.overall_recall == pytest.approx(1.0)
    assert metrics.overall_precision == pytest.approx(6 / 9)


# ---------------------------------------------------------------------------
# 3. Perturbed scenarios (all in tmp_path copies of data/)
# ---------------------------------------------------------------------------
def _run_perturbed_scenario(tmp_path: Path, scenario: str):
    dst_data, claims_path = _copy_data_tree(tmp_path)

    if scenario == "front_impact_vs_left_side":
        _mutate_claim_record(claims_path, "CLM-SYN-001", description="Front impact while parking.")
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "rear_impact_en_vs_left_side":
        _mutate_claim_record(claims_path, "CLM-SYN-001", description="Rear impact")
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "rear_impact_fr_vs_left_side":
        _mutate_claim_record(claims_path, "CLM-SYN-001", description="Choc arriere")
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "lateral_impact_compatible":
        _mutate_claim_record(claims_path, "CLM-SYN-001", description="Lateral impact")
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "choc_lateral_droite_vs_left_side":
        _mutate_claim_record(claims_path, "CLM-SYN-001", description="Choc lateral droite")
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "no_zone_description":
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-001",
            description="Major damage reported after an overnight incident.",
        )
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "intact_image_on_collision":
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-001",
            attachments=[
                "../sample-claim/damage-front-bumper.svg",
                "../sample-claim/repair-estimate.txt",
            ],
        )
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "two_images_damaged_matching_plus_intact_other":
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-001",
            attachments=[
                "../sample-claim/damage-left-side.svg",
                "../sample-claim/damage-front-bumper.svg",
                "../sample-claim/repair-estimate.txt",
            ],
        )
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "multi_zone_description_compatible":
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-001",
            description="Front and left side impact while parking.",
        )
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "unknown_damage_state_svg":
        unknown_svg = dst_data / "sample-claim" / "neutral-view.svg"
        unknown_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
            "<title>Vue vehicule</title>"
            "<text x=\"10\" y=\"30\">Zone a analyser: Pare-chocs avant</text>"
            "</svg>",
            encoding="utf-8",
        )
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-001",
            attachments=[
                "../sample-claim/neutral-view.svg",
                "../sample-claim/repair-estimate.txt",
            ],
        )
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    if scenario == "mechanical_failure_with_intact_image":
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-004",
            attachments=[
                "../sample-claim/repair-estimate.txt",
                "../sample-claim/damage-front-bumper.svg",
            ],
        )
        return run_claim(claims_path, claim_id="CLM-SYN-004", allowed_root=dst_data)

    if scenario == "high_fraud_and_x2_together":
        _mutate_claim_record(claims_path, "CLM-SYN-003", description="Front bumper impact.")
        return run_claim(claims_path, claim_id="CLM-SYN-003", allowed_root=dst_data)

    if scenario == "limitation_turning_left_false_positive":
        damaged_front_svg = dst_data / "sample-claim" / "damaged-front-bumper.svg"
        damaged_front_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
            "<title>Vue avant</title>"
            "<text x=\"10\" y=\"30\">Zone a analyser: Pare-chocs avant</text>"
            '<rect x="20" y="40" width="80" height="30" fill="#dc4b4b" stroke="#a82222" stroke-dasharray="4 4"/>'
            "</svg>",
            encoding="utf-8",
        )
        _mutate_claim_record(
            claims_path,
            "CLM-SYN-001",
            description="Collision while turning left.",
            attachments=[
                "../sample-claim/damaged-front-bumper.svg",
                "../sample-claim/repair-estimate.txt",
            ],
        )
        return run_claim(claims_path, claim_id="CLM-SYN-001", allowed_root=dst_data)

    raise ValueError(f"Unknown scenario: {scenario}")


@pytest.mark.parametrize("scenario", list(PERTURBED_EXPECTED.keys()))
def test_perturbed_cross_modal_scenarios(tmp_path: Path, scenario: str) -> None:
    exp = PERTURBED_EXPECTED[scenario]
    res = _run_perturbed_scenario(tmp_path, scenario)

    assert res.evidence_store is not None
    assert res.decision is not None
    assert res.accepted is True
    assert res.status is exp["status"]
    assert res.decision.decision is exp["decision"]
    assert res.decision.route is exp["route"]
    assert res.fired_rule == exp["fired_rule"]
    assert res.evidence_store.consistency.status is exp["consistency_status"]
    assert res.decision.fraud_score == pytest.approx(exp["fraud_score"])
    assert res.decision.confidence == pytest.approx(exp["confidence"])

    for cite in exp["must_cite"]:
        assert cite in res.decision.citations, f"{scenario}: expected citation {cite}"

    x_issues = [
        issue
        for issue in res.evidence_store.consistency.issues
        if issue.startswith(CROSS_MODAL_ISSUE_PREFIXES)
    ]
    if exp["x_prefix"] is None:
        assert not x_issues, f"{scenario}: expected no X issues, got {x_issues}"
    else:
        assert any(issue.startswith(exp["x_prefix"]) for issue in x_issues), (
            f"{scenario}: expected prefix {exp['x_prefix']}, got {res.evidence_store.consistency.issues}"
        )

    _assert_x_issues_valid(res.evidence_store)


# ---------------------------------------------------------------------------
# 4. Blindness & zero circular import tests
# ---------------------------------------------------------------------------
def test_blind_auditor_retrieval_arbiter_from_json_dump(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cross-modal audit, C-03 retrieval, and arbitration run with zero disk access."""
    clauses = load_contract_clauses(DEFAULT_SYNTHETIC_CONTRACT_PATH)
    res = run_claim(SYNTHETIC_CLAIMS_JSON, claim_id="CLM-SYN-002", allowed_root=DATA_DIR)
    assert res.evidence_store is not None
    store_json = res.evidence_store.model_dump_json()

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Blind stage attempted filesystem I/O")

    monkeypatch.setattr(builtins, "open", _forbid)
    monkeypatch.setattr(Path, "read_text", _forbid)
    monkeypatch.setattr(Path, "read_bytes", _forbid)

    reloaded = EvidenceStore.model_validate_json(store_json)
    report = audit_consistency(reloaded)
    assert report.status is ConsistencyStatus.AMBIGUOUS
    assert any(issue.startswith(X1_ISSUE_PREFIX) for issue in report.issues)

    retrieved = retrieve_clauses(reloaded, clauses)
    assert any(item.clause.clause_id == "C-03" for item in retrieved)

    outcome = arbitrate_validated(reloaded, retrieved, clauses)
    assert outcome.accepted is True
    assert outcome.decision is not None
    assert outcome.decision.route is Route.HUMAN_REVIEW
    assert outcome.decision.confidence == pytest.approx(0.70)


def test_no_circular_import_between_auditor_and_retrieval() -> None:
    """Verify auditor and retrieval import cleanly in both orders in fresh interpreters."""
    for code in (
        "import src.consistency.auditor as a, src.contract.retrieval as r; "
        "assert r.CROSS_MODAL_ISSUE_PREFIXES == a.CROSS_MODAL_ISSUE_PREFIXES",
        "import src.contract.retrieval as r, src.consistency.auditor as a; "
        "assert r.CROSS_MODAL_ISSUE_PREFIXES == a.CROSS_MODAL_ISSUE_PREFIXES",
    ):
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Circular import failed: {proc.stderr}"
