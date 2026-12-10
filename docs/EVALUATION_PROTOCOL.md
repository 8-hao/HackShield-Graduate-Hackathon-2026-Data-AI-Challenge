# VeriClaim Evaluation Protocol

## 1. Purpose

This document specifies how the VeriClaim prototype is evaluated quantitatively and qualitatively. Its goal is to produce reproducible, transparent measurements of decision accuracy, routing safety, fraud review classification, per-specialist extraction accuracy, citation traceability, robustness under degraded inputs, and operational latency — while separating development sanity checks from pre-committed test cases and documenting every known limitation honestly.

---

## 2. Evaluation Sets and Independence

We maintain two strictly separated evaluation sets:

- **Set D (Development — 41 cases, supplement only)**: Every case visible while rules, weights, thresholds, and keyword tables were designed:
  - 5 base claims (`CLM-DEMO-001` and `CLM-SYN-001`..`004`),
  - 10 fraud/arbiter variants from `tests/test_fraud_and_consistency.py` and `tests/test_arbiter.py`,
  - 13 degraded scenarios from `src/run_cli.py`,
  - 13 cross-modal perturbations from `tests/test_cross_modal.py`.
  - **Interpretation**: Metrics on Set D are **regression sanity checks, not generalization performance**.
- **Set T (Test — 68 new combinatorial cases across 12 families, headline set)**: Newly authored test cases materialized deterministically (fixed seed `20261210`) into isolated temporary copies of `data/` without modifying `data/`.
  - **Pre-commitment procedure**: `docs/EVALUATION_PROTOCOL.md`, the deterministic generator (`evaluation/generator.py`), and the complete labels (`evaluation/test_labels.{json,csv,md}`, including the SHA-256 hash of every generated case's files) are committed in **Commit 1** *before* the evaluation harness is implemented or executed. At the start of `make evaluate`, the harness recomputes every case's SHA-256 and fails loudly if any case or generator file drifted after Commit 1.
  - **Honest independence caveat**: Although Set T labels are pre-committed prior to running the harness, the **same authors** wrote both the deterministic rules and the Set T labels. Set T is therefore only **partly independent**, not a blind third-party benchmark.
  - **Correction policy**: If a labeling mistake is discovered after Commit 1, it is never edited silently; it must be fixed in a separate, explicitly named git commit recording the old label, new label, and reason, and any such correction is listed in `results/evaluation.md`.

---

## 3. Contract-Grounded Truth Specification

Ground truth for every Set T case is derived solely from the synthetic auto policy (`data/synthetic-dataset/contracts/auto-policy-synthetic.md`, Clauses `C-01`–`C-05`) and the policy schedule — **never** from what the current pipeline outputs.

### 3.1 Clear Cases (Single Expected Decision and Route)

1. **Covered collision (`covered` / `automatic`, fraud class `negative`)**:
   - Declared collision (`C-01`) occurring inside the policy's verifiable `[effective_from, effective_to]` period, with complete readable repair estimate and compatible damage image, normal date order (estimate on or after incident, declaration not before incident), and small or zero amount difference (up to ~5%). Deductible applies per `C-05`.
2. **Excluded mechanical failure (`not_covered` / `automatic`, fraud class `negative`)**:
   - Declared `mechanical_failure` without an insured collision (`C-02`), where the policy does not list mechanical-failure coverage and no material fraud contradiction exists.
3. **Human review (`undetermined` / `human_review`, fraud class `negative`)**:
   - Missing, deleted, empty, corrupted, unreadable, or unsupported evidence (`C-03`: missing evidence never proves fraud);
   - Declared collision where all provided images depict an intact vehicle with no damage marker (`C-03`);
   - Clear zone mismatch between a damaged image and the incident description (`C-01` / `C-03`);
   - Incident date outside the policy effective period, or missing policy effective dates preventing verification (`C-01`);
   - Mechanical failure on a policy that explicitly includes mechanical-failure coverage (cannot apply `C-02` exclusion automatically).
4. **Fraud review (`undetermined` / `fraud_review`, fraud class `positive`)**:
   - Clear material contradictions (`C-04`): very large amount discrepancy (3x or higher in either direction), declaration timestamp preceding the incident date, or an estimate predating the incident corroborated by a large (3x+) amount discrepancy. Per `C-04`, fraud review is a human investigation route, never an automated accusation.
5. **Rejected malformed input (`rejected` / `rejected`, fraud class `negative`)**:
   - Malformed JSON, missing required schema fields, path-traversal attachments, or zero existing attachments on disk (nothing to analyze; flagged `requires_manual_handling=True`).

### 3.2 Borderline / Ambiguous Cases (`borderline: true`)

Because Clause `C-04` does not define numeric cutoffs for "material contradictions", cases in gray zones are labeled with an **acceptable set of routes** (for example `{"automatic", "human_review"}` or `{"human_review", "fraud_review"}`), `expected_fraud_class: "ambiguous"`, and a one-line contract rationale that does not reference the system's internal weights or thresholds:

- Moderate amount gaps between ~15% and ~2.5x;
- An estimate predating the incident *without* a clear 3x+ amount gap;
- Late declaration delays (>30 days) alone or paired with a single date anomaly;
- Neutral SVG images with neither damage marker nor intact wording;
- Overlapping multi-word French zone descriptions (e.g., `"Portiere avant gauche"` against a front image);
- Mechanical failure paired with moderate non-extreme discrepancies.

**Separation in reporting**:
- **Headline metrics** report **Set T clear cases only** (always displaying `k/n` and Wilson 95% confidence intervals).
- **Borderline cases** are reported separately as `"inside acceptable set: k/n"` and are never blended into headline accuracy.
- **Fraud precision / recall / F1** are computed on clear `positive` and `negative` cases only; `ambiguous` cases are reported separately.

---

## 4. Metrics Reported

Every proportion is reported with its exact `k/n` numerator/denominator and a **Wilson 95% confidence interval** (`z = 1.96`), noting explicitly that small sample sizes yield wide intervals.

1. **Decision & Routing**: decision accuracy, routing accuracy, 4×4 route confusion matrix (`automatic`, `human_review`, `fraud_review`, `rejected`), human-review/abstention rate, invalid-citation rate (must be `0/n`), rejected-decision count, schema-error and regenerated-output counts (measured as `0` by design: the deterministic pipeline has no regeneration loop).
2. **Fraud Classification**: precision, recall, F1, 2×2 confusion matrix (`fraud_review` positive class) on clear cases, score distribution per expected class, and a complete list of every false positive and false negative with fired signals.
3. **Extraction Exact Match**: per-field and per-specialist exact match (`form_agent`: declared amount, incident date, incident type; `document_agent`: estimate amount, estimate date; `image_agent`: canonical zone, damage state) against generator ground truth.
4. **Traceability**:
   - Automatic checks derivable strictly from existing outputs (without modifying `src/`): cited `evidence_id`s exist in `EvidenceStore` (`k/n`), cited `clause_id`s exist in the contract (`k/n`), cited clauses belong to the retrieved set (`k/n`), decision explanations contain zero accusatory fraud-proven wording (`k/n`), and references to static/runtime blindness proofs (`test_static_ast_arbiter_is_strictly_blind`, `test_no_raw_file_io_outside_agents_and_input_validation`, `test_orchestrator_preserves_arbiter_blindness_arguments`).
   - *Limitation*: `src/arbiter/` does not export a machine-readable per-rule support map, so semantic support ("does the cited text actually support the conclusion?") is audited manually via `results/traceability_audit.md` (10 seeded decisions across rules/routes plus 3 borderline cases, with the human column left blank).
5. **Robustness & Operations**: safe-usable-state rate (no uncaught exception + valid `PipelineResult`), failure/degradation rate per specialist, local CPU latency mean/median/p95 per claim and per stage (machine-dependent, clearly labeled and excluded from deterministic comparison fields), marginal API cost (`0 EUR` — no LLM or paid API called), and a qualitative unmeasured projection of what real LLM/vision specialists would change.
6. **Rule & Signal Coverage**: hit counts across arbiter rules `R1`–`R7`, all 4 fraud signals, and cross-modal rules `X1`/`X2`, explicitly naming any rule or signal that fired `0` times.

---

## 5. Per-Stage Error Attribution Heuristic

For every mismatch (predicted decision or route not matching ground truth), the harness runs a deterministic **first-diverging-stage heuristic** checking stages in strict pipeline order:

1. **`validate`**: `status == rejected` when ground truth expected a non-rejected route, or vice versa.
2. **`extract`**: any ground-truth extractable field (`declared_amount`, `incident_date`, `incident_type`, `estimate_amount`, `estimate_date`, `image_zones`, `image_damage_states`) differs from the extracted `EvidenceStore` card.
3. **`fraud_signals`**: clear `positive` fraud case produced `fraud.score < 0.50`, or clear `negative` fraud case produced `fraud.score >= 0.50`.
4. **`consistency`**: consistency status contradicts ground truth (e.g., false-positive `X1`/`X2` turning a valid claim `ambiguous`, or missing an expected `inconsistent`/`ambiguous` flag).
5. **`retrieve_clauses`**: a clause required by the ground-truth route (`C-01`/`C-05` for covered, `C-02` for mechanical exclusion, `C-03` for human review, `C-04` for fraud review) is absent from retrieved candidates.
6. **`arbiter_rule`**: upstream store and retrieved clauses were consistent with ground truth, but the fired arbiter rule (`R1`–`R7`) chose a different decision/route.
7. **`citation_gate`**: the gate rejected the draft (`accepted == False`) and substituted a fail-safe decision.

Cases flagged `borderline: true` whose predicted route falls outside the acceptable set are tagged **`label-ambiguity`** and counted separately from system errors. Because attribution assigns a single first-divergence stage per case, it is a diagnostic heuristic rather than formal causal proof.

---

## 6. What Is NOT Measured

- Real-world photographs (e.g., VehiDE): `image_agent` parses synthetic SVG text/markers only.
- Real insurer fraud ground truth: fraud precision/recall reflect synthetic cases labeled by the project authors.
- Languages outside English and French for zone/collision wording.
- Concurrency, throughput under load, memory saturation, or multi-tenant deployment.
- Real LLM/vision token cost, API latency, prompt drift, or hallucination rates.
- Adversarial attacks beyond the explicitly listed malformed/corrupted/entity/traversal perturbations.
