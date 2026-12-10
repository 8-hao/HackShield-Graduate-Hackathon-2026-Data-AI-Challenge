# VeriClaim — Plain-English Explainer

## The Problem (in 5 Lines)

1. A car-insurance claim arrives as a bundle of forms, photos, and repair quotes that take humans time to cross-check.
2. Fast black-box AI can guess a decision, but insurers, regulators, and juries need **proof**, not guesses.
3. If an AI hallucinates a policy clause or misreads a number, a customer is unfairly denied or a bad payout slips through.
4. VeriClaim separates **reading raw files** from **judging the claim** so every conclusion must cite a real, numbered piece of evidence.
5. Whenever files are missing, damaged, or contradictory, VeriClaim flags the case for a **human reviewer** instead of inventing an answer.

---

## The Courthouse Analogy

To understand VeriClaim without reading a single line of code, picture a strict **courthouse**:

- **The Receptionist** (`input_validation.py`): inspects the incoming claim folder at the door, blocks unsafe paths or broken files, and lists any missing attachments.
- **The Specialist Clerks** (`agents/form_agent.py`, `agents/document_agent.py`): the *only* staff allowed to open raw claim files. Each clerk writes clean, numbered **evidence cards** and never argues about who is right.
- **The Evidence Box** (`evidence_store.py`, `evidence_builder.py`): a locked, schema-checked box (`EvidenceStore`) holding every numbered evidence card (`ev-...`), a fraud risk summary, and a consistency report.
- **The Fraud Analyst & Consistency Auditor** (`fraud/`, `consistency/auditor.py`): blind reviewers who read *only* the numbered cards in the box to spot number/date mismatches or missing paperwork.
- **The Law Library** (`contract/clauses.py`, `contract/retrieval.py`): reads the static insurance contract (`C-01`–`C-05`) and pulls the candidate policy clauses triggered by cards in the box.
- **The Blind Judge** *(Planned — not built yet)*: will read only the Evidence Box and retrieved clauses to write a verdict (`Decision`) and payout letter — never seeing the raw files.
- **The Citation Auditor** (`citations.py`): checks every verdict before release and rejects it (`citation_invalid`) if it cites any card or clause that does not exist or was not retrieved.

---

## Architecture & Pipeline Diagram

![VeriClaim Courthouse Pipeline](diagrams/pipeline.svg)

> **Honest status check**: Solid teal boxes are built and verified by **96 passing tests** today. Dashed amber boxes (**Image Clerk**, **Blind Judge / Arbiter**, **Orchestrator / Router**, and **Output Letter Generator**) are **planned next steps** and are not implemented yet.

---

## Component-by-Component Guide

### 1. Reception — Input Validator (`src/input_validation.py`, `src/errors.py`)
- **What it does**: Checks that the claim folder exists, parses `claim.json` (or `claims.json` + `policies.json`) into one strict `ClaimInput` shape, enforces `allowed_root` path safety against directory traversal and escaping symlinks, rejects empty/oversized files, and records missing attachments.
- **What it never does**: Never crashes on malformed input (always returns a structured `ValidationResult` with `invalid_input`), and never rejects a well-formed claim like `CLM-SYN-002` just because one optional modality is absent.
- **Real example**: `CLM-SYN-002` has only a front-bumper image and no repair quote, yet Reception accepts it (`ok=True`, `missing_files=[]`) so it reaches the pipeline and lands in human review.

### 2. The Evidence Box — Schema & Builder (`src/evidence_store.py`, `src/evidence_builder.py`)
- **What it does**: Mirrors `contracts/evidence-store.schema.json` using strict Pydantic v2 models (`extra="forbid"`), provides `has_evidence_id(store, id)`, rejects duplicate evidence IDs, and preserves any clerk failure messages inside `consistency.issues`.
- **What it never does**: Never opens raw claim files, never invents fields outside the JSON schema, and never hides extraction errors.
- **Real example**: Every assembled store for `CLM-DEMO-001` and `CLM-SYN-001`–`004` validates against both Pydantic and the official Draft 2020-12 JSON Schema file.

