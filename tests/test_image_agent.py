"""Tests for the deterministic synthetic-SVG image specialist (src/agents/image_agent.py)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from src.agents.image_agent import (
    DAMAGE_STATE_CONFIDENCE,
    INTACT_KEYWORDS_FR,
    LABEL_CONFIDENCE,
    UNKNOWN_CONFIDENCE,
    ZONE_KEYWORDS_FR,
    run_image_agent,
)
from src.errors import ErrorState
from src.evidence_builder import extract_claim_to_store
from src.evidence_store import EvidenceStore, SourceType
from src.input_validation import validate_claim_folder
from src.orchestrator import PipelineStatus, run_claim

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
SYNTHETIC_CLAIMS_PATH = DATA_DIR / "synthetic-dataset" / "claims.json"
SCHEMA_PATH = REPO_ROOT / "contracts" / "evidence-store.schema.json"


def _schema_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _make_claim_folder(
    tmp_path: Path,
    name: str,
    attachments: list[dict[str, str]],
    files: dict[str, bytes],
) -> Path:
    folder = tmp_path / name
    folder.mkdir(parents=True, exist_ok=True)
    claim_payload: dict[str, Any] = {
        "claim_id": f"CLM-{name.upper()}",
        "domain": "auto",
        "incident": {
            "date": "2026-11-17",
            "type": "collision",
            "description": "Lateral impact while parking.",
            "estimated_amount_eur": 1850,
        },
        "policy": {
            "policy_id": "POL-IMG-TEST",
            "product": "auto-premium",
            "effective_from": "2026-01-01",
            "effective_to": "2026-12-31",
            "coverage": ["collision_damage"],
            "deductible_eur": 300,
        },
        "attachments": attachments,
    }
    (folder / "claim.json").write_text(json.dumps(claim_payload), encoding="utf-8")
    for rel, content in files.items():
        (folder / rel).write_bytes(content)
    return folder


# 1. Real synthetic cases & sample claim exact SVG extraction
def test_image_extraction_on_four_real_synthetic_cases_and_sample_claim() -> None:
    validator = _schema_validator()

    # CLM-SYN-001: damage-left-side.svg
    res_001 = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-001", allowed_root=DATA_DIR)
    assert res_001.evidence_store is not None
    validator.validate(res_001.evidence_store.model_dump(mode="json", exclude_none=True))
    ev1 = {e.evidence_id: e for e in res_001.evidence_store.evidences}
    assert ev1["ev-img-1-zone"].source_type is SourceType.IMAGE
    assert ev1["ev-img-1-zone"].confidence == LABEL_CONFIDENCE
    assert ev1["ev-img-1-zone"].attributes == {
        "zone_label": "portiere avant gauche",
        "canonical_zone": "left_side",
    }
    assert ev1["ev-img-1-damage-state"].confidence == DAMAGE_STATE_CONFIDENCE
    assert ev1["ev-img-1-damage-state"].attributes == {
        "damage_state": "damage_detected",
        "damage_detected": True,
        "has_red_marker": True,
    }
    assert ev1["ev-img-inventory"].attributes == {
        "images_declared": 1,
        "images_parsed": 1,
        "images_with_damage": 1,
        "images_intact": 0,
        "images_unknown": 0,
    }

    # CLM-SYN-002: damage-front-bumper.svg (intact!)
    res_002 = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-002", allowed_root=DATA_DIR)
    assert res_002.evidence_store is not None
    validator.validate(res_002.evidence_store.model_dump(mode="json", exclude_none=True))
    ev2 = {e.evidence_id: e for e in res_002.evidence_store.evidences}
    assert ev2["ev-img-1-zone"].attributes == {
        "zone_label": "Pare-chocs avant",
        "canonical_zone": "front_bumper",
    }
    assert ev2["ev-img-1-damage-state"].attributes == {
        "damage_state": "intact",
        "damage_detected": False,
        "has_red_marker": False,
    }

    # CLM-SYN-003: damage-left-side.svg
    res_003 = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-003", allowed_root=DATA_DIR)
    assert res_003.evidence_store is not None
    ev3 = {e.evidence_id: e for e in res_003.evidence_store.evidences}
    assert ev3["ev-img-1-damage-state"].attributes["damage_state"] == "damage_detected"

    # CLM-SYN-004: 0 images -> no ev-img-* evidence and no crash
    res_004 = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-004", allowed_root=DATA_DIR)
    assert res_004.evidence_store is not None
    assert not any(e.evidence_id.startswith("ev-img-") for e in res_004.evidence_store.evidences)

    # Sample claim CLM-DEMO-001: 3 SVGs (1 damaged + 2 intact)
    res_demo = run_claim(SAMPLE_CLAIM_DIR)
    assert res_demo.evidence_store is not None
    validator.validate(res_demo.evidence_store.model_dump(mode="json", exclude_none=True))
    ev_demo = {e.evidence_id: e for e in res_demo.evidence_store.evidences}
    assert ev_demo["ev-img-1-zone"].attributes["canonical_zone"] == "left_side"
    assert ev_demo["ev-img-1-damage-state"].attributes["damage_state"] == "damage_detected"
    assert ev_demo["ev-img-2-zone"].attributes["canonical_zone"] == "front_bumper"
    assert ev_demo["ev-img-2-damage-state"].attributes["damage_state"] == "intact"
    assert ev_demo["ev-img-3-zone"].attributes["canonical_zone"] == "rear"
    assert ev_demo["ev-img-3-damage-state"].attributes["damage_state"] == "intact"
    assert ev_demo["ev-img-inventory"].attributes == {
        "images_declared": 3,
        "images_parsed": 3,
        "images_with_damage": 1,
        "images_intact": 2,
        "images_unknown": 0,
    }


# 2. Extraction chain parity: run_claim vs extract_claim_to_store
def test_run_claim_and_extract_claim_to_store_produce_identical_evidence_ids() -> None:
    # Sample claim
    ext_demo, errs_demo = extract_claim_to_store(SAMPLE_CLAIM_DIR, data_dir=DATA_DIR)
    run_demo = run_claim(SAMPLE_CLAIM_DIR)
    assert not errs_demo and ext_demo is not None and run_demo.evidence_store is not None
    assert sorted(e.evidence_id for e in ext_demo.evidences) == sorted(
        e.evidence_id for e in run_demo.evidence_store.evidences
    )

    # All 4 synthetic cases
    for claim_id in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        ext_store, errs = extract_claim_to_store(claim_id=claim_id, data_dir=DATA_DIR)
        run_res = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id=claim_id, allowed_root=DATA_DIR)
        assert not errs and ext_store is not None and run_res.evidence_store is not None
        ext_ids = sorted(e.evidence_id for e in ext_store.evidences)
        run_ids = sorted(e.evidence_id for e in run_res.evidence_store.evidences)
        assert ext_ids == run_ids, f"Chain drift detected on {claim_id}: {ext_ids} vs {run_ids}"


# 3. Content, NOT filenames: swapped filenames still extract from SVG content
def test_zone_and_damage_state_follow_svg_content_not_filenames(tmp_path: Path) -> None:
    intact_bumper_bytes = (SAMPLE_CLAIM_DIR / "damage-front-bumper.svg").read_bytes()
    damaged_left_bytes = (SAMPLE_CLAIM_DIR / "damage-left-side.svg").read_bytes()
    estimate_bytes = (SAMPLE_CLAIM_DIR / "repair-estimate.txt").read_bytes()

    folder = _make_claim_folder(
        tmp_path,
        "swapped-names",
        attachments=[
            {"type": "image", "path": "damage-left-side.svg"},  # actually intact front bumper!
            {"type": "image", "path": "front-bumper.svg"},      # actually damaged left side!
            {"type": "pdf", "path": "repair-estimate.txt"},
        ],
        files={
            "damage-left-side.svg": intact_bumper_bytes,
            "front-bumper.svg": damaged_left_bytes,
            "repair-estimate.txt": estimate_bytes,
        },
    )

    val = validate_claim_folder(folder)
    assert val.ok and val.claim is not None
    res = run_image_agent(val.claim, val, base_dir=folder, allowed_root=folder)
    assert res.error_state is None
    by_id = {e.evidence_id: e for e in res.evidences}

    # Image 1 is named "damage-left-side.svg" but contains intact front bumper
    assert by_id["ev-img-1-zone"].attributes["canonical_zone"] == "front_bumper"
    assert by_id["ev-img-1-damage-state"].attributes["damage_state"] == "intact"
    assert by_id["ev-img-1-damage-state"].attributes["damage_detected"] is False

    # Image 2 is named "front-bumper.svg" but contains damaged left side
    assert by_id["ev-img-2-zone"].attributes["canonical_zone"] == "left_side"
    assert by_id["ev-img-2-damage-state"].attributes["damage_state"] == "damage_detected"
    assert by_id["ev-img-2-damage-state"].attributes["damage_detected"] is True


# 4. Damage-state unknown rule (neither red dashed marker nor intact wording -> unknown, conf 0.50)
def test_svg_without_marker_or_intact_wording_yields_unknown_at_0_50(tmp_path: Path) -> None:
    ambiguous_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        b"<title>Photo neutre</title>"
        b"<desc>Vehicule stationne.</desc>"
        b'<rect width="100" height="100" fill="#eeeeee"/>'
        b"<text>Vue generale</text>"
        b"</svg>"
    )
    folder = _make_claim_folder(
        tmp_path,
        "unknown-state",
        attachments=[
            {"type": "image", "path": "neutral.svg"},
            {"type": "pdf", "path": "repair-estimate.txt"},
        ],
        files={
            "neutral.svg": ambiguous_svg,
            "repair-estimate.txt": (SAMPLE_CLAIM_DIR / "repair-estimate.txt").read_bytes(),
        },
    )

    val = validate_claim_folder(folder)
    assert val.ok and val.claim is not None
    res = run_image_agent(val.claim, val, base_dir=folder, allowed_root=folder)
    assert res.error_state is None
    by_id = {e.evidence_id: e for e in res.evidences}

    state_ev = by_id["ev-img-1-damage-state"]
    assert state_ev.attributes == {
        "damage_state": "unknown",
        "damage_detected": None,
        "has_red_marker": False,
    }
    assert state_ev.confidence == UNKNOWN_CONFIDENCE == 0.50


def test_explicit_french_keyword_lists_present() -> None:
    assert "aucun dommage notable" in INTACT_KEYWORDS_FR
    assert "intact" in INTACT_KEYWORDS_FR
    assert "left_side" in ZONE_KEYWORDS_FR
    assert "front_bumper" in ZONE_KEYWORDS_FR
    assert "rear" in ZONE_KEYWORDS_FR


# 5. Security & perturbation tests: corrupted, empty, oversized, DOCTYPE/ENTITY, raster .png/.jpg
def test_corrupted_svg_returns_low_quality_without_raising(tmp_path: Path) -> None:
    folder = _make_claim_folder(
        tmp_path,
        "corrupted-svg",
        attachments=[
            {"type": "image", "path": "broken.svg"},
            {"type": "pdf", "path": "repair-estimate.txt"},
        ],
        files={
            "broken.svg": b"<svg><title>Broken</svg>",
            "repair-estimate.txt": (SAMPLE_CLAIM_DIR / "repair-estimate.txt").read_bytes(),
        },
    )
    res = run_claim(folder)
    assert res.status is PipelineStatus.HUMAN_REVIEW
    assert res.error_state is ErrorState.LOW_QUALITY


def test_empty_svg_returns_low_quality_in_image_agent(tmp_path: Path) -> None:
    folder = _make_claim_folder(
        tmp_path,
        "empty-svg",
        attachments=[{"type": "image", "path": "empty.svg"}],
        files={"empty.svg": b"<svg/>"},
    )
    val = validate_claim_folder(folder)
    assert val.ok and val.claim is not None
    (folder / "empty.svg").write_bytes(b"")

    res = run_image_agent(val.claim, val, base_dir=folder, allowed_root=folder)
    assert res.error_state is ErrorState.LOW_QUALITY
    assert res.evidences == []
    assert any("empty" in m.lower() for m in res.messages)


def test_oversized_svg_rejected_via_stat_before_reading(tmp_path: Path) -> None:
    folder = _make_claim_folder(
        tmp_path,
        "big-svg",
        attachments=[{"type": "image", "path": "big.svg"}],
        files={"big.svg": b"<svg>" + b" " * 2048 + b"</svg>"},
    )
    val = validate_claim_folder(folder)
    assert val.ok and val.claim is not None

    res = run_image_agent(val.claim, val, base_dir=folder, allowed_root=folder, max_svg_bytes=512)
    assert res.error_state is ErrorState.LOW_QUALITY
    assert res.evidences == []
    assert any("size limit" in m.lower() for m in res.messages)


@pytest.mark.parametrize(
    "unsafe_payload",
    [
        b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg>&xxe;</svg>',
        b'<!doctype svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://example.com/svg.dtd"><svg/>',
        b'<!entity lol "lol"><svg><title>&lol;</title></svg>',
    ],
)
def test_svg_with_doctype_or_entity_refused_safely(tmp_path: Path, unsafe_payload: bytes) -> None:
    folder = _make_claim_folder(
        tmp_path,
        "unsafe-xml",
        attachments=[
            {"type": "image", "path": "unsafe.svg"},
            {"type": "pdf", "path": "repair-estimate.txt"},
        ],
        files={
            "unsafe.svg": unsafe_payload,
            "repair-estimate.txt": (SAMPLE_CLAIM_DIR / "repair-estimate.txt").read_bytes(),
        },
    )

    val = validate_claim_folder(folder)
    assert val.ok and val.claim is not None
    res = run_image_agent(val.claim, val, base_dir=folder, allowed_root=folder)
    assert res.error_state is ErrorState.LOW_QUALITY
    assert res.evidences == []
    assert any("doctype" in m.lower() or "entity" in m.lower() for m in res.messages)

    pipe = run_claim(folder)
    assert pipe.status is PipelineStatus.HUMAN_REVIEW
    assert pipe.error_state is ErrorState.LOW_QUALITY


@pytest.mark.parametrize("raster_name", ["photo.png", "photo.jpg"])
def test_unsupported_raster_image_returns_extraction_failed_and_human_review(
    tmp_path: Path,
    raster_name: str,
) -> None:
    folder = _make_claim_folder(
        tmp_path,
        f"raster-{raster_name}",
        attachments=[
            {"type": "image", "path": raster_name},
            {"type": "pdf", "path": "repair-estimate.txt"},
        ],
        files={
            raster_name: b"\x89PNG\r\n\x1a\nfake-raster-bytes",
            "repair-estimate.txt": (SAMPLE_CLAIM_DIR / "repair-estimate.txt").read_bytes(),
        },
    )

    val = validate_claim_folder(folder)
    assert val.ok and val.claim is not None
    agent_res = run_image_agent(val.claim, val, base_dir=folder, allowed_root=folder)
    assert agent_res.error_state is ErrorState.EXTRACTION_FAILED
    assert agent_res.evidences == []
    assert any("raster" in m.lower() for m in agent_res.messages)

    pipe = run_claim(folder)
    assert pipe.status is PipelineStatus.HUMAN_REVIEW
    assert pipe.error_state is ErrorState.EXTRACTION_FAILED
    assert pipe.requires_manual_handling is True


def test_image_agent_source_refs_are_always_relative() -> None:
    res = run_claim(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-001", allowed_root=DATA_DIR)
    assert res.evidence_store is not None
    for ev in res.evidence_store.evidences:
        if ev.source_ref is not None:
            assert not Path(ev.source_ref).is_absolute()
