"""Deterministic synthetic-SVG image specialist (standard library XML only).

IMPORTANT LIMITATION:
    This specialist reads author-supplied French text labels (<title>, <desc>,
    <text>) and vector highlight styles from SYNTHETIC SVG files only. It
    cannot see or detect damage in real raster photographs (.png/.jpg, such as
    VehiDE photos). Unsupported raster formats return ErrorState.EXTRACTION_FAILED
    with a plain message so the claim routes safely to human review.

Damage-state rule (strictly content-based, never inferred from filenames):
    1. Red dashed SVG marker present (stroke-dasharray + red fill/stroke) ->
       damage_state = "damage_detected" (damage_detected=True, confidence=0.70).
    2. No red dashed marker AND French intact wording ("aucun dommage notable",
       "sans dommage notable", "intact", "intacte") in <title>/<desc>/<text> ->
       damage_state = "intact" (damage_detected=False, confidence=0.70).
    3. Neither red dashed marker nor intact wording ->
       damage_state = "unknown" (damage_detected=None, confidence=0.50; never a guess).

This specialist ONLY extracts structured image cards; it never compares image
content against the claim description, never scores fraud, and never decides
coverage.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from src.agents.models import AgentResult
from src.errors import ErrorState
from src.evidence_store import Evidence, SourceType
from src.input_validation import ClaimInput, ValidationResult

AGENT_NAME = "image_agent"

MAX_SVG_BYTES = 2 * 1024 * 1024  # 2 MiB
SUPPORTED_SVG_EXTENSIONS = {".svg"}

# Confidences intentionally below 1.0 (structured JSON) and below 0.80
# (CONFIDENCE_MIN_AUTOMATIC): synthetic SVG labels are not pixel vision.
LABEL_CONFIDENCE = 0.75
DAMAGE_STATE_CONFIDENCE = 0.70
UNKNOWN_CONFIDENCE = 0.50

# Explicit French keyword lists (tested directly)
INTACT_KEYWORDS_FR: tuple[str, ...] = (
    "aucun dommage notable",
    "sans dommage notable",
    "intact",
    "intacte",
)

ZONE_KEYWORDS_FR: dict[str, tuple[str, ...]] = {
    "left_side": (
        "portiere avant gauche",
        "aile avant gauche",
        "dommage lateral",
        "lateral",
        "cote gauche",
    ),
    "front_bumper": (
        "pare-chocs avant",
        "vue avant",
        "pare-chocs",
    ),
    "rear": (
        "carrosserie arriere",
        "vue arriere",
        "arriere",
    ),
}

RED_MARKER_COLORS: frozenset[str] = frozenset(
    {"#dc4b4b", "#a82222", "red", "#ff0000", "#dc2626", "#e53e3e"}
)

_ZONE_PREFIX_RE = re.compile(r"^\s*zone\s+a\s+analyser\s*:\s*(.+?)\s*$", re.IGNORECASE)
_ZONE_COLON_RE = re.compile(r"^\s*([^:]+?)\s*:\s*(.+?)\s*$")


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _has_red_dashed_marker(root: ET.Element) -> bool:
    """Detect a red dashed highlight marker shape inside the SVG DOM."""
    shape_tags = {"path", "rect", "circle", "polygon", "ellipse", "polyline"}
    for elem in root.iter():
        if _local_tag(elem.tag) not in shape_tags:
            continue
        dasharray = (elem.attrib.get("stroke-dasharray") or "").strip()
        if not dasharray or dasharray.lower() == "none":
            continue
        fill = (elem.attrib.get("fill") or "").strip().lower()
        stroke = (elem.attrib.get("stroke") or "").strip().lower()
        if fill in RED_MARKER_COLORS or stroke in RED_MARKER_COLORS:
            return True
    return False


def _extract_zone_from_content(
    text_labels: list[str],
    combined_lower: str,
) -> tuple[str | None, str]:
    """Derive raw zone label and canonical zone strictly from SVG text content."""
    zone_label: str | None = None
    for label in text_labels:
        m_prefix = _ZONE_PREFIX_RE.match(label)
        if m_prefix:
            zone_label = m_prefix.group(1).strip()
            break
    if zone_label is None:
        for label in text_labels:
            m_colon = _ZONE_COLON_RE.match(label)
            if m_colon:
                candidate = m_colon.group(1).strip()
                if candidate and "donnee synthetique" not in candidate.lower():
                    zone_label = candidate
                    break

    search_text = f"{zone_label.lower()} {combined_lower}" if zone_label else combined_lower
    canonical_zone = "unknown"
    for canonical, keywords in ZONE_KEYWORDS_FR.items():
        if any(kw in search_text for kw in keywords):
            canonical_zone = canonical
            break

    return zone_label, canonical_zone


def _classify_damage_state(
    has_red_marker: bool,
    combined_lower: str,
) -> tuple[str, bool | None, float]:
    """Apply the explicit 3-way damage-state rule strictly from SVG content."""
    if has_red_marker:
        return "damage_detected", True, DAMAGE_STATE_CONFIDENCE
    if any(kw in combined_lower for kw in INTACT_KEYWORDS_FR):
        return "intact", False, DAMAGE_STATE_CONFIDENCE
    return "unknown", None, UNKNOWN_CONFIDENCE


def parse_svg_bytes(
    raw_bytes: bytes,
    *,
    source_ref: str,
    index: int,
) -> tuple[list[Evidence], str | None, ErrorState | None, list[str]]:
    """Safely parse raw SVG bytes into structured Evidences (content-only, no filename logic).

    Returns (evidences, damage_state_or_none, error_state_or_none, messages).
    """
    if Path(source_ref).is_absolute():
        raise ValueError(f"source_ref must be a relative path, got: {source_ref!r}")

    if not raw_bytes:
        return [], None, ErrorState.LOW_QUALITY, [f"image file is empty: {source_ref}"]

    lowered_bytes = raw_bytes.lower()
    if b"<!doctype" in lowered_bytes or b"<!entity" in lowered_bytes:
        return (
            [],
            None,
            ErrorState.LOW_QUALITY,
            [f"refused unsafe SVG containing DOCTYPE or ENTITY declaration: {source_ref}"],
        )

    try:
        svg_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return (
            [],
            None,
            ErrorState.LOW_QUALITY,
            [f"image SVG file is not valid UTF-8 text: {source_ref}"],
        )

    if not svg_text.strip():
        return [], None, ErrorState.LOW_QUALITY, [f"image file is empty: {source_ref}"]

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        return (
            [],
            None,
            ErrorState.LOW_QUALITY,
            [f"corrupted or malformed SVG XML ({exc.__class__.__name__}): {source_ref}"],
        )

    if _local_tag(root.tag) != "svg":
        return (
            [],
            None,
            ErrorState.LOW_QUALITY,
            [f"XML root element is '{_local_tag(root.tag)}', expected 'svg': {source_ref}"],
        )

    title: str | None = None
    desc: str | None = None
    text_labels: list[str] = []

    for elem in root.iter():
        tag = _local_tag(elem.tag)
        content = "".join(elem.itertext()).strip()
        if not content:
            continue
        if tag == "title" and title is None:
            title = content
        elif tag == "desc" and desc is None:
            desc = content
        elif tag == "text":
            text_labels.append(content)

    combined_parts = [p for p in [title, desc, *text_labels] if p]
    combined_lower = " ".join(combined_parts).lower()

    has_red_marker = _has_red_dashed_marker(root)
    damage_state, damage_detected, state_conf = _classify_damage_state(
        has_red_marker, combined_lower
    )
    zone_label, canonical_zone = _extract_zone_from_content(text_labels, combined_lower)
    zone_conf = LABEL_CONFIDENCE if (zone_label or canonical_zone != "unknown") else UNKNOWN_CONFIDENCE

    prefix = f"ev-img-{index}"
    evidences: list[Evidence] = []

    summary_sentence = (
        f"SVG image {index} summary: title='{title or 'none'}'; desc='{desc or 'none'}'."
    )
    evidences.append(
        Evidence(
            evidence_id=f"{prefix}-summary",
            source_type=SourceType.IMAGE,
            source_ref=source_ref,
            claim=summary_sentence,
            confidence=LABEL_CONFIDENCE if (title or desc or text_labels) else UNKNOWN_CONFIDENCE,
            attributes={
                "title": title,
                "description": desc,
                "text_labels": text_labels,
            },
        )
    )

    zone_display = zone_label or canonical_zone
    evidences.append(
        Evidence(
            evidence_id=f"{prefix}-zone",
            source_type=SourceType.IMAGE,
            source_ref=source_ref,
            claim=f"SVG image {index} depicts vehicle zone '{zone_display}' (canonical: {canonical_zone}).",
            confidence=zone_conf,
            attributes={
                "zone_label": zone_label,
                "canonical_zone": canonical_zone,
            },
        )
    )

    if damage_state == "damage_detected":
        state_claim = f"SVG image {index} marks damage as present (red dashed highlight marker)."
    elif damage_state == "intact":
        state_claim = f"SVG image {index} indicates an intact area with no notable damage."
    else:
        state_claim = (
            f"SVG image {index} has neither a damage marker nor intact wording; state is unknown."
        )

    evidences.append(
        Evidence(
            evidence_id=f"{prefix}-damage-state",
            source_type=SourceType.IMAGE,
            source_ref=source_ref,
            claim=state_claim,
            confidence=state_conf,
            attributes={
                "damage_state": damage_state,
                "damage_detected": damage_detected,
                "has_red_marker": has_red_marker,
            },
        )
    )

    return evidences, damage_state, None, []


def run_image_agent(
    claim: ClaimInput,
    validation: ValidationResult | None = None,
    context: Any = None,
    *,
    base_dir: str | Path | None = None,
    allowed_root: str | Path | None = None,
    max_svg_bytes: int = MAX_SVG_BYTES,
) -> AgentResult:
    """Read declared image attachments inside allowed_root and extract SVG metadata.

    Matches the orchestrator specialist interface `(claim, validation, context)`
    and also supports direct keyword calls with `base_dir` / `allowed_root`.
    Never raises on missing, empty, oversized, malformed, unsafe, or raster files.
    """
    del validation
    eff_base = base_dir if base_dir is not None else getattr(context, "base_dir", None)
    eff_root = allowed_root if allowed_root is not None else getattr(context, "allowed_root", None)
    if eff_base is None:
        return AgentResult(
            agent_name=AGENT_NAME,
            evidences=[],
            error_state=ErrorState.EXTRACTION_FAILED,
            messages=["image_agent requires base_dir or context.base_dir"],
            source_files=[],
        )

    base_path = Path(eff_base)
    root_resolved = (
        Path(eff_root).resolve() if eff_root is not None else base_path.resolve()
    )

    image_attachments = [att for att in claim.attachments if att.type is SourceType.IMAGE]
    if not image_attachments:
        return AgentResult(
            agent_name=AGENT_NAME,
            evidences=[],
            error_state=None,
            messages=["no image attachment declared on claim"],
            source_files=[],
        )

    all_evidences: list[Evidence] = []
    all_messages: list[str] = []
    source_files: list[str] = []
    final_error: ErrorState | None = None

    parsed_count = 0
    damage_count = 0
    intact_count = 0
    unknown_count = 0

    for idx, attachment in enumerate(image_attachments, start=1):
        raw_att_path = Path(attachment.path)
        if raw_att_path.is_absolute():
            final_error = final_error or ErrorState.INVALID_INPUT
            all_messages.append(f"rejected absolute image path: {attachment.path}")
            continue

        try:
            resolved = (base_path / raw_att_path).resolve()
        except (OSError, ValueError) as exc:
            final_error = final_error or ErrorState.INVALID_INPUT
            all_messages.append(f"cannot resolve image path '{attachment.path}': {exc}")
            continue

        if not resolved.is_relative_to(root_resolved):
            final_error = final_error or ErrorState.INVALID_INPUT
            all_messages.append(f"image path escapes allowed root: {attachment.path}")
            continue

        rel_ref = resolved.relative_to(root_resolved).as_posix()

        if not resolved.exists():
            final_error = final_error or ErrorState.EXTRACTION_FAILED
            all_messages.append(f"image file missing on disk: {rel_ref}")
            continue

        if not resolved.is_file():
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"image path is not a regular file: {rel_ref}")
            continue

        suffix = resolved.suffix.lower()
        if suffix not in SUPPORTED_SVG_EXTENSIONS:
            final_error = final_error or ErrorState.EXTRACTION_FAILED
            all_messages.append(
                f"unsupported image format '{suffix or '<none>'}' for {rel_ref}: "
                "deterministic SVG reader cannot analyze real raster photographs"
            )
            continue

        try:
            file_size = resolved.stat().st_size
        except OSError as exc:
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"cannot stat image file {rel_ref}: {exc}")
            continue

        if file_size == 0:
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"image file is empty (0 bytes): {rel_ref}")
            continue

        if file_size > max_svg_bytes:
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(
                f"image file exceeds size limit ({file_size} > {max_svg_bytes} bytes): {rel_ref}"
            )
            continue

        source_files.append(rel_ref)
        try:
            raw_bytes = resolved.read_bytes()
        except OSError as exc:
            final_error = final_error or ErrorState.LOW_QUALITY
            all_messages.append(f"failed to read image file {rel_ref}: {exc}")
            continue

        evidences, damage_state, err_state, msgs = parse_svg_bytes(
            raw_bytes,
            source_ref=rel_ref,
            index=idx,
        )
        all_evidences.extend(evidences)
        all_messages.extend(msgs)
        if err_state is not None and final_error is None:
            final_error = err_state
        if evidences:
            parsed_count += 1
            if damage_state == "damage_detected":
                damage_count += 1
            elif damage_state == "intact":
                intact_count += 1
            else:
                unknown_count += 1

    if parsed_count > 0:
        all_evidences.append(
            Evidence(
                evidence_id="ev-img-inventory",
                source_type=SourceType.IMAGE,
                source_ref=source_files[0],
                claim=(
                    f"Parsed {parsed_count} of {len(image_attachments)} image(s): "
                    f"{damage_count} with damage marker, {intact_count} intact, "
                    f"{unknown_count} unknown."
                ),
                confidence=LABEL_CONFIDENCE,
                attributes={
                    "images_declared": len(image_attachments),
                    "images_parsed": parsed_count,
                    "images_with_damage": damage_count,
                    "images_intact": intact_count,
                    "images_unknown": unknown_count,
                },
            )
        )

    return AgentResult(
        agent_name=AGENT_NAME,
        evidences=all_evidences,
        error_state=final_error,
        messages=all_messages,
        source_files=source_files,
    )