### 3. Form Clerk (`src/agents/form_agent.py`)
- **What it does**: Turns a validated `ClaimInput` into structured `ev-form-*` cards at confidence `1.00`, including an attachment inventory card (`ev-form-attachments-declared`) listing declared types, paths, and any files missing on disk.
- **What it never does**: Never compares form numbers against repair quotes, never computes fraud scores, and never makes coverage decisions.
- **Real example**: On `CLM-SYN-002`, it writes `ev-form-attachments-declared`: *"Declared attachments: 1 image; no pdf. Missing on disk: none."* — telling downstream blind stages that no PDF exists without opening a folder.

### 4. Document Clerk (`src/agents/document_agent.py`)
- **What it does**: Reads repair quote text files (`.txt` standing in for PDF text) inside `allowed_root` with strictly relative paths, extracting `Montant total TTC` (`0.90`), `Date du devis` validated as a real ISO date (`0.90`), `Reference` (`0.85`), `Zone`, and `Vehicule` (`0.80`). Empty/binary files return `low_quality`; missing or ambiguous totals return `extraction_failed` while keeping partial fields.
- **What it never does**: Never raises unhandled exceptions on garbage files, never grabs random numbers off non-total lines, and never flags contradictions against the claim form.
- **Real example**: On `CLM-SYN-003`, it extracts `ev-pdf-estimate-amount` (`1850 EUR`, confidence `0.90`) and `ev-pdf-estimate-date` (`2026-11-18`, confidence `0.90`).

![Real Evidence Card from CLM-SYN-003](diagrams/evidence-card.svg)

### 5. Blind Fraud Analyst (`src/fraud/signals.py`, `src/fraud/aggregator.py`, `src/fraud/metrics.py`)
- **What it does**: Reads only the `EvidenceStore`, runs pure signals (`AMOUNT_MISMATCH`, `ESTIMATE_BEFORE_INCIDENT`, `DECLARATION_DATE_ORDER`), and combines weights via **Noisy-OR**: `score = 1 - product(1 - weight_i)`. Also computes precision/recall/F1, confusion matrices, and weight sensitivity reports.
- **What it never does**: Never reads raw files, never penalizes missing documents as fraud (missing files are recorded as `not_evaluated` per Clause `C-03`), and never states that fraud is "proven".
- **Real example**: On `CLM-SYN-001`, declared `1850 EUR` matches estimate `1850 EUR` → score `0.0000` (`low`). On `CLM-SYN-003`, two signals combine to **0.8375** (`high`).

### 6. Blind Consistency Auditor & Enricher (`src/consistency/auditor.py`, `src/pipeline_stages.py`)
- **What it does**: Produces a new, immutable `EvidenceStore` via `enrich_store(store)`. Marks `inconsistent` when fraud score reaches `0.50` or incident date falls outside `[effective_from, effective_to]`; marks `ambiguous` when attachments are missing or clerks reported errors; marks `consistent` when all checks pass. Every issue cites evidence IDs in brackets.
- **What it never does**: Never mutates the input store, never drops clerk failure messages, and never reads files from disk.
- **Real example**: `CLM-SYN-001` is `consistent` (0 issues); `CLM-SYN-002` is `ambiguous` (`[ev-form-attachments-declared]`); `CLM-SYN-003` is `inconsistent` citing 4 evidence IDs.

