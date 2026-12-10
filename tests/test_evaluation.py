"""Tests for the standalone VeriClaim evaluation harness, generator, and audit kit."""

from __future__ import annotations

import ast
import getpass
import json
import tempfile
from pathlib import Path

import pytest

from evaluation.generator import SET_T_SEED, generate_labels_document, materialize_case
from evaluation.io import (
    DEFAULT_LABELS_CSV,
    DEFAULT_LABELS_JSON,
    DEFAULT_LABELS_MD,
    REPO_ROOT,
    load_test_labels,
    sha256_file,
)
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.evaluation.audit_kit import AUDIT_KIT_SEED, render_traceability_audit_kit
from src.evaluation.dataset import run_set_t
from src.evaluation.metrics import (
    CaseRunRecord,
    attribute_first_diverging_stage,
    build_route_confusion_matrix,
    compute_split_summary,
    wilson_ci,
)
from src.evaluation.runner import run_evaluation
from src.fraud.metrics import compute_fraud_metrics


# ---------------------------------------------------------------------------
# 1. Pure metric unit tests on tiny hand-made inputs with known values
# ---------------------------------------------------------------------------
def test_wilson_ci_known_analytical_values() -> None:
    # 0/0 -> (0.0, 0.0)
    assert wilson_ci(0, 0) == (0.0, 0.0)

    # 8/10 with z=1.96 -> center=(0.8 + 0.19208)/1.38416 ~= 0.7167, half ~= 0.2286
    low, high = wilson_ci(8, 10)
    assert low == pytest.approx(0.49016, abs=1e-3)
    assert high == pytest.approx(0.94332, abs=1e-3)

    # 10/10 -> upper bound exactly 1.0, lower bound ~0.7225
    low_10, high_10 = wilson_ci(10, 10)
    assert high_10 == 1.0
    assert low_10 == pytest.approx(0.72246, abs=1e-3)

    # 0/10 -> lower bound exactly 0.0, upper bound ~0.2775
    low_0, high_0 = wilson_ci(0, 10)
    assert low_0 == 0.0
    assert high_0 == pytest.approx(0.27754, abs=1e-3)


def test_fraud_precision_recall_f1_and_route_confusion_hand_made() -> None:
    # TP=3, FP=1, FN=2, TN=4 -> P=3/4=0.75, R=3/5=0.60, F1=2*0.75*0.60/1.35=0.666667
    pairs = [
        ("fraud_review", "fraud_review"),
        ("fraud_review", "fraud_review"),
        ("fraud_review", "fraud_review"),
        ("fraud_review", "not_fraud_review"),
        ("not_fraud_review", "fraud_review"),
        ("not_fraud_review", "fraud_review"),
        ("not_fraud_review", "not_fraud_review"),
        ("not_fraud_review", "not_fraud_review"),
        ("not_fraud_review", "not_fraud_review"),
        ("not_fraud_review", "not_fraud_review"),
    ]
    res = compute_fraud_metrics(pairs, positive_label="fraud_review")
    assert res.precision == pytest.approx(0.75)
    assert res.recall == pytest.approx(0.60)
    assert res.f1 == pytest.approx(2 * 0.75 * 0.60 / 1.35, abs=1e-5)
    assert (res.confusion_matrix.tp, res.confusion_matrix.fp, res.confusion_matrix.fn, res.confusion_matrix.tn) == (
        3,
        1,
        2,
        4,
    )

    cm = build_route_confusion_matrix(
        [
            ("automatic", "automatic"),
            ("human_review", "automatic"),
            ("fraud_review", "fraud_review"),
            ("rejected", "human_review"),
        ]
    )
    assert cm["automatic"]["automatic"] == 1
    assert cm["automatic"]["human_review"] == 1
    assert cm["fraud_review"]["fraud_review"] == 1
    assert cm["human_review"]["rejected"] == 1


def test_per_stage_attribution_heuristic_hand_made() -> None:
    base = dict(
        split="T",
        family="unit",
        borderline=False,
        expected_decision="covered",
        acceptable_decisions=["covered"],
        expected_route="automatic",
        acceptable_routes=["automatic"],
        expected_fraud_class="negative",
        rationale="unit test",
        pipeline_status="human_review",
        requires_manual_handling=True,
        predicted_decision="undetermined",
        predicted_route="human_review",
        fired_rule="R4",
        accepted=True,
        citation_check_ok=True,
    )

    # 1. Borderline -> label-ambiguity
    rec_amb = CaseRunRecord(case_id="U-1", **{**base, "borderline": True})
    assert attribute_first_diverging_stage(rec_amb)[0] == "label-ambiguity"

    # 2. Rejected when expected human_review -> validate
    rec_val = CaseRunRecord(
        case_id="U-2",
        **{
            **base,
            "expected_decision": "undetermined",
            "acceptable_decisions": ["undetermined"],
            "expected_route": "human_review",
            "acceptable_routes": ["human_review"],
            "pipeline_status": "rejected",
            "predicted_decision": "rejected",
            "predicted_route": "rejected",
        },
    )
    assert attribute_first_diverging_stage(rec_val)[0] == "validate"

    # 3. Consistency false positive (ambiguous when expected covered/automatic)
    rec_cons = CaseRunRecord(
        case_id="U-3",
        **{**base, "fraud_score": 0.0, "consistency_status": "ambiguous"},
    )
    assert attribute_first_diverging_stage(rec_cons)[0] == "consistency"

    # 4. Fraud signal miss on positive case
    rec_fraud = CaseRunRecord(
        case_id="U-4",
        **{
            **base,
            "expected_decision": "undetermined",
            "acceptable_decisions": ["undetermined"],
            "expected_route": "fraud_review",
            "acceptable_routes": ["fraud_review"],
            "expected_fraud_class": "positive",
            "fraud_score": 0.2,
            "consistency_status": "consistent",
        },
    )
    assert attribute_first_diverging_stage(rec_fraud)[0] == "fraud_signals"


