# VeriClaim — Traceable Automobile Insurance Claim Triage

**VeriClaim** is a car insurance claim helper that reads a claim folder (the driver's form, the garage repair quote, and a damage drawing) and sorts it into **one clear, provable outcome**: automatically **Covered**, automatically **Not Covered**, **Ask a Human** (`human_review`), or **Check Fraud** (`fraud_review`).

You do **not** need an AI background or any API keys to understand or run VeriClaim — everything runs **100% locally, offline, and deterministically** (the same claim always produces the exact same answer).

- **Team**: `OR Twins`
- **Members**: `Redouane HSSAYN` (`hnrdwan751@gmail.com`), `Oumaima BAKRI` (`oumaima.bakri08@gmail.com`)
- **Delivery branch**: `BRANCH_ORTwins`
- **Full Illustrated Report**: [docs/report/REPORT.pdf](docs/report/REPORT.pdf) (23-page picture guide + technical evaluation)

---

## Why VeriClaim Exists (In Plain English)

When a car gets damaged, a messy folder of documents arrives at the insurer. Handling it has two classic traps:
- **A person reads every single claim** → careful, but slow. Simple, obvious claims wait behind hard ones.
- **An AI guesses the answer freely** → fast, but it can invent facts, misquote contract rules, or wrongly accuse an honest driver of fraud.

**VeriClaim solves this like a tiny, strict courthouse:**
1. **Door Guard (Validator)** checks that the folder is real, complete enough, and contains no unsafe file paths.
2. **Three Clerks (Specialists)** are the *only* parts allowed to open raw files. They copy each fact onto a numbered index card (for example `ev-pdf-estimate-amount`: *"Repair estimate total is 1850 EUR"*).
3. **Card Box (`EvidenceStore`)** holds every numbered card and checks that no two cards share an ID. Original papers stay behind a brick wall.
4. **Detective & Fact Checker** compare the cards for contradictions (like a driver declaring 9,800 EUR when the garage quote says 1,850 EUR, or a quote dated *before* the crash) and check whether the damage drawing matches the written story.
5. **Librarian (Clause Retrieval)** pulls only the contract rules (`C-01` to `C-05`) that match the cards.
6. **Blindfolded Judge (Arbiter)** decides using **only** the numbered cards and retrieved rules — it can never open raw files.
7. **Hall Monitor (Citation Gate)** checks every proof cited by the judge. If any card ID or rule ID does not exist, the draft is rejected and safely handed to a human.

> **Four promises:** (1) No invented facts or rules, (2) The judge never peeks at raw files, (3) A high fraud score only asks a human investigator to look — never states fraud as proven, and (4) Broken or sneaky files never crash the app.

---

## Architecture at a Glance

```text
Incoming Claim Folder (form + repair quote + damage SVG)
        │
        ▼
[1. Door Guard — Input Validator]  ──(broken/unsafe)──► Safe Rejection (manual handling)
        │
        ▼
[2. Three Clerks — Specialists]    (ONLY stage allowed to read raw claim files)
        │                           form_agent · document_agent · image_agent
        ▼
[3. Card Box — EvidenceStore]      (Schema-validated numbered cards: ev-form-*, ev-pdf-*, ev-img-*)
        │
        ├──► [4a. Detective — Fraud Score (Noisy-OR)]  &  [4b. Fact Checker — Consistency + X1/X2]
        │
        ▼
[5. Librarian — Clause Retrieval]  (Selects matching contract clauses C-01..C-05)
        │
        ▼
[6. Blindfolded Judge — Arbiter]   (Rules R1–R7; reads ONLY cards + retrieved clauses)
        │
        ▼
[7. Hall Monitor — Citation Gate]  ──(invalid citation)──► Validated Fail-Safe Human Review
        │
        ▼
Final Result: automatic (covered / not_covered)  |  human_review  |  fraud_review
```

### Quick Plain-Language Dictionary
- **Evidence card (`ev-*`)**: One extracted fact with a unique ID, its source file, and a confidence score (`0.00`–`1.00`).
- **Contract clause (`C-01`..`C-05`)**: One rule from the insurance policy (collision coverage, mechanical exclusion, evidence requirement, fraud review, deductible).
- **Citation**: A proof pointer (`ev-*` or `C-*`) attached to a decision so anyone can audit *why* it was made.
- **Noisy-OR**: A simple formula (`1 - product(1 - weight)`) that combines independent warning clues into a score between `0.00` and `1.00` (`0.20` = watch, `0.50` = fraud review).
- **Deterministic**: Zero randomness, zero LLMs — identical inputs always yield identical outputs.

---

## Quick Start (3 Steps)

### Prerequisites
- **Python** `>= 3.10` (declared in [pyproject.toml](pyproject.toml))
- **uv** (fast Python package manager): [https://docs.astral.sh/uv/getting-started/installation/](https://docs.astral.sh/uv/getting-started/installation/)
- **GNU Make** and **Git**

### 1. Install dependencies (creates a local `.venv/`)
```bash
make install
```

### 2. Launch the interactive single-screen Demo UI (offline, localhost only)
```bash
make ui
```
Open the printed URL (`http://127.0.0.1:8000`) in your browser (or use a custom port: `make ui PORT=8080`). You can pick any of the 18 built-in cases, step through all 5 stages one screen at a time with **Previous / Next**, click any `ev-*` chip to jump straight to that evidence card, click any `C-01`..`C-05` chip to read the contract rule, open the **Stage Trace** drawer, or inspect pre-computed benchmarks in the **Evaluation** tab.

### 3. Run the automated test suite
```bash
make test
```
- **Expected result**: **`174 passed`** across 10 test suites (`tests/test_*.py`), including automated proofs that the arbiter never reads raw files, zero invalid citations escape the gate, and the demo UI blocks XSS and path leaks.

---

## All Available Commands

Every command runs 100% locally from the repository root:

```bash
# Run the full pipeline on one claim and print its decision + stage trace
make run CLAIM_ID=CLM-SYN-001

# Run all 4 starter synthetic claims and write outputs to results/
make run-all

# Print the 4-claim decision, fraud score, rule, and citation table
make decide-all

# Run all 13 degraded/perturbed failure scenarios in isolated temp copies
make degraded

# Measure local CPU speed (1 warm-up + 20 passes x 4 claims) -> results/bench.md
make bench

# Verify Set T SHA-256 hashes and run the full 68-case evaluation -> results/evaluation.{json,md}
make evaluate

# Generate the 13-decision manual traceability audit kit -> results/traceability_audit.md
make audit-kit

# Launch the offline localhost single-screen demo UI (127.0.0.1:8000)
make ui

# Inspect individual pipeline stages
make validate
make extract CLAIM_ID=CLM-SYN-003
make fraud CLAIM_ID=CLM-SYN-003
make clauses CLAIM_ID=CLM-SYN-001
```

---

## Expected Output on the 4 Starter Claims

From [results/summary.md](results/summary.md) (generated by `make run-all`):

| Claim | What Happened | Decision | Route | Risk Score | Rule | Match |
| --- | --- | --- | --- | ---: | --- | --- |
| `CLM-SYN-001` | Clean collision (`1850 EUR` quote − `300 EUR` deductible = `1550 EUR`) | `covered` | `automatic` | `0.0000` | `R5` | **yes** |
| `CLM-SYN-002` | Missing repair quote + intact front bumper SVG (`X1`); not fraud | `undetermined` | `human_review` | `0.0000` | `R4` | **yes** |
| `CLM-SYN-003` | Declared `9800 EUR` vs `1850 EUR` quote (`5.3×`) dated 7 days early | `undetermined` | `fraud_review` | `0.8375` | `R1` | **yes** |
| `CLM-SYN-004` | Mechanical failure excluded by Clause `C-02` (risk `0.48 < 0.50`) | `not_covered` | `automatic` | `0.4800` | `R3` | **yes** |

---

## Project Structure

```text
.
├── contracts/                 JSON Schema for EvidenceStore (untouched starter contract)
├── data/                      Synthetic sample claim + 4-claim dataset & policy clauses (untouched)
├── src/
│   ├── errors.py              Shared 5 pipeline ErrorState values
│   ├── evidence_store.py      Strict Pydantic v2 EvidenceStore models
│   ├── input_validation.py    Door Guard: schema, path-safety, and dual-shape loader
│   ├── agents/                Three Clerks: form_agent, document_agent, image_agent (ONLY raw-file readers)
│   ├── evidence_builder.py    Assembles validated EvidenceStore; rejects duplicate IDs
│   ├── fraud/                 Detective: independent signals, Noisy-OR aggregator, sensitivity metrics
│   ├── consistency/           Fact Checker: policy-date audit & EN/FR X1/X2 cross-modal checks
│   ├── contract/              Librarian: clause parser (C-01..C-05) & EvidenceStore-only retrieval
│   ├── citations.py           Decision model & two-namespace citation validator
│   ├── arbiter/               Blindfolded Judge (R1–R7) & Hall Monitor citation gate
│   ├── orchestrator.py        Fixed 7-stage coordinator, specialist registry & timing trace
│   ├── evaluation/            Isolated evaluation harness & traceability audit kit
│   └── ui/                    Stdlib localhost HTTP server (`make ui`, zero new dependencies)
├── ui_assets/                 Offline static frontend (index.html, styles.css, app.js) & read-only loader
├── evaluation/                Pre-committed Set T generator & SHA-256 labels (68 cases)
├── tests/                     10 pytest suites (174 passing tests)
├── results/                   Committed outputs (summary, degraded, bench, evaluation, audit kit)
├── docs/
│   ├── report/                Final 23-page illustrated technical report (REPORT.pdf & REPORT.md)
│   ├── EVALUATION_PROTOCOL.md Formal Set D vs. Set T evaluation methodology
│   └── SPECIALIST_INTERFACE.md How to plug in a new specialist (e.g. vision or LLM)
├── DECISIONS.md               Chronological engineering decision log
├── Makefile                   All install, UI, pipeline, benchmark, and test targets
└── pyproject.toml / uv.lock   Pinned Python dependencies (pydantic only at runtime)
```

---

## Datasets & Honest Limits

- **Synthetic data only**: VeriClaim uses the starter synthetic sample (`data/sample-claim/`), synthetic 4-claim pack (`data/synthetic-dataset/`), and 68 deterministic Set T cases generated in temporary copies (`evaluation/generator.py`). **Real-photo datasets (`VehiDE` and `CarDD`) were NOT used.**
- **Zero API keys or secrets**: No LLM, external API, or `.env` file is required. All outputs are leak-checked so no local paths or usernames appear.

### Six Honest Limitations (from [results/evaluation.md](results/evaluation.md))
1. **Self-authored evaluation set**: Set T (`53` clear + `15` borderline cases, `51/53` clear accuracy, `15/15` borderline in-set, `0/63` invalid citations) was authored by the same team that wrote the rules, so it is only partly independent and has wide Wilson 95% confidence intervals.
2. **Synthetic SVGs, not real photographs**: `image_agent` reads labels and red dashed markers in synthetic `.svg` files; real `.png`/`.jpg` photos safely return `extraction_failed` and route to human review.
3. **EN/FR keyword zone matching**: Free-text zone checks (`X2`) can false-positive on directional driving phrases like `"turning left"` (`T-045` → safe `human_review`, never fraud).
4. **0-byte attachment inconsistency**: A 0-byte quote (`T-025`) rejects the whole claim at validation (`invalid_input`), whereas a non-empty binary garbage quote reaches `human_review` under Clause `C-03`.
5. **Hand-picked fraud weights & thin margin**: Option B weights are expert priors, not learned from real insurer data; `CLM-SYN-004` sits at `0.48` (only `0.02` below the `0.50` `fraud_review` threshold).
6. **Rule `R7` & confidence semantics**: Catch-all rule `R7` had `0` end-to-end hits (unit-tested only), and `confidence` is the minimum confidence of cited cards — an evidence-quality floor, *not* a calibrated probability of correctness.

---

## Starter Kit Reference

This repository builds on the VeriClaim hackathon starter kit, whose original specifications remain untouched for jury reference:
- [BRIEF.md](BRIEF.md) — Challenge objectives and scope
- [ARCHITECTURE.md](ARCHITECTURE.md) — Target blind-arbiter architecture and 5 minimal error states
- [RESULTS_EXPECTATIONS.md](RESULTS_EXPECTATIONS.md) — Expected JSON format, metrics, and traceability rules
- [EVALUATOR_GUIDE.md](EVALUATOR_GUIDE.md) & [EVALUATION.md](EVALUATION.md) — Grading rubric and traceability check procedure
- [SUBMISSION.md](SUBMISSION.md) — Deliverables and live demonstration format
- [DATASETS.md](DATASETS.md) — Bundled synthetic data and optional external datasets