### 7. Law Library & Clause Retrieval (`src/contract/clauses.py`, `src/contract/retrieval.py`)
- **What it does**: Loads static contract Markdown clauses (`C-01`–`C-05`, rejecting empty or duplicate clause files) and retrieves a **candidate set** of applicable clauses from the `EvidenceStore`, attaching the exact `trigger_evidence_ids` that caused each clause to fire.
- **What it never does**: Never retrieves a clause without at least one existing triggering `evidence_id`, never guesses coverage priority (the future Judge decides priority, e.g. `C-02` exclusion over `C-03`), and never duplicates fraud threshold math (uses `FRAUD_REVIEW_THRESHOLD` directly).
- **Real example**: On enriched `CLM-SYN-001`, retrieval returns `['C-01', 'C-05']` (exact match with `expected-results.json`). Note: the standalone `make clauses CLAIM_ID=CLM-SYN-003` command runs before enrichment today, so it prints `C-01` and `C-05`; after `enrich_store`, retrieval returns `['C-01', 'C-04', 'C-05']`.

### 8. Citation Auditor & Decision Schema (`src/citations.py`)
- **What it does**: Defines the strict `Decision` Pydantic model (enforcing `route == automatic` ⇔ `needs_human_review == False`) and `validate_citations`, which checks every cited ID against two separate namespaces (`^ev-[a-z0-9-]+$` and `^C-[0-9]{2}$`), rejects duplicates/empty/malformed/missing IDs, enforces decision-shape rules (`covered`/`not_covered` must cite at least one evidence AND one clause), and rejects unretrieved clauses as `unsupported`.
- **What it never does**: Never makes a coverage decision itself (that belongs to the planned Judge), and never touches disk.
- **Real example**: Validating `["ev-form-fake", "C-99"]` returns `ok=False`, `error_state="citation_invalid"`, messages: *Evidence ID not found in EvidenceStore: 'ev-form-fake'; Clause ID not found in contract: 'C-99'; Decision 'covered' must cite at least 1 evidence and 1 contract clause.*. Validating `["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"]` on `CLM-SYN-001` returns `ok=True`.

### 9. Planned Components (Not Built Yet)
- **Image Clerk** *(Planned)*: Analyze vehicle damage photos (e.g., VehiDE / SVG overlays) into `ev-img-*` cards.
- **Blind Judge / Arbiter** *(Planned)*: Produce the final `Decision` and `eligible_amount_eur` using only the enriched `EvidenceStore` and retrieved clauses.
- **Orchestrator & Router** *(Planned)*: Run the full pipeline end-to-end and enforce routing (`inconsistent` → human/fraud review even if fraud score `< 0.50`).
- **Output Letter Generator** *(Planned)*: Draft the plain-language policyholder response letter.

---

## Walkthrough 1: `CLM-SYN-003` (High-Risk Contradictions → Fraud Review)

1. **Reception** validates `CLM-SYN-003` from `data/synthetic-dataset/claims.json` + `policies.json` (`POL-SYN-AUTO-003`, deductible `750 EUR`, effective `2026-06-01` to `2026-12-31`).
2. **Form Clerk** writes 9 cards (`confidence=1.00`), including:
   - `ev-form-incident-date`: *"Declared incident date is 2026-11-25."*
   - `ev-form-declared-amount`: *"Declared estimated damage amount is 9800 EUR."*
3. **Document Clerk** reads `sample-claim/repair-estimate.txt` and writes 5 cards, including:
   - `ev-pdf-estimate-amount`: *"Repair estimate total amount is 1850 EUR."* (`confidence=0.90`)
   - `ev-pdf-estimate-date`: *"Repair estimate is dated 2026-11-18."* (`confidence=0.90`)
   - Neither clerk flags any contradiction — extraction stays neutral.
4. **Fraud Analyst** evaluates the cards blindly:
   - `AMOUNT_MISMATCH` (weight `0.75`): `9800 EUR` vs `1850 EUR` (`5.30x` ratio) `[ev-form-declared-amount, ev-pdf-estimate-amount]`
   - `ESTIMATE_BEFORE_INCIDENT` (weight `0.35`): quote `2026-11-18` precedes incident `2026-11-25` by 7 days `[ev-pdf-estimate-date, ev-form-incident-date]`
   - **Noisy-OR score**: `1 - (1 - 0.75) × (1 - 0.35) = 0.8375` (`high`, above `0.50`). This is a **signal requiring human fraud review**, never proof of fraud.
