"""Tests for form_agent, document_agent, evidence_builder, and raw-file boundaries."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from src.agents.document_agent import run_document_agent
from src.agents.form_agent import run_form_agent
from src.agents.models import AgentResult
from src.errors import ErrorState
from src.evidence_builder import build_evidence_store, extract_claim_to_store
from src.evidence_store import ConsistencyStatus, Evidence, EvidenceStore, SourceType
from src.input_validation import validate_claim, validate_claim_folder

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
SYNTHETIC_DIR = DATA_DIR / "synthetic-dataset"
SYNTHETIC_CLAIMS_PATH = SYNTHETIC_DIR / "claims.json"
SCHEMA_PATH = REPO_ROOT / "contracts" / "evidence-store.schema.json"


def _schema_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _evidence_by_id(store: EvidenceStore) -> dict[str, Evidence]:
    ids = [ev.evidence_id for ev in store.evidences]
    assert len(ids) == len(set(ids)), "evidence_ids must be unique"
    return {ev.evidence_id: ev for ev in store.evidences}


def _assert_store_conforms(store: EvidenceStore) -> None:
    validator = _schema_validator()
    serialized = store.model_dump(mode="json", exclude_none=True)
    validator.validate(serialized)
    EvidenceStore.model_validate(serialized)

    for ev in store.evidences:
        if ev.source_ref is not None:
            assert not Path(ev.source_ref).is_absolute(), f"Absolute source_ref: {ev.source_ref}"


# 1. Sample claim read-only
def test_extract_sample_claim_real_files() -> None:
    store, errors = extract_claim_to_store(SAMPLE_CLAIM_DIR, data_dir=DATA_DIR)
    assert errors == []
    assert store is not None
    _assert_store_conforms(store)

    by_id = _evidence_by_id(store)
    assert store.claim_id == "CLM-DEMO-001"
    assert by_id["ev-form-incident-date"].attributes == {"date": "2026-11-17"}
    assert by_id["ev-form-incident-date"].confidence == 1.0
    assert by_id["ev-form-incident-location"].attributes == {
        "location": "Parking public - zone A"
    }
    assert by_id["ev-form-declared-amount"].attributes == {"amount": 1850.0, "currency": "EUR"}
    assert by_id["ev-form-policy-id"].attributes == {"policy_id": "POL-SYN-001"}
    assert by_id["ev-form-policy-coverage"].attributes == {"coverage": ["dommages collision"]}
    assert by_id["ev-form-policy-deductible"].attributes == {"amount": 300.0, "currency": "EUR"}
    assert by_id["ev-form-attachments-declared"].attributes == {
        "declared_types": ["image", "image", "image", "pdf"],
        "declared_paths": [
            "damage-left-side.svg",
            "damage-front-bumper.svg",
            "damage-rear-view.svg",
            "repair-estimate.txt",
        ],
        "missing_files": [],
    }

    assert by_id["ev-pdf-estimate-amount"].attributes == {"amount": 1850.0, "currency": "EUR"}
    assert by_id["ev-pdf-estimate-amount"].confidence == 0.90
    assert by_id["ev-pdf-estimate-date"].attributes == {"date": "2026-11-18"}
    assert by_id["ev-pdf-estimate-date"].confidence == 0.90
    assert by_id["ev-pdf-estimate-reference"].attributes == {"reference": "DEV-001"}
    assert by_id["ev-pdf-estimate-reference"].confidence == 0.85
    assert by_id["ev-pdf-estimate-zone"].confidence == 0.80
    assert by_id["ev-pdf-estimate-vehicle"].confidence == 0.80

    assert store.fraud.score == 0.0
    assert store.fraud.signals == []
    assert store.consistency.status is ConsistencyStatus.AMBIGUOUS
    assert store.consistency.issues == ["Consistency checks not run yet."]


# 2. All 4 real synthetic cases read-only
@pytest.mark.parametrize(
    ("claim_id", "inc_date", "inc_type", "declared_amt", "deductible", "has_pdf"),
    [
        ("CLM-SYN-001", "2026-11-17", "collision", 1850.0, 300.0, True),
        ("CLM-SYN-002", "2026-11-20", "collision", 4200.0, 500.0, False),
        ("CLM-SYN-003", "2026-11-25", "collision", 9800.0, 750.0, True),
        ("CLM-SYN-004", "2026-11-28", "mechanical_failure", 3100.0, 0.0, True),
    ],
)
def test_extract_all_four_real_synthetic_cases(
    claim_id: str,
    inc_date: str,
    inc_type: str,
    declared_amt: float,
    deductible: float,
    has_pdf: bool,
) -> None:
    store, errors = extract_claim_to_store(claim_id=claim_id, data_dir=DATA_DIR)
    assert errors == []
    assert store is not None
    _assert_store_conforms(store)

    by_id = _evidence_by_id(store)
    assert store.claim_id == claim_id
    assert by_id["ev-form-incident-date"].attributes == {"date": inc_date}
    assert by_id["ev-form-incident-type"].attributes == {"incident_type": inc_type}
    assert by_id["ev-form-declared-amount"].attributes == {
        "amount": declared_amt,
        "currency": "EUR",
    }
    assert by_id["ev-form-policy-deductible"].attributes == {
        "amount": deductible,
        "currency": "EUR",
    }
    assert by_id["ev-form-reported-by"].attributes == {"reported_by": "policyholder"}

    if has_pdf:
        assert by_id["ev-pdf-estimate-amount"].attributes == {
            "amount": 1850.0,
            "currency": "EUR",
        }
        assert by_id["ev-pdf-estimate-date"].attributes == {"date": "2026-11-18"}
    else:
        assert not any(ev_id.startswith("ev-pdf-") for ev_id in by_id)


def test_clm_syn_002_inventory_has_no_pdf_and_no_pdf_evidences() -> None:
    store, errors = extract_claim_to_store(claim_id="CLM-SYN-002", data_dir=DATA_DIR)
    assert errors == []
    assert store is not None
    _assert_store_conforms(store)

    by_id = _evidence_by_id(store)
    inventory = by_id["ev-form-attachments-declared"]
    assert inventory.attributes is not None
    assert "pdf" not in inventory.attributes["declared_types"]
    assert "image" in inventory.attributes["declared_types"]
    assert inventory.attributes["missing_files"] == []
    assert "no pdf" in inventory.claim.lower()
    assert not any(ev_id.startswith("ev-pdf-") for ev_id in by_id)


def test_clm_syn_003_boundary_extractors_do_not_flag_contradictions() -> None:
    store, errors = extract_claim_to_store(claim_id="CLM-SYN-003", data_dir=DATA_DIR)
    assert errors == []
    assert store is not None
    _assert_store_conforms(store)

    by_id = _evidence_by_id(store)
    assert by_id["ev-form-declared-amount"].attributes == {"amount": 9800.0, "currency": "EUR"}
    assert by_id["ev-pdf-estimate-amount"].attributes == {"amount": 1850.0, "currency": "EUR"}
    assert by_id["ev-form-incident-date"].attributes == {"date": "2026-11-25"}
    assert by_id["ev-pdf-estimate-date"].attributes == {"date": "2026-11-18"}

    # Extractors must not judge contradictions or score fraud
    assert store.fraud.score == 0.0
    assert store.fraud.signals == []
    assert store.consistency.status is ConsistencyStatus.AMBIGUOUS
    assert store.consistency.issues == ["Consistency checks not run yet."]


def test_clm_syn_004_no_image_produces_valid_store() -> None:
    store, errors = extract_claim_to_store(claim_id="CLM-SYN-004", data_dir=DATA_DIR)
    assert errors == []
    assert store is not None
    _assert_store_conforms(store)

    by_id = _evidence_by_id(store)
    inventory = by_id["ev-form-attachments-declared"]
    assert inventory.attributes is not None
    assert "image" not in inventory.attributes["declared_types"]
    assert "pdf" in inventory.attributes["declared_types"]


def test_agent_source_files_are_always_relative() -> None:
    validation = validate_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-001",
        allowed_root=DATA_DIR,
    )
    assert validation.ok and validation.claim is not None

    form_res = run_form_agent(
        validation.claim,
        validation_result=validation,
        source_ref="synthetic-dataset/claims.json",
        policy_source_ref="synthetic-dataset/policies.json",
    )
    doc_res = run_document_agent(
        validation.claim,
        base_dir=SYNTHETIC_DIR,
        allowed_root=DATA_DIR,
    )

    for res in (form_res, doc_res):
        for src_file in res.source_files:
            assert not Path(src_file).is_absolute()
        for ev in res.evidences:
            if ev.source_ref is not None:
                assert not Path(ev.source_ref).is_absolute()


# 3. Perturbation tests in tmp_path
def _copy_sample_claim(tmp_path: Path, name: str) -> Path:
    dest = tmp_path / name
    shutil.copytree(SAMPLE_CLAIM_DIR, dest)
    return dest


def test_perturbation_deleted_estimate_in_sample_copy(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "missing-estimate")
    (copied / "repair-estimate.txt").unlink()

    validation = validate_claim_folder(copied)
    assert validation.ok is True
    assert validation.claim is not None
    assert validation.missing_files == ["repair-estimate.txt"]

    form_res = run_form_agent(validation.claim, validation_result=validation)
    doc_res = run_document_agent(validation.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is ErrorState.EXTRACTION_FAILED
    assert doc_res.evidences == []

    store = build_evidence_store(validation.claim, [form_res, doc_res])
    _assert_store_conforms(store)

    by_id = _evidence_by_id(store)
    assert by_id["ev-form-attachments-declared"].attributes is not None
    assert by_id["ev-form-attachments-declared"].attributes["missing_files"] == [
        "repair-estimate.txt"
    ]
    assert any(
        "document_agent: extraction_failed" in issue and "repair-estimate.txt" in issue
        for issue in store.consistency.issues
    )


def test_perturbation_empty_estimate_file(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "empty-estimate")
    val_before = validate_claim_folder(copied)
    assert val_before.claim is not None
    (copied / "repair-estimate.txt").write_bytes(b"")

    form_res = run_form_agent(val_before.claim, validation_result=val_before)
    doc_res = run_document_agent(val_before.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is ErrorState.LOW_QUALITY
    assert doc_res.evidences == []
    assert any("empty" in msg.lower() for msg in doc_res.messages)

    store = build_evidence_store(val_before.claim, [form_res, doc_res])
    _assert_store_conforms(store)
    assert any("document_agent: low_quality" in issue for issue in store.consistency.issues)


def test_perturbation_binary_garbage_estimate_file(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "binary-estimate")
    (copied / "repair-estimate.txt").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\xfdgarbage")

    validation = validate_claim_folder(copied)
    assert validation.ok and validation.claim is not None

    form_res = run_form_agent(validation.claim, validation_result=validation)
    doc_res = run_document_agent(validation.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is ErrorState.LOW_QUALITY
    assert doc_res.evidences == []

    store = build_evidence_store(validation.claim, [form_res, doc_res])
    _assert_store_conforms(store)
    assert any("document_agent: low_quality" in issue for issue in store.consistency.issues)


def test_perturbation_estimate_with_no_amount_keeps_partial_fields(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "no-amount")
    (copied / "repair-estimate.txt").write_text(
        "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
        "Reference: DEV-002\n"
        "Sous-total pieces: 900 EUR\n"
        "Date du devis: 2026-11-19\n",
        encoding="utf-8",
    )

    validation = validate_claim_folder(copied)
    assert validation.ok and validation.claim is not None

    form_res = run_form_agent(validation.claim, validation_result=validation)
    doc_res = run_document_agent(validation.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is ErrorState.EXTRACTION_FAILED
    doc_ids = {ev.evidence_id: ev for ev in doc_res.evidences}
    assert "ev-pdf-estimate-amount" not in doc_ids
    assert doc_ids["ev-pdf-estimate-date"].attributes == {"date": "2026-11-19"}
    assert doc_ids["ev-pdf-estimate-reference"].attributes == {"reference": "DEV-002"}

    store = build_evidence_store(validation.claim, [form_res, doc_res])
    _assert_store_conforms(store)
    assert any("document_agent: extraction_failed" in issue for issue in store.consistency.issues)


def test_perturbation_ambiguous_multiple_totals_rejected(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "ambiguous-amounts")
    (copied / "repair-estimate.txt").write_text(
        "Reference: DEV-003\n"
        "Montant total TTC: 1850 EUR\n"
        "Montant total TTC: 2400 EUR\n"
        "Date du devis: 2026-11-18\n",
        encoding="utf-8",
    )

    validation = validate_claim_folder(copied)
    assert validation.ok and validation.claim is not None

    form_res = run_form_agent(validation.claim, validation_result=validation)
    doc_res = run_document_agent(validation.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is ErrorState.EXTRACTION_FAILED
    assert any("ambiguous amounts" in msg.lower() for msg in doc_res.messages)
    doc_ids = {ev.evidence_id: ev for ev in doc_res.evidences}
    assert "ev-pdf-estimate-amount" not in doc_ids
    assert doc_ids["ev-pdf-estimate-date"].attributes == {"date": "2026-11-18"}
    assert doc_ids["ev-pdf-estimate-reference"].attributes == {"reference": "DEV-003"}

    store = build_evidence_store(validation.claim, [form_res, doc_res])
    _assert_store_conforms(store)
    assert any("ambiguous amounts" in issue.lower() for issue in store.consistency.issues)


def test_perturbation_changed_estimate_date_extracted(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "changed-date")
    (copied / "repair-estimate.txt").write_text(
        "Reference: DEV-001\n"
        "Montant total TTC: 1850 EUR\n"
        "Date du devis: 2026-12-01\n",
        encoding="utf-8",
    )

    validation = validate_claim_folder(copied)
    assert validation.ok and validation.claim is not None

    form_res = run_form_agent(validation.claim, validation_result=validation)
    doc_res = run_document_agent(validation.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is None
    doc_ids = {ev.evidence_id: ev for ev in doc_res.evidences}
    assert doc_ids["ev-pdf-estimate-date"].attributes == {"date": "2026-12-01"}

    store = build_evidence_store(validation.claim, [form_res, doc_res])
    _assert_store_conforms(store)


def test_perturbation_invalid_iso_date_not_emitted(tmp_path: Path) -> None:
    copied = _copy_sample_claim(tmp_path, "invalid-date")
    (copied / "repair-estimate.txt").write_text(
        "Reference: DEV-001\n"
        "Montant total TTC: 1850 EUR\n"
        "Date du devis: 2026-13-45\n",
        encoding="utf-8",
    )

    validation = validate_claim_folder(copied)
    assert validation.ok and validation.claim is not None

    form_res = run_form_agent(validation.claim, validation_result=validation)
    doc_res = run_document_agent(validation.claim, base_dir=copied, allowed_root=copied)

    assert doc_res.error_state is ErrorState.EXTRACTION_FAILED
    doc_ids = {ev.evidence_id: ev for ev in doc_res.evidences}
    assert "ev-pdf-estimate-date" not in doc_ids
    assert doc_ids["ev-pdf-estimate-amount"].attributes == {"amount": 1850.0, "currency": "EUR"}

    store = build_evidence_store(validation.claim, [form_res, doc_res])
    _assert_store_conforms(store)
    assert any("2026-13-45" in issue for issue in store.consistency.issues)


# 4. Duplicate evidence_id rejection
def test_builder_rejects_duplicate_evidence_ids() -> None:
    validation = validate_claim_folder(SAMPLE_CLAIM_DIR)
    assert validation.ok and validation.claim is not None

    dup_evidence = Evidence(
        evidence_id="ev-form-incident-date",
        source_type=SourceType.FORM,
        source_ref="claim.json",
        claim="Duplicate fact.",
        confidence=1.0,
    )
    res1 = AgentResult(agent_name="agent_a", evidences=[dup_evidence])
    res2 = AgentResult(agent_name="agent_b", evidences=[dup_evidence])

    with pytest.raises(ValueError, match="Duplicate evidence_id"):
        build_evidence_store(validation.claim, [res1, res2])


# 5. Grep-style raw-file boundary check
def test_no_raw_file_io_outside_agents_and_input_validation() -> None:
    src_dir = REPO_ROOT / "src"
    allowed_dir = (src_dir / "agents").resolve()
    # Only specialist agents, the input validator, and the static contract
    # reference-data loader (src/contract/clauses.py — never claim files)
    # are permitted to perform file I/O.
    allowed_files = {
        (src_dir / "input_validation.py").resolve(),
        (src_dir / "contract" / "clauses.py").resolve(),
    }
    forbidden_tokens = ("open(", "read_text", "read_bytes")

    violations: list[str] = []
    for py_file in sorted(src_dir.rglob("*.py")):
        resolved = py_file.resolve()
        if resolved in allowed_files or resolved.is_relative_to(allowed_dir):
            continue
        content = py_file.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            if token in content:
                violations.append(f"{py_file.relative_to(REPO_ROOT)} contains '{token}'")

    assert violations == [], f"Raw file I/O boundary violated: {violations}"
