# VeriClaim Hackathon Technical Report

**Traceable, Blind-Arbiter Automobile Insurance Claim Triage Prototype**

- **Repository Branch**: `BRANCH_ORTwins`
- **Date**: December 10, 2026
- **PDF Deliverable**: [REPORT.pdf](REPORT.pdf) (23-page illustrated technical report built via `python3 docs/report/build_pdf.py`)
- **Source Verification**: Every metric, citation, score, and latency number in this report is copied verbatim from repository outputs (`results/evaluation.md`, `results/evaluation.json`, `results/summary.md`, `results/cases/CLM-SYN-00*.json`, `results/degraded/summary.md`, `results/bench.md`, `results/traceability_audit.md`) and live test runs (`make test`, `make fraud`).

---

## 1. Team Table

| Field | Details |
| --- | --- |
| **Team Name (as registered)** | OR Twins |
| **Member 1** | Redouane HSSAYN (`hnrdwan751@gmail.com`) |
| **Member 2** | Oumaima BAKRI (`oumaima.bakri08@gmail.com`) |
| **Delivery Branch** | `BRANCH_ORTwins` |

---

## 2. Project Description

Automobile insurance claim triage requires transforming a heterogeneous dossier — typically a claim declaration form, a garage repair quote, and damage visuals — into one of three operational outcomes: an automatic coverage decision (`covered` or `not_covered`), a referral to a human claims adjuster (`human_review`), or a referral to a fraud investigator (`fraud_review`). In practice, automation fails in two opposite ways: either it silently hallucinates facts or contract rules without proof, or it accuses policyholders of fraud without auditable evidence.

**VeriClaim** is a deterministic, fully traceable prototype designed around a single guiding metaphor — a **courthouse**:

- **Reception (Input Validator)** inspects each incoming folder for valid structure and safe relative file paths before any processing begins.
- **Clerks (Modality Specialists)** are the only components permitted to open raw claim files (JSON forms, text repair estimates, and synthetic SVG drawings); they convert raw files into standardized, numbered **evidence cards** stored inside a central **EvidenceStore** (a strictly typed JSON container validated against a formal schema).
- **The Blind Judge (Arbiter)** reads *only* the numbered evidence cards and relevant policy clauses (`C-01`–`C-05`), never the original claim files.
- **The Citation Auditor (Citation Gate)** inspects every draft verdict and rejects any decision that cites an invented evidence ID, a missing clause, or an unretrieved clause, substituting a validated human-review fallback.

Rather than chasing broad but unverified generative coverage, our team prioritized a complete, end-to-end, rigorously measured chain where **0% of released decisions lack valid citations** (`results/evaluation.md`), every degraded input ends in a safe usable state (`68/68` on Set T and `41/41` on Set D), and **fraud is never stated as proven** — only flagged as an explainable review signal for human investigators.

---

## 3. Implemented Architecture and Workflow

VeriClaim executes a fixed, seven-stage deterministic workflow coordinated by `src/orchestrator.py`. Nothing in the system decides dynamically which control steps run; every stage emits a structured `StageRecord` with status, item count, messages, and execution duration in milliseconds.

*(Illustrated in [REPORT.pdf](REPORT.pdf), Page 3 — Courthouse Architecture Map.)*

### 3.1 Pipeline Stages

1. **Input Validation (`src/input_validation.py`)**: Normalizes both starter dossier shapes (`data/sample-claim/claim.json` and `data/synthetic-dataset/claims.json` + `policies.json`) into a single `ClaimInput` model. Enforces path safety by resolving every attachment path inside an explicit `allowed_root` (blocking absolute paths, `../` traversal, and escaping symlinks), rejects malformed JSON or missing required fields with `ErrorState.INVALID_INPUT`, and tolerates partially missing attachments while rejecting claims whose declared attachments are completely absent on disk.
2. **Modality Specialists (`src/agents/`)**: Three built-in specialists execute through a pluggable `SpecialistSpec` registry (`docs/SPECIALIST_INTERFACE.md`), with at most one automatic retry on transient operating-system I/O errors (`OSError`) prepared for future external specialists:
   - **`form_agent`** (`src/agents/form_agent.py`): Extracts structured JSON fields (incident date, incident type, description, declared amount, policy ID and effective dates, coverage list, deductible, reporter, optional `declared_at`, and the attachment inventory card `ev-form-attachments-declared`) at confidence `1.00`.
   - **`document_agent`** (`src/agents/document_agent.py`): Reads text repair quotes (standing in for PDF text) and extracts `Montant total TTC` (total amount, confidence `0.90`), `Date du devis` (validated with ISO calendar parsing, confidence `0.90`), reference (`0.85`), and vendor/zone/line items (`0.80`). Rejects ambiguous multi-total documents with `ErrorState.EXTRACTION_FAILED` and empty/binary files with `ErrorState.LOW_QUALITY` without crashing.
   - **`image_agent`** (`src/agents/image_agent.py`): Safely parses synthetic SVG files using Python's standard library XML parser after checking file size via `stat` (`<= 2 MiB`) and rejecting `<!doctype` / `<!entity` declarations case-insensitively on raw bytes. Extracts zone labels (`0.75`), damage state (`0.70` when red dashed highlight marker or French intact wording is present; `0.50` `"unknown"` otherwise), strictly from SVG content rather than filenames. Unsupported raster files (`.png`, `.jpg`) return `ErrorState.EXTRACTION_FAILED` so they route safely to human review.
3. **EvidenceStore Assembly (`src/evidence_builder.py`, `src/evidence_store.py`)**: Combines specialist outputs into a strict Pydantic v2 `EvidenceStore` (`extra="forbid"`) conforming to `contracts/evidence-store.schema.json`. Duplicate `evidence_id` values raise an explicit error caught by the orchestrator (`failed_safe` + manual handling), and specialist failure messages are preserved inside `consistency.issues`.

*(Illustrated in [REPORT.pdf](REPORT.pdf), Page 7 — EvidenceStore Card Anatomy & Blind Wall.)*

