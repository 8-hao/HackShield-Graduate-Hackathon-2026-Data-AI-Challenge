"""Tests for the deterministic orchestrator, degraded scenarios, retries, results, and boundaries."""

from __future__ import annotations

import ast
import getpass
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from src import input_validation as input_val_mod
from src import orchestrator as orchestrator_mod
from src.agents.models import AgentResult
from src.arbiter.gate import arbitrate_validated as real_arbitrate_validated
from src.contract.clauses import Clause
from src.contract.retrieval import RetrievedClause
from src.errors import ErrorState
from src.evidence_store import Evidence, EvidenceStore, SourceType, has_evidence_id
from src.input_validation import ClaimInput, ValidationResult, load_expected_results
from src.orchestrator import (
    DEFAULT_SPECIALISTS,
    MANUAL_HANDLING_MESSAGE,
    PipelineStatus,
    SpecialistContext,
    SpecialistSpec,
    StageStatus,
    run_claim,
)
from src.results_writer import (
    write_bench_report,
    write_degraded_results,
    write_synthetic_results,
)
from src.run_cli import DEGRADED_EXPECTED, run_benchmark, run_degraded_scenarios

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SYNTHETIC_CLAIMS_PATH = DATA_DIR / "synthetic-dataset" / "claims.json"
EXPECTED_RESULTS_PATH = DATA_DIR / "synthetic-dataset" / "expected-results.json"
SCHEMA_PATH = REPO_ROOT / "contracts" / "evidence-store.schema.json"

EXPECTED_FIXED_STAGES = [
    "validate",
    "specialist:form_agent",
    "specialist:document_agent",
    "specialist:image_agent",
    "build_store",
    "enrich",
    "retrieve_clauses",
    "arbitrate_gate",
    "finalize",
]


def _schema_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


# 1. End-to-end on the 4 real synthetic cases + fixed stage order
def test_orchestrator_four_synthetic_cases_end_to_end() -> None:
    expected = load_expected_results(EXPECTED_RESULTS_PATH)
    validator = _schema_validator()

    for claim_id, exp in expected.items():
        res = run_claim(
            SYNTHETIC_CLAIMS_PATH,
            claim_id=claim_id,
            allowed_root=DATA_DIR,
        )

        assert res.claim_id == claim_id
        assert res.accepted is True
        assert res.decision is not None
        assert res.evidence_store is not None
        assert [step.stage for step in res.trace] == EXPECTED_FIXED_STAGES
        assert all(step.duration_ms >= 0.0 for step in res.trace)

        validator.validate(res.evidence_store.model_dump(mode="json", exclude_none=True))

        assert res.decision.decision.value == exp["coverage_decision"]
        assert res.decision.route.value == exp["route"]
        for req_clause in exp["required_citations"]:
            assert req_clause in res.decision.citations

        if exp["route"] == "automatic":
            assert res.status is PipelineStatus.DECIDED
            assert res.requires_manual_handling is False
            assert res.error_state is None
        elif exp["route"] == "fraud_review":
            assert res.status is PipelineStatus.FRAUD_REVIEW
            assert res.requires_manual_handling is True
        else:
            assert res.status is PipelineStatus.HUMAN_REVIEW
            assert res.requires_manual_handling is True


# 2. All 13 degraded scenarios against pre-committed expected table
def test_all_thirteen_degraded_scenarios() -> None:
    entries = run_degraded_scenarios(data_dir=DATA_DIR)
    assert len(entries) == 13
    assert set(e["scenario"] for e in entries) == set(DEGRADED_EXPECTED.keys())

    for entry in entries:
        name = entry["scenario"]
        res = entry["result"]
        assert res.status.value == entry["expected_status"], f"{name} status mismatch"
        actual_route = res.decision.route.value if res.decision is not None else None
        assert actual_route == entry["expected_route"], f"{name} route mismatch"
        actual_err = res.error_state.value if res.error_state is not None else None
        assert actual_err == entry["expected_error_state"], f"{name} error_state mismatch"

        if res.status in (PipelineStatus.REJECTED, PipelineStatus.FAILED_SAFE):
            assert res.requires_manual_handling is True, f"{name} must require manual handling"
            assert MANUAL_HANDLING_MESSAGE in res.messages

        if name in ("malformed_claim_json", "missing_claim_folder"):
            assert res.claim_id is None
            assert any("target label" in msg for msg in res.messages)

        # Every cited evidence ID must exist in the store
        if res.decision is not None and res.evidence_store is not None:
            for cid in res.decision.citations:
                if cid.startswith("ev-"):
                    assert has_evidence_id(res.evidence_store, cid), (
                        f"{name}: unknown evidence_id {cid}"
                    )


