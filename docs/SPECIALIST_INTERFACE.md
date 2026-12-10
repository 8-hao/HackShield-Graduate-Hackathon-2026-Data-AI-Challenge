# VeriClaim Specialist Agent Interface

New modality specialists (such as an audio transcription agent or a future VehiDE photo vision model) plug into the deterministic orchestrator without modifying pipeline control logic.

## 1. Function Signature & Registration

A specialist is registered as a `SpecialistSpec(name, run)` in `src/orchestrator.py`:

```python
from src.agents.models import AgentResult
from src.input_validation import ClaimInput, ValidationResult
from src.orchestrator import SpecialistContext, SpecialistSpec

def run_my_specialist(
    claim: ClaimInput,
    validation: ValidationResult,
    context: SpecialistContext,
) -> AgentResult:
    ...
```

To enable a specialist by default, append `SpecialistSpec(name="<name>", run=<fn>)` to `DEFAULT_SPECIALISTS` in `src/orchestrator.py`, or pass a custom `specialists=(*DEFAULT_SPECIALISTS, SpecialistSpec(...))` tuple to `run_claim(...)`.

## 2. Worked Example: `src/agents/image_agent.py`

`src/agents/image_agent.py` is the built-in second-modality specialist registered in `DEFAULT_SPECIALISTS`:

```python
from src.agents.image_agent import run_image_agent
from src.orchestrator import SpecialistSpec

DEFAULT_SPECIALISTS = (
    SpecialistSpec(name="form_agent", run=_form_specialist),
    SpecialistSpec(name="document_agent", run=_document_specialist),
    SpecialistSpec(name="image_agent", run=run_image_agent),
)
```

How `run_image_agent` conforms to every rule of the interface:
- **Modality & IDs**: reads only `SourceType.IMAGE` attachments inside `context.allowed_root` and emits unique `^ev-img-[a-z0-9-]+$` cards (`ev-img-1-summary`, `ev-img-1-zone`, `ev-img-1-damage-state`, `ev-img-inventory`) with relative `source_ref` and `source_files`.
- **Content-only & safety**: checks file size via `stat` before reading (`<= 2 MiB`), rejects `<!doctype` and `<!entity` case-insensitively on raw bytes before `xml.etree.ElementTree.fromstring`, and derives zone and damage state strictly from SVG content (never filenames).
- **Calibrated honesty in confidence**: uses `0.75` for literal SVG labels, `0.70` for damage-state rules, and `0.50` for `"unknown"` when neither marker nor intact wording is present — staying below `1.0` (structured JSON) and `0.80` (`CONFIDENCE_MIN_AUTOMATIC`).
- **Graceful errors (never raises)**: returns `ErrorState.LOW_QUALITY` for empty/oversized/corrupted/unsafe SVGs and `ErrorState.EXTRACTION_FAILED` for missing files or unsupported raster photographs (`.png`/`.jpg` such as VehiDE), routing those claims safely to human review.
- **Separation of concerns & raw I/O boundary**: lives under `src/agents/` (preserving the raw-file boundary verified by `tests/test_extraction.py`) and strictly extracts facts without comparing against the claim description, scoring fraud, or deciding coverage.
