"""Deterministic document agent extracting facts from repair estimate files."""

from __future__ import annotations

import datetime
import re
from pathlib import Path

from src.agents.models import AgentResult
from src.errors import ErrorState
from src.evidence_store import Evidence, SourceType
from src.input_validation import ClaimInput

AGENT_NAME = "document_agent"

AMOUNT_CONFIDENCE = 0.90
DATE_CONFIDENCE = 0.90
REFERENCE_CONFIDENCE = 0.85
METADATA_CONFIDENCE = 0.80

_TOTAL_LINE_RE = re.compile(
    r"^\s*montant\s+total\s+ttc\s*:\s*([0-9]+(?:[ \u00a0][0-9]{3})*(?:[.,][0-9]+)?)\s*(EUR|€)\b",
    re.IGNORECASE,
)
_DATE_LINE_RE = re.compile(r"^\s*date\s+du\s+devis\s*:\s*(\S+)\s*$", re.IGNORECASE)
_REFERENCE_LINE_RE = re.compile(r"^\s*r[eé]f[eé]rence\s*:\s*(.+?)\s*$", re.IGNORECASE)
_ZONE_LINE_RE = re.compile(r"^\s*zone\s*:\s*(.+?)\s*$", re.IGNORECASE)
_VEHICLE_LINE_RE = re.compile(r"^\s*v[eé]hicule\s*:\s*(.+?)\s*$", re.IGNORECASE)
_VENDOR_LINE_RE = re.compile(
    r"^\s*(?:garage|prestataire|fournisseur|vendor)\s*:\s*(.+?)\s*$",
    re.IGNORECASE,
)
_LINE_ITEM_RE = re.compile(
    r"^\s*[-*]\s*(.+?)\s*:\s*([0-9]+(?:[ \u00a0][0-9]{3})*(?:[.,][0-9]+)?)\s*(EUR|€)\b",
    re.IGNORECASE,
)


def _format_amount(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return f"{value:.2f}"


def _parse_numeric_amount(raw_number: str) -> float:
    cleaned = raw_number.replace(" ", "").replace("\u00a0", "").replace(",", ".")
    return float(cleaned)


def _is_binary_or_garbage(raw_bytes: bytes) -> tuple[bool, str | None]:
    if not raw_bytes:
        return True, "estimate file is empty"
    if b"\x00" in raw_bytes:
        return True, "estimate file appears to be binary (contains null bytes)"
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return True, "estimate file is not valid UTF-8 text"
    if not text.strip():
        return True, "estimate file is empty"

    control_chars = sum(1 for ch in text if ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
    if control_chars / len(text) > 0.10:
        return True, "estimate file contains unreadable control characters"

    return False, None


def parse_estimate_text(
    text: str,
    *,
    source_ref: str,
    id_prefix: str = "ev-pdf",
) -> tuple[list[Evidence], ErrorState | None, list[str]]:
    """Parse repair estimate text into structured evidences without raising.

    Kept decoupled from file I/O so real PDF text extractors can plug in later.
    This specialist only extracts facts; it never compares values or scores fraud.
    """
    if Path(source_ref).is_absolute():
        raise ValueError(f"source_ref must be a relative path, got: {source_ref!r}")

    evidences: list[Evidence] = []
    messages: list[str] = []
    error_state: ErrorState | None = None

    total_amounts: list[float] = []
    valid_date: str | None = None
    invalid_dates: list[str] = []
    reference_val: str | None = None
    zone_val: str | None = None
    vehicle_val: str | None = None
    vendor_val: str | None = None
    line_items: list[dict[str, object]] = []

    for line in text.splitlines():
        total_match = _TOTAL_LINE_RE.match(line)
        if total_match:
            total_amounts.append(_parse_numeric_amount(total_match.group(1)))
            continue

        date_match = _DATE_LINE_RE.match(line)
        if date_match:
            raw_date = date_match.group(1)
            try:
                datetime.date.fromisoformat(raw_date)
                if valid_date is None:
                    valid_date = raw_date
            except ValueError:
                invalid_dates.append(raw_date)
            continue

        ref_match = _REFERENCE_LINE_RE.match(line)
        if ref_match and reference_val is None:
            reference_val = ref_match.group(1)
            continue

        zone_match = _ZONE_LINE_RE.match(line)
        if zone_match and zone_val is None:
            zone_val = zone_match.group(1)
            continue

        veh_match = _VEHICLE_LINE_RE.match(line)
        if veh_match and vehicle_val is None:
            vehicle_val = veh_match.group(1)
            continue

        vendor_match = _VENDOR_LINE_RE.match(line)
        if vendor_match and vendor_val is None:
            vendor_val = vendor_match.group(1)
            continue

        item_match = _LINE_ITEM_RE.match(line)
        if item_match:
            line_items.append(
                {
                    "description": item_match.group(1).strip(),
                    "amount": _parse_numeric_amount(item_match.group(2)),
                    "currency": "EUR",
                }
            )

    distinct_amounts = sorted(set(total_amounts))
    if len(distinct_amounts) == 1:
        amount = distinct_amounts[0]
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-amount",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate total amount is {_format_amount(amount)} EUR.",
                confidence=AMOUNT_CONFIDENCE,
                attributes={"amount": amount, "currency": "EUR"},
            )
        )
    elif len(distinct_amounts) > 1:
        error_state = ErrorState.EXTRACTION_FAILED
        messages.append(
            f"ambiguous amounts in {source_ref}: found multiple distinct totals {distinct_amounts}"
        )
    else:
        error_state = ErrorState.EXTRACTION_FAILED
        messages.append(f"no recognizable Montant total TTC amount found in {source_ref}")

    if valid_date is not None:
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-date",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate is dated {valid_date}.",
                confidence=DATE_CONFIDENCE,
                attributes={"date": valid_date},
            )
        )
    elif invalid_dates:
        if error_state is None:
            error_state = ErrorState.EXTRACTION_FAILED
        messages.append(f"invalid estimate date '{invalid_dates[0]}' in {source_ref}")

    if reference_val is not None:
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-reference",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate reference is {reference_val}.",
                confidence=REFERENCE_CONFIDENCE,
                attributes={"reference": reference_val},
            )
        )

    if zone_val is not None:
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-zone",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate covers damage zone: {zone_val}.",
                confidence=METADATA_CONFIDENCE,
                attributes={"zone": zone_val},
            )
        )

    if vehicle_val is not None:
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-vehicle",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate vehicle is {vehicle_val}.",
                confidence=METADATA_CONFIDENCE,
                attributes={"vehicle": vehicle_val},
            )
        )

    if vendor_val is not None:
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-vendor",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate vendor is {vendor_val}.",
                confidence=METADATA_CONFIDENCE,
                attributes={"vendor": vendor_val},
            )
        )

    if line_items:
        evidences.append(
            Evidence(
                evidence_id=f"{id_prefix}-estimate-line-items",
                source_type=SourceType.PDF,
                source_ref=source_ref,
                claim=f"Repair estimate lists {len(line_items)} line item(s).",
                confidence=METADATA_CONFIDENCE,
                attributes={"items": line_items},
            )
        )

    return evidences, error_state, messages