5. **Consistency Auditor** marks status **`inconsistent`** citing all 4 evidence IDs.
6. **Law Library** retrieves candidate clauses **`C-01, C-04, C-05`** (including required `C-01` and `C-04`).

![Noisy-OR Fraud Score Combination](diagrams/fraud-noisy-or.svg)

---

## Walkthrough 2: `CLM-SYN-002` (Missing Document → Human Review, Not Fraud)

1. **Reception** inspects `CLM-SYN-002` (collision on `2026-11-20`, declared `4200 EUR`, policy `POL-SYN-AUTO-002`, only `damage-front-bumper.svg` attached). Because the folder record is structurally valid and has an existing attachment, Reception returns `ok=True` — it does **not** reject it as `invalid_input`.
2. **Form Clerk** writes 9 cards, including `ev-form-attachments-declared`: *"Declared attachments: 1 image; no pdf. Missing on disk: none."*.
3. **Document Clerk** sees no PDF attachment and returns cleanly with 0 cards and no crash.
4. **Fraud Analyst** marks `AMOUNT_MISMATCH` and `ESTIMATE_BEFORE_INCIDENT` as **`not evaluated`** (missing quote). Per Clause `C-03`, missing evidence never increases the fraud score: score stays **`0.0000`** (risk band **`unknown`**).
5. **Consistency Auditor** marks status **`ambiguous`** with issue: *"No repair estimate (pdf) attachment declared; amount/date checks not evaluated [ev-form-attachments-declared]"*.
6. **Law Library** retrieves **`C-01, C-03`** (`C-03` triggered by `ev-form-attachments-declared`), directing the future Judge/Router to send the claim to **human review**.

---

## Deterministic vs. Probabilistic

- **100% Deterministic today**: Every single module currently built in `src/` — input validation, Pydantic schemas, form extraction, regex quote parsing, Noisy-OR scoring, consistency auditing, clause loading/retrieval, citation validation, and all **96** tests — is purely deterministic Python code with zero LLM or network calls. Given the same claim, it produces the exact same output every time.
- **Probabilistic (0% today — planned later)**: Future optional stages such as a vision model for the Image Clerk or an LLM assisting the Blind Judge or letter drafting will be probabilistic — which is precisely why the deterministic Evidence Box, blindness wall, and Citation Auditor were built first to guard them.

---

## How We Prove the Judge Cannot See Raw Files

VeriClaim enforces the blindness boundary with **two automated tests** that run on every `make test`:

1. **Code-level boundary scan (`test_no_raw_file_io_outside_agents_and_input_validation`)**: Scans every `.py` file under `src/`. Only `src/agents/`, `src/input_validation.py`, and the static contract reference loader (`src/contract/clauses.py`) are permitted to call `open(`, `read_text`, or `read_bytes`. `src/fraud/`, `src/consistency/`, `src/contract/retrieval.py`, `src/citations.py`, `src/evidence_builder.py`, and `src/pipeline_stages.py` contain **zero** file-reading calls.
2. **Runtime disk-disabled blindness tests**: `test_blindness_retrieval_and_citation_validation_never_touch_disk` and `test_blindness_enrich_store_works_with_file_io_disabled` serialize an `EvidenceStore` to JSON, monkeypatch `builtins.open`, `Path.open`, `Path.read_text`, and `Path.read_bytes` to raise `PermissionError`, and verify that fraud scoring, consistency auditing, clause retrieval, and citation validation all succeed with disk I/O completely blocked.

---

## Real Test Results & Measured Metrics