4. **Blind Enrichment — Fraud & Consistency (`src/pipeline_stages.py`, `src/fraud/`, `src/consistency/`)**: Produces a *new* immutable `EvidenceStore` without mutating its input:
   - **Fraud Aggregator** evaluates four independent signals (`AMOUNT_MISMATCH`, `ESTIMATE_BEFORE_INCIDENT`, `DECLARATION_DATE_ORDER`, `DECLARATION_DELAY`) strictly from `ev-*` cards and combines their weights via the Noisy-OR formula into a bounded score in `[0.0, 1.0]`. Missing documents are recorded as `"not evaluated"`, never penalized as fraud (Clause `C-03`).
   - **Consistency Auditor** checks policy effective-date bounds, high fraud scores (`>= 0.50`), missing attachments, specialist degradation messages, and two blind cross-modal checks comparing `ev-img-*` against `ev-form-*`: **`X1_INTACT_VS_COLLISION`** (collision declared while every parsed image is intact) and **`X2_ZONE_MISMATCH`** (damaged image zone incompatible with every zone mentioned in the incident description). Cross-modal checks emit `ambiguous` issues only — never fraud signals and never downgrading an `inconsistent` status.
5. **Candidate Clause Retrieval (`src/contract/clauses.py`, `src/contract/retrieval.py`)**: Parses static contract Markdown (`C-01`–`C-05`) and selects applicable candidate clauses strictly from the enriched `EvidenceStore`, attaching explicit triggering `evidence_id`s to every retrieved clause.
6. **Blind Arbiter (`src/arbiter/arbiter.py`)**: Evaluates a single top-to-bottom deterministic priority table (`R1`–`R7`) over the `EvidenceStore` and retrieved clauses only:
   - **`R1`** (`fraud_score >= 0.50`): `undetermined` / `fraud_review` citing `C-04` (plus `C-01` when retrieved) and signal evidence IDs.
   - **`R2`** (`consistency == inconsistent` below `0.50`, e.g., incident outside policy dates): `undetermined` / `human_review`.
   - **`R3`** (`incident_type == mechanical_failure`, `C-02` retrieved, and policy does not cover mechanical failure): `not_covered` / `automatic` citing `C-02`.
   - **`R4`** (`consistency == ambiguous`, including missing files, specialist failures, and `X1`/`X2` issues): `undetermined` / `human_review` citing `C-03` and issue evidence IDs.
   - **`R5`** (consistent collision inside verified `[effective_from, effective_to]`, `fraud_score < 0.20`, `confidence >= 0.80`, estimate present): `covered` / `automatic` citing `C-01`, `C-05`, and computing `eligible_amount_eur = max(estimate - deductible, 0)`.
   - **`R6`** (watch band `[0.20, 0.50)`, missing policy period dates, or confidence `< 0.80` on an otherwise coverable collision): `undetermined` / `human_review`.
   - **`R7`** (fail-safe catch-all): `undetermined` / `human_review` citing the specific examined evidence IDs.
7. **Citation Gate (`src/arbiter/gate.py`, `src/citations.py`)**: Validates every draft decision's citations against two separate namespaces (`^ev-[a-z0-9-]+$` and `^C-[0-9]{2}$`), rejecting empty lists, duplicates, malformed IDs, unknown evidence IDs, unknown or unretrieved clauses, and `covered`/`not_covered` decisions lacking both a clause and an evidence ID. If validation fails, the invalid draft is stored in `rejected_decision` for audit and replaced by a validated fail-safe `human_review` decision (or `decision=None` / `failed_safe` if no relevant valid citations survive).

### 3.2 Deterministic vs. Probabilistic Separation

| Component | Deterministic or Probabilistic? | Explanation |
| --- | --- | --- |
| Input validation, specialists (`form`, `document`, `image`), builder | **100% Deterministic** | Schema checks, regular expressions (pattern-based text matchers), and standard-library XML parsing produce identical cards on every run. |
| Fraud signals, Noisy-OR aggregator, consistency auditor (`X1`, `X2`) | **100% Deterministic** | Closed-form arithmetic and explicit EN/FR word-boundary keyword tables with zero randomness. |
| Clause retrieval, blind arbiter (`R1`–`R7`), citation gate, orchestrator | **100% Deterministic** | Fixed rule-priority evaluation and explicit citation membership checks; zero LLM or neural inference. |
| Probabilistic components in current build | **None (0%)** | By design for auditability within hackathon time constraints; `SpecialistSpec` allows plugging probabilistic LLM/vision specialists later behind the same blind wall and citation gate. |

### 3.3 How Blindness and Citation Integrity Are Proved

Rather than treating arbiter blindness as a verbal promise, VeriClaim enforces it through **four automated tests** (`tests/`):

1. **Static AST blindness (`tests/test_arbiter.py::test_static_ast_arbiter_is_strictly_blind`)**: Parses every Python module under `src/arbiter/` into an Abstract Syntax Tree (AST — a structural code representation) and fails the test suite if any module imports `src.agents`, `src.input_validation`, `src.evidence_builder`, `pathlib`, `os`, `io`, or calls `open`, `read_text`, or `read_bytes`.
2. **Global raw-file I/O boundary (`tests/test_extraction.py::test_no_raw_file_io_outside_agents_and_input_validation`)**: Scans every module under `src/` and forbids file-reading calls outside `src/agents/`, `src/input_validation.py`, and the static contract reader `src/contract/clauses.py`.
3. **Runtime disk-blocked blindness (`tests/test_arbiter.py::test_runtime_blindness_arbitrate_validated_with_disk_blocked`)**: Deserializes an `EvidenceStore` from JSON, monkeypatches Python's file I/O primitives to raise `PermissionError`, and verifies `arbitrate_validated` still produces the exact decision.
4. **Orchestrator argument spy (`tests/test_orchestrator.py::test_orchestrator_preserves_arbiter_blindness_arguments`)**: Wraps `arbitrate_validated` inside `run_claim` and asserts its arguments are strictly `(EvidenceStore, list[RetrievedClause], list[Clause])` — never file paths or `ClaimInput`.

Similarly, `tests/test_arbiter.py::test_gate_rejects_invented_citations_and_returns_validated_failsafe` monkeypatches an arbiter rule to inject fake citations (`C-99` and `ev-form-fake`) and proves the gate sets `accepted=False`, `error_state=CITATION_INVALID`, preserves the rejected draft for audit, and returns a validated `human_review` fail-safe.

---

## 4. Datasets Used and Sources

