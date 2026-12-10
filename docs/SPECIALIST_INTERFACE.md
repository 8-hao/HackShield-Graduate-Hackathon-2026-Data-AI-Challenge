# VeriClaim Specialist Agent Interface

New modality specialists (such as an **image agent** for VehiDE vehicle damage photos or an audio transcription agent) plug into the deterministic orchestrator without modifying pipeline control logic.

## 1. Function Signature

A specialist is registered as a `SpecialistSpec(name, run)` in `src/orchestrator.py`:

```python
from src.agents.models import AgentResult
from src.input_validation import ClaimInput, ValidationResult
from src.orchestrator import SpecialistContext, SpecialistSpec

def run_image_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    ...
```

To enable a new specialist by default, append `SpecialistSpec(name="image_agent", run=run_image_specialist)` to `DEFAULT_SPECIALISTS` in `src/orchestrator.py`, or pass a custom `specialists=(*DEFAULT_SPECIALISTS, SpecialistSpec(...))` tuple to `run_claim(...)`.

## 2. Requirements for an Image Specialist

1. **Modality & IDs**:
   - `source_type` MUST be `SourceType.IMAGE` (`"image"`).
   - Every `evidence_id` MUST match `^ev-img-[a-z0-9-]+$` (e.g., `ev-img-left-door-damage`) and stay unique across all attachments.
   - `source_ref` and `source_files` MUST be relative paths confined inside `context.allowed_root` (never absolute local paths).
2. **Confidence**:
   - Use values strictly below `1.0` (e.g., model detection confidence in `[0.0, 0.99]`) to distinguish visual inference from exact JSON form fields (`1.0`).
3. **Graceful Errors (Never Raise)**:
   - Return `AgentResult(agent_name="image_agent", evidences=partial, error_state=ErrorState.LOW_QUALITY, messages=[...])` for unreadable/blurry images, or `ErrorState.EXTRACTION_FAILED` if inference fails.
   - If a specialist raises a transient `OSError`, the orchestrator retries at most once; any remaining exception is caught and converted to `extraction_failed` so the claim routes safely to `human_review`.
4. **Strict Separation of Concerns**:
   - Specialists **only extract facts** into `Evidence` cards. They must never compute fraud scores, detect cross-modality contradictions, or decide coverage.
5. **Raw File I/O Boundary**:
   - Place the specialist module under `src/agents/` so it stays inside the architecture's raw-file boundary verified by `tests/test_extraction.py`.