### Automated Test Suite (`make test`)
- **Total**: **96 passed** in `0.19s` (0 failed, 0 skipped)
- `tests/test_contract_and_citations.py`: **13** tests passing
- `tests/test_evidence_store.py`: **28** tests passing
- `tests/test_extraction.py`: **18** tests passing
- `tests/test_fraud_and_consistency.py`: **9** tests passing
- `tests/test_input_validation.py`: **28** tests passing

### The 4 Synthetic Cases (Live `make fraud` + Enriched Retrieval)

| Claim | Fraud Score | Risk Band | Consistency | Enriched Clauses Retrieved | Expected Citations | Expected Route |
| --- | ---: | --- | --- | --- | --- | --- |
| `CLM-SYN-001` | `0.0000` | `low` | `consistent` | `C-01, C-05` | `C-01, C-05` | `automatic` |
| `CLM-SYN-002` | `0.0000` | `unknown` | `ambiguous` | `C-01, C-03` | `C-03` | `human_review` |
| `CLM-SYN-003` | `0.8375` | `high` | `inconsistent` | `C-01, C-04, C-05` | `C-01, C-04` | `fraud_review` |
| `CLM-SYN-004` | `0.4800` | `watch` | `ambiguous` | `C-02, C-03` | `C-02` | `automatic` |

### Clause Retrieval Recall & Precision (Enriched Stores vs. `expected-results.json`)

| Claim | Retrieved | Required | Extra Candidates | Recall | Precision |
| --- | --- | --- | --- | ---: | ---: |
| `CLM-SYN-001` | `C-01, C-05` | `C-01, C-05` | `none` | 1.00 | 1.00 |
| `CLM-SYN-002` | `C-01, C-03` | `C-03` | `C-01` | 1.00 | 0.50 |
| `CLM-SYN-003` | `C-01, C-04, C-05` | `C-01, C-04` | `C-05` | 1.00 | 0.67 |
| `CLM-SYN-004` | `C-02, C-03` | `C-02` | `C-03` | 1.00 | 0.50 |

- **Overall retrieval**: Recall = **1.00**, Precision = **0.67** (retrieval supplies candidate clauses; the planned Judge selects final priority, e.g. `C-02` over `C-03`).

### Held-Out Fraud Evaluation (10 Synthetic Variants in Temporary Folders)

| Case | Declared | Score | Predicted Band | Expected Band | Fraud-Review Route Match | Consistency |
| --- | ---: | ---: | --- | --- | --- | --- |
| `HO-01-exact` | 1850 EUR | 0.0000 | `low` | `low` | Yes | `consistent` |
| `HO-02-plus-5pct` | 1942 EUR | 0.0000 | `low` | `low` | Yes | `consistent` |
| `HO-03-plus-20pct` | 2220 EUR | 0.0000 | `low` | `low` | Yes | `consistent` |
| `HO-04-x1.5` | 2775 EUR | 0.2000 | `watch` | `low` | Yes | `consistent` |
| `HO-05-x3.0` | 5550 EUR | 0.5500 | `high` | `high` | Yes | `inconsistent` |
| `HO-06-x6.0` | 11100 EUR | 0.7500 | `high` | `high` | Yes | `inconsistent` |
| `HO-07-est-after-inc` | 1850 EUR | 0.0000 | `low` | `low` | Yes | `consistent` |
| `HO-08-outside-policy` | 1850 EUR | 0.0000 | `low` | `low` | Yes | `inconsistent` |
| `HO-09-est-before-only` | 1850 EUR | 0.3500 | `watch` | `watch` | Yes | `consistent` |
| `HO-10-est-before-and-3x` | 5550 EUR | 0.7075 | `high` | `high` | Yes | `inconsistent` |

- **Binary `fraud_review` metrics (`compute_fraud_metrics`)**: Precision = **1.00**, Recall = **1.00**, F1 = **1.00** (`TP=3, FP=0, TN=7, FN=0`).
- **3-band mismatch reported honestly**: `HO-04-x1.5 (predicted=watch, expected=low, score=0.2000)` (`HO-04-x1.5` lands right on the `0.20` watch threshold while still staying safely below `0.50` fraud review).

