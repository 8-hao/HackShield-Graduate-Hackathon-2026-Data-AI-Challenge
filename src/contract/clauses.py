"""Deterministic loader and parser for static contract clause reference files."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

DEFAULT_SYNTHETIC_CONTRACT_PATH = Path(
    "data/synthetic-dataset/contracts/auto-policy-synthetic.md"
)

_CLAUSE_HEADING_RE = re.compile(r"^##\s+Clause\s+(.+?)\s+-\s+(.+?)\s*$")
_CLAUSE_ID_RE = re.compile(r"^C-[0-9]{2}$")


class Clause(BaseModel):
    """Single parsed contract clause from a static policy reference document."""

    model_config = ConfigDict(extra="forbid")

    clause_id: str = Field(..., pattern=r"^C-[0-9]{2}$")
    title: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    source_ref: str = Field(..., min_length=1)

    @field_validator("source_ref")
    @classmethod
    def _ensure_relative_source_ref(cls, value: str) -> str:
        if Path(value).is_absolute():
            raise ValueError(f"source_ref must be a relative path, got: {value!r}")
        return Path(value).as_posix()


def parse_contract_markdown(markdown_text: str, *, source_ref: str) -> list[Clause]:
    """Parse markdown contract clauses headed '## Clause C-XX - Title'.

    Rejects empty contracts, malformed clause IDs, empty clause bodies, and
    duplicate clause IDs.
    """
    if not markdown_text.strip():
        raise ValueError(f"Contract markdown is empty: {source_ref}")

    clauses: list[Clause] = []
    seen_ids: set[str] = set()

    current_id: str | None = None
    current_title: str | None = None
    body_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_id, current_title, body_lines
        if current_id is None or current_title is None:
            return
        body = "\n".join(body_lines).strip()
        if not body:
            raise ValueError(f"Clause '{current_id}' has an empty body in {source_ref}")
        if current_id in seen_ids:
            raise ValueError(f"Duplicate clause_id '{current_id}' in {source_ref}")
        seen_ids.add(current_id)
        clauses.append(
            Clause(
                clause_id=current_id,
                title=current_title,
                text=body,
                source_ref=source_ref,
            )
        )
        current_id = None
        current_title = None
        body_lines = []

    for line in markdown_text.splitlines():
        if line.startswith("## "):
            _flush()
            match = _CLAUSE_HEADING_RE.match(line)
            if not match:
                raise ValueError(f"Malformed clause heading in {source_ref}: {line!r}")
            raw_id = match.group(1).strip()
            raw_title = match.group(2).strip()
            if not _CLAUSE_ID_RE.match(raw_id):
                raise ValueError(
                    f"Invalid clause_id '{raw_id}' in {source_ref} (expected ^C-[0-9]{{2}}$)"
                )
            current_id = raw_id
            current_title = raw_title
            body_lines = []
        elif current_id is not None:
            body_lines.append(line)

    _flush()

    if not clauses:
        raise ValueError(f"No clauses found in contract: {source_ref}")

    return clauses


def load_contract_clauses(
    path: str | Path,
    *,
    relative_to: str | Path | None = None,
) -> list[Clause]:
    """Load and parse static contract reference clauses from a markdown file.

    Contract files are static policy reference data, never raw claim files.
    """
    file_path = Path(path)
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"Contract file not found: {file_path}")

    if relative_to is not None:
        source_ref = file_path.resolve().relative_to(Path(relative_to).resolve()).as_posix()
    elif not file_path.is_absolute():
        source_ref = file_path.as_posix()
    else:
        source_ref = file_path.name

    text = file_path.read_text(encoding="utf-8")
    return parse_contract_markdown(text, source_ref=source_ref)
