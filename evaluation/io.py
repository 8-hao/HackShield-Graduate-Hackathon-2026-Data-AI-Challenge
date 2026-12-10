"""Read/write helpers and SHA-256 integrity checks for evaluation labels and cases.

This module lives under `evaluation/` (outside `src/`) so no production pipeline
module can import it and raw-file I/O boundaries inside `src/` remain intact.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EVALUATION_DIR = REPO_ROOT / "evaluation"
DEFAULT_LABELS_JSON = DEFAULT_EVALUATION_DIR / "test_labels.json"
DEFAULT_LABELS_CSV = DEFAULT_EVALUATION_DIR / "test_labels.csv"
DEFAULT_LABELS_MD = DEFAULT_EVALUATION_DIR / "test_labels.md"


class ExpectedExtractedFields(BaseModel):
    """Ground-truth extractable field values known from the case generator."""

    model_config = ConfigDict(extra="forbid")

    declared_amount_eur: float | None = None
    incident_date: str | None = None
    incident_type: str | None = None
    estimate_amount_eur: float | None = None
    estimate_date: str | None = None
    image_zones: list[str] = Field(default_factory=list)
    image_damage_states: list[str] = Field(default_factory=list)


class EvalCaseLabel(BaseModel):
    """Single pre-committed evaluation case specification and ground-truth label."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., pattern=r"^T-[0-9]{3}$")
    family: str = Field(..., min_length=1)
    borderline: bool
    expected_decision: str | None = None
    acceptable_decisions: list[str] = Field(..., min_length=1)
    expected_route: str | None = None
    acceptable_routes: list[str] = Field(..., min_length=1)
    expected_fraud_class: Literal["positive", "negative", "ambiguous"]
    expected_extracted: ExpectedExtractedFields
    rationale: str = Field(..., min_length=1)
    recipe: dict[str, Any] = Field(default_factory=dict)
    case_sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")


class EvalLabelsDocument(BaseModel):
    """Top-level pre-committed Set T labels document."""

    model_config = ConfigDict(extra="forbid")

    version: str = "1.0"
    seed: int
    total_cases: int = Field(..., ge=1)
    clear_cases: int = Field(..., ge=0)
    borderline_cases: int = Field(..., ge=0)
    corrections: list[dict[str, str]] = Field(default_factory=list)
    cases: list[EvalCaseLabel] = Field(..., min_length=1)


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a single file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_directory(root_dir: Path) -> str:
    """Compute deterministic SHA-256 over all files inside `root_dir` (paths + bytes).

    Independent of the absolute temp path; returns a sentinel digest if `root_dir`
    does not exist (for missing-folder test cases).
    """
    hasher = hashlib.sha256()
    if not root_dir.exists():
        hasher.update(b"MISSING_CASE_DIRECTORY")
        return hasher.hexdigest()

    files = sorted(p for p in root_dir.rglob("*") if p.is_file())
    for file_path in files:
        rel_posix = file_path.relative_to(root_dir).as_posix()
        hasher.update(rel_posix.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(file_path.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()


def load_test_labels(path: Path = DEFAULT_LABELS_JSON) -> EvalLabelsDocument:
    """Load and validate the pre-committed Set T labels JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return EvalLabelsDocument.model_validate(raw)


def load_json_file(path: Path) -> Any:
    """Read and parse a JSON file (evaluation-only helper outside `src/`)."""
    return json.loads(path.read_text(encoding="utf-8"))


def read_text_file(path: Path) -> str:
    """Read UTF-8 text from a static evaluation or data template file."""
    return path.read_text(encoding="utf-8")


def read_bytes_file(path: Path) -> bytes:
    """Read raw bytes from a static evaluation or data template file."""
    return path.read_bytes()


def write_labels_files(
    doc: EvalLabelsDocument,
    *,
    json_path: Path = DEFAULT_LABELS_JSON,
    csv_path: Path = DEFAULT_LABELS_CSV,
    md_path: Path = DEFAULT_LABELS_MD,
) -> None:
    """Write Set T labels to JSON, CSV, and Markdown (used only for Commit 1 authoring)."""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(doc.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )

    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "case_id",
                "family",
                "borderline",
                "expected_decision",
                "acceptable_decisions",
                "expected_route",
                "acceptable_routes",
                "expected_fraud_class",
                "case_sha256",
                "rationale",
            ]
        )
        for case in doc.cases:
            writer.writerow(
                [
                    case.case_id,
                    case.family,
                    str(case.borderline).lower(),
                    case.expected_decision or "",
                    "|".join(case.acceptable_decisions),
                    case.expected_route or "",
                    "|".join(case.acceptable_routes),
                    case.expected_fraud_class,
                    case.case_sha256,
                    case.rationale,
                ]
            )

    lines = [
        "# VeriClaim Set T Pre-Committed Test Labels",
        "",
        f"- **Seed**: `{doc.seed}`",
        f"- **Total cases**: `{doc.total_cases}` (`{doc.clear_cases}` clear, `{doc.borderline_cases}` borderline)",
        "- **Ground truth basis**: Synthetic auto policy Clauses `C-01`–`C-05` and policy schedule only.",
        "",
        "| Case ID | Family | Borderline | Decision(s) | Route(s) | Fraud Class | SHA-256 (prefix) | Rationale |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in doc.cases:
        dec_str = ", ".join(case.acceptable_decisions)
        route_str = ", ".join(case.acceptable_routes)
        b_str = "yes" if case.borderline else "no"
        lines.append(
            f"| `{case.case_id}` | `{case.family}` | {b_str} | `{dec_str}` | `{route_str}` "
            f"| `{case.expected_fraud_class}` | `{case.case_sha256[:12]}` | {case.rationale} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
