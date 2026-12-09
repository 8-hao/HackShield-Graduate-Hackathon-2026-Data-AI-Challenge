"""Deterministic form agent extracting structured facts from ClaimInput."""

from __future__ import annotations

import datetime
from collections import Counter
from pathlib import Path

from src.agents.models import AgentResult
from src.evidence_store import Evidence, SourceType
from src.input_validation import ClaimInput, ValidationResult

AGENT_NAME = "form_agent"
FORM_CONFIDENCE = 1.0


def _ensure_relative_ref(ref: str) -> str:
    if Path(ref).is_absolute():
        raise ValueError(f"source_ref must be a relative path, got: {ref!r}")
    return Path(ref).as_posix()


def _format_amount(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return f"{value:.2f}"


def _extract_iso_date_from_timestamp(raw_value: str) -> str | None:
    """Safely parse an ISO datetime or date string (supporting trailing 'Z')."""
    text = raw_value.strip()
    if not text:
        return None
    normalized = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        return datetime.datetime.fromisoformat(normalized).date().isoformat()
    except ValueError:
        try:
            return datetime.date.fromisoformat(text).isoformat()
        except ValueError:
            return None


def _format_attachment_inventory_claim(
    declared_types: list[str],
    missing_files: list[str],
) -> str:
    counts = Counter(declared_types)
    ordered_types = ["image", "pdf", "audio", "form", "contract"]
    present_parts = [f"{counts[t]} {t}" for t in ordered_types if counts.get(t, 0) > 0]
    for extra_type, count in counts.items():
        if extra_type not in ordered_types and count > 0:
            present_parts.append(f"{count} {extra_type}")

    absent_parts = [
        f"no {key_type}" for key_type in ("image", "pdf") if counts.get(key_type, 0) == 0
    ]

    if present_parts and absent_parts:
        declared_summary = f"{', '.join(present_parts)}; {', '.join(absent_parts)}"
    elif present_parts:
        declared_summary = ", ".join(present_parts)
    else:
        declared_summary = "none"

    missing_summary = ", ".join(missing_files) if missing_files else "none"
    return f"Declared attachments: {declared_summary}. Missing on disk: {missing_summary}."


def run_form_agent(
    claim: ClaimInput,
    *,
    validation_result: ValidationResult | None = None,
    source_ref: str = "claim.json",
    policy_source_ref: str | None = None,
) -> AgentResult:
    """Extract structured form and policy facts from a validated ClaimInput.

    This specialist only extracts declared facts; it never compares values,
    detects contradictions, scores fraud, or decides coverage.
    """
    claim_ref = _ensure_relative_ref(source_ref)
    pol_ref = _ensure_relative_ref(policy_source_ref) if policy_source_ref else claim_ref

    evidences: list[Evidence] = []

    evidences.append(
        Evidence(
            evidence_id="ev-form-incident-date",
            source_type=SourceType.FORM,
            source_ref=claim_ref,
            claim=f"Declared incident date is {claim.incident.date}.",
            confidence=FORM_CONFIDENCE,
            attributes={"date": claim.incident.date},
        )
    )

    if claim.declared_at and claim.declared_at.strip():
        declared_date = _extract_iso_date_from_timestamp(claim.declared_at)
        declared_attrs: dict[str, object] = {"declared_at": claim.declared_at}
        if declared_date is not None:
            declared_attrs["date"] = declared_date
        evidences.append(
            Evidence(
                evidence_id="ev-form-declared-at",
                source_type=SourceType.FORM,
                source_ref=claim_ref,
                claim=f"Claim was declared at {claim.declared_at}.",
                confidence=FORM_CONFIDENCE,
                attributes=declared_attrs,
            )
        )

    if claim.incident.type:
        evidences.append(
            Evidence(
                evidence_id="ev-form-incident-type",
                source_type=SourceType.FORM,
                source_ref=claim_ref,
                claim=f"Declared incident type is {claim.incident.type}.",
                confidence=FORM_CONFIDENCE,
                attributes={"incident_type": claim.incident.type},
            )
        )

    evidences.append(
        Evidence(
            evidence_id="ev-form-incident-description",
            source_type=SourceType.FORM,
            source_ref=claim_ref,
            claim=f"Declared incident description: {claim.incident.description}",
            confidence=FORM_CONFIDENCE,
            attributes={"description": claim.incident.description},
        )
    )

    if claim.incident.location:
        evidences.append(
            Evidence(
                evidence_id="ev-form-incident-location",
                source_type=SourceType.FORM,
                source_ref=claim_ref,
                claim=f"Declared incident location is {claim.incident.location}.",
                confidence=FORM_CONFIDENCE,
                attributes={"location": claim.incident.location},
            )
        )

    if claim.estimated_amount_eur is not None:
        amount_val = float(claim.estimated_amount_eur)
        evidences.append(
            Evidence(
                evidence_id="ev-form-declared-amount",
                source_type=SourceType.FORM,
                source_ref=claim_ref,
                claim=f"Declared estimated damage amount is {_format_amount(amount_val)} EUR.",
                confidence=FORM_CONFIDENCE,
                attributes={"amount": amount_val, "currency": "EUR"},
            )
        )

    if claim.policy_id:
        policy_attrs: dict[str, object] = {"policy_id": claim.policy_id}
        policy_sentence = f"Claim references policy {claim.policy_id}."
        if claim.policy is not None:
            if claim.policy.product:
                policy_attrs["product"] = claim.policy.product
            if claim.policy.effective_from:
                policy_attrs["effective_from"] = claim.policy.effective_from
            if claim.policy.effective_to:
                policy_attrs["effective_to"] = claim.policy.effective_to
            if claim.policy.effective_from and claim.policy.effective_to:
                policy_sentence = (
                    f"Claim references policy {claim.policy_id} "
                    f"(effective {claim.policy.effective_from} to {claim.policy.effective_to})."
                )
        evidences.append(
            Evidence(
                evidence_id="ev-form-policy-id",
                source_type=SourceType.FORM,
                source_ref=pol_ref,
                claim=policy_sentence,
                confidence=FORM_CONFIDENCE,
                attributes=policy_attrs,
            )
        )

    if claim.policy is not None:
        evidences.append(
            Evidence(
                evidence_id="ev-form-policy-coverage",
                source_type=SourceType.FORM,
                source_ref=pol_ref,
                claim=f"Policy coverage includes: {', '.join(claim.policy.coverage)}.",
                confidence=FORM_CONFIDENCE,
                attributes={"coverage": list(claim.policy.coverage)},
            )
        )

        deductible_val = float(claim.policy.deductible_eur)
        evidences.append(
            Evidence(
                evidence_id="ev-form-policy-deductible",
                source_type=SourceType.FORM,
                source_ref=pol_ref,
                claim=f"Policy deductible is {_format_amount(deductible_val)} EUR.",
                confidence=FORM_CONFIDENCE,
                attributes={"amount": deductible_val, "currency": "EUR"},
            )
        )

    if claim.reported_by:
        evidences.append(
            Evidence(
                evidence_id="ev-form-reported-by",
                source_type=SourceType.FORM,
                source_ref=claim_ref,
                claim=f"Claim was reported by {claim.reported_by}.",
                confidence=FORM_CONFIDENCE,
                attributes={"reported_by": claim.reported_by},
            )
        )

    declared_types = [att.type.value for att in claim.attachments]
    declared_paths = [att.path for att in claim.attachments]
    missing_files = (
        list(validation_result.missing_files) if validation_result is not None else []
    )
    evidences.append(
        Evidence(
            evidence_id="ev-form-attachments-declared",
            source_type=SourceType.FORM,
            source_ref=claim_ref,
            claim=_format_attachment_inventory_claim(declared_types, missing_files),
            confidence=FORM_CONFIDENCE,
            attributes={
                "declared_types": declared_types,
                "declared_paths": declared_paths,
                "missing_files": missing_files,
            },
        )
    )

    source_files = [claim_ref]
    if pol_ref != claim_ref:
        source_files.append(pol_ref)

    return AgentResult(
        agent_name=AGENT_NAME,
        evidences=evidences,
        error_state=None,
        messages=[],
        source_files=source_files,
    )