def run_document_agent(
    claim: ClaimInput,
    *,
    base_dir: str | Path,
    allowed_root: str | Path | None = None,
) -> AgentResult:
    """Read PDF/estimate attachments for a claim and extract structured evidences.

    Never raises on unreadable, empty, binary, missing, or unparseable documents.
    All source_ref and source_files values are relative paths.
    """
    base_path = Path(base_dir)
    root_resolved = (
        Path(allowed_root).resolve() if allowed_root is not None else base_path.resolve()
    )

    pdf_attachments = [att for att in claim.attachments if att.type is SourceType.PDF]
    if not pdf_attachments:
        return AgentResult(
            agent_name=AGENT_NAME,
            evidences=[],
            error_state=None,
            messages=["no repair estimate document attached to claim"],
            source_files=[],
        )

    all_evidences: list[Evidence] = []
    all_messages: list[str] = []
    source_files: list[str] = []
    final_error: ErrorState | None = None

    for index, attachment in enumerate(pdf_attachments):
        id_prefix = "ev-pdf" if index == 0 else f"ev-pdf-{index + 1}"
        raw_att_path = Path(attachment.path)

        if raw_att_path.is_absolute():
            final_error = final_error or ErrorState.INVALID_INPUT
            all_messages.append(f"rejected absolute document path: {attachment.path}")
            continue

        try:
            resolved = (base_path / raw_att_path).resolve()
        except (OSError, ValueError) as exc:
            final_error = final_error or ErrorState.INVALID_INPUT
            all_messages.append(f"cannot resolve document path '{attachment.path}': {exc}")
            continue

        if not resolved.is_relative_to(root_resolved):
            final_error = final_error or ErrorState.INVALID_INPUT
            all_messages.append(f"document path escapes allowed root: {attachment.path}")
            continue

        rel_ref = resolved.relative_to(root_resolved).as_posix()

        if not resolved.exists():
            final_error = final_error or ErrorState.EXTRACTION_FAILED
            all_messages.append(f"estimate file missing on disk: {rel_ref}")
            continue

        if not resolved.is_file():
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"estimate path is not a regular file: {rel_ref}")
            continue

        source_files.append(rel_ref)

        try:
            raw_bytes = resolved.read_bytes()
        except OSError as exc:
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"failed to read estimate file {rel_ref}: {exc}")
            continue

        is_bad, bad_reason = _is_binary_or_garbage(raw_bytes)
        if is_bad:
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"{bad_reason}: {rel_ref}")
            continue

        text = raw_bytes.decode("utf-8")
        evidences, err_state, msgs = parse_estimate_text(
            text,
            source_ref=rel_ref,
            id_prefix=id_prefix,
        )
        all_evidences.extend(evidences)
        all_messages.extend(msgs)
        if err_state is not None and final_error is None:
            final_error = err_state

    return AgentResult(
        agent_name=AGENT_NAME,
        evidences=all_evidences,
        error_state=final_error,
        messages=all_messages,
        source_files=source_files,
    )
