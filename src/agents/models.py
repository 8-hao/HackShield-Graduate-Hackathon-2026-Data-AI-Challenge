"""Shared result model returned by specialist extraction agents."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from src.errors import ErrorState
from src.evidence_store import Evidence


class AgentResult(BaseModel):
    """Structured output produced by a specialist extraction agent."""

    model_config = ConfigDict(extra="forbid")

    agent_name: str = Field(..., min_length=1)
    evidences: list[Evidence] = Field(default_factory=list)
    error_state: ErrorState | None = None
    messages: list[str] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)