---

## Honest Limits

1. **Expert-prior weights, not learned**: The fraud weights (`AMOUNT_MISMATCH` bands `0.20`/`0.55`/`0.75`, `ESTIMATE_BEFORE_INCIDENT` = `0.35`) are hand-chosen expert priors set while `CLM-SYN-004` was known — they are not trained on historical insurance data.
2. **Thin margin on `CLM-SYN-004`**: Because `CLM-SYN-004` reuses `sample-claim/repair-estimate.txt` (`1850 EUR`, `2026-11-18`) alongside declared `3100 EUR` on `2026-11-28`, it scores **`0.48`** — just **`+0.02`** below the `0.50` fraud-review line. Our sensitivity sweep shows all 4 synthetic cases stay on their expected side only for `ESTIMATE_BEFORE_INCIDENT` weights in **`[0.00, 0.35]`** (step `0.05`).
3. **Small evaluation set**: 4 core synthetic cases and 10 held-out variants test logic cleanly, but real deployment requires a larger labeled dataset.
4. **Partial deterministic support check**: `validate_citations` proves that every cited ID exists and every cited clause was retrieved from the store, but it cannot verify whether free-text prose in `explanation` semantically twists a valid card's meaning.
5. **CLI stage note**: `make clauses CLAIM_ID=CLM-SYN-003` currently inspects the pre-enrichment store (`C-01`, `C-05`), whereas running `enrich_store` first retrieves `C-01`, `C-04`, `C-05`. The planned Orchestrator will wire all stages in order.
6. **No latency or LLM cost figures yet**: Because no LLM or vision model is wired yet, we report no invented latency or API cost numbers.

---

## Glossary

- **EvidenceStore**: The single structured JSON "Evidence Box" holding all extracted evidence cards, the fraud assessment, and the consistency report for one claim.
- **`evidence_id`**: A unique lowercase card tag matching `^ev-[a-z0-9-]+$` (such as `ev-pdf-estimate-amount`) that lets decisions point to an exact fact.
- **Clause**: A numbered rule from the insurance contract matching `^C-[0-9]{2}$` (such as `C-01` Collision damage or `C-03` Evidence requirement).
- **Citation**: Any reference listed on a decision — either an `evidence_id` or a contract `clause` ID — verified by the Citation Auditor.
- **Blind**: An architectural rule meaning downstream analysis and judging modules receive only the validated `EvidenceStore` and contract clauses, never raw claim files.
- **Deterministic**: Code that always produces the exact same output for the same input, using explicit rules and math rather than random or probabilistic AI guesses.
- **Noisy-OR**: A transparent formula, `1 - product(1 - weight_i)`, that combines multiple independent risk weights into a single score between `0.00` and `1.00` that never decreases when new signals are added.
- **Threshold**: A fixed numeric cutoff (`0.20` for the watch band, `0.50` for triggering human fraud review and Clause `C-04`).

---

## What Is Next

1. **Image Specialist Clerk**: Extract structured damage zones and severity cards (`ev-img-*`) from claim photos (VehiDE / SVG fixtures).
2. **Blind Judge (Arbiter)**: Consume only the enriched `EvidenceStore` and retrieved clauses to produce a validated `Decision` (resolving clause priority such as `C-02` exclusion over `C-03`) and calculate `eligible_amount_eur`.
3. **Deterministic Orchestrator & Router**: Chain Reception → Clerks → Evidence Box → Fraud/Consistency → Clause Retrieval → Blind Judge → Citation Auditor, ensuring `inconsistent` claims always route to human/fraud review even if `fraud.score < 0.50`.
4. **Policyholder Letter & Evaluation Dashboard**: Generate draft explanation letters and export `results/example-decision.json` with full end-to-end metrics.