| Dataset | Status | Source / Path | Role in VeriClaim |
| --- | --- | --- | --- |
| **Synthetic Sample Claim** | **Used** | `data/sample-claim/` (bundled starter kit) | Single-claim dossier (`CLM-DEMO-001`) with `claim.json`, `repair-estimate.txt`, and 3 synthetic SVGs (`damage-left-side.svg`, `damage-front-bumper.svg`, `damage-rear-view.svg`). |
| **Synthetic Dataset Pack** | **Used** | `data/synthetic-dataset/` (bundled starter kit) | 4 end-to-end claims (`CLM-SYN-001`–`004`), 4 policies (`policies.json`), 5 contract clauses (`contracts/auto-policy-synthetic.md`, `C-01`–`C-05`), and reference `expected-results.json`. |
| **Generated Evaluation Set T** | **Used** | `evaluation/generator.py` & `evaluation/test_labels.json` | 68 synthetic combinatorial dossiers materialized deterministically in temporary copies of `data/` (seed `20261210`); `data/` is never edited. |
| **VehiDE** (~13,945 photos, Apache 2.0) | **NOT Used** | `data/vehide/README.md` (not downloaded) | Excluded due to time-box, lack of local GPU/pretrained damage-segmentation pipeline, and priority on verifiable end-to-end architecture. |
| **CarDD** (real car damage dataset) | **NOT Used** | External academic dataset (not downloaded) | Same rationale: no vision model weights were trained or integrated in this hackathon prototype. |

**What excluding VehiDE and CarDD means**: VeriClaim proves the *multimodal integration architecture* (image evidence cards entering the `EvidenceStore`, cross-modal consistency checks `X1`/`X2`, and graceful failure handling), but **does not prove real-world computer vision performance**. Any real `.jpg` or `.png` photograph submitted today is intentionally rejected by `image_agent` with `ErrorState.EXTRACTION_FAILED` and routed safely to human review rather than guessed. All data in the repository is 100% synthetic with zero personal data.

---

## 5. Models, Algorithms and Technologies

**Plain statement**: VeriClaim calls **no Large Language Model (LLM)**, **no multimodal vision model**, and **no external cloud API**. Every decision is produced by transparent, inspectable, deterministic algorithms:

- **Structured & Regex Extraction**: `form_agent` reads validated JSON via Pydantic v2 models (strict data-validation classes that reject unexpected keys). `document_agent` applies anchored regular expressions strictly to labeled lines (`Montant total TTC:` and `Date du devis:`) and rejects calendar-invalid dates (e.g., `2026-13-45`) or conflicting totals.
- **Safe SVG Parsing**: `image_agent` parses synthetic SVG drawings with Python's standard library `xml.etree.ElementTree`, enforcing a `2 MiB` `stat` cap and raw-byte rejection of `<!doctype` / `<!entity` before parsing to block XML entity-expansion attacks. Damage state is determined strictly from SVG content (red dashed highlight markers vs. explicit French intact wording; neither yields `"unknown"` at confidence `0.50`).
- **Noisy-OR Fraud Risk Aggregation**: Each independent risk signal $i$ carries an expert-prior severity weight $w_i \in [0, 1]$ (`AMOUNT_MISMATCH`: `0.20` for symmetric ratio $\ge 1.25\times$, `0.55` for $\ge 2.0\times$, `0.75` for $\ge 4.0\times$; `ESTIMATE_BEFORE_INCIDENT`: `0.35`; `DECLARATION_DATE_ORDER`: `0.55`; `DECLARATION_DELAY` $> 30$ days: `0.20`). Signals combine via **Noisy-OR** (a bounded probability-style union formula where independent risk factors compound monotonically without ever exceeding `1.0`):

$$\text{score} = 1 - \prod_{i} (1 - w_i)$$

  Two fixed bands govern routing: `< 0.20` (`low`), `[0.20, 0.50)` (`watch` — blocks automatic payout under `R6` but does not escalate to fraud review alone), and `>= 0.50` (`fraud_review` under `R1`).

*(Illustrated in [REPORT.pdf](REPORT.pdf), Page 8 — Noisy-OR Sieve & Risk Thermometer.)*

- **Cross-Modal Consistency (`src/consistency/zones.py`, `auditor.py`)**: Normalizes English and French incident descriptions via Unicode NFKD accent folding (stripping accents so `arrière` matches `arriere`) and regex word boundaries (`\b`) to map descriptions into five canonical zones (`left_side`, `right_side`, `front_bumper`, `rear`, `generic_side`), with specific sides (`left_side`/`right_side`) refining `generic_side`.
- **Rule-Table Arbiter & Confidence**: Evaluates `R1`–`R7` in conservative priority order (`R1`/`R2` before `R3`, asymmetric stricter bar `CONFIDENCE_MIN_AUTOMATIC = 0.80` for automatic payouts under `R5`). Decision `confidence` is defined deterministically as the **minimum confidence among cited evidence cards** (clauses count as `1.00`) — a worst-link evidence-quality floor, *not* a calibrated probability of correctness.
- **Engineering Stack**: Python `3.10+` (executed on CPython `3.14.10`), **Pydantic v2** (`pydantic>=2,<3`), **JSON Schema** Draft 2020-12 (`jsonschema`), **pytest** (174 automated tests), **uv** (`pyproject.toml` + `uv.lock` pinned to local `.venv`), **GNU Make** (`Makefile`), and a zero-dependency stdlib localhost Demo UI (`src/ui/server.py`, `ui_assets/static/*`, `make ui`).

---

## 6. Modifications Made to the Starter Project

The starter repository (`1867c64`–`0209b9e`) contained only specification Markdown documents, `contracts/evidence-store.schema.json`, and synthetic data under `data/`. From `git diff --stat 1867c64..HEAD -- src tests`, our team added **39 source and test files (`12,459` lines)** plus standalone evaluation, documentation, and reproducible result artifacts without modifying `contracts/` or `data/`:

