"""Deterministic English/French vehicle zone vocabulary and collision text helpers.

Pure string-processing module with zero file I/O, zero network calls, and zero
project imports so it can be reused safely across blind stages.

Specificity rule:
    If a description names a generic side term (for example "lateral" or "side")
    together with a specific side ("left" / "gauche" or "right" / "droite"),
    the generic side label is superseded by the specific side(s). As a result,
    "Choc lateral droite" resolves to {"right_side"} (mismatching a left_side
    image), whereas "Lateral impact while parking." resolves to {"generic_side"}
    (compatible with both left_side and right_side).

Known limitations (by design in this deterministic keyword matcher):
    (a) Free-text keywords can misfire on non-zone uses of directional words
        (for example "collision while turning left" extracts "left_side", so a
        damaged front_bumper image would raise X2_ZONE_MISMATCH — a false
        positive that routes only to human review, never fraud_review or denial).
    (b) Overlapping multi-word phrases such as "portiere avant gauche" match
        both "front_bumper" (via "avant") and "left_side" (via "gauche"), which
        makes X2 more lenient (compatible with either zone), never stricter.
"""

from __future__ import annotations

import re
import unicodedata

DESCRIPTION_ZONE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "left_side": (
        "left",
        "left side",
        "left door",
        "left fender",
        "gauche",
        "cote gauche",
        "portiere gauche",
        "portiere avant gauche",
        "aile avant gauche",
    ),
    "right_side": (
        "right",
        "right side",
        "right door",
        "right fender",
        "droite",
        "droit",
        "cote droit",
        "cote droite",
        "portiere droite",
        "portiere avant droite",
        "aile avant droite",
    ),
    "front_bumper": (
        "front",
        "front bumper",
        "bumper",
        "hood",
        "bonnet",
        "avant",
        "pare-chocs",
        "pare-chocs avant",
        "capot",
    ),
    "rear": (
        "rear",
        "back",
        "rear bumper",
        "trunk",
        "tailgate",
        "arriere",
        "pare-chocs arriere",
        "coffre",
        "hayon",
    ),
    "generic_side": (
        "side",
        "lateral",
        "laterale",
        "cote",
        "flanc",
    ),
}

_SPECIFIC_SIDES: frozenset[str] = frozenset({"left_side", "right_side"})

_COLLISION_NEGATION_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"without\s+(?:a\s+|any\s+)?(?:collision|impact)"
    r"|no\s+(?:collision|impact)"
    r"|not\s+a\s+(?:collision|impact)"
    r"|sans\s+(?:aucune?\s+)?(?:collision|choc|impact|accrochage)"
    r"|aucune?\s+(?:collision|choc|impact|accrochage)"
    r"|pas\s+de\s+(?:collision|choc|impact|accrochage)"
    r")(?![a-z0-9])"
)

_COLLISION_POSITIVE_RE = re.compile(
    r"(?<![a-z0-9])(?:collision|choc|impact|accrochage|carambolage|heurt)(?![a-z0-9])"
)


def normalize_text(text: str) -> str:
    """Fold Unicode accents to ASCII and lowercase for deterministic matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return ascii_only.lower()


def _keyword_matches(normalized_text: str, keyword: str) -> bool:
    pattern = rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])"
    return re.search(pattern, normalized_text) is not None


def extract_described_zones(description: str | None) -> set[str]:
    """Extract canonical vehicle zones mentioned in an incident description.

    Returns an empty set when the description names no recognizable zone
    ("not evaluated" by cross-modal rule X2).
    """
    if not description or not isinstance(description, str):
        return set()

    normalized = normalize_text(description)
    found: set[str] = set()
    for zone, keywords in DESCRIPTION_ZONE_KEYWORDS.items():
        if any(_keyword_matches(normalized, kw) for kw in keywords):
            found.add(zone)

    # A specific side ("left_side" / "right_side") refines "generic_side".
    if "generic_side" in found and (found & _SPECIFIC_SIDES):
        found.discard("generic_side")

    return found


def zones_are_compatible(described_zones: set[str], image_zone: str | None) -> bool | None:
    """Compare described zones against a damaged image's canonical zone.

    Returns:
        None when the comparison cannot be evaluated (zero described zones or
        missing/unknown image zone).
        True when at least one described zone is compatible with `image_zone`
        ("generic_side" is compatible with "left_side" and "right_side").
        False when `described_zones` is non-empty and none matches `image_zone`.
    """
    if not described_zones or not image_zone or image_zone == "unknown":
        return None

    if image_zone in described_zones:
        return True

    if "generic_side" in described_zones and image_zone in _SPECIFIC_SIDES:
        return True

    return False


def description_indicates_collision(description: str | None) -> bool:
    """Return True when free-text description states a collision (negation-aware).

    Intended ONLY as a fallback when `ev-form-incident-type` is absent.
    Strips negated phrases such as "without a collision", "without any collision",
    "no collision", "sans collision", and "sans aucune collision" before checking
    for positive collision terms.
    """
    if not description or not isinstance(description, str):
        return False

    normalized = normalize_text(description)
    without_negations = _COLLISION_NEGATION_RE.sub(" ", normalized)
    return _COLLISION_POSITIVE_RE.search(without_negations) is not None
