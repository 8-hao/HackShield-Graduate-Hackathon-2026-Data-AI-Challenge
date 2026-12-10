# VeriClaim Manual Traceability Audit Kit

Prepared for the evaluator traceability verification procedure (`EVALUATOR_GUIDE.md`).

- **Sampling seed**: `20261210`
- **Sample size**: `13` decisions (`10` clear stratified across arbiter rules + `3` borderline)
- **Automatic checks passing**: `13/13`
- **Human reviewer instructions**: Fill in the `Human (yes/no)` column below for each decision. The **Text supports conclusion** check is intentionally left blank for human judgment.
- **Blindness proofs**: Verified statically by `tests/test_arbiter.py::test_static_ast_arbiter_is_strictly_blind` and `tests/test_extraction.py::test_no_raw_file_io_outside_agents_and_input_validation`, and at runtime by `tests/test_orchestrator.py::test_orchestrator_preserves_arbiter_blindness_arguments`.

---

## Case 1: `T-066` (CLEAR — `under_declaration_and_deductible`)

- **Decision**: `undetermined` | **Route**: `fraud_review` | **Fired rule**: `R1`
- **Fraud score**: `0.7500` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Material discrepancies require human fraud review (risk score 0.75 >= 0.50; signals: AMOUNT_MISMATCH). This score is a review signal, not proof of fraud.
- **Ground-truth rationale**: Fivefold under-declaration (500 EUR vs 2500 EUR estimate) is a clear material contradiction requiring fraud review (Clause C-04).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-declared-amount` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared estimated damage amount is 500 EUR. |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 2500 EUR. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |
| `C-04` | Fraud review | Material contradictions between the declared date, the damage description, the repair estimate and available history require a fraud review. A fraud signal is not, by itself, proof of fraud. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (2/2 exist, 2/2 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 2: `T-022` (CLEAR — `policy_period_variants`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R2`
- **Fraud score**: `0.0000` | **Confidence**: `1.0` | **Gate accepted**: `True`
- **Explanation**: Consistency audit flagged an unresolved conflict requiring human review: Declared incident date (2027-01-01) falls outside policy effective period (2026-01-01 to 2026-12-31) [ev-form-incident-date, ev-form-policy-id]
- **Ground-truth rationale**: Incident occurred one day after policy effective_to; cannot be covered automatically (Clause C-01).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2027-01-01. |
| `ev-form-policy-id` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Claim references policy POL-SYN-AUTO-001 (effective 2026-01-01 to 2026-12-31). |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 3: `T-046` (CLEAR — `mechanical_failure_variants`)