| Module Group | Files Added | Lines (`src`/`tests`) | Purpose |
| --- | --- | ---: | --- |
| **Schema & Error Core** | `src/evidence_store.py`, `src/errors.py`, `tests/test_evidence_store.py` | 380 | Strict Pydantic v2 `EvidenceStore` (`extra="forbid"`), `has_evidence_id`, 5 `ErrorState` values, JSON Schema cross-validation. |
| **Input Validation** | `src/input_validation.py`, `tests/test_input_validation.py` | 835 | Dual-shape claim normalizer, `policies.json` resolution, `allowed_root` path-safety checks, missing-file tolerance. |
| **Modality Specialists & Builder** | `src/agents/{models,form_agent,document_agent,image_agent}.py`, `src/evidence_builder.py`, `tests/test_{extraction,image_agent}.py` | 2,069 | Raw-file form, quote, and synthetic-SVG extraction; duplicate-ID rejection; raw-file I/O boundary grep test. |
| **Fraud & Consistency** | `src/fraud/{signals,aggregator,metrics}.py`, `src/consistency/{auditor,zones}.py`, `src/pipeline_stages.py`, `tests/test_{fraud_and_consistency,cross_modal}.py` | 2,271 | Blind Noisy-OR scoring, sensitivity analysis, policy-date audit, EN/FR `X1`/`X2` cross-modal consistency. |
| **Contracts & Citations** | `src/contract/{clauses,retrieval}.py`, `src/citations.py`, `tests/test_contract_and_citations.py` | 1,281 | Clause Markdown parser (`C-01`–`C-05`), EvidenceStore-only retrieval with recall/precision metrics, `Decision` model & validator. |
| **Blind Arbiter & Gate** | `src/arbiter/{arbiter,gate,metrics}.py`, `src/decide_cli.py`, `tests/test_arbiter.py` | 1,506 | Rule table `R1`–`R7`, validated fail-safe citation gate, static AST & runtime blindness proofs, `make decide`. |
| **Orchestrator & Results CLI** | `src/orchestrator.py`, `src/results_writer.py`, `src/run_cli.py`, `tests/test_orchestrator.py` | 1,805 | Fixed 7-stage coordinator, `SpecialistSpec` registry, max-1 `OSError` retry, 13 degraded scenarios, benchmark, leak-checked writer. |
| **Evaluation Harness & Audit Kit** | `src/evaluation/{__init__,metrics,dataset,audit_kit,runner}.py`, `tests/test_evaluation.py` (+ root `evaluation/{io,generator}.py`, `test_labels.*`) | 2,312 *(src/tests)* | Pre-committed Set T generator with SHA-256 verification, Wilson CIs, per-stage attribution, 13-decision audit kit. |
| **Tooling, Demo UI & Documentation** | `pyproject.toml`, `uv.lock`, `Makefile`, `src/ui/`, `ui_assets/`, `tests/test_ui.py`, `DECISIONS.md`, `README.md`, `docs/{EVALUATION_PROTOCOL,SPECIALIST_INTERFACE}.md`, `docs/report/`, `results/` | — | Reproducible `uv`/Make workflow, offline 5-step single-screen Demo UI (`make ui`), chronological engineering log, illustrated final report, and committed outputs. |

---

## 7. Test Cases and Experimental Protocol

Our formal protocol is documented in `docs/EVALUATION_PROTOCOL.md`. Its core principle is **honest separation** between cases observed while writing rules and newly generated pre-committed test cases:

