"""Shared pipeline error states matching ARCHITECTURE.md."""

from __future__ import annotations

from enum import Enum


class ErrorState(str, Enum):
    """Minimal error states defined in ARCHITECTURE.md."""

    INVALID_INPUT = "invalid_input"
    LOW_QUALITY = "low_quality"
    EXTRACTION_FAILED = "extraction_failed"
    CITATION_INVALID = "citation_invalid"
    NEEDS_HUMAN_REVIEW = "needs_human_review"