- **Decision**: `not_covered` | **Route**: `automatic` | **Fired rule**: `R3`
- **Fraud score**: `0.0000` | **Confidence**: `1.0` | **Gate accepted**: `True`
- **Explanation**: Claim is not covered under Clause C-02: declared incident type mechanical_failure without an insured collision is excluded from coverage.
- **Ground-truth rationale**: Mechanical failure without collision is excluded from collision_damage coverage (Clause C-02).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-incident-type` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident type is mechanical_failure. |
| `ev-form-policy-coverage` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Policy coverage includes: third_party_liability. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-02` | Mechanical failure | Mechanical failure without an insured collision is excluded from `collision_damage` coverage. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 4: `T-049` (CLEAR — `mechanical_failure_variants`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R3_HUMAN_REVIEW`
- **Fraud score**: `0.0000` | **Confidence**: `1.0` | **Gate accepted**: `True`
- **Explanation**: Declared incident is mechanical_failure, but policy coverage lists mechanical-failure coverage; automatic denial under Clause C-02 is skipped and the claim is routed to human review.
- **Ground-truth rationale**: Policy explicitly covers mechanical_failure, so Clause C-02 exclusion cannot be applied automatically.

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-incident-type` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident type is mechanical_failure. |
| `ev-form-policy-coverage` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Policy coverage includes: collision_damage, mechanical_failure. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-02` | Mechanical failure | Mechanical failure without an insured collision is excluded from `collision_damage` coverage. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 5: `T-038` (CLEAR — `zone_mismatch_en_fr`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R4`
- **Fraud score**: `0.0000` | **Confidence**: `0.75` | **Gate accepted**: `True`
- **Explanation**: Missing or low-quality evidence requires human review under Clause C-03: X2_ZONE_MISMATCH: Damaged image shows zone 'left_side' while incident description mentions 'front_bumper'; human review required [ev-img-1-zone, ev-form-incident-description]
- **Ground-truth rationale**: Description reports front impact while damaged image shows left side; inconsistency needs human review (Clause C-03).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-img-1-zone` | `image` (`sample-claim/damage-left-side.svg`) | `0.75` | SVG image 1 depicts vehicle zone 'portiere avant gauche' (canonical: left_side). |
| `ev-form-incident-description` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident description: Front bumper crushed while parking. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-03` | Evidence requirement | The claimant must provide a description of the incident and reasonable evidence of the damage. Missing evidence does not prove fraud; it requires human review. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 6: `T-012` (CLEAR — `date_order_variants`)

- **Decision**: `covered` | **Route**: `automatic` | **Fired rule**: `R5`
- **Fraud score**: `0.0000` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Collision covered under Clause C-01 (incident 2026-11-17 falls within policy period 2026-01-01 to 2026-12-31). Eligible amount is 1850 EUR minus 300 EUR deductible = 1550 EUR.
- **Ground-truth rationale**: Repair estimate issued 7 days after the collision; normal repair workflow (Clauses C-01, C-05).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2026-11-17. |
| `ev-form-policy-id` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Claim references policy POL-SYN-AUTO-001 (effective 2026-01-01 to 2026-12-31). |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 1850 EUR. |
| `ev-form-policy-deductible` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Policy deductible is 300 EUR. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |
| `C-05` | Deductible | When a covered claim is accepted, the deductible stated in the policy is subtracted from the eligible repair amount. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (4/4) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (2/2 exist, 2/2 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 7: `T-064` (CLEAR — `borderline_threshold_edges`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R6`
- **Fraud score**: `0.0000` | **Confidence**: `1.0` | **Gate accepted**: `True`
- **Explanation**: Collision claim routed to human review because policy period cannot be verified (missing or out-of-range effective_from/effective_to).
- **Ground-truth rationale**: Policy record omits effective_from and effective_to so active coverage dates cannot be verified (Clause C-01).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-policy-id` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Claim references policy POL-SYN-AUTO-001. |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2026-11-17. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 8: `T-051` (CLEAR — `mechanical_failure_variants`)

- **Decision**: `undetermined` | **Route**: `fraud_review` | **Fired rule**: `R1`
- **Fraud score**: `0.7075` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Material discrepancies require human fraud review (risk score 0.71 >= 0.50; signals: AMOUNT_MISMATCH, ESTIMATE_BEFORE_INCIDENT). This score is a review signal, not proof of fraud.
- **Ground-truth rationale**: Mechanical failure with 3.5x amount inflation and predated estimate is a clear material contradiction requiring fraud review (Clause C-04).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-declared-amount` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared estimated damage amount is 6475 EUR. |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 1850 EUR. |
| `ev-pdf-estimate-date` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate is dated 2026-11-18. |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2026-11-28. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-04` | Fraud review | Material contradictions between the declared date, the damage description, the repair estimate and available history require a fraud review. A fraud signal is not, by itself, proof of fraud. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (4/4) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 9: `T-045` (CLEAR — `zone_mismatch_en_fr`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R4`
- **Fraud score**: `0.0000` | **Confidence**: `0.75` | **Gate accepted**: `True`
- **Explanation**: Missing or low-quality evidence requires human review under Clause C-03: X2_ZONE_MISMATCH: Damaged image shows zone 'front_bumper' while incident description mentions 'left_side'; human review required [ev-img-1-zone, ev-form-incident-description]
- **Ground-truth rationale**: Description refers to turning maneuver, not left-side damage; front collision damage is consistent with Clause C-01.

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-img-1-zone` | `image` (`sample-claim/damaged-front.svg`) | `0.75` | SVG image 1 depicts vehicle zone 'Pare-chocs avant' (canonical: front_bumper). |
| `ev-form-incident-description` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident description: Collision while turning left. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-03` | Evidence requirement | The claimant must provide a description of the incident and reasonable evidence of the damage. Missing evidence does not prove fraud; it requires human review. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 10: `T-009` (CLEAR — `normal_collision_amount_sweep`)

- **Decision**: `undetermined` | **Route**: `fraud_review` | **Fired rule**: `R1`
- **Fraud score**: `0.5500` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Material discrepancies require human fraud review (risk score 0.55 >= 0.50; signals: AMOUNT_MISMATCH). This score is a review signal, not proof of fraud.
- **Ground-truth rationale**: Threefold declared-vs-estimate disparity is a clear material contradiction requiring fraud review (Clause C-04).

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-declared-amount` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared estimated damage amount is 5550 EUR. |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 1850 EUR. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |
| `C-04` | Fraud review | Material contradictions between the declared date, the damage description, the repair estimate and available history require a fraud review. A fraud signal is not, by itself, proof of fraud. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (2/2) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (2/2 exist, 2/2 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 11: `T-014` (BORDERLINE — `date_order_variants`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R6`
- **Fraud score**: `0.3500` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Collision claim routed to human review because risk score 0.35 is in the watch band (>= 0.20).
- **Ground-truth rationale**: Estimate predates incident by 2 days with matching amounts; single date anomaly may warrant human or fraud review.

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-pdf-estimate-date` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate is dated 2026-11-15. |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2026-11-17. |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 1850 EUR. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (3/3) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 12: `T-015` (BORDERLINE — `date_order_variants`)

- **Decision**: `undetermined` | **Route**: `human_review` | **Fired rule**: `R6`
- **Fraud score**: `0.3500` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Collision claim routed to human review because risk score 0.35 is in the watch band (>= 0.20).
- **Ground-truth rationale**: Estimate predates incident by 10 days with matching amounts; lone chronological contradiction warrants review.

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-pdf-estimate-date` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate is dated 2026-11-07. |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2026-11-17. |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 1850 EUR. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (3/3) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (1/1 exist, 1/1 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---

## Case 13: `T-037` (BORDERLINE — `intact_image_vs_collision`)

- **Decision**: `covered` | **Route**: `automatic` | **Fired rule**: `R5`
- **Fraud score**: `0.0000` | **Confidence**: `0.9` | **Gate accepted**: `True`
- **Explanation**: Collision covered under Clause C-01 (incident 2026-11-17 falls within policy period 2026-01-01 to 2026-12-31). Eligible amount is 1850 EUR minus 300 EUR deductible = 1550 EUR.
- **Ground-truth rationale**: Image contains neither damage marker nor intact statement; contract does not resolve inconclusive photos.

### Cited Evidences

| Evidence ID | Source | Confidence | Claim Text |
| --- | --- | ---: | --- |
| `ev-form-incident-date` | `form` (`synthetic-dataset/claims.json`) | `1.0` | Declared incident date is 2026-11-17. |
| `ev-form-policy-id` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Claim references policy POL-SYN-AUTO-001 (effective 2026-01-01 to 2026-12-31). |
| `ev-pdf-estimate-amount` | `pdf` (`sample-claim/repair-estimate.txt`) | `0.9` | Repair estimate total amount is 1850 EUR. |
| `ev-form-policy-deductible` | `form` (`synthetic-dataset/policies.json`) | `1.0` | Policy deductible is 300 EUR. |

### Cited Contract Clauses

| Clause ID | Title | Contract Text |
| --- | --- | --- |
| `C-01` | Collision damage | Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event. |
| `C-05` | Deductible | When a covered claim is accepted, the deductible stated in the policy is subtracted from the eligible repair amount. |

### Audit Checklist

| Verification Step | Automatic Check | Human (yes/no) |
| --- | --- | --- |
| 1. Every cited `evidence_id` exists in `EvidenceStore` | PASS (4/4) | |
| 2. Cited evidence text supports the conclusion | *(manual only — not auto-filled)* | |
| 3. Arbiter received only `EvidenceStore` + retrieved clauses (blind) | PASS (AST + runtime spy) | |
| 4. Every cited `clause_id` exists in the contract & was retrieved | PASS (2/2 exist, 2/2 retrieved) | |
| 5. Explanation uses non-accusatory language | PASS | |

---