# ---------------------------------------------------------------------------
# 2. Pipeline isolation AST test (pipeline never imports src.evaluation or evaluation)
# ---------------------------------------------------------------------------
def test_ast_pipeline_never_imports_evaluation() -> None:
    src_dir = REPO_ROOT / "src"
    eval_pkg_dir = (src_dir / "evaluation").resolve()
    violations: list[str] = []

    for py_file in sorted(src_dir.rglob("*.py")):
        resolved = py_file.resolve()
        if resolved.is_relative_to(eval_pkg_dir):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        rel = py_file.relative_to(REPO_ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if (
                        alias.name == "evaluation"
                        or alias.name.startswith("evaluation.")
                        or alias.name == "src.evaluation"
                        or alias.name.startswith("src.evaluation.")
                    ):
                        violations.append(f"{rel} imports '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if (
                    mod == "evaluation"
                    or mod.startswith("evaluation.")
                    or mod == "src.evaluation"
                    or mod.startswith("src.evaluation.")
                ):
                    violations.append(f"{rel} imports from '{mod}'")

    assert violations == [], f"Pipeline imported evaluation code: {violations}"


# ---------------------------------------------------------------------------
# 3. Determinism, hash verification, and labels immutability tests
# ---------------------------------------------------------------------------
def test_set_t_generator_is_deterministic_across_two_runs() -> None:
    doc1 = generate_labels_document(seed=SET_T_SEED)
    doc2 = generate_labels_document(seed=SET_T_SEED)
    assert doc1.total_cases == doc2.total_cases >= 60
    assert [c.case_sha256 for c in doc1.cases] == [c.case_sha256 for c in doc2.cases]

    committed = load_test_labels(DEFAULT_LABELS_JSON)
    assert committed.total_cases == doc1.total_cases
    assert [c.case_sha256 for c in committed.cases] == [c.case_sha256 for c in doc1.cases]


def test_harness_fails_loudly_on_tampered_case_hash() -> None:
    committed = load_test_labels(DEFAULT_LABELS_JSON)
    tampered_case = committed.cases[0].model_copy(update={"case_sha256": "0" * 64})
    tampered_doc = committed.model_copy(update={"cases": [tampered_case]})
    clauses = load_contract_clauses(DEFAULT_SYNTHETIC_CONTRACT_PATH)

    with pytest.raises(ValueError, match="Integrity check failed"):
        run_set_t(tampered_doc, clauses, verify_hashes=True)


def test_evaluation_does_not_modify_labels_and_writes_leak_free_outputs(tmp_path: Path) -> None:
    before_hash = sha256_file(DEFAULT_LABELS_JSON)
    payload = run_evaluation(
        labels_path=DEFAULT_LABELS_JSON,
        results_dir=tmp_path,
        bench_passes=2,
        verify_hashes=True,
    )
    after_hash = sha256_file(DEFAULT_LABELS_JSON)
    assert after_hash == before_hash

    assert payload["headline_set_t"]["total_cases"] >= 60
    assert payload["headline_set_t"]["traceability"]["decisions_without_valid_citation"]["k"] == 0
    assert payload["headline_set_t"]["robustness"]["uncaught_exceptions"] == 0

    # Verify audit kit leaves human support column blank and includes 10 clear + 3 borderline
    audit_text = (tmp_path / "traceability_audit.md").read_text(encoding="utf-8")
    assert payload["audit_kit_summary"]["clear_count"] == 10
    assert payload["audit_kit_summary"]["borderline_count"] == 3
    assert "| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |" in audit_text

    # Leak scan across written outputs and committed labels
    forbidden = {str(REPO_ROOT.resolve()), str(Path.home().resolve())}
    user = getpass.getuser()
    if user and len(user) >= 3:
        forbidden.add(user)

    files_to_scan = [
        tmp_path / "evaluation.json",
        tmp_path / "evaluation.md",
        tmp_path / "traceability_audit.md",
        DEFAULT_LABELS_JSON,
        DEFAULT_LABELS_CSV,
        DEFAULT_LABELS_MD,
    ]
    for path in files_to_scan:
        content = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, f"Leak '{token}' found in {path}"
