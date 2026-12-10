"""Deterministic EvidenceStore-only consistency auditor (zero raw file I/O)."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import re
from typing import Any

from src.consistency.zones import (
    description_indicates_collision,
    extract_described_zones,
    zones_are_compatible,
)
from src.evidence_store import (
    ConsistencyReport,
    ConsistencyStatus,
    Evidence,
    EvidenceStore,
    has_evidence_id,
)
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FraudAggregationResult,
    aggregate_fraud_detailed,
)

BUILDER_PLACEHOLDER_ISSUE = "Consistency checks not run yet."
X1_ISSUE_PREFIX = "X1_INTACT_VS_COLLISION:"
X2_ISSUE_PREFIX = "X2_ZONE_MISMATCH:"
CROSS_MODAL_ISSUE_PREFIXES: tuple[str, ...] = (X1_ISSUE_PREFIX, X2_ISSUE_PREFIX)

_BRACKET_EVIDENCE_RE = re.compile(r"\[ev-[a-z0-9-]+(?:,\s*ev-[a-z0-9-]+)*\]")
_IMG_DAMAGE_STATE_RE = re.compile(r"^ev-img-(\d+)-damage-state$")


@dataclass(frozen=True)
class _ParsedImageCard:
    index: int
    damage_state_ev_id: str
    damage_state: str
    zone_ev_id: str | None
    canonical_zone: str | None


def _collect_image_cards(by_id: dict[str, Evidence]) -> list[_ParsedImageCard]:
    """Pair ev-img-{n}-damage-state and ev-img-{n}-zone cards strictly from store."""
    cards: list[_ParsedImageCard] = []
    for ev_id, ev in by_id.items():
        match = _IMG_DAMAGE_STATE_RE.match(ev_id)
        if not match:
            continue
        idx = int(match.group(1))
        state = str((ev.attributes or {}).get("damage_state", "")).strip().lower()
        zone_ev_id = f"ev-img-{idx}-zone"
        zone_ev = by_id.get(zone_ev_id)
        canonical_zone: str | None = None
        if zone_ev is not None and zone_ev.attributes:
            raw_zone = zone_ev.attributes.get("canonical_zone")
            if isinstance(raw_zone, str) and raw_zone.strip():
                canonical_zone = raw_zone.strip().lower()
        cards.append(
            _ParsedImageCard(
                index=idx,
                damage_state_ev_id=ev_id,
                damage_state=state,
                zone_ev_id=zone_ev_id if zone_ev is not None else None,
                canonical_zone=canonical_zone,
            )
        )
    cards.sort(key=lambda item: item.index)
    return cards


def _is_declared_collision(by_id: dict[str, Evidence]) -> tuple[bool, str | None]:
    """Determine if the claim declares a collision strictly from form evidences.

    Uses ev-form-incident-type when present; falls back to negation-aware
    collision wording in ev-form-incident-description ONLY when
    ev-form-incident-type is absent.
    """
    incident_type_ev = by_id.get("ev-form-incident-type")
    if incident_type_ev is not None and incident_type_ev.attributes:
        incident_type = str(incident_type_ev.attributes.get("incident_type", "")).strip().lower()
        return (incident_type == "collision", "ev-form-incident-type")

    desc_ev = by_id.get("ev-form-incident-description")
    if desc_ev is not None and desc_ev.attributes:
        desc_text = desc_ev.attributes.get("description")
        if description_indicates_collision(desc_text if isinstance(desc_text, str) else None):
            return (True, "ev-form-incident-description")

    return (False, None)


def _parse_iso_date(raw: Any) -> datetime.date | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _format_cited_ids(store: EvidenceStore, candidate_ids: list[str]) -> str:
    valid = [ev_id for ev_id in dict.fromkeys(candidate_ids) if has_evidence_id(store, ev_id)]
    if not valid and store.evidences:
        valid = [store.evidences[0].evidence_id]
    return f"[{', '.join(valid)}]" if valid else ""


def _ensure_bracket_citation(issue: str, store: EvidenceStore, fallback_ids: list[str]) -> str:
    if _BRACKET_EVIDENCE_RE.search(issue):
        return issue
    suffix = _format_cited_ids(store, fallback_ids)
    return f"{issue} {suffix}".strip() if suffix else issue


def audit_consistency(
    store: EvidenceStore,
    *,
    fraud_result: FraudAggregationResult | None = None,
) -> ConsistencyReport:
    """Audit cross-modality consistency strictly from an EvidenceStore.

    Preserves readable agent failure issues already recorded in
    `store.consistency.issues` (filtering out only the builder placeholder).

    Cross-modal rules (X1 and X2):
        - Produce consistency issues only (never fraud signals) and set status
          to `ambiguous` when no inconsistency is present.
        - Cross-modal issues NEVER downgrade an `inconsistent` status: when a
          material contradiction or out-of-period date is also present, status
          remains `inconsistent` while X1/X2 issues are still listed.
        - Images with `damage_state == "unknown"` (confidence 0.50) produce no
          X1 or X2 issue.
        - Rule X2 compares only images with `damage_state == "damage_detected"`;
          intact images in other zones are never flagged as mismatches.

    TODO(tasks 10/11): An `inconsistent` consistency status must route to
    human_review or fraud_review even when `fraud.score < FRAUD_REVIEW_THRESHOLD`
    (for example, when the incident date falls outside the policy effective period).
    """
    by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in store.evidences}
    effective_fraud = fraud_result if fraud_result is not None else aggregate_fraud_detailed(store)

    issues: list[str] = []
    has_inconsistency = False
    has_ambiguity = False

    # 1. Preserve prior agent issues (e.g. low_quality / extraction_failed) from builder
    for prior_issue in store.consistency.issues:
        if prior_issue.strip() == BUILDER_PLACEHOLDER_ISSUE:
            continue
        cited_prior = _ensure_bracket_citation(
            prior_issue,
            store,
            ["ev-form-attachments-declared", "ev-form-incident-date"],
        )
        issues.append(cited_prior)
        lowered = prior_issue.lower()
        if "low_quality" in lowered or "extraction_failed" in lowered:
            has_ambiguity = True

    # 2. Check material fraud contradictions above the review threshold
    if effective_fraud.assessment.score >= FRAUD_REVIEW_THRESHOLD:
        has_inconsistency = True
        cited_ids: list[str] = []
        for sig in effective_fraud.structured_signals:
            cited_ids.extend(sig.evidence_ids)
        citation_tag = _format_cited_ids(store, cited_ids)
        codes = ", ".join(sig.code for sig in effective_fraud.structured_signals)
        issues.append(
            f"Material contradictions require review (score {effective_fraud.assessment.score:.2f} "
            f">= {FRAUD_REVIEW_THRESHOLD:.2f}; signals: {codes}) {citation_tag}".strip()
        )

    # 3. Check incident date against policy effective_from / effective_to when present
    incident_ev = by_id.get("ev-form-incident-date")
    policy_ev = by_id.get("ev-form-policy-id")
    if incident_ev is not None and policy_ev is not None and policy_ev.attributes:
        incident_date = _parse_iso_date(
            incident_ev.attributes.get("date") if incident_ev.attributes else None
        )
        eff_from = _parse_iso_date(policy_ev.attributes.get("effective_from"))
        eff_to = _parse_iso_date(policy_ev.attributes.get("effective_to"))
        if incident_date is not None and eff_from is not None and eff_to is not None:
            if not (eff_from <= incident_date <= eff_to):
                has_inconsistency = True
                tag = _format_cited_ids(store, ["ev-form-incident-date", "ev-form-policy-id"])
                issues.append(
                    f"Declared incident date ({incident_date.isoformat()}) falls outside policy "
                    f"effective period ({eff_from.isoformat()} to {eff_to.isoformat()}) {tag}".strip()
                )

    # 4. Check missing evidence / incomplete attachments (per Clause C-03 -> ambiguous)
    inv_ev = by_id.get("ev-form-attachments-declared")
    if inv_ev is not None and inv_ev.attributes:
        declared_types = inv_ev.attributes.get("declared_types", [])
        missing_files = inv_ev.attributes.get("missing_files", [])
        inv_tag = _format_cited_ids(store, ["ev-form-attachments-declared"])

        if missing_files:
            has_ambiguity = True
            issues.append(
                f"Declared attachment(s) missing on disk: {', '.join(missing_files)} {inv_tag}".strip()
            )
        if isinstance(declared_types, list) and "pdf" not in declared_types:
            has_ambiguity = True
            issues.append(
                f"No repair estimate (pdf) attachment declared; amount/date checks not evaluated {inv_tag}".strip()
            )
        if isinstance(declared_types, list) and "image" not in declared_types:
            has_ambiguity = True
            issues.append(f"No damage image attachment declared {inv_tag}".strip())

        if (
            isinstance(declared_types, list)
            and "pdf" in declared_types
            and not missing_files
            and "ev-pdf-estimate-amount" not in by_id
        ):
            has_ambiguity = True
            issues.append(
                f"Repair estimate amount could not be extracted from declared pdf {inv_tag}".strip()
            )

    # 5. Cross-modal image vs. form consistency checks (X1, X2 -> ambiguous only;
    # never emit fraud signals and never downgrade an inconsistent status)
    image_cards = _collect_image_cards(by_id)

    # X1: declared collision with only intact image(s)
    is_collision, collision_ev_id = _is_declared_collision(by_id)
    if (
        is_collision
        and collision_ev_id is not None
        and image_cards
        and all(card.damage_state == "intact" for card in image_cards)
    ):
        has_ambiguity = True
        x1_ids = [card.damage_state_ev_id for card in image_cards] + [collision_ev_id]
        x1_tag = _format_cited_ids(store, x1_ids)
        issues.append(
            f"{X1_ISSUE_PREFIX} Declared collision has only intact image(s) with no "
            f"visible damage marker; human review required {x1_tag}".strip()
        )

    # X2: damaged image zone incompatible with every zone named in incident description
    desc_ev = by_id.get("ev-form-incident-description")
    desc_text = (
        desc_ev.attributes.get("description")
        if desc_ev is not None and desc_ev.attributes
        else None
    )
    described_zones = extract_described_zones(desc_text if isinstance(desc_text, str) else None)
    if described_zones:
        desc_sorted = ", ".join(sorted(described_zones))
        for card in image_cards:
            if card.damage_state != "damage_detected" or card.zone_ev_id is None:
                continue
            compatible = zones_are_compatible(described_zones, card.canonical_zone)
            if compatible is False:
                has_ambiguity = True
                x2_tag = _format_cited_ids(
                    store,
                    [card.zone_ev_id, "ev-form-incident-description"],
                )
                issues.append(
                    f"{X2_ISSUE_PREFIX} Damaged image shows zone '{card.canonical_zone}' "
                    f"while incident description mentions '{desc_sorted}'; "
                    f"human review required {x2_tag}".strip()
                )

    if has_inconsistency:
        status = ConsistencyStatus.INCONSISTENT
    elif has_ambiguity:
        status = ConsistencyStatus.AMBIGUOUS
    else:
        status = ConsistencyStatus.CONSISTENT

    return ConsistencyReport(status=status, issues=issues)
