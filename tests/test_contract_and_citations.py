"""Tests for contract clause loading, EvidenceStore-only retrieval, and citation validation."""

from __future__ import annotations

import builtins
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.citations import (
    CitationKind,
    Decision,
    DecisionOutcome,
    Route,
    classify_citation,
    validate_citations,
    validate_decision_citations,
)
from src.contract.clauses import (
    DEFAULT_SYNTHETIC_CONTRACT_PATH,
    load_contract_clauses,
    parse_contract_markdown,
)
from src.contract.retrieval import (
    compute_retrieval_metrics,
    format_retrieval_metrics,
    retrieve_clauses,
)
from src.errors import ErrorState
from src.evidence_builder import extract_claim_to_store
from src.evidence_store import (
    EvidenceStore,
    has_evidence_id,
)
from src.pipeline_stages import enrich_store

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
CONTRACT_PATH = REPO_ROOT / DEFAULT_SYNTHETIC_CONTRACT_PATH
EXPECTED_RESULTS_PATH = DATA_DIR / "synthetic-dataset" / "expected-results.json"


def _load_expected_citations() -> dict[str, list[str]]:
    raw = json.loads(EXPECTED_RESULTS_PATH.read_text(encoding="utf-8"))
    return {entry["claim_id"]: list(entry["required_citations"]) for entry in raw}


# 1. Clause loading & parsing
def test_load_real_synthetic_contract_clauses() -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)

    assert [c.clause_id for c in clauses] == ["C-01", "C-02", "C-03", "C-04", "C-05"]
    assert len({c.clause_id for c in clauses}) == 5
    for clause in clauses:
        assert not Path(clause.source_ref).is_absolute()
        assert clause.title
        assert clause.text