# 3. Result writer + mandatory path/home/username leak scan + no timings in summary
def test_results_writer_schema_and_no_local_path_or_username_leaks(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    validator = _schema_validator()

    synthetic_results = [
        run_claim(SYNTHETIC_CLAIMS_PATH, claim_id=cid, allowed_root=DATA_DIR)
        for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004")
    ]
    expected = load_expected_results(EXPECTED_RESULTS_PATH)
    written_syn = write_synthetic_results(synthetic_results, expected, results_dir=out_dir)

    degraded_entries = run_degraded_scenarios(data_dir=DATA_DIR)
    written_deg = write_degraded_results(degraded_entries, results_dir=out_dir)

    bench_md = run_benchmark(passes=2, data_dir=DATA_DIR)
    written_bench = write_bench_report(bench_md, results_dir=out_dir)

    assert (out_dir / "example-decision.json").exists()
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "summary.md").exists()
    assert (out_dir / "degraded" / "summary.md").exists()
    assert written_bench.exists()

    # Validate every written evidence-store.json against official JSON Schema
    for store_file in sorted(out_dir.rglob("*.evidence-store.json")):
        payload = json.loads(store_file.read_text(encoding="utf-8"))
        validator.validate(payload)

    # Confirm summary.json and summary.md contain NO timings
    summary_json_text = (out_dir / "summary.json").read_text(encoding="utf-8")
    summary_md_text = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "duration_ms" not in summary_json_text
    assert "duration_ms" not in summary_md_text

    # Mandatory leak scan across ALL written files
    forbidden_leaks = {
        str(REPO_ROOT),
        str(REPO_ROOT.resolve()),
        str(Path.home()),
        str(Path.home().resolve()),
    }
    username = getpass.getuser()
    if username and len(username) >= 3:
        forbidden_leaks.add(username)

    all_written = [*written_syn, *written_deg, written_bench]
    for path in all_written:
        content = path.read_text(encoding="utf-8")
        for secret_str in forbidden_leaks:
            assert secret_str not in content, (
                f"Leaked local string {secret_str!r} in written file {path.name}"
            )


# 4. Plug-in stub image specialist (verifies specialist registry extensibility)
def test_plugin_stub_image_specialist_without_touching_pipeline() -> None:
    def _stub_image_agent(
        claim: ClaimInput,
        validation: ValidationResult,
        context: SpecialistContext,
    ) -> AgentResult:
        del validation, context
        img_atts = [att for att in claim.attachments if att.type is SourceType.IMAGE]
        if not img_atts:
            return AgentResult(agent_name="image_stub", evidences=[], source_files=[])
        return AgentResult(
            agent_name="image_stub",
            evidences=[
                Evidence(
                    evidence_id="ev-img-left-door-damage",
                    source_type=SourceType.IMAGE,
                    source_ref="sample-claim/damage-left-side.svg",
                    claim="Detected lateral impact zone on front-left door.",
                    confidence=0.88,
                    attributes={"zone": "front_left_door", "severity": "moderate"},
                )
            ],
            source_files=["sample-claim/damage-left-side.svg"],
        )

    res = run_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-001",
        allowed_root=DATA_DIR,
        specialists=(*DEFAULT_SPECIALISTS, SpecialistSpec("image_stub", _stub_image_agent)),
    )

    assert res.accepted is True
    assert res.status is PipelineStatus.DECIDED
    assert res.evidence_store is not None
    assert has_evidence_id(res.evidence_store, "ev-img-left-door-damage")
    assert "specialist:image_stub" in [step.stage for step in res.trace]
    _schema_validator().validate(res.evidence_store.model_dump(mode="json", exclude_none=True))


