"""Pure, EvidenceStore-only fraud risk signals (deterministic, no raw file I/O)."""

from __future__ import annotations

import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.evidence_store import Evidence, EvidenceStore, has_evidence_id

# Expert-prior signal weights (Option B), set while CLM-SYN-004 was known
# (not claimed as validated by CLM-SYN-004):
# "a single date anomaly alone is a watch signal; fraud review needs a
# corroborating discrepancy".
AMOUNT_MISMATCH_MODERATE_RATIO = 1.25
AMOUNT_MISMATCH_STRONG_RATIO = 2.0
AMOUNT_MISMATCH_EXTREME_RATIO = 4.0

AMOUNT_MISMATCH_MODERATE_WEIGHT = 0.20
AMOUNT_MISMATCH_STRONG_WEIGHT = 0.55
AMOUNT_MISMATCH_EXTREME_WEIGHT = 0.75

ESTIMATE_BEFORE_INCIDENT_WEIGHT = 0.35

DECLARATION_BEFORE_INCIDENT_WEIGHT = 0.55
DECLARATION_LATE_DAYS_THRESHOLD = 30
DECLARATION_LATE_WEIGHT = 0.20


class FraudSignal(BaseModel):
    """Structured explainable risk signal citing existing EvidenceStore IDs."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., pattern=r"^[A-Z][A-Z0-9_]*$")
    weight: float = Field(..., ge=0.0, le=1.0)
    description: str = Field(..., min_length=1)
    evidence_ids: list[str] = Field(..., min_length=1)


class SignalEvaluation(BaseModel):
    """Output of evaluating all deterministic fraud signals on an EvidenceStore."""

    model_config = ConfigDict(extra="forbid")

    signals: list[FraudSignal] = Field(default_factory=list)
    not_evaluated: list[str] = Field(default_factory=list)


def _evidence_map(store: EvidenceStore) -> dict[str, Evidence]:
    return {ev.evidence_id: ev for ev in store.evidences}


def _parse_iso_date_safe(raw: Any) -> datetime.date | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    normalized = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        return datetime.datetime.fromisoformat(normalized).date()
    except ValueError:
        try:
            return datetime.date.fromisoformat(text)
        except ValueError:
            return None


def _format_eur(amount: float) -> str:
    if amount.is_integer():
        return str(int(amount))
    return f"{amount:.2f}"


def _checked_evidence_ids(store: EvidenceStore, ids: list[str]) -> list[str]:
    missing = [ev_id for ev_id in ids if not has_evidence_id(store, ev_id)]
    if missing:
        raise ValueError(f"Signal attempted to cite absent evidence_id(s): {missing}")
    return ids


def evaluate_amount_mismatch(
    store: EvidenceStore,
) -> tuple[FraudSignal | None, str | None]:
    """Compare declared amount vs repair estimate using a symmetric ratio.

    Returns (signal_or_none, not_evaluated_reason_or_none).
    Per Clause C-03, a missing estimate is reported as not evaluated rather than
    penalized as a fraud signal.
    """
    by_id = _evidence_map(store)
    declared_ev = by_id.get("ev-form-declared-amount")
    estimate_ev = by_id.get("ev-pdf-estimate-amount")

    if declared_ev is None or estimate_ev is None:
        return None, "AMOUNT_MISMATCH: not evaluated (missing declared or estimate amount evidence)"

    declared_raw = declared_ev.attributes.get("amount") if declared_ev.attributes else None
    estimate_raw = estimate_ev.attributes.get("amount") if estimate_ev.attributes else None
    if not isinstance(declared_raw, (int, float)) or not isinstance(estimate_raw, (int, float)):
        return None, "AMOUNT_MISMATCH: not evaluated (non-numeric amount attributes)"

    declared = float(declared_raw)
    estimate = float(estimate_raw)
    if declared < 0 or estimate < 0:
        return None, "AMOUNT_MISMATCH: not evaluated (negative amount)"

    if declared == 0 and estimate == 0:
        return None, None

    if declared == 0 or estimate == 0:
        ratio = float("inf")
        ratio_text = "infinite"
    else:
        ratio = max(declared, estimate) / min(declared, estimate)
        ratio_text = f"{ratio:.2f}x"

    if ratio < AMOUNT_MISMATCH_MODERATE_RATIO:
        return None, None

    if ratio >= AMOUNT_MISMATCH_EXTREME_RATIO:
        weight = AMOUNT_MISMATCH_EXTREME_WEIGHT
        band = "very large"
    elif ratio >= AMOUNT_MISMATCH_STRONG_RATIO:
        weight = AMOUNT_MISMATCH_STRONG_WEIGHT
        band = "large"
    else:
        weight = AMOUNT_MISMATCH_MODERATE_WEIGHT
        band = "moderate"

    signal = FraudSignal(
        code="AMOUNT_MISMATCH",
        weight=weight,
        description=(
            f"Declared amount ({_format_eur(declared)} EUR) and repair estimate "
            f"({_format_eur(estimate)} EUR) show a {band} gap (symmetric ratio {ratio_text})."
        ),
        evidence_ids=_checked_evidence_ids(
            store, ["ev-form-declared-amount", "ev-pdf-estimate-amount"]
        ),
    )
    return signal, None


def evaluate_estimate_date_order(
    store: EvidenceStore,
    *,
    weight: float = ESTIMATE_BEFORE_INCIDENT_WEIGHT,
) -> tuple[FraudSignal | None, str | None]:
    """Check whether the repair estimate date precedes the declared incident date.

    Under Option B (default weight 0.35), a single date anomaly alone is a watch
    signal; crossing the fraud review threshold requires a corroborating discrepancy.
    """
    by_id = _evidence_map(store)
    incident_ev = by_id.get("ev-form-incident-date")
    estimate_ev = by_id.get("ev-pdf-estimate-date")

    if incident_ev is None or estimate_ev is None:
        return (
            None,
            "ESTIMATE_BEFORE_INCIDENT: not evaluated (missing incident or estimate date evidence)",
        )

    incident_date = _parse_iso_date_safe(
        incident_ev.attributes.get("date") if incident_ev.attributes else None
    )
    estimate_date = _parse_iso_date_safe(
        estimate_ev.attributes.get("date") if estimate_ev.attributes else None
    )

    if incident_date is None or estimate_date is None:
        return None, "ESTIMATE_BEFORE_INCIDENT: not evaluated (unparseable date)"

    if estimate_date < incident_date:
        days_before = (incident_date - estimate_date).days
        signal = FraudSignal(
            code="ESTIMATE_BEFORE_INCIDENT",
            weight=weight,
            description=(
                f"Repair estimate date ({estimate_date.isoformat()}) precedes declared "
                f"incident date ({incident_date.isoformat()}) by {days_before} day(s)."
            ),
            evidence_ids=_checked_evidence_ids(
                store, ["ev-pdf-estimate-date", "ev-form-incident-date"]
            ),
        )
        return signal, None

    return None, None


def evaluate_declaration_date_order(
    store: EvidenceStore,
) -> tuple[FraudSignal | None, str | None]:
    """Compare ev-form-declared-at against ev-form-incident-date when declared_at exists.

    Unparseable timestamps never raise: the signal is skipped and recorded in not_evaluated.
    """
    by_id = _evidence_map(store)
    declared_ev = by_id.get("ev-form-declared-at")
    incident_ev = by_id.get("ev-form-incident-date")

    if declared_ev is None:
        return None, "DECLARATION_DATE_ORDER: not evaluated (no declared_at evidence)"
    if incident_ev is None:
        return None, "DECLARATION_DATE_ORDER: not evaluated (no incident date evidence)"

    attrs = declared_ev.attributes or {}
    declared_date = _parse_iso_date_safe(attrs.get("date")) or _parse_iso_date_safe(
        attrs.get("declared_at")
    )
    incident_date = _parse_iso_date_safe(
        incident_ev.attributes.get("date") if incident_ev.attributes else None
    )

    if declared_date is None or incident_date is None:
        return None, "DECLARATION_DATE_ORDER: not evaluated (unparseable declared_at or incident date)"

    if declared_date < incident_date:
        days_before = (incident_date - declared_date).days
        signal = FraudSignal(
            code="DECLARATION_DATE_ORDER",
            weight=DECLARATION_BEFORE_INCIDENT_WEIGHT,
            description=(
                f"Claim declaration date ({declared_date.isoformat()}) precedes declared "
                f"incident date ({incident_date.isoformat()}) by {days_before} day(s)."
            ),
            evidence_ids=_checked_evidence_ids(
                store, ["ev-form-declared-at", "ev-form-incident-date"]
            ),
        )
        return signal, None

    delay_days = (declared_date - incident_date).days
    if delay_days > DECLARATION_LATE_DAYS_THRESHOLD:
        signal = FraudSignal(
            code="DECLARATION_DELAY",
            weight=DECLARATION_LATE_WEIGHT,
            description=(
                f"Claim was declared {delay_days} day(s) after the incident "
                f"({incident_date.isoformat()} to {declared_date.isoformat()}), "
                f"exceeding {DECLARATION_LATE_DAYS_THRESHOLD} days."
            ),
            evidence_ids=_checked_evidence_ids(
                store, ["ev-form-declared-at", "ev-form-incident-date"]
            ),
        )
        return signal, None

    return None, None


def evaluate_all_signals(
    store: EvidenceStore,
    *,
    estimate_before_incident_weight: float = ESTIMATE_BEFORE_INCIDENT_WEIGHT,
) -> SignalEvaluation:
    """Evaluate all deterministic fraud signals on an EvidenceStore."""
    signals: list[FraudSignal] = []
    not_evaluated: list[str] = []

    results = [
        evaluate_amount_mismatch(store),
        evaluate_estimate_date_order(store, weight=estimate_before_incident_weight),
        evaluate_declaration_date_order(store),
    ]

    for sig, skipped_reason in results:
        if sig is not None:
            signals.append(sig)
        elif skipped_reason is not None:
            not_evaluated.append(skipped_reason)

    return SignalEvaluation(signals=signals, not_evaluated=not_evaluated)