def test_parse_contract_rejects_empty_contract(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.md"
    empty_file.write_text("# Policy with no clauses\n\nJust prose.\n", encoding="utf-8")

    with pytest.raises(ValueError, match="No clauses found"):
        load_contract_clauses(empty_file)


def test_parse_contract_rejects_duplicate_clause_ids(tmp_path: Path) -> None:
    dup_file = tmp_path / "dup.md"
    dup_file.write_text(
        "# Policy\n\n"
        "## Clause C-01 - First\n\nFirst body.\n\n"
        "## Clause C-01 - Duplicate\n\nSecond body.\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate clause_id"):
        load_contract_clauses(dup_file)


def test_parse_contract_rejects_malformed_clause_id_and_empty_body() -> None:
    with pytest.raises(ValueError, match="Invalid clause_id"):
        parse_contract_markdown("## Clause C-1 - Bad ID\n\nSome text.", source_ref="test.md")

    with pytest.raises(ValueError, match="empty body"):
        parse_contract_markdown("## Clause C-01 - Empty\n\n", source_ref="test.md")


# 2. Clause retrieval on real synthetic cases & metrics
def test_retrieval_on_four_synthetic_cases_and_metrics() -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    expected = _load_expected_citations()

    retrieved_by_claim: dict[str, list[str]] = {}

    for claim_id in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        store, errors = extract_claim_to_store(claim_id=claim_id, data_dir=DATA_DIR)
        assert errors == []
        assert store is not None

        if claim_id == "CLM-SYN-003":
            # Verify extraction-only store (neutral placeholders) does NOT retrieve C-04
            pre_fraud_ids = [rc.clause.clause_id for rc in retrieve_clauses(store, clauses)]
            assert "C-04" not in pre_fraud_ids

        # Enrich via the real blind fraud aggregator + consistency auditor pipeline
        store = enrich_store(store)

        retrieved = retrieve_clauses(store, clauses)
        retrieved_ids = [rc.clause.clause_id for rc in retrieved]
        retrieved_by_claim[claim_id] = retrieved_ids

        # Every retrieved clause must have existing trigger evidence IDs in the store
        for rc in retrieved:
            assert len(rc.trigger_evidence_ids) >= 1
            for ev_id in rc.trigger_evidence_ids:
                assert has_evidence_id(store, ev_id), (
                    f"{claim_id} {rc.clause.clause_id} cites missing evidence {ev_id}"
                )

        # required_clauses must be a subset of retrieved_clauses
        assert set(expected[claim_id]).issubset(set(retrieved_ids)), (
            f"{claim_id}: required {expected[claim_id]} not subset of retrieved {retrieved_ids}"
        )

    metrics = compute_retrieval_metrics(retrieved_by_claim, expected)
    report = format_retrieval_metrics(metrics)
    print("\n" + report)

    assert metrics.overall_recall == 1.0
    assert 0.0 < metrics.overall_precision <= 1.0
    by_case = {c.claim_id: c for c in metrics.cases}
    assert by_case["CLM-SYN-001"].retrieved == ["C-01", "C-05"]
    assert by_case["CLM-SYN-001"].extra == []
    assert "C-03" in by_case["CLM-SYN-002"].retrieved
    assert {"C-01", "C-04"}.issubset(set(by_case["CLM-SYN-003"].retrieved))
    assert "C-02" in by_case["CLM-SYN-004"].retrieved


def test_retrieval_on_sample_claim() -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    store, errors = extract_claim_to_store(SAMPLE_CLAIM_DIR, data_dir=DATA_DIR)
    assert errors == [] and store is not None

    retrieved = retrieve_clauses(store, clauses)
    retrieved_ids = [rc.clause.clause_id for rc in retrieved]
    assert retrieved_ids == ["C-01", "C-05"]
    for rc in retrieved:
        for ev_id in rc.trigger_evidence_ids:
            assert has_evidence_id(store, ev_id)


# 3. Decision model validators
def test_decision_model_valid_automatic_and_review_forms() -> None:
    auto_decision = Decision(
        claim_id="CLM-SYN-001",
        decision=DecisionOutcome.COVERED,
        route=Route.AUTOMATIC,
        fraud_score=0.12,
        fraud_signals=[],
        eligible_amount_eur=1550,
        citations=["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"],
        confidence=0.91,
        needs_human_review=False,
        explanation="Collision covered. Eligible amount is 1850 EUR minus 300 EUR deductible.",
    )
    assert auto_decision.needs_human_review is False

    review_decision = Decision(
        decision=DecisionOutcome.UNDETERMINED,
        route=Route.HUMAN_REVIEW,
        fraud_score=0.0,
        citations=["ev-form-attachments-declared", "C-03"],
        confidence=0.7,
        needs_human_review=True,
        explanation="Missing repair estimate requires human review under C-03.",
    )
    assert review_decision.needs_human_review is True


def test_decision_model_route_and_needs_human_review_consistency() -> None:
    with pytest.raises(ValidationError, match="needs_human_review=False"):
        Decision(
            decision=DecisionOutcome.COVERED,
            route=Route.AUTOMATIC,
            fraud_score=0.1,
            citations=["ev-form-incident-date", "C-01"],
            confidence=0.9,
            needs_human_review=True,
            explanation="Invalid combination.",
        )

    with pytest.raises(ValidationError, match="needs_human_review=True"):
        Decision(
            decision=DecisionOutcome.UNDETERMINED,
            route=Route.HUMAN_REVIEW,
            fraud_score=0.1,
            citations=["ev-form-attachments-declared", "C-03"],
            confidence=0.7,
            needs_human_review=False,
            explanation="Invalid combination.",
        )

    with pytest.raises(ValidationError, match="needs_human_review=True"):
        Decision(
            decision=DecisionOutcome.UNDETERMINED,
            route=Route.FRAUD_REVIEW,
            fraud_score=0.85,
            citations=["ev-form-declared-amount", "C-04"],
            confidence=0.8,
            needs_human_review=False,
            explanation="Invalid combination.",
        )


def test_decision_model_rejects_blank_explanation_and_out_of_range_scores() -> None:
    with pytest.raises(ValidationError):
        Decision(
            decision=DecisionOutcome.COVERED,
            route=Route.AUTOMATIC,
            fraud_score=0.1,
            citations=["ev-form-incident-date", "C-01"],
            confidence=0.9,
            needs_human_review=False,
            explanation="   ",
        )

    with pytest.raises(ValidationError):
        Decision(
            decision=DecisionOutcome.COVERED,
            route=Route.AUTOMATIC,
            fraud_score=1.5,
            citations=["ev-form-incident-date", "C-01"],
            confidence=0.9,
            needs_human_review=False,
            explanation="Out of range fraud score.",
        )


# 4. Citation validator tests
def test_classify_citation_namespaces() -> None:
    assert classify_citation("ev-form-incident-date") is CitationKind.EVIDENCE
    assert classify_citation("C-01") is CitationKind.CLAUSE
    assert classify_citation("C-1") is CitationKind.MALFORMED
    assert classify_citation("EV-01") is CitationKind.MALFORMED
    assert classify_citation("random") is CitationKind.MALFORMED


def test_validate_citations_valid_decision_passes() -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    store, _ = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert store is not None

    decision = Decision(
        claim_id="CLM-SYN-001",
        decision=DecisionOutcome.COVERED,
        route=Route.AUTOMATIC,
        fraud_score=0.12,
        eligible_amount_eur=1550,
        citations=["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"],
        confidence=0.91,
        needs_human_review=False,
        explanation="Collision covered with deductible applied.",
    )
    check = validate_decision_citations(decision, store, clauses)
    assert check.ok is True
    assert check.error_state is None
    assert check.messages == []


def test_validate_citations_rejects_all_invalid_cases() -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    store, _ = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert store is not None

    # Invented evidence ID
    res_fake_ev = validate_citations(["ev-form-fake", "C-01"], store, clauses, decision="covered")
    assert res_fake_ev.ok is False
    assert res_fake_ev.error_state is ErrorState.CITATION_INVALID
    assert res_fake_ev.unknown_evidence_ids == ["ev-form-fake"]

    # Invented clause ID
    res_fake_cl = validate_citations(
        ["ev-form-incident-date", "C-99"], store, clauses, decision="covered"
    )
    assert res_fake_cl.ok is False
    assert res_fake_cl.error_state is ErrorState.CITATION_INVALID
    assert res_fake_cl.unknown_clause_ids == ["C-99"]

    # Empty citation list
    res_empty = validate_citations([], store, clauses, decision="covered")
    assert res_empty.ok is False
    assert res_empty.error_state is ErrorState.CITATION_INVALID

    # Duplicate citations
    res_dup = validate_citations(
        ["ev-form-incident-date", "ev-form-incident-date", "C-01"],
        store,
        clauses,
        decision="covered",
    )
    assert res_dup.ok is False
    assert res_dup.error_state is ErrorState.CITATION_INVALID
    assert res_dup.duplicates == ["ev-form-incident-date"]

    # Malformed ID
    res_malformed = validate_citations(
        ["not-a-valid-id", "C-01"], store, clauses, decision="covered"
    )
    assert res_malformed.ok is False
    assert res_malformed.error_state is ErrorState.CITATION_INVALID
    assert res_malformed.malformed == ["not-a-valid-id"]

    # Valid contract clause NOT retrieved for CLM-SYN-001 (C-02 is mechanical failure)
    res_unsupported = validate_citations(
        ["ev-form-incident-date", "C-02"], store, clauses, decision="covered"
    )
    assert res_unsupported.ok is False
    assert res_unsupported.error_state is ErrorState.CITATION_INVALID
    assert res_unsupported.unsupported_clause_ids == ["C-02"]
    assert any("unsupported" in msg.lower() for msg in res_unsupported.messages)

    # Covered with only evidence and no clause
    res_no_clause = validate_citations(
        ["ev-form-incident-date", "ev-pdf-estimate-amount"],
        store,
        clauses,
        decision=DecisionOutcome.COVERED,
        route=Route.AUTOMATIC,
    )
    assert res_no_clause.ok is False
    assert res_no_clause.error_state is ErrorState.CITATION_INVALID
    assert any("clause" in msg.lower() for msg in res_no_clause.messages)

    # Human review with a single valid evidence passes
    res_review_ok = validate_citations(
        ["ev-form-attachments-declared"],
        store,
        clauses,
        decision=DecisionOutcome.UNDETERMINED,
        route=Route.HUMAN_REVIEW,
    )
    assert res_review_ok.ok is True
    assert res_review_ok.error_state is None


# 5. Blindness test: retrieval & citation validation work with ALL file I/O disabled
def test_blindness_retrieval_and_citation_validation_never_touch_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    raw_store, errors = extract_claim_to_store(claim_id="CLM-SYN-001", data_dir=DATA_DIR)
    assert errors == [] and raw_store is not None

    # Round-trip store through pure JSON to sever any path references
    store_json = raw_store.model_dump_json(exclude_none=True)
    detached_store = EvidenceStore.model_validate_json(store_json)

    def _forbid_io(*args: object, **kwargs: object) -> None:
        raise PermissionError("Raw files are unavailable to blind components")

    monkeypatch.setattr(builtins, "open", _forbid_io)
    monkeypatch.setattr(Path, "open", _forbid_io)
    monkeypatch.setattr(Path, "read_text", _forbid_io)
    monkeypatch.setattr(Path, "read_bytes", _forbid_io)

    retrieved = retrieve_clauses(detached_store, clauses)
    assert [rc.clause.clause_id for rc in retrieved] == ["C-01", "C-05"]

    decision = Decision(
        claim_id="CLM-SYN-001",
        decision=DecisionOutcome.COVERED,
        route=Route.AUTOMATIC,
        fraud_score=0.12,
        eligible_amount_eur=1550,
        citations=["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"],
        confidence=0.91,
        needs_human_review=False,
        explanation="Collision covered and deductible applied.",
    )
    check = validate_decision_citations(decision, detached_store, clauses, retrieved_clauses=retrieved)
    assert check.ok is True
    assert check.error_state is None
