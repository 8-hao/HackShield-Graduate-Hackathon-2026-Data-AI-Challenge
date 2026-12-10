"""Deterministic end-to-end VeriClaim orchestrator with specialist registry and trace.

The coordinator is plain deterministic Python code: it fixes the stage order,
retry policy, and error states. Nothing decides dynamically which control steps
run. Zero raw file I/O lives in this module; all claim reading happens inside
src/input_validation.py and src/agents/, and static contract loading happens
inside src/contract/clauses.py.

Retry note (honest design boundary):
    All built-in stages today are deterministic, so retrying them never alters
    a deterministic result. `run_claim` implements at most 1 retry exclusively
    around transient `OSError` exceptions in specialist calls as a hook for
    future LLM, vision, or remote-storage specialists.

Extensibility (adding an image specialist):
    A specialist is a `SpecialistSpec(name, run)` whose callable accepts
    `(claim: ClaimInput, validation: ValidationResult, context: SpecialistContext)`
    and returns an `AgentResult`. A teammate's image specialist plugs in by
    appending a `SpecialistSpec` to `DEFAULT_SPECIALISTS` (or passing a custom
    `specialists` tuple to `run_claim`) without modifying this orchestrator.
    See docs/SPECIALIST_INTERFACE.md for the image specialist contract.
"""

from __future__ import annotations

import getpass
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.agents.document_agent import run_document_agent
from src.agents.form_agent import run_form_agent
from src.agents.image_agent import run_image_agent
from src.agents.models import AgentResult
from src.arbiter.gate import arbitrate_validated
from src.citations import CitationCheckResult, Decision, Route
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.contract.retrieval import retrieve_clauses
from src.errors import ErrorState
from src.evidence_builder import build_evidence_store
from src.evidence_store import EvidenceStore
from src.input_validation import (
    ClaimInput,
    ValidationResult,
    validate_claim,
    validate_claim_folder,
)
from src.pipeline_stages import enrich_store

REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_SPECIALIST_IO_RETRIES = 1
MANUAL_HANDLING_MESSAGE = "No automated decision was made; this claim needs manual handling."

# Declarative failure policy table (mirrors DECISIONS.md)
FAILURE_POLICY: dict[str, str] = {
    "invalid_input": (
        "Stop before specialists; mark downstream stages skipped; emit no decision; "
        "status=rejected, requires_manual_handling=True."
    ),
    "specialist_exception": (
        "Retry at most once on transient OSError; otherwise catch and convert to "
        "AgentResult(error_state=extraction_failed) naming exception type only; "
        "continue with remaining specialists toward safe human_review."
    ),
    "specialist_degraded": (
        "Record stage status=degraded for low_quality / extraction_failed; preserve "
        "partial evidences and continue so consistency auditor marks ambiguous -> human_review."
    ),
    "build_or_contract_error": (
        "Catch duplicate evidence_id or broken contract cleanly; stop downstream stages; "
        "status=failed_safe, decision=None, requires_manual_handling=True."
    ),
    "citation_invalid_with_fallback": (
        "Preserve rejected_decision for audit; expose accepted=False and error_state=citation_invalid; "
        "return gate-validated human_review fallback with requires_manual_handling=True."
    ),
    "citation_invalid_no_fallback": (
        "No decision released (decision=None); status=failed_safe, error_state=citation_invalid, "
        "requires_manual_handling=True."
    ),
}

_ABS_TMP_RE = re.compile(r"/tmp/[^\s'\",;)\]]+/")


class StageStatus(str, Enum):
    """Execution status of a single orchestrator stage."""

    OK = "ok"
    DEGRADED = "degraded"
    FAILED = "failed"
    SKIPPED = "skipped"


class PipelineStatus(str, Enum):
    """Final orchestration outcome status."""

    DECIDED = "decided"
    HUMAN_REVIEW = "human_review"
    FRAUD_REVIEW = "fraud_review"
    REJECTED = "rejected"
    FAILED_SAFE = "failed_safe"


class StageRecord(BaseModel):
    """Observable execution record for one stage in the fixed pipeline trace."""

    model_config = ConfigDict(extra="forbid")

    stage: str = Field(..., min_length=1)
    status: StageStatus
    duration_ms: float = Field(..., ge=0.0)
    items_produced: int = Field(default=0, ge=0)
    messages: list[str] = Field(default_factory=list)


