"""Tests for deterministic input validation of VeriClaim dossiers."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from src.errors import ErrorState
from src.evidence_store import Domain, SourceType
from src.input_validation import (
    load_claim_record,
    validate_claim,
    validate_claim_folder,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
SYNTHETIC_CLAIMS_PATH = DATA_DIR / "synthetic-dataset" / "claims.json"


def _write_claim_folder(
    folder: Path,
    claim_data: dict[str, Any],
    files: dict[str, bytes] | None = None,
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "claim.json").write_text(json.dumps(claim_data), encoding="utf-8")
    for rel_path, content in (files or {}).items():
        target = folder / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return folder


def _minimal_valid_claim_dict() -> dict[str, Any]:
    return {
        "claim_id": "CLM-TEST-001",
        "domain": "auto",
        "incident": {
            "date": "2026-11-17",
            "description": "Minor bumper scratch.",
        },
        "policy": {
            "policy_id": "POL-TEST-001",
            "coverage": "collision_damage",
            "deductible_eur": 300,
        },
        "attachments": [
            {"type": "image", "path": "photo.svg"},
        ],
    }


# 1. Valid real sample claim (read-only)
def test_valid_sample_claim_folder() -> None:
    result = validate_claim_folder(SAMPLE_CLAIM_DIR)

    assert result.ok is True
    assert result.error_state is None
    assert result.problems == []
    assert result.missing_files == []
    assert result.claim is not None
    assert result.claim.claim_id == "CLM-DEMO-001"
    assert result.claim.domain is Domain.AUTO
    assert result.claim.policy is not None
    assert result.claim.policy.policy_id == "POL-SYN-001"
    assert result.claim.policy.coverage == ["dommages collision"]
    assert result.claim.estimated_amount_eur == 1850
    assert len(result.claim.attachments) == 4


# 2. All 4 synthetic cases validated against the REAL files (read-only, no copy)
@pytest.mark.parametrize(
    ("claim_id", "expected_policy_id", "expected_types"),
    [
        ("CLM-SYN-001", "POL-SYN-AUTO-001", [SourceType.IMAGE, SourceType.PDF]),
        ("CLM-SYN-002", "POL-SYN-AUTO-002", [SourceType.IMAGE]),
        ("CLM-SYN-003", "POL-SYN-AUTO-003", [SourceType.IMAGE, SourceType.PDF]),
        ("CLM-SYN-004", "POL-SYN-AUTO-004", [SourceType.PDF]),
    ],
)
def test_all_four_real_synthetic_cases_accepted(
    claim_id: str,
    expected_policy_id: str,
    expected_types: list[SourceType],
) -> None:
    result = validate_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id=claim_id,
        allowed_root=DATA_DIR,
    )

    assert result.ok is True
    assert result.error_state is None
    assert result.problems == []
    assert result.missing_files == []
    assert result.claim is not None
    assert result.claim.claim_id == claim_id
    assert result.claim.policy_id == expected_policy_id
    assert result.claim.policy is not None
    assert result.claim.policy.policy_id == expected_policy_id
    assert [att.type for att in result.claim.attachments] == expected_types


def test_clm_syn_002_and_004_not_rejected_as_invalid_input() -> None:
    res_002 = validate_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-002",
        allowed_root=DATA_DIR,
    )
    res_004 = validate_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-004",
        allowed_root=DATA_DIR,
    )

    assert res_002.ok is True
    assert res_002.error_state is None
    assert res_004.ok is True
    assert res_004.error_state is None


def test_load_claim_record_normalizes_both_shapes() -> None:
    sample_claim = load_claim_record(SAMPLE_CLAIM_DIR)
    synthetic_claim = load_claim_record(SYNTHETIC_CLAIMS_PATH, claim_id="CLM-SYN-001")

    assert sample_claim.claim_id == "CLM-DEMO-001"
    assert sample_claim.policy is not None
    assert sample_claim.attachments[3].type is SourceType.PDF

    assert synthetic_claim.claim_id == "CLM-SYN-001"
    assert synthetic_claim.policy is not None
    assert synthetic_claim.policy.deductible_eur == 300
    assert synthetic_claim.attachments[0].type is SourceType.IMAGE
    assert synthetic_claim.attachments[1].type is SourceType.PDF


# 3. Path safety: "../sample-claim/..." accepted with allowed_root=data/ and rejected with default root
def test_relative_parent_path_accepted_with_data_root_and_rejected_with_default_root() -> None:
    with_data_root = validate_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-001",
        allowed_root=DATA_DIR,
    )
    with_default_root = validate_claim(
        SYNTHETIC_CLAIMS_PATH,
        claim_id="CLM-SYN-001",
    )

    assert with_data_root.ok is True
    assert with_data_root.error_state is None

    assert with_default_root.ok is False
    assert with_default_root.error_state is ErrorState.INVALID_INPUT
    assert with_default_root.claim is None
    assert any("escapes allowed root" in msg for msg in with_default_root.problems)


# 4. Missing declared file on disk (partial vs all missing)
def test_deleted_declared_file_in_sample_copy_reports_missing_files(tmp_path: Path) -> None:
    copied = tmp_path / "sample-claim"
    shutil.copytree(SAMPLE_CLAIM_DIR, copied)
    (copied / "repair-estimate.txt").unlink()

    result = validate_claim_folder(copied)

    assert result.ok is True
    assert result.error_state is None
    assert result.claim is not None
    assert result.missing_files == ["repair-estimate.txt"]
    assert any("repair-estimate.txt" in msg for msg in result.problems)


def test_all_declared_attachments_missing_rejected_as_invalid_input(tmp_path: Path) -> None:
    folder = _write_claim_folder(tmp_path / "all-missing", _minimal_valid_claim_dict())

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None
    assert result.missing_files == ["photo.svg"]
    assert any("nothing to analyze" in msg.lower() for msg in result.problems)


def test_empty_attachments_list_rejected_as_invalid_input(tmp_path: Path) -> None:
    claim = _minimal_valid_claim_dict()
    claim["attachments"] = []
    folder = _write_claim_folder(tmp_path / "no-attachments", claim)

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


# 5. Rejection tests using tmp_path
def test_nonexistent_folder_rejected(tmp_path: Path) -> None:
    result = validate_claim_folder(tmp_path / "does-not-exist")

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None
    assert result.problems


def test_file_path_instead_of_folder_rejected(tmp_path: Path) -> None:
    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("hello", encoding="utf-8")

    result = validate_claim_folder(not_a_dir)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_missing_claim_json_rejected(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty-claim"
    empty_dir.mkdir()

    result = validate_claim_folder(empty_dir)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_invalid_json_rejected(tmp_path: Path) -> None:
    folder = tmp_path / "bad-json"
    folder.mkdir()
    (folder / "claim.json").write_text("{not valid json", encoding="utf-8")

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


@pytest.mark.parametrize("missing_field", ["claim_id", "incident", "policy", "attachments"])
def test_missing_required_field_rejected(tmp_path: Path, missing_field: str) -> None:
    claim = _minimal_valid_claim_dict()
    del claim[missing_field]
    folder = _write_claim_folder(
        tmp_path / f"missing-{missing_field}",
        claim,
        files={"photo.svg": b"<svg/>"},
    )

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_extra_field_forbidden_rejected(tmp_path: Path) -> None:
    claim = _minimal_valid_claim_dict()
    claim["unexpected_extra_key"] = "forbidden"
    folder = _write_claim_folder(
        tmp_path / "extra-key",
        claim,
        files={"photo.svg": b"<svg/>"},
    )

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_unsupported_attachment_type_rejected(tmp_path: Path) -> None:
    claim = _minimal_valid_claim_dict()
    claim["attachments"] = [{"type": "video", "path": "clip.mp4"}]
    folder = _write_claim_folder(
        tmp_path / "bad-type",
        claim,
        files={"clip.mp4": b"fake video bytes"},
    )

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_unknown_string_attachment_extension_rejected(tmp_path: Path) -> None:
    claim = _minimal_valid_claim_dict()
    claim["attachments"] = ["archive.zip"]
    folder = _write_claim_folder(
        tmp_path / "bad-ext",
        claim,
        files={"archive.zip": b"PK\x03\x04"},
    )

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None
    assert any(".zip" in msg for msg in result.problems)


@pytest.mark.parametrize("bad_path", ["/etc/passwd", "../../outside.txt"])
def test_path_traversal_rejected(tmp_path: Path, bad_path: str) -> None:
    claim = _minimal_valid_claim_dict()
    claim["attachments"] = [{"type": "pdf", "path": bad_path}]
    folder = _write_claim_folder(tmp_path / "traversal", claim)

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_symlink_escaping_allowed_root_rejected(tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("sensitive", encoding="utf-8")

    claim = _minimal_valid_claim_dict()
    claim["attachments"] = [{"type": "pdf", "path": "link.txt"}]
    folder = _write_claim_folder(tmp_path / "symlink-escape", claim)
    (folder / "link.txt").symlink_to(outside)

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_empty_attachment_file_rejected(tmp_path: Path) -> None:
    folder = _write_claim_folder(
        tmp_path / "empty-file",
        _minimal_valid_claim_dict(),
        files={"photo.svg": b""},
    )

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None
    assert any("empty" in msg.lower() for msg in result.problems)


def test_empty_claim_json_rejected(tmp_path: Path) -> None:
    folder = tmp_path / "empty-json"
    folder.mkdir()
    (folder / "claim.json").write_bytes(b"")

    result = validate_claim_folder(folder)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None


def test_oversized_attachment_file_rejected(tmp_path: Path) -> None:
    folder = _write_claim_folder(
        tmp_path / "oversized",
        _minimal_valid_claim_dict(),
        files={"photo.svg": b"x" * 1024},
    )

    result = validate_claim_folder(folder, max_file_size_bytes=512)

    assert result.ok is False
    assert result.error_state is ErrorState.INVALID_INPUT
    assert result.claim is None
    assert any("size limit" in msg.lower() for msg in result.problems)
