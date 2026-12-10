"""Deterministic input validator and loader for incoming VeriClaim dossiers."""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from src.errors import ErrorState
from src.evidence_store import Domain, SourceType

DEFAULT_MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024  # 20 MiB
MAX_JSON_FILE_SIZE_BYTES = 1 * 1024 * 1024  # 1 MiB

EXTENSION_TO_SOURCE_TYPE: dict[str, SourceType] = {
    ".svg": SourceType.IMAGE,
    ".png": SourceType.IMAGE,
    ".jpg": SourceType.IMAGE,
    ".jpeg": SourceType.IMAGE,
    ".pdf": SourceType.PDF,
    ".txt": SourceType.PDF,
    ".wav": SourceType.AUDIO,
    ".mp3": SourceType.AUDIO,
    ".json": SourceType.FORM,
}


class ClaimIncident(BaseModel):
    """Normalized incident metadata declared in a claim."""

    model_config = ConfigDict(extra="forbid")

    date: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    location: str | None = None
    type: str | None = None
    estimated_amount_eur: float | None = Field(default=None, ge=0)

    @field_validator("date")
    @classmethod
    def _validate_iso_date(cls, value: str) -> str:
        datetime.date.fromisoformat(value)
        return value


class ClaimPolicy(BaseModel):
    """Normalized policy metadata embedded in claim.json or resolved from policies.json."""

    model_config = ConfigDict(extra="forbid")

    policy_id: str = Field(..., min_length=1)
    coverage: list[str] = Field(..., min_length=1)
    deductible_eur: float = Field(..., ge=0)
    product: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None

    @field_validator("coverage", mode="before")
    @classmethod
    def _normalize_coverage(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("coverage must not be empty")
            return [stripped]
        return value


class ClaimAttachment(BaseModel):
    """Normalized attachment reference with explicit modality type and relative path."""

    model_config = ConfigDict(extra="forbid")

    type: SourceType
    path: str = Field(..., min_length=1)


class ClaimInput(BaseModel):
    """Canonical claim representation normalized from claim.json or synthetic claims.json."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(..., min_length=1)
    domain: Domain = Domain.AUTO
    declared_at: str | None = None
    incident: ClaimIncident
    policy: ClaimPolicy | None = None
    policy_id: str | None = None
    estimated_amount_eur: float | None = Field(default=None, ge=0)
    reported_by: str | None = None
    attachments: list[ClaimAttachment]

    @model_validator(mode="after")
    def _normalize_and_check_policy(self) -> ClaimInput:
        if self.policy is None and (self.policy_id is None or not self.policy_id.strip()):
            raise ValueError("Either 'policy' or 'policy_id' must be provided")

        if self.policy is not None:
            if self.policy_id is None:
                self.policy_id = self.policy.policy_id
            elif self.policy.policy_id != self.policy_id:
                raise ValueError(
                    f"policy_id '{self.policy_id}' does not match policy.policy_id '{self.policy.policy_id}'"
                )

        if self.estimated_amount_eur is None and self.incident.estimated_amount_eur is not None:
            self.estimated_amount_eur = self.incident.estimated_amount_eur

        return self


class ValidationResult(BaseModel):
    """Structured outcome returned by validate_claim_folder and validate_claim."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    error_state: ErrorState | None = None
    problems: list[str] = Field(default_factory=list)
    claim: ClaimInput | None = None
    missing_files: list[str] = Field(default_factory=list)


def _infer_source_type(raw_path: str) -> SourceType:
    suffix = Path(raw_path).suffix.lower()
    if suffix not in EXTENSION_TO_SOURCE_TYPE:
        raise ValueError(f"Unsupported attachment extension '{suffix or '<none>'}' for '{raw_path}'")
    return EXTENSION_TO_SOURCE_TYPE[suffix]


def _read_json_file(file_path: Path, *, max_bytes: int = MAX_JSON_FILE_SIZE_BYTES) -> Any:
    if not file_path.exists():
        raise FileNotFoundError(f"Required JSON file not found: {file_path}")
    if not file_path.is_file():
        raise ValueError(f"Expected a regular file, got non-file: {file_path}")

    size = file_path.stat().st_size
    if size == 0:
        raise ValueError(f"JSON file is empty: {file_path}")
    if size > max_bytes:
        raise ValueError(f"JSON file exceeds size limit ({size} > {max_bytes} bytes): {file_path}")

    text = file_path.read_text(encoding="utf-8")
    return json.loads(text)


def load_expected_results(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load expected-results.json for post-hoc evaluation and reporting ONLY.

    BOUNDARY RULE: This helper exists solely for evaluation and results
    reporting (e.g., src/run_cli.py and src/results_writer.py AFTER run_claim
    returns). It must NEVER be imported by pipeline stages (src/orchestrator.py,
    src/arbiter/, src/fraud/, src/consistency/, src/contract/, src/agents/).
    """
    rows = _read_json_file(Path(path))
    if not isinstance(rows, list):
        raise ValueError(f"Expected a JSON list in {path}")
    return {
        row["claim_id"]: row
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("claim_id"), str)
    }


def _resolve_policy_from_policies_json(base_dir: Path, policy_id: str) -> dict[str, Any] | None:
    policies_path = base_dir / "policies.json"
    if not policies_path.exists():
        return None

    data = _read_json_file(policies_path)
    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON list in {policies_path}")

    for entry in data:
        if isinstance(entry, dict) and entry.get("policy_id") == policy_id:
            return entry
    return None


def _normalize_raw_claim(raw: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    normalized: dict[str, Any] = dict(raw)

    raw_attachments = normalized.get("attachments")
    if isinstance(raw_attachments, list):
        normalized_attachments: list[Any] = []
        for item in raw_attachments:
            if isinstance(item, str):
                if not item.strip():
                    raise ValueError("Attachment path string must not be empty")
                inferred_type = _infer_source_type(item)
                normalized_attachments.append({"type": inferred_type.value, "path": item})
            else:
                normalized_attachments.append(item)
        normalized["attachments"] = normalized_attachments

    if "policy" not in normalized and isinstance(normalized.get("policy_id"), str):
        resolved_policy = _resolve_policy_from_policies_json(base_dir, normalized["policy_id"])
        if resolved_policy is not None:
            normalized["policy"] = resolved_policy

    return normalized


def load_claim_record(source: str | Path, claim_id: str | None = None) -> ClaimInput:
    """Load and normalize a claim from a claim folder (claim.json) or a claims.json file."""
    source_path = Path(source)
    if not source_path.exists():
        raise FileNotFoundError(f"Claim source does not exist: {source_path}")

    if source_path.is_dir():
        json_path = source_path / "claim.json"
        base_dir = source_path
    elif source_path.is_file():
        json_path = source_path
        base_dir = source_path.parent
    else:
        raise ValueError(f"Unsupported claim source path: {source_path}")

    payload = _read_json_file(json_path)

    if isinstance(payload, list):
        if not claim_id:
            raise ValueError(f"claim_id is required when loading from claim list '{json_path}'")
        matching = [
            item for item in payload if isinstance(item, dict) and item.get("claim_id") == claim_id
        ]
        if not matching:
            raise ValueError(f"Claim '{claim_id}' not found in '{json_path}'")
        raw_claim = matching[0]
    elif isinstance(payload, dict):
        if claim_id is not None and payload.get("claim_id") != claim_id:
            raise ValueError(
                f"Requested claim_id '{claim_id}' does not match '{payload.get('claim_id')}' in '{json_path}'"
            )
        raw_claim = payload
    else:
        raise ValueError(f"Expected JSON object or list in '{json_path}'")

    normalized = _normalize_raw_claim(raw_claim, base_dir)
    return ClaimInput.model_validate(normalized)


def _format_validation_error(exc: ValidationError) -> list[str]:
    messages: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ())) or "<root>"
        messages.append(f"Invalid field '{loc}': {err.get('msg', 'validation error')}")
    return messages


def _check_attachment_path(
    att_path_str: str,
    base_dir: Path,
    allowed_root: Path,
) -> tuple[Path | None, str | None]:
    if not att_path_str.strip() or "\x00" in att_path_str:
        return None, f"Invalid attachment path: {att_path_str!r}"

    raw_path = Path(att_path_str)
    if raw_path.is_absolute():
        return None, f"Attachment path must be relative, not absolute: '{att_path_str}'"

    try:
        resolved = (base_dir / raw_path).resolve()
    except (OSError, ValueError) as exc:
        return None, f"Cannot resolve attachment path '{att_path_str}': {exc}"

    if not resolved.is_relative_to(allowed_root):
        return (
            None,
            f"Attachment path '{att_path_str}' escapes allowed root '{allowed_root}'",
        )

    return resolved, None


def validate_claim(
    source: str | Path,
    *,
    claim_id: str | None = None,
    allowed_root: str | Path | None = None,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
) -> ValidationResult:
    """Validate a claim folder or claims.json record without raising on bad input."""
    source_path = Path(source)
    if not source_path.exists():
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=[f"Claim source does not exist: '{source_path}'"],
        )

    base_dir = source_path if source_path.is_dir() else source_path.parent
    try:
        root_resolved = (
            Path(allowed_root).resolve() if allowed_root is not None else base_dir.resolve()
        )
    except OSError as exc:
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=[f"Cannot resolve allowed_root: {exc}"],
        )

    try:
        claim = load_claim_record(source_path, claim_id=claim_id)
    except ValidationError as exc:
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=_format_validation_error(exc),
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=[str(exc)],
        )

    hard_errors: list[str] = []
    warnings: list[str] = []
    missing_files: list[str] = []
    valid_existing_count = 0

    if not claim.attachments:
        hard_errors.append("Claim declares no attachments; at least one attachment is required.")
    else:
        for attachment in claim.attachments:
            resolved, path_error = _check_attachment_path(
                attachment.path, base_dir, root_resolved
            )
            if path_error is not None or resolved is None:
                hard_errors.append(path_error or f"Invalid path: '{attachment.path}'")
                continue

            if not resolved.exists():
                missing_files.append(attachment.path)
                warnings.append(f"Declared attachment missing on disk: '{attachment.path}'")
                continue

            if not resolved.is_file():
                hard_errors.append(
                    f"Declared attachment is not a regular file: '{attachment.path}'"
                )
                continue

            try:
                file_size = resolved.stat().st_size
            except OSError as exc:
                hard_errors.append(f"Cannot inspect attachment '{attachment.path}': {exc}")
                continue

            if file_size == 0:
                hard_errors.append(f"Attachment file is empty (0 bytes): '{attachment.path}'")
                continue

            if file_size > max_file_size_bytes:
                hard_errors.append(
                    f"Attachment '{attachment.path}' exceeds size limit "
                    f"({file_size} > {max_file_size_bytes} bytes)"
                )
                continue

            valid_existing_count += 1

        if valid_existing_count == 0 and not hard_errors:
            hard_errors.append(
                "None of the declared attachments exist on disk; nothing to analyze."
            )

    if hard_errors:
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=hard_errors + warnings,
            claim=None,
            missing_files=missing_files,
        )

    return ValidationResult(
        ok=True,
        error_state=None,
        problems=warnings,
        claim=claim,
        missing_files=missing_files,
    )


def validate_claim_folder(
    path: str | Path,
    *,
    allowed_root: str | Path | None = None,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
) -> ValidationResult:
    """Validate an incoming claim folder containing claim.json without raising on bad input."""
    folder = Path(path)
    if not folder.exists():
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=[f"Claim folder does not exist: '{folder}'"],
        )
    if not folder.is_dir():
        return ValidationResult(
            ok=False,
            error_state=ErrorState.INVALID_INPUT,
            problems=[f"Claim path is not a directory: '{folder}'"],
        )
    return validate_claim(
        folder,
        allowed_root=allowed_root,
        max_file_size_bytes=max_file_size_bytes,
    )


def format_validation_result(result: ValidationResult, target: str | Path) -> str:
    """Format a ValidationResult as human-readable console output."""
    status = "VALID" if result.ok else "INVALID"
    lines = [
        f"Target: {target}",
        f"Status: {status}",
        f"Error state: {result.error_state.value if result.error_state else 'none'}",
    ]
    if result.claim is not None:
        lines.append(f"Claim ID: {result.claim.claim_id}")
        lines.append(f"Domain: {result.claim.domain.value}")
        lines.append(f"Policy ID: {result.claim.policy_id}")
        lines.append(f"Attachments declared: {len(result.claim.attachments)}")
    lines.append(
        f"Missing files: {', '.join(result.missing_files) if result.missing_files else 'none'}"
    )
    if result.problems:
        lines.append("Problems:")
        for problem in result.problems:
            lines.append(f"  - {problem}")
    else:
        lines.append("Problems: none")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    target = args[0] if args else "data/sample-claim"
    result = validate_claim_folder(target)
    print(format_validation_result(result, target))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