# 5. Specialist OSError retry (succeeds on attempt 2, and fails safely on permanent OSError)
def test_specialist_oserror_retry_succeeds_once_and_fails_safely_when_permanent() -> None:
    calls = {"count": 0}

    def _flaky_specialist(
        claim: ClaimInput,
        validation: ValidationResult,
        context: SpecialistContext,
    ) -> AgentResult:
        del claim, validation, context
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError("transient read error")
        return AgentResult(
            agent_name="flaky_stub",
            evidences=[
                Evidence(
                    evidence_id="ev-img-recovered",
                    source_type=SourceType.IMAGE,
                    source_ref="sample-claim/damage-left-side.svg",
                    claim="Recovered after transient OSError.",
                    confidence=0.85,
                )
            ],
        )

    res_ok = run_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-001",
        allowed_root=DATA_DIR,
        specialists=(*DEFAULT_SPECIALISTS, SpecialistSpec("flaky_stub", _flaky_specialist)),
    )
    assert calls["count"] == 2
    assert res_ok.accepted is True
    assert res_ok.evidence_store is not None
    assert has_evidence_id(res_ok.evidence_store, "ev-img-recovered")
    flaky_stage = next(s for s in res_ok.trace if s.stage == "specialist:flaky_stub")
    assert flaky_stage.status is StageStatus.OK
    assert any("retrying once" in m.lower() for m in flaky_stage.messages)

    perm_calls = {"count": 0}

    def _always_oserror(
        claim: ClaimInput,
        validation: ValidationResult,
        context: SpecialistContext,
    ) -> AgentResult:
        del claim, validation, context
        perm_calls["count"] += 1
        raise OSError("disk offline")

    res_fail = run_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-001",
        allowed_root=DATA_DIR,
        specialists=(*DEFAULT_SPECIALISTS, SpecialistSpec("offline_stub", _always_oserror)),
    )
    assert perm_calls["count"] == 2
    assert res_fail.status is PipelineStatus.HUMAN_REVIEW
    assert res_fail.error_state is ErrorState.EXTRACTION_FAILED
    assert res_fail.requires_manual_handling is True


# 6. Idempotence: two runs produce identical decisions and evidence IDs (timings excepted)
@pytest.mark.parametrize("claim_id", ["CLM-SYN-001", "CLM-SYN-003"])
def test_orchestrator_idempotence(claim_id: str) -> None:
    r1 = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id=claim_id, allowed_root=DATA_DIR)
    r2 = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id=claim_id, allowed_root=DATA_DIR)

    assert r1.status == r2.status
    assert r1.fired_rule == r2.fired_rule
    assert r1.decision is not None and r2.decision is not None
    assert r1.decision.model_dump() == r2.decision.model_dump()
    assert r1.evidence_store is not None and r2.evidence_store is not None
    assert [e.evidence_id for e in r1.evidence_store.evidences] == [
        e.evidence_id for e in r2.evidence_store.evidences
    ]


# 7. Blindness preservation spy: arbiter gate receives ONLY (EvidenceStore, RetrievedClause list, Clause list)
def test_orchestrator_preserves_arbiter_blindness_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_args: list[tuple[Any, ...]] = []

    def _spy(store: Any, retrieved: Any, clauses: Any) -> Any:
        captured_args.append((store, retrieved, clauses))
        return real_arbitrate_validated(store, retrieved, clauses)

    monkeypatch.setattr(orchestrator_mod, "arbitrate_validated", _spy)

    res = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-001", allowed_root=DATA_DIR)
    assert res.accepted is True
    assert len(captured_args) == 1
    arg_store, arg_retrieved, arg_clauses = captured_args[0]
    assert isinstance(arg_store, EvidenceStore)
    assert all(isinstance(item, RetrievedClause) for item in arg_retrieved)
    assert all(isinstance(item, Clause) for item in arg_clauses)


# 8. Expected-results boundary: run_claim never depends on expected-results.json
def test_run_claim_identical_when_expected_results_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline = {
        cid: run_claim(SYNTHETIC_CLAIMS_PATH, claim_id=cid, allowed_root=DATA_DIR)
        for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004")
    }

    def _forbid_expected(*args: object, **kwargs: object) -> Any:
        raise RuntimeError("expected-results.json is unavailable")

    monkeypatch.setattr(input_val_mod, "load_expected_results", _forbid_expected)

    for cid, base_res in baseline.items():
        after_res = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id=cid, allowed_root=DATA_DIR)
        assert after_res.decision is not None and base_res.decision is not None
        assert after_res.decision.model_dump() == base_res.decision.model_dump()
        assert after_res.evidence_store is not None and base_res.evidence_store is not None
        assert [e.evidence_id for e in after_res.evidence_store.evidences] == [
            e.evidence_id for e in base_res.evidence_store.evidences
        ]


def test_ast_orchestrator_and_arbiter_never_import_load_expected_results() -> None:
    targets = [
        REPO_ROOT / "src" / "orchestrator.py",
        *sorted((REPO_ROOT / "src" / "arbiter").rglob("*.py")),
    ]
    for py_file in targets:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    assert alias.name != "load_expected_results", (
                        f"{py_file.relative_to(REPO_ROOT)} must not import load_expected_results"
                    )