class PipelineResult(BaseModel):
    """Complete structured output of run_claim, including audit trace and manual flag."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str | None = None
    status: PipelineStatus
    requires_manual_handling: bool
    decision: Decision | None = None
    evidence_store: EvidenceStore | None = None
    citation_check: CitationCheckResult | None = None
    fired_rule: str | None = None
    accepted: bool = False
    rejected_decision: Decision | None = None
    error_state: ErrorState | None = None
    messages: list[str] = Field(default_factory=list)
    trace: list[StageRecord] = Field(default_factory=list)


class SpecialistContext(BaseModel):
    """Read-only context passed to every specialist callable."""

    model_config = ConfigDict(extra="forbid")

    base_dir: Path
    allowed_root: Path
    claim_source_ref: str
    policy_source_ref: str | None = None


SpecialistFn = Callable[[ClaimInput, ValidationResult, SpecialistContext], AgentResult]


@dataclass(frozen=True)
class SpecialistSpec:
    """Registered specialist entry: unique name and callable returning AgentResult."""

    name: str
    run: SpecialistFn


def _form_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    return run_form_agent(
        claim,
        validation_result=validation,
        source_ref=context.claim_source_ref,
        policy_source_ref=context.policy_source_ref,
    )


def _document_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    del validation
    return run_document_agent(
        claim,
        base_dir=context.base_dir,
        allowed_root=context.allowed_root,
    )


DEFAULT_SPECIALISTS: tuple[SpecialistSpec, ...] = (
    SpecialistSpec(name="form_agent", run=_form_specialist),
    SpecialistSpec(name="document_agent", run=_document_specialist),
    SpecialistSpec(name="image_agent", run=run_image_agent),
)


def sanitize_message(text: str) -> str:
    """Strip absolute local paths, home paths, and current OS username from messages."""
    cleaned = text
    candidates = [
        str(REPO_ROOT.resolve()),
        str(REPO_ROOT),
        str(Path.home().resolve()),
        str(Path.home()),
    ]
    for prefix in sorted(set(candidates), key=len, reverse=True):
        if prefix and prefix in cleaned:
            cleaned = cleaned.replace(prefix + "/", "").replace(prefix, ".")
    cleaned = _ABS_TMP_RE.sub("<temp>/", cleaned)
    try:
        user = getpass.getuser()
    except OSError:
        user = ""
    if user:
        cleaned = cleaned.replace(f"/{user}/", "/<user>/")
    return cleaned


def _relative_ref(path: Path, root: Path, fallback: str) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return fallback


def _run_specialist_with_retry(
    spec: SpecialistSpec,
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> tuple[AgentResult, StageRecord]:
    """Execute one specialist with at most 1 retry on transient OSError."""
    start = time.perf_counter()
    stage_messages: list[str] = []

    for attempt in range(MAX_SPECIALIST_IO_RETRIES + 1):
        try:
            raw_result = spec.run(claim, validation, context)
            if not isinstance(raw_result, AgentResult):
                agent_result = AgentResult.model_validate(raw_result)
            else:
                agent_result = raw_result
            duration_ms = round((time.perf_counter() - start) * 1000.0, 3)

            sanitized_agent_msgs = [sanitize_message(m) for m in agent_result.messages]
            if agent_result.error_state is not None:
                stage_status = StageStatus.DEGRADED
                stage_messages.append(
                    f"{agent_result.error_state.value}: {'; '.join(sanitized_agent_msgs) or 'degraded output'}"
                )
            else:
                stage_status = StageStatus.OK
                stage_messages.extend(sanitized_agent_msgs)

            cleaned_result = agent_result.model_copy(update={"messages": sanitized_agent_msgs})
            return cleaned_result, StageRecord(
                stage=f"specialist:{spec.name}",
                status=stage_status,
                duration_ms=duration_ms,
                items_produced=len(cleaned_result.evidences),
                messages=stage_messages,
            )
        except OSError as exc:
            if attempt < MAX_SPECIALIST_IO_RETRIES:
                stage_messages.append(
                    f"Transient {type(exc).__name__} in {spec.name}; retrying once (attempt {attempt + 2})."
                )
                continue
            duration_ms = round((time.perf_counter() - start) * 1000.0, 3)
            msg = f"Specialist '{spec.name}' failed after retry with {type(exc).__name__}"
            stage_messages.append(msg)
            fallback_res = AgentResult(
                agent_name=spec.name,
                evidences=[],
                error_state=ErrorState.EXTRACTION_FAILED,
                messages=[msg],
                source_files=[],
            )
            return fallback_res, StageRecord(
                stage=f"specialist:{spec.name}",
                status=StageStatus.FAILED,
                duration_ms=duration_ms,
                items_produced=0,
                messages=stage_messages,
            )
        except (ValidationError, Exception) as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 3)
            msg = f"Specialist '{spec.name}' raised {type(exc).__name__}"
            stage_messages.append(msg)
            fallback_res = AgentResult(
                agent_name=spec.name,
                evidences=[],
                error_state=ErrorState.EXTRACTION_FAILED,
                messages=[msg],
                source_files=[],
            )
            return fallback_res, StageRecord(
                stage=f"specialist:{spec.name}",
                status=StageStatus.FAILED,
                duration_ms=duration_ms,
                items_produced=0,
                messages=stage_messages,
            )

    raise AssertionError("Unreachable specialist retry loop termination")


def _skipped_stages(names: Sequence[str], reason: str) -> list[StageRecord]:
    return [
        StageRecord(
            stage=name,
            status=StageStatus.SKIPPED,
            duration_ms=0.0,
            items_produced=0,
            messages=[reason],
        )
        for name in names
    ]


def run_claim(
    source: str | Path,
    *,
    claim_id: str | None = None,
    allowed_root: str | Path | None = None,
    clauses_path: str | Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
    specialists: Sequence[SpecialistSpec] = DEFAULT_SPECIALISTS,
) -> PipelineResult:
    """Execute the fixed deterministic VeriClaim pipeline on a claim source.

    Fixed stage order:
        1. validate
        2. specialist:<name> for each registered specialist
        3. build_store
        4. enrich (fraud aggregator + consistency auditor)
        5. retrieve_clauses
        6. arbitrate_gate (blind arbiter + citation validator)
        7. finalize

    Never raises on malformed input, missing folders, or crashing specialists.
    """
    source_path = Path(source)
    target_label = source_path.name or "unknown-target"
    trace: list[StageRecord] = []
    messages: list[str] = []

    # ------------------------------------------------------------------
    # Stage 1: validate
    # ------------------------------------------------------------------
    t0 = time.perf_counter()
    if claim_id is not None:
        validation = validate_claim(
            source_path,
            claim_id=claim_id,
            allowed_root=allowed_root,
        )
    else:
        validation = validate_claim_folder(
            source_path,
            allowed_root=allowed_root,
        )
    val_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    sanitized_val_problems = [sanitize_message(p) for p in validation.problems]
    if not validation.ok or validation.claim is None:
        trace.append(
            StageRecord(
                stage="validate",
                status=StageStatus.FAILED,
                duration_ms=val_ms,
                items_produced=0,
                messages=sanitized_val_problems,
            )
        )
        downstream = [
            *(f"specialist:{s.name}" for s in specialists),
            "build_store",
            "enrich",
            "retrieve_clauses",
            "arbitrate_gate",
            "finalize",
        ]
        trace.extend(_skipped_stages(downstream, "Skipped because input validation failed."))

        if claim_id is None:
            messages.append(
                f"Could not parse claim_id; using target label '{target_label}'."
            )
        messages.extend(sanitized_val_problems)
        messages.append(MANUAL_HANDLING_MESSAGE)
        return PipelineResult(
            claim_id=claim_id,
            status=PipelineStatus.REJECTED,
            requires_manual_handling=True,
            decision=None,
            evidence_store=None,
            citation_check=None,
            fired_rule=None,
            accepted=False,
            rejected_decision=None,
            error_state=validation.error_state or ErrorState.INVALID_INPUT,
            messages=messages,
            trace=trace,
        )

    claim = validation.claim
    trace.append(
        StageRecord(
            stage="validate",
            status=StageStatus.DEGRADED if validation.missing_files else StageStatus.OK,
            duration_ms=val_ms,
            items_produced=len(claim.attachments),
            messages=sanitized_val_problems,
        )
    )

    # ------------------------------------------------------------------
    # Stage 2: specialists
    # ------------------------------------------------------------------
    base_dir = source_path if source_path.is_dir() else source_path.parent
    eff_root = Path(allowed_root).resolve() if allowed_root is not None else base_dir.resolve()
    if source_path.is_dir():
        claim_ref = "claim.json"
        pol_ref = None
    else:
        claim_ref = _relative_ref(source_path, eff_root, source_path.name)
        pol_candidate = base_dir / "policies.json"
        pol_ref = (
            _relative_ref(pol_candidate, eff_root, "policies.json")
            if pol_candidate.exists()
            else None
        )

    context = SpecialistContext(
        base_dir=base_dir,
        allowed_root=eff_root,
        claim_source_ref=claim_ref,
        policy_source_ref=pol_ref,
    )

    agent_results: list[AgentResult] = []
    specialist_error_state: ErrorState | None = None
    for spec in specialists:
        agent_res, stage_rec = _run_specialist_with_retry(spec, claim, validation, context)
        agent_results.append(agent_res)
        trace.append(stage_rec)
        if agent_res.error_state is not None and specialist_error_state is None:
            specialist_error_state = agent_res.error_state

    # ------------------------------------------------------------------
    # Stage 3: build_store
    # ------------------------------------------------------------------
    t_build = time.perf_counter()
    try:
        raw_store = build_evidence_store(claim, agent_results)
    except (ValueError, ValidationError) as exc:
        build_ms = round((time.perf_counter() - t_build) * 1000.0, 3)
        err_msg = sanitize_message(f"build_store failed ({type(exc).__name__}): {exc}")
        trace.append(
            StageRecord(
                stage="build_store",
                status=StageStatus.FAILED,
                duration_ms=build_ms,
                items_produced=0,
                messages=[err_msg],
            )
        )
        trace.extend(
            _skipped_stages(
                ["enrich", "retrieve_clauses", "arbitrate_gate", "finalize"],
                "Skipped because EvidenceStore assembly failed.",
            )
        )
        return PipelineResult(
            claim_id=claim.claim_id,
            status=PipelineStatus.FAILED_SAFE,
            requires_manual_handling=True,
            decision=None,
            evidence_store=None,
            citation_check=None,
            fired_rule=None,
            accepted=False,
            rejected_decision=None,
            error_state=ErrorState.EXTRACTION_FAILED,
            messages=[err_msg, MANUAL_HANDLING_MESSAGE],
            trace=trace,
        )
    build_ms = round((time.perf_counter() - t_build) * 1000.0, 3)
    trace.append(
        StageRecord(
            stage="build_store",
            status=StageStatus.OK,
            duration_ms=build_ms,
            items_produced=len(raw_store.evidences),
            messages=[],
        )
    )

    # ------------------------------------------------------------------
    # Stage 4: enrich (fraud aggregator + consistency auditor)
    # ------------------------------------------------------------------
    t_enrich = time.perf_counter()
    enriched_store = enrich_store(raw_store)
    enrich_ms = round((time.perf_counter() - t_enrich) * 1000.0, 3)
    trace.append(
        StageRecord(
            stage="enrich",
            status=StageStatus.OK,
            duration_ms=enrich_ms,
            items_produced=len(enriched_store.fraud.signals) + len(enriched_store.consistency.issues),
            messages=[
                f"fraud_score={enriched_store.fraud.score:.4f}, "
                f"consistency={enriched_store.consistency.status.value}"
            ],
        )
    )

    # ------------------------------------------------------------------
    # Stage 5: retrieve_clauses
    # ------------------------------------------------------------------
    t_ret = time.perf_counter()
    try:
        clauses = load_contract_clauses(clauses_path, relative_to=REPO_ROOT)
    except (OSError, ValueError, ValidationError) as exc:
        ret_ms = round((time.perf_counter() - t_ret) * 1000.0, 3)
        err_msg = sanitize_message(f"Contract clause loading failed ({type(exc).__name__}): {exc}")
        trace.append(
            StageRecord(
                stage="retrieve_clauses",
                status=StageStatus.FAILED,
                duration_ms=ret_ms,
                items_produced=0,
                messages=[err_msg],
            )
        )
        trace.extend(
            _skipped_stages(
                ["arbitrate_gate", "finalize"],
                "Skipped because contract clauses could not be loaded.",
            )
        )
        return PipelineResult(
            claim_id=claim.claim_id,
            status=PipelineStatus.FAILED_SAFE,
            requires_manual_handling=True,
            decision=None,
            evidence_store=enriched_store,
            citation_check=None,
            fired_rule=None,
            accepted=False,
            rejected_decision=None,
            error_state=ErrorState.EXTRACTION_FAILED,
            messages=[err_msg, MANUAL_HANDLING_MESSAGE],
            trace=trace,
        )

    retrieved = retrieve_clauses(enriched_store, clauses)
    ret_ms = round((time.perf_counter() - t_ret) * 1000.0, 3)
    trace.append(
        StageRecord(
            stage="retrieve_clauses",
            status=StageStatus.OK,
            duration_ms=ret_ms,
            items_produced=len(retrieved),
            messages=[f"retrieved={[rc.clause.clause_id for rc in retrieved]}"],
        )
    )

    # ------------------------------------------------------------------
    # Stage 6: arbitrate_gate (blind arbiter + citation validator)
    # ------------------------------------------------------------------
    t_arb = time.perf_counter()
    outcome = arbitrate_validated(enriched_store, retrieved, clauses)
    arb_ms = round((time.perf_counter() - t_arb) * 1000.0, 3)
    gate_msgs = [sanitize_message(m) for m in outcome.messages]
    if outcome.accepted:
        arb_status = StageStatus.OK
    elif outcome.decision is not None:
        arb_status = StageStatus.DEGRADED
    else:
        arb_status = StageStatus.FAILED
    trace.append(
        StageRecord(
            stage="arbitrate_gate",
            status=arb_status,
            duration_ms=arb_ms,
            items_produced=1 if outcome.decision is not None else 0,
            messages=[
                f"fired_rule={outcome.fired_rule}, accepted={outcome.accepted}",
                *gate_msgs,
            ],
        )
    )

    # ------------------------------------------------------------------
    # Stage 7: finalize
    # ------------------------------------------------------------------
    t_fin = time.perf_counter()
    if outcome.decision is None:
        final_status = PipelineStatus.FAILED_SAFE
        final_error = outcome.error_state or ErrorState.CITATION_INVALID
        requires_manual = True
        final_msgs = [*gate_msgs, MANUAL_HANDLING_MESSAGE]
    elif not outcome.accepted:
        final_status = PipelineStatus.HUMAN_REVIEW
        final_error = outcome.error_state or ErrorState.CITATION_INVALID
        requires_manual = True
        final_msgs = list(gate_msgs)
    elif outcome.decision.route is Route.AUTOMATIC:
        final_status = PipelineStatus.DECIDED
        final_error = None
        requires_manual = False
        final_msgs = []
    elif outcome.decision.route is Route.FRAUD_REVIEW:
        final_status = PipelineStatus.FRAUD_REVIEW
        final_error = specialist_error_state or ErrorState.NEEDS_HUMAN_REVIEW
        requires_manual = True
        final_msgs = []
    else:
        final_status = PipelineStatus.HUMAN_REVIEW
        final_error = specialist_error_state or ErrorState.NEEDS_HUMAN_REVIEW
        requires_manual = True
        final_msgs = []

    fin_ms = round((time.perf_counter() - t_fin) * 1000.0, 3)
    trace.append(
        StageRecord(
            stage="finalize",
            status=StageStatus.OK if final_status is not PipelineStatus.FAILED_SAFE else StageStatus.FAILED,
            duration_ms=fin_ms,
            items_produced=1 if outcome.decision is not None else 0,
            messages=[f"status={final_status.value}, requires_manual_handling={requires_manual}"],
        )
    )

    return PipelineResult(
        claim_id=claim.claim_id,
        status=final_status,
        requires_manual_handling=requires_manual,
        decision=outcome.decision,
        evidence_store=enriched_store,
        citation_check=outcome.citation_check,
        fired_rule=outcome.fired_rule,
        accepted=outcome.accepted,
        rejected_decision=outcome.rejected_decision,
        error_state=final_error,
        messages=final_msgs,
        trace=trace,
    )