- **Set D (Development — 41 cases, supplement only)**: Every case visible during rule and threshold design — the 5 real base claims (`CLM-DEMO-001`, `CLM-SYN-001`–`004`), 10 fraud/arbiter sweep variants (`tests/test_arbiter.py`), 13 degraded scenarios (`results/degraded/summary.md`), and 13 cross-modal perturbations (`tests/test_cross_modal.py`). Numbers on Set D are strictly **regression sanity checks**, never generalization performance.
- **Set T (Pre-Committed Test — 68 cases across 12 families, headline set)**: Materialized deterministically (fixed seed `20261210`) in isolated temporary copies of `data/` via `evaluation/generator.py`.
  - **Two-Commit Pre-Commitment**: Commit `876c4a2` locked in `docs/EVALUATION_PROTOCOL.md`, `evaluation/generator.py`, `evaluation/io.py`, and `evaluation/test_labels.{json,csv,md}` (including a deterministic **SHA-256 hash** — a cryptographic fingerprint — of every generated case's files) *before* the evaluation harness existed. Commit `90e4500` then added `src/evaluation/` and ran `make evaluate`, which recomputes and checks all 68 SHA-256 hashes at startup and fails loudly on any drift. Post-Commit-1 label corrections: **`0`** (`results/evaluation.md`).
  - **Partial Independence Caveat**: Although Set T was committed before running the harness, the **same team** wrote both the deterministic rules and the Set T labels, so Set T is only *partly* independent.
- **Clear vs. Borderline Ground Truth**: Ground truth is derived solely from Clauses `C-01`–`C-05` and the policy schedule. Clear cases (`53/68`) receive a single expected decision, single expected route, and `positive`/`negative` fraud class. Because Clause `C-04` specifies no numeric threshold for "material contradictions", gray-zone cases (`15/68`, e.g., `15%`–`2.0x` amount gaps, lone predated estimates, late filings, unknown SVG states, overlapping French phrases) are flagged `borderline: true` with an **acceptable route set** (such as `{human_review, fraud_review}`), `fraud_class: ambiguous`, and are reported strictly separately from headline accuracy.
- **Degraded & Cross-Modal Stress Tests**: All 13 degraded scenarios (`results/degraded/summary.md`: deleted/empty/binary estimate, deleted image, date shift, declared amount spike, malformed JSON, missing folder, incident outside policy, crashing specialist, invalid evidence ID, duplicate ID, all attachments deleted) plus EN/FR zone mismatches and intact-image collisions are verified to terminate without uncaught exceptions.

| Set T Family (`evaluation/test_labels.md`) | Cases | Clear | Borderline | Focus |
| --- | ---: | ---: | ---: | --- |
| `normal_collision_amount_sweep` | 10 | 5 | 5 | Exact, ±5%, +15% to 2.0x gray zone, 3.0x & 5.5x |
| `date_order_variants` | 8 | 5 | 3 | Normal +1d/+7d/same-day, predated alone/corroborated, `declared_at` before incident |
| `zone_mismatch_en_fr` | 8 | 8 | 0 | EN/FR mismatches, compatible side, zero-zone, directional false-positive test (`T-045`) |
| `borderline_threshold_edges` | 6 | 1 | 5 | `1.24x`, `2.00x`, late declaration, missing policy dates, overlapping French zone |
| `mechanical_failure_variants` | 6 | 5 | 1 | Exclusion with/without image, covered policy, borderline `0.48`, high-fraud `R1` |
| `missing_or_corrupt_estimate` | 6 | 6 | 0 | Absent, deleted, 0-byte empty (`T-025`), binary garbage, missing total, conflicting totals |
| `missing_or_corrupt_image` | 5 | 5 | 0 | Absent, deleted, corrupt XML, `.png` raster, `<!DOCTYPE` entity attack |
| `intact_image_vs_collision` | 4 | 3 | 1 | 1–2 intact SVGs, intact + missing quote, neutral `unknown`-state SVG |
| `multi_attachment_variants` | 4 | 4 | 0 | Multi-image dossiers (damaged + intact reference angles, multi-zone text) |
| `policy_period_variants` | 4 | 4 | 0 | Exact `effective_from`/`effective_to` boundaries and ±1 day outside |
| `unreadable_or_malformed_claims` | 4 | 4 | 0 | Malformed JSON, missing `incident`, `../../` traversal, all attachments missing |
| `under_declaration_and_deductible` | 3 | 3 | 0 | 5x under-declaration, estimate below deductible (`0 EUR` payout), zero deductible |
| **Total Set T** | **68** | **53** | **15** | **Pre-committed in Commit `876c4a2`** |

---

## 8. Results and Evaluation Metrics

All figures below come verbatim from `results/evaluation.md` and `results/evaluation.json`. Every proportion reports exact `k/n` counts and a **Wilson 95% confidence interval** (a statistical range estimating uncertainty around a proportion; with `n = 53` or `n = 6`, intervals are intentionally wide).

### 8.1 Summary Across Splits

| Metric | Set T — Clear Headline (`n = 53`) | Set D — Dev Supplement (`n = 41`, not independent) | Combined D + T (`n = 94` clear, not independent) |
| --- | --- | --- | --- |
| **Decision accuracy** | **51/53 (96.2%, 95% CI [87.2%, 99.0%])** | 41/41 (100.0%, 95% CI [91.4%, 100.0%]) | 92/94 (97.9%, 95% CI [92.6%, 99.4%]) |
| **Routing accuracy** | **51/53 (96.2%, 95% CI [87.2%, 99.0%])** | 41/41 (100.0%, 95% CI [91.4%, 100.0%]) | 92/94 (97.9%, 95% CI [92.6%, 99.4%]) |
| **Human/manual review rate** | 34/53 (64.2%, 95% CI [50.7%, 75.7%]) | 28/41 (68.3%, 95% CI [53.0%, 80.4%]) | 62/94 (66.0%, 95% CI [55.9%, 74.7%]) |
| **Invalid-citation decisions** | **0/63 (0.0%, 95% CI [0.0%, 5.7%])** | 0/36 (0.0%, 95% CI [0.0%, 9.6%]) | 0/99 (0.0%, 95% CI [0.0%, 3.7%]) |
| **Cited evidences exist** | 183/183 (100.0%, 95% CI [97.9%, 100.0%]) | 103/103 (100.0%, 95% CI [96.4%, 100.0%]) | 286/286 (100.0%, 95% CI [98.7%, 100.0%]) |
| **Cited clauses exist & retrieved** | 86/86 (100.0%, 95% CI [95.7%, 100.0%]) | 51/51 (100.0%, 95% CI [93.0%, 100.0%]) | 137/137 (100.0%, 95% CI [97.3%, 100.0%]) |
| **Safe usable state (0 crashes)** | 68/68 (100.0%, 95% CI [94.7%, 100.0%]) | 41/41 (100.0%, 95% CI [91.4%, 100.0%]) | 109/109 (100.0%, 95% CI [96.6%, 100.0%]) |
| **Schema errors / regenerations** | 0 / 0 *(by design: no regen loop)* | 0 / 0 | 0 / 0 |

- **Set T Borderline Cases (reported strictly separately, `results/evaluation.md`)**:
  - Predicted route inside acceptable set: **`15/15` (100.0%, 95% CI [79.6%, 100.0%])**.
  - Predicted decision inside acceptable set: **`15/15` (100.0%, 95% CI [79.6%, 100.0%])**.
- **Clause Retrieval on the 4 Starter Synthetic Claims (`tests/test_contract_and_citations.py`)**: overall **recall = `1.00`**, **precision = `0.67`** (`CLM-SYN-001`: `1.00/1.00`; `CLM-SYN-002`: `1.00/0.50`; `CLM-SYN-003`: `1.00/0.67`; `CLM-SYN-004`: `1.00/0.50`).

### 8.2 Set T Clear Route Confusion Matrix (`results/evaluation.md`)

| Expected \ Predicted | `automatic` | `human_review` | `fraud_review` | `rejected` |
| --- | ---: | ---: | ---: | ---: |
| **`automatic`** | 19 | **1** (`T-045`) | 0 | 0 |
| **`human_review`** | 0 | 22 | 0 | **1** (`T-025`) |
| **`fraud_review`** | 0 | 0 | 6 | 0 |
| **`rejected`** | 0 | 0 | 0 | 4 |

### 8.3 Extraction Exact Match & Per-Stage Error Attribution (`results/evaluation.md`)

| Specialist | Overall Exact Match (Set T) | Field Breakdown |
| --- | --- | --- |
| **`form_agent`** | **189/192 (98.4%, 95% CI [95.5%, 99.5%])** | `declared_amount_eur` 63/64, `incident_date` 63/64, `incident_type` 63/64 |
| **`document_agent`** | **116/116 (100.0%, 95% CI [96.8%, 100.0%])** | `estimate_amount_eur` 57/57, `estimate_date` 59/59 |
| **`image_agent`** | **108/110 (98.2%, 95% CI [93.6%, 99.5%])** | `image_zones` 54/55, `image_damage_states` 54/55 |

*(Every extraction miss in `form_agent` and `image_agent` comes solely from `T-025`, which stopped at `validate` before specialists ran.)*

| First Diverging Stage (Heuristic, Set T) | Count | Cases |
| --- | ---: | --- |
| `validate` | **1** | `T-025` (0-byte estimate rejected instead of `human_review`) |
| `consistency` | **1** | `T-045` (`X2_ZONE_MISMATCH` false positive on `"turning left"`) |
| `extract`, `fraud_signals`, `retrieve_clauses`, `arbiter_rule`, `citation_gate` | **0** | — |
| `label-ambiguity` (borderline mismatches) | **0** | — |
| **Total System Errors / Label-Ambiguity** | **2 / 0** | — |

### 8.4 Rule & Signal Coverage (`results/evaluation.md`)

| Category | Exercised Items (Set T Hits) | Untested (`0` Hits) |
| --- | --- | --- |
| **Arbiter rules** | `R1` (7), `R2` (2), `R3` (4), `R4` (19), `R5` (21), `R6` (9) | **`R7` (0)** *(tested in unit tests only)* |
| **Fraud signals** | `AMOUNT_MISMATCH` (11), `ESTIMATE_BEFORE_INCIDENT` (7), `DECLARATION_DATE_ORDER` (1), `DECLARATION_DELAY` (2) | None |
| **Cross-modal rules** | `X1_INTACT_VS_COLLISION` (3), `X2_ZONE_MISMATCH` (6) | None |

---

## 9. Examples of Correct Predictions, Errors and False Positives

### 9.1 Correct Predictions on the 4 Starter Synthetic Claims (`results/summary.md`, `results/cases/CLM-SYN-00*.json`)

| Claim | Decision / Route | Rule / Score / Conf | Real Citations | Key Output Summary |
| --- | --- | --- | --- | --- |
| **`CLM-SYN-001`** | `covered` / `automatic` | `R5` / `0.0000` / `0.90` | `ev-form-incident-date`, `ev-form-policy-id`, `ev-pdf-estimate-amount`, `ev-form-policy-deductible`, `C-01`, `C-05` | Collision inside 2026 policy dates; `1850 EUR - 300 EUR deductible = 1550 EUR` eligible payout. |
| **`CLM-SYN-002`** | `undetermined` / `human_review` | `R4` / `0.0000` / `0.70` | `ev-form-attachments-declared`, `ev-img-1-damage-state`, `ev-form-incident-type`, `C-03` | No repair estimate declared AND sole front-bumper SVG is intact (`X1_INTACT_VS_COLLISION`); safely sent to human review, not fraud. |
| **`CLM-SYN-003`** | `undetermined` / `fraud_review` | `R1` / `0.8375` / `0.90` | `ev-form-declared-amount`, `ev-pdf-estimate-amount`, `ev-pdf-estimate-date`, `ev-form-incident-date`, `C-01`, `C-04` | Signals `AMOUNT_MISMATCH` (`9800` vs `1850 EUR`, `5.30x`) + `ESTIMATE_BEFORE_INCIDENT` (`2026-11-18` vs `2026-11-25`). Explanation states explicitly: *"This score is a review signal, not proof of fraud."* |
| **`CLM-SYN-004`** | `not_covered` / `automatic` | `R3` / `0.4800` / `1.00` | `ev-form-incident-type`, `ev-form-policy-coverage`, `C-02` | `mechanical_failure` without insured collision excluded under `C-02`; score `0.48` remains below the `0.50` `R1` threshold. |

### 9.2 Detailed Error Analysis: Both Set T System Errors (`results/evaluation.md`)

1. **`T-025` — Empty 0-Byte Repair Estimate (`validate` error)**:
   - *Setup*: Valid collision form (`1850 EUR`) and valid damaged `left_side` SVG, paired with a `0`-byte `repair-estimate.txt`.
   - *Ground truth (Clause `C-03`)*: `undetermined` / `human_review` because the form and damage image are valid while one document is unreadable.
   - *Actual outcome*: `rejected` (`ErrorState.INVALID_INPUT`, `requires_manual_handling=True`, `fired_rule=None`).
   - *Root cause*: `src/input_validation.py` enforces a blanket non-empty file check on all existing attachments, rejecting the entire claim before specialists run — whereas a non-empty binary garbage estimate (`T-026`) passes validation and reaches `R4` `human_review` with Clause `C-03`. Both outcomes require manual handling, so no wrongful payout occurs, but the stage behavior is inconsistent.
2. **`T-045` — Directional Keyword False Positive (`consistency` error)**:
   - *Setup*: Valid collision (`1850 EUR`, matching quote) with description `"Collision while turning left."` and a damaged `front_bumper` SVG.
   - *Ground truth (Clause `C-01`)*: `covered` / `automatic` because `"turning left"` describes the driving maneuver, not left-side vehicle damage.
   - *Actual outcome*: `undetermined` / `human_review` (`R4`, `fraud_score=0.0000`, `confidence=0.75`) citing `X2_ZONE_MISMATCH: Damaged image shows zone 'front_bumper' while incident description mentions 'left_side'`.
   - *Root cause*: `src/consistency/zones.py` matches whole-word directional keywords without syntactic parsing. Because `X2` emits an `ambiguous` consistency issue rather than a fraud signal, the false positive fails safely into human review — never fraud review and never automatic denial.

### 9.3 Borderline Case Examples (`results/evaluation.md`)

- **`T-006`** (`+25%` gap, `2313` vs `1850 EUR`, acceptable `{automatic, human_review}`): Triggers `AMOUNT_MISMATCH` (`0.20`) -> `R6` `human_review` (inside acceptable set).
- **`T-016`** (`+50%` gap + predated estimate, acceptable `{human_review, fraud_review}`): Combines `0.20` + `0.35` via Noisy-OR to `0.4800` -> `R6` `human_review` (just `0.02` below `fraud_review`).
- **`T-050`** (`mechanical_failure` + `1.65x` gap + predated estimate, acceptable `{automatic, human_review, fraud_review}`): Score `0.4800 < 0.50`, so `R3` applies `not_covered` / `automatic` (mirroring `CLM-SYN-004`'s thin-margin sensitivity).
- **`T-061`** (`2.00x` exact gap, `3700` vs `1850 EUR`, acceptable `{human_review, fraud_review}`): Triggers `AMOUNT_MISMATCH` (`0.55`) -> `R1` `fraud_review` (inside acceptable set).

---

## 10. Fraud Detection Performance

On Set T clear cases (`results/evaluation.md`), binary classification for the `fraud_review` route yields:

- **Precision**: **`6/6` (100.0%, 95% CI [61.0%, 100.0%])** (`TP = 6, FP = 0`)
- **Recall**: **`6/6` (100.0%, 95% CI [61.0%, 100.0%])** (`TP = 6, FN = 0`)
- **F1**: **`1.0000`** (`TN = 47`; `15` ambiguous borderline cases excluded from clear P/R/F1)
- **Score distribution by expected class (`results/evaluation.md`)**:
  - `positive` (`n = 6`): min `0.5500`, median `0.7075`, mean `0.6692`, max `0.7500`
  - `negative` (`n = 42` scored): min `0.0000`, median `0.0000`, mean `0.0000`, max `0.0000`
  - `ambiguous` (`n = 15`): min `0.0000`, median `0.2000`, mean `0.2327`, max `0.5500`

### Critical Caveats (Must Be Read Alongside `1.0000` F1)

1. **Structurally easy clear positives & wide confidence interval**: With only `6` clear positives (3x–5.5x amount inflation, 5x under-declaration, `declared_at` before incident), the Wilson 95% CI spans `[61.0%, 100.0%]`. Real-world subtle fraud schemes (e.g., staged minor collisions or inflated labor rates of +30%) are not represented.
2. **No real insurer fraud labels**: These metrics measure consistency with our own synthetic contract-grounded labels, not confirmed Special Investigation Unit (SIU) outcomes.
3. **Expert-chosen weights & `CLM-SYN-004` thin margin (`make fraud CLAIM_ID=CLM-SYN-004`)**: The Option B weights (`ESTIMATE_BEFORE_INCIDENT = 0.35`, `AMOUNT_MISMATCH_MODERATE = 0.20`, threshold `0.50`) were chosen as expert priors while `CLM-SYN-004` was visible. Because `CLM-SYN-004` combines a `1.68x` gap (`0.20`) and a predated quote (`0.35`), its Noisy-OR score is **`0.4800`** — only **`+0.0200` below `0.50`**. Our sensitivity sweep (`step = 0.05`) shows the joint valid range for `ESTIMATE_BEFORE_INCIDENT_WEIGHT` across `CLM-SYN-001`–`004` is **`[0.00, 0.35]`**: raising that weight to `0.40` pushes `CLM-SYN-004` to `0.52` and flips it from `R3` (`not_covered`) to `R1` (`fraud_review`).
4. **Non-accusatory invariant**: Across all `63/63` Set T decisions and `36/36` Set D decisions, `100%` of explanations satisfy the automated non-accusatory wording check (`results/evaluation.md`) — fraud is never stated as proven.

---

## 11. Decision Accuracy and Human-Review Rate

We define the **human/manual review rate** strictly as **every claim that is NOT resolved automatically** — the exact union of `human_review`, `fraud_review`, and `rejected` (all of which set `requires_manual_handling = True`). On Set T clear cases (`n = 53`, `results/evaluation.md`):

| Outcome Category | Count (`k/53`) | Share | Wilson 95% CI | Notes |
| --- | ---: | ---: | --- | --- |
| **Automatic (`covered` + `not_covered`)** | **19/53** | **35.8%** | `[24.3%, 49.3%]` | `R5` covered collisions & `R3` mechanical-failure exclusions |
| ↳ `human_review` (`R2`, `R4`, `R6`) | 23/53 | 43.4% | `[31.0%, 56.7%]` | Missing/corrupt docs, `X1`/`X2`, outside policy dates, `T-045` FP |
| ↳ `fraud_review` (`R1`) | 6/53 | 11.3% | `[5.3%, 22.6%]` | Material contradictions (`score >= 0.50`) for human investigators |
| ↳ `rejected` (`invalid_input`) | 5/53 | 9.4% | `[4.1%, 20.3%]` | 4 malformed/traversal/empty-dossier claims + `T-025` (0-byte quote) |
| **Total Non-Automatic (Human/Manual Review)** | **34/53** | **64.2%** | **`[50.7%, 75.7%]`** | **All `34` cases flagged `requires_manual_handling = True`** |

**Interpretation**: Clear decision accuracy and routing accuracy are both **`51/53` (96.2%, 95% CI [87.2%, 99.0%])**, and crucially **0 claims were wrongly paid automatically and 0 claims were wrongly denied automatically**. Both errors (`T-025` and `T-045`) erred conservatively toward manual handling, reflecting our asymmetric design bar: paying or denying a claim automatically requires stronger guarantees than asking a human to look.

---

## 12. Processing Time, Estimated Cost and System Limitations

### 12.1 Local CPU Latency & Cost (`results/evaluation.md`, `results/bench.md`)

> **Machine-dependent numbers**: Measured on local CPU only after 1 discarded warm-up pass + `20` timed passes × `4` synthetic claims (`80` samples total). Not hardware-independent SLAs.

| Stage | Samples | Mean (ms) | Median (ms) | p95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| `validate` | 80 | 0.114 | 0.115 | 0.128 |
| `specialist:form_agent` | 80 | 0.030 | 0.030 | 0.031 |
| `specialist:document_agent` | 80 | 0.050 | 0.062 | 0.065 |
| `specialist:image_agent` | 80 | 0.081 | 0.101 | 0.107 |
| `build_store` | 80 | 0.006 | 0.006 | 0.007 |
| `enrich` (fraud + consistency) | 80 | 0.113 | 0.110 | 0.139 |
| `retrieve_clauses` | 80 | 0.084 | 0.082 | 0.094 |
| `arbitrate_gate` | 80 | 0.027 | 0.028 | 0.031 |
| `finalize` | 80 | 0.001 | 0.001 | 0.001 |
| **Total per claim** | **80** | **0.505 ms** | **0.503 ms** | **0.596 ms** |

- **Marginal API cost per claim**: **0 EUR** (no LLM, no vision API, no paid database or tracing service called).
- **Unmeasured model latency/cost**: Integrating a real vision or LLM specialist later will add external network latency (typically hundreds of milliseconds to seconds per claim), non-zero per-token/per-image API fees, and retry overhead; none of those are measured here.

### 12.2 Comprehensive System Limitations (`results/evaluation.md`)

1. **Self-authored, small evaluation sets**: Set T (`68` cases) was authored by the same team that wrote the rules, yielding wide Wilson 95% CIs and only partial independence.
2. **Synthetic SVGs, not real photographs**: `image_agent` reads French text labels and red dashed SVG shapes only; real `.jpg`/`.png` photographs return `extraction_failed` and route to human review.
3. **English and French keywords only**: Free-text zone parsing (`src/consistency/zones.py`) handles EN/FR terms only, can misfire on non-zone directional phrases (`T-045`), and is lenient on overlapping phrases (`"Portiere avant gauche"`).
4. **Untested end-to-end rule `R7`**: Rule `R7` (the final fail-safe fallback) fired **`0` times** across both Set T and Set D (`results/evaluation.md`); it is currently verified only in unit tests (`tests/test_arbiter.py::test_removed_estimate_evidence_cannot_produce_covered`).
5. **Unverified semantic confidence**: Decision `confidence` is the minimum confidence of cited evidence cards — a deterministic floor, *not* a statistically calibrated probability that the verdict is right.
6. **Validator 0-byte attachment inconsistency**: Empty files (`T-025`) reject the entire dossier at `validate`, whereas corrupted non-empty files (`T-026`) reach `human_review` via `C-03`.
7. **No automated semantic support export**: `src/arbiter/` does not export a machine-readable per-rule support map, so semantic support ("does the cited text genuinely justify the conclusion?") must be verified manually via `results/traceability_audit.md`.
8. **No load, concurrency, or adversarial red-teaming**: No multi-process throughput tests, memory-pressure tests, or adversarial prompt/document-injection tests beyond the listed malformed/entity/traversal cases were conducted.

---

## 13. Challenges Encountered and Possible Future Improvements

### Key Challenges Solved During Implementation

- **Preventing silent image-evidence leakage into payout thresholds**: Because `image_agent` confidences (`0.70`–`0.75`) sit intentionally below `CONFIDENCE_MIN_AUTOMATIC = 0.80`, we verified through explicit diff checks that adding `image_agent` did not alter `CLM-SYN-001` (`R5`) while naturally lowering `CLM-SYN-002`'s `R4` confidence to `0.70` once `X1` cited `ev-img-1-damage-state`.
- **Balancing strict path safety with cross-folder synthetic data**: Replacing a naive `"no .."` check with canonical `resolved.is_relative_to(allowed_root)` preserved strict traversal/symlink blocking while cleanly supporting `data/synthetic-dataset/claims.json` referencing `../sample-claim/`.
- **Keeping evaluation completely isolated from pipeline code**: Placing the label reader and generator under root-level `evaluation/` kept `tests/test_extraction.py`'s raw-file I/O boundary untouched while an AST test proves zero pipeline modules import evaluation code.

### Prioritized Roadmap for Future Improvements

1. **Fix the 0-byte attachment inconsistency (`T-025`)**: Move empty-attachment handling from hard dossier rejection in `src/input_validation.py` to per-specialist `ErrorState.LOW_QUALITY` whenever at least one other valid attachment exists, aligning empty quotes with Clause `C-03` `human_review`.
2. **Upgrade zone extraction beyond bag-of-keywords (`T-045`)**: Replace standalone directional keyword matching with lightweight syntactic or dependency parsing (distinguishing `"turning left"` maneuvers from `"left door"` vehicle parts) and expand beyond EN/FR.
3. **Plug in a real vision specialist (VehiDE / CarDD)**: Implement a computer-vision damage-detection specialist conforming to `SpecialistSpec` (`docs/SPECIALIST_INTERFACE.md`) for real `.jpg`/`.png` photographs, keeping calibrated confidences below `1.0` and routing low-confidence detections to human review.
4. **Calibrate fraud weights from real labeled claims**: Replace expert priors (`Option B`) with empirically calibrated weights learned on real insurer SIU datasets, resolving the thin `0.48` vs `0.50` margin on `CLM-SYN-004`-like cases.
5. **Add optional LLM specialists behind the same blind wall and citation gate**: Use LLMs strictly inside `src/agents/` (for unstructured PDF quotes, adjuster notes, or audio transcripts) while keeping the `EvidenceStore` schema, blind arbiter, and citation gate untouched so hallucinations cannot slip into verdicts.
6. **Build a human-review portal**: Expose `EvidenceStore` cards, fraud signals, and `results/traceability_audit.md` checklists in a lightweight adjuster UI that records human sign-off and feeds labeled outcomes back into offline evaluation.

---

## 14. Strengths and Weaknesses of Our Own System

To help evaluators assess VeriClaim candidly, we summarize what genuinely works today versus where the prototype remains fragile:

| Strengths (Verified by Code & Tests) | Weaknesses (Honestly Observed) |
| --- | --- |
| **Hard, test-enforced blindness & traceability**: AST + runtime + grep tests prove the arbiter never reads raw files; `0/99` invalid citations across all D + T decisions (`results/evaluation.md`). | **No real visual perception**: Only synthetic SVG text/markers are parsed; real photographs cannot be assessed automatically. |
| **Graceful degradation without crashes**: `109/109` cases (including 13 degraded scenarios, crashing stubs, corrupt XML, and `<!DOCTYPE` attacks) end in a safe usable state with `0` uncaught exceptions. | **Fragile threshold margin & keyword edge cases**: `CLM-SYN-004` sits `+0.02` below `0.50`; directional wording (`T-045`) and 0-byte quotes (`T-025`) caused our 2 Set T clear errors. |
| **Honest, reproducible evaluation**: Two-commit pre-committed Set T (`876c4a2` -> `90e4500`) with SHA-256 verification, Wilson CIs, separate borderline reporting, and zero hidden tuning. | **Limited external validity**: Small self-authored test set (`53` clear cases, `6` fraud positives), wide CIs, no real fraud labels, and `R7` untested end-to-end. |
| **Zero-cost, sub-millisecond, pluggable core**: `0.505 ms` local CPU mean latency, `0 EUR` API cost, and clean `SpecialistSpec` plug-in boundary ready for future ML/LLM specialists. | **High manual review rate (`64.2%` on Set T clear)**: Conservative fail-safe routing protects against wrongful payouts/denials, but real operations would need better specialists to reduce adjuster workload. |

---

## 15. Appendix: Reproduction Commands & Traceability Audit

### 15.1 Exact Commands to Reproduce Every Number

From a clean checkout of `BRANCH_ORTwins` (requires Python `>= 3.10`, `uv`, and GNU Make; zero API keys or `.env` needed):

```bash
make install                       # Sync dependencies into local .venv (uv sync)
make test                          # Run all 174 pytest tests (AST blindness, boundary, UI, e2e)
make ui                            # Launch offline 5-step Demo UI on 127.0.0.1:8000
make run-all                       # Execute CLM-SYN-001..004 -> results/summary.{md,json}, results/cases/*
make decide-all                    # Print 4-claim decision, score, rule, and citation table
make degraded                      # Run 13 degraded scenarios in temp copies -> results/degraded/
make bench                         # Local CPU benchmark (1 warm-up + 20 passes x 4 claims) -> results/bench.md
make evaluate                      # Verify Set T SHA-256 hashes, evaluate T & D -> results/evaluation.{json,md}
make audit-kit                     # Generate 13-decision manual audit kit -> results/traceability_audit.md
make fraud CLAIM_ID=CLM-SYN-004    # Print CLM-SYN-004 signals and weight sensitivity report
```

### 15.2 Manual Traceability Audit Summary (`results/traceability_audit.md`)

Generated deterministically with sampling seed `20261210` across **13 decisions** (`10` clear stratified across arbiter rules `R1`–`R6` + `R3_HUMAN_REVIEW`: `T-066`, `T-022`, `T-046`, `T-049`, `T-038`, `T-012`, `T-064`, `T-051`, `T-045`, `T-009`; plus `3` borderline cases: `T-014`, `T-015`, `T-037`):

| Traceability Verification Step | Automated Check Result (`results/traceability_audit.md`) | Human Audit Result |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | **PASS (`13/13` decisions)** | `MANUAL_AUDIT_EV_EXISTS_TALLY` *(fill after manual check)* |
| 2. Cited evidence text supports the conclusion | *(Manual only — intentionally not auto-filled)* | **`MANUAL_AUDIT_SUPPORTS_TALLY`** *(fill `k/13` after manual audit)* |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses | **PASS (`13/13`, AST + runtime spy)** | `MANUAL_AUDIT_BLIND_TALLY` *(fill after manual check)* |
| 4. Every cited `clause_id` exists in contract & was retrieved | **PASS (`13/13` decisions)** | `MANUAL_AUDIT_CLAUSE_TALLY` *(fill after manual check)* |
| 5. Explanation uses non-accusatory language | **PASS (`13/13` decisions)** | `MANUAL_AUDIT_LANGUAGE_TALLY` *(fill after manual check)* |
