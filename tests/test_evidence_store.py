"""Tests for the VeriClaim EvidenceStore Pydantic v2 models."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from src.evidence_store import (
    ConsistencyReport,
    ConsistencyStatus,
    Domain,
    Evidence,
    EvidenceStore,
    FraudAssessment,
    SourceType,
    has_evidence_id,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "contracts" / "evidence-store.schema.json"
SAMPLE_CLAIM_DIR = REPO_ROOT / "data" / "sample-claim"
 

def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def build_sample_claim_payload() -> dict[str, Any]:
    """Build a valid EvidenceStore payload from data/sample-claim/."""
    with (SAMPLE_CLAIM_DIR / "claim.json").open("r", encoding="utf-8") as fh:
        claim_form = json.load(fh)

    estimate_text = (SAMPLE_CLAIM_DIR / "repair-estimate.txt").read_text(encoding="utf-8")
    assert "DEV-001" in estimate_text
    assert "1850 EUR" in estimate_text

    return {
        "claim_id": claim_form["claim_id"],
        "domain": claim_form["domain"],
        "evidences": [
            {
                "evidence_id": "ev-form-incident-date",
                "source_type": "form",
                "source_ref": "data/sample-claim/claim.json",
                "claim": (
                    f"Incident declared on {claim_form['incident']['date']}: "
                    f"{claim_form['incident']['description']}"
                ),
                "confidence": 1.0,
                "attributes": {
                    "incident_date": claim_form["incident"]["date"],
                    "estimated_amount_eur": claim_form["incident"]["estimated_amount_eur"],
                    "deductible_eur": claim_form["policy"]["deductible_eur"],
                },
            },
            {
                "evidence_id": "ev-img-left-side-damage",
                "source_type": "image",
                "source_ref": "data/sample-claim/damage-left-side.svg",
                "claim": "Lateral impact damage detected on front-left door.",
                "confidence": 0.92,
                "attributes": {"zone": "front_left_door"},
            },
            {
                "evidence_id": "ev-img-front-bumper",
                "source_type": "image",
                "source_ref": "data/sample-claim/damage-front-bumper.svg",
                "claim": "Front bumper shows no notable damage.",
                "confidence": 0.95,
            },
            {
                "evidence_id": "ev-pdf-estimate-amount",
                "source_type": "pdf",
                "source_ref": "data/sample-claim/repair-estimate.txt",
                "claim": "Repair estimate DEV-001 totals 1850 EUR dated 2026-11-18.",
                "confidence": 0.98,
                "attributes": {
                    "reference": "DEV-001",
                    "total_eur": 1850,
                    "estimate_date": "2026-11-18",
                },
            },
        ],
        "fraud": {
            "score": 0.12,
            "signals": [],
        },
        "consistency": {
            "status": "consistent",
            "issues": [],
        },
    }


# (a) Valid EvidenceStore built from the sample claim passes
def test_valid_evidence_store_from_sample_claim() -> None:
    payload = build_sample_claim_payload()
    store = EvidenceStore.model_validate(payload)

    assert store.claim_id == "CLM-DEMO-001"
    assert store.domain is Domain.AUTO
    assert len(store.evidences) == 4
    assert store.evidences[0].source_type is SourceType.FORM
    assert store.evidences[2].attributes is None
    assert store.fraud.score == 0.12
    assert store.fraud.signals == []
    assert store.consistency.status is ConsistencyStatus.CONSISTENT
    assert store.consistency.issues == []


def test_has_evidence_id_helper() -> None:
    store = EvidenceStore.model_validate(build_sample_claim_payload())

    assert has_evidence_id(store, "ev-form-incident-date") is True
    assert has_evidence_id(store, "ev-pdf-estimate-amount") is True
    assert has_evidence_id(store, "ev-does-not-exist") is False
    assert has_evidence_id(store, "C-01") is False


# (b) An object missing a required field is rejected
@pytest.mark.parametrize(
    "missing_field",
    ["claim_id", "domain", "evidences", "fraud", "consistency"],
)
def test_missing_top_level_required_field_rejected(missing_field: str) -> None:
    payload = build_sample_claim_payload()
    del payload[missing_field]

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


@pytest.mark.parametrize(
    "missing_field",
    ["evidence_id", "source_type", "claim", "confidence"],
)
def test_missing_evidence_required_field_rejected(missing_field: str) -> None:
    payload = build_sample_claim_payload()
    del payload["evidences"][0][missing_field]

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


@pytest.mark.parametrize("missing_field", ["score", "signals"])
def test_missing_fraud_required_field_rejected(missing_field: str) -> None:
    payload = build_sample_claim_payload()
    del payload["fraud"][missing_field]

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


@pytest.mark.parametrize("missing_field", ["status", "issues"])
def test_missing_consistency_required_field_rejected(missing_field: str) -> None:
    payload = build_sample_claim_payload()
    del payload["consistency"][missing_field]

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


# (c) Invalid enum values, pattern/range constraints, and extra fields are rejected
def test_invalid_domain_enum_rejected() -> None:
    payload = build_sample_claim_payload()
    payload["domain"] = "home"

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


def test_invalid_source_type_enum_rejected() -> None:
    payload = build_sample_claim_payload()
    payload["evidences"][0]["source_type"] = "video"

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


def test_invalid_consistency_status_enum_rejected() -> None:
    payload = build_sample_claim_payload()
    payload["consistency"]["status"] = "unknown"

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


@pytest.mark.parametrize("bad_id", ["C-01", "EV-123", "ev_form_1", "ev-", "form-1"])
def test_invalid_evidence_id_pattern_rejected(bad_id: str) -> None:
    payload = build_sample_claim_payload()
    payload["evidences"][0]["evidence_id"] = bad_id

    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


@pytest.mark.parametrize("bad_value", [-0.01, 1.01])
def test_out_of_range_confidence_and_fraud_score_rejected(bad_value: float) -> None:
    payload = build_sample_claim_payload()
    payload["evidences"][0]["confidence"] = bad_value
    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)

    payload2 = build_sample_claim_payload()
    payload2["fraud"]["score"] = bad_value
    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload2)


def test_extra_fields_forbidden_on_all_models() -> None:
    with pytest.raises(ValidationError):
        Evidence(
            evidence_id="ev-test-1",
            source_type=SourceType.FORM,
            claim="Declared date",
            confidence=0.9,
            unexpected="nope",
        )

    with pytest.raises(ValidationError):
        FraudAssessment(score=0.1, signals=[], unexpected="nope")

    with pytest.raises(ValidationError):
        ConsistencyReport(status=ConsistencyStatus.CONSISTENT, issues=[], unexpected="nope")

    payload = build_sample_claim_payload()
    payload["unexpected"] = "nope"
    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(payload)


# (d) Models validate against contracts/evidence-store.schema.json itself
def test_models_validate_against_json_schema_file() -> None:
    schema = load_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)

    # Full sample-claim store
    store = EvidenceStore.model_validate(build_sample_claim_payload())
    serialized = store.model_dump(mode="json", exclude_none=True)
    validator.validate(serialized)

    # Minimal store with optional fields (source_ref, attributes) omitted
    minimal = EvidenceStore(
        claim_id="CLM-MIN-001",
        domain=Domain.AUTO,
        evidences=[
            Evidence(
                evidence_id="ev-form-minimal",
                source_type=SourceType.FORM,
                claim="Minimal claim fact.",
                confidence=0.5,
            )
        ],
        fraud=FraudAssessment(score=0.0, signals=[]),
        consistency=ConsistencyReport(status=ConsistencyStatus.CONSISTENT, issues=[]),
    )
    validator.validate(minimal.model_dump(mode="json", exclude_none=True))


def test_invalid_payloads_rejected_by_both_pydantic_and_json_schema() -> None:
    schema = load_schema()
    validator = Draft202012Validator(schema)

    bad_enum = copy.deepcopy(build_sample_claim_payload())
    bad_enum["consistency"]["status"] = "invalid_status"
    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(bad_enum)
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad_enum)

    missing_required = copy.deepcopy(build_sample_claim_payload())
    del missing_required["claim_id"]
    with pytest.raises(ValidationError):
        EvidenceStore.model_validate(missing_required)
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(missing_required)
