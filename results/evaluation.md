# VeriClaim Evaluation Report

Protocol: [`docs/EVALUATION_PROTOCOL.md`](../docs/EVALUATION_PROTOCOL.md). All proportions show exact `k/n` denominators and Wilson 95% confidence intervals (with small sample sizes, intervals are intentionally wide).

## Provenance & Integrity

- **Set T labels file**: `evaluation/test_labels.json` (seed `20261210`, SHA-256 `9615a25137af275c...`, every generated case SHA-256 verified before running)
- **Post-Commit-1 label corrections**: `0`
- **Manual traceability audit kit**: `results/traceability_audit.md` (`13/13` automatic checks passed; human support column left blank)
- **Reproduce**:
  ```bash
  make test
  make evaluate
  make audit-kit
  ```

## Set T Case Counts by Family

| Family | Cases |
| --- | ---: |
| `borderline_threshold_edges` | 6 |
| `date_order_variants` | 8 |
| `intact_image_vs_collision` | 4 |
| `mechanical_failure_variants` | 6 |
| `missing_or_corrupt_estimate` | 6 |
| `missing_or_corrupt_image` | 5 |
| `multi_attachment_variants` | 4 |
| `normal_collision_amount_sweep` | 10 |
| `policy_period_variants` | 4 |
| `under_declaration_and_deductible` | 3 |
| `unreadable_or_malformed_claims` | 4 |
| `zone_mismatch_en_fr` | 8 |
| **Total Set T** | **68** (`53` clear, `15` borderline) |

## Headline Results — Set T (Pre-Committed Test Set)

> Pre-committed test cases (labels committed before harness execution; partly independent because authored by the same team).

- **Cases**: `68` total (`53` clear, `15` borderline)
- **Decision accuracy (clear cases)**: 51/53 (96.2%, 95% CI [87.2%, 99.0%])
- **Routing accuracy (clear cases)**: 51/53 (96.2%, 95% CI [87.2%, 99.0%])
- **Human/manual review rate (clear cases)**: 34/53 (64.2%, 95% CI [50.7%, 75.7%])
- **Decisions without valid citation**: 0/63 (0.0%, 95% CI [0.0%, 5.7%]) (must be 0)
- **Rejected arbiter drafts (citation gate)**: `0`
- **Schema errors / regenerated outputs**: `0` / `0` *(0 by design: deterministic pipeline has no regeneration step)*

### Route Confusion Matrix (Clear Cases Only)

| Expected \\ Predicted | `automatic` | `human_review` | `fraud_review` | `rejected` |
| --- | ---: | ---: | ---: | ---: |
| **`automatic`** | 19 | 1 | 0 | 0 |
| **`human_review`** | 0 | 22 | 0 | 1 |
| **`fraud_review`** | 0 | 0 | 6 | 0 |
| **`rejected`** | 0 | 0 | 0 | 4 |

### Fraud Classification (`fraud_review` Class — Clear Positives & Negatives Only)

- **Precision**: 6/6 (100.0%, 95% CI [61.0%, 100.0%]) (`TP=6, FP=0`)
- **Recall**: 6/6 (100.0%, 95% CI [61.0%, 100.0%]) (`TP=6, FN=0`)
- **F1**: `1.0000` | **2×2 Confusion**: `TP=6, FP=0, TN=47, FN=0`
- **Ambiguous fraud cases (excluded from clear P/R/F1)**: `15`

| Expected Fraud Class | Count | Min Score | Median | Mean | Max Score |
| --- | ---: | ---: | ---: | ---: | ---: |
| `positive` | 6 | 0.5500 | 0.7075 | 0.6692 | 0.7500 |
| `negative` | 42 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| `ambiguous` | 15 | 0.0000 | 0.2000 | 0.2327 | 0.5500 |

- **Fraud false positives / false negatives on clear cases**: `0` FP, `0` FN.

### Borderline Cases (Reported Separately — Excluded from Headline Accuracy)

- **Predicted route inside acceptable set**: 15/15 (100.0%, 95% CI [79.6%, 100.0%])
- **Predicted decision inside acceptable set**: 15/15 (100.0%, 95% CI [79.6%, 100.0%])

| Case | Family | Acceptable Routes | Predicted Route | In Set? | Rule | Score | Signals |
| --- | --- | --- | --- | --- | --- | ---: | --- |
| `T-004` | `normal_collision_amount_sweep` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-005` | `normal_collision_amount_sweep` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-006` | `normal_collision_amount_sweep` | `automatic, human_review` | `human_review` | yes | `R6` | 0.2000 | `AMOUNT_MISMATCH` |
| `T-007` | `normal_collision_amount_sweep` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.2000 | `AMOUNT_MISMATCH` |
| `T-008` | `normal_collision_amount_sweep` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.2000 | `AMOUNT_MISMATCH` |
| `T-014` | `date_order_variants` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.3500 | `ESTIMATE_BEFORE_INCIDENT` |
| `T-015` | `date_order_variants` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.3500 | `ESTIMATE_BEFORE_INCIDENT` |
| `T-016` | `date_order_variants` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.4800 | `AMOUNT_MISMATCH, ESTIMATE_BEFORE_INCIDENT` |
| `T-037` | `intact_image_vs_collision` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-050` | `mechanical_failure_variants` | `automatic, human_review, fraud_review` | `automatic` | yes | `R3` | 0.4800 | `AMOUNT_MISMATCH, ESTIMATE_BEFORE_INCIDENT` |
| `T-060` | `borderline_threshold_edges` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-061` | `borderline_threshold_edges` | `human_review, fraud_review` | `fraud_review` | yes | `R1` | 0.5500 | `AMOUNT_MISMATCH` |
| `T-062` | `borderline_threshold_edges` | `automatic, human_review` | `human_review` | yes | `R6` | 0.2000 | `DECLARATION_DELAY` |
| `T-063` | `borderline_threshold_edges` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.4800 | `ESTIMATE_BEFORE_INCIDENT, DECLARATION_DELAY` |
| `T-065` | `borderline_threshold_edges` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |

### Extraction Exact Match (Against Generator Ground Truth)

| Specialist | Field | Exact Match |
| --- | --- | --- |
| **`form_agent`** | **overall** | **189/192 (98.4%, 95% CI [95.5%, 99.5%])** |
| `form_agent` | `declared_amount_eur` | 63/64 (98.4%, 95% CI [91.7%, 99.7%]) |
| `form_agent` | `incident_date` | 63/64 (98.4%, 95% CI [91.7%, 99.7%]) |
| `form_agent` | `incident_type` | 63/64 (98.4%, 95% CI [91.7%, 99.7%]) |
| **`document_agent`** | **overall** | **116/116 (100.0%, 95% CI [96.8%, 100.0%])** |
| `document_agent` | `estimate_amount_eur` | 57/57 (100.0%, 95% CI [93.7%, 100.0%]) |
| `document_agent` | `estimate_date` | 59/59 (100.0%, 95% CI [93.9%, 100.0%]) |
| **`image_agent`** | **overall** | **108/110 (98.2%, 95% CI [93.6%, 99.5%])** |
| `image_agent` | `image_zones` | 54/55 (98.2%, 95% CI [90.4%, 99.7%]) |
| `image_agent` | `image_damage_states` | 54/55 (98.2%, 95% CI [90.4%, 99.7%]) |

### Traceability (Automatic Checks Derivable From Outputs)

- **Cited `evidence_id`s exist in `EvidenceStore`**: 183/183 (100.0%, 95% CI [97.9%, 100.0%])
- **Cited `clause_id`s exist in contract**: 86/86 (100.0%, 95% CI [95.7%, 100.0%])
- **Cited `clause_id`s were in retrieved set**: 86/86 (100.0%, 95% CI [95.7%, 100.0%])
- **Non-accusatory explanations**: 63/63 (100.0%, 95% CI [94.3%, 100.0%])
- **Decisions without valid citation**: 0/63 (0.0%, 95% CI [0.0%, 5.7%])

### Robustness & Specialist Degradation Rate

- **Cases ending in a safe usable state (zero uncaught exceptions)**: 68/68 (100.0%, 95% CI [94.7%, 100.0%]) (`uncaught_exceptions=0`)

| Specialist | Degraded / Failed Runs |
| --- | --- |
| `specialist:document_agent` | 4/63 (6.3%, 95% CI [2.5%, 15.2%]) |
| `specialist:form_agent` | 0/63 (0.0%, 95% CI [0.0%, 5.7%]) |
| `specialist:image_agent` | 4/63 (6.3%, 95% CI [2.5%, 15.2%]) |

### Per-Stage First-Divergence Error Analysis (Heuristic)

- **System errors**: `2` | **Label-ambiguity mismatches**: `0`

| First Diverging Stage | Count |
| --- | ---: |
| `validate` | 1 |
| `extract` | 0 |
| `fraud_signals` | 0 |
| `consistency` | 1 |
| `retrieve_clauses` | 0 |
| `arbiter_rule` | 0 |
| `citation_gate` | 0 |
| `label-ambiguity` | 0 |

#### Mismatch Details

| Case | Family | Expected | Predicted | Rule | First Stage | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `T-025` | `missing_or_corrupt_estimate` | `undetermined/human_review` | `rejected/rejected` | `None` | `validate` | Validator produced status=rejected (error_state=invalid_input) while expected route was human_review. |
| `T-045` | `zone_mismatch_en_fr` | `covered/automatic` | `undetermined/human_review` | `R4` | `consistency` | Expected covered/automatic but consistency status was 'ambiguous' (issues: X2_ZONE_MISMATCH: Damaged image shows zone 'front_bumper' while incident description mentions 'left_side'; human review required [ev-img-1-zone, ev-form-incident-description]). |

### Rule & Signal Coverage

| Category | Item | Hits |
| --- | --- | ---: |
| Arbiter rule | `R1` | 7 |
| Arbiter rule | `R2` | 2 |
| Arbiter rule | `R3` | 4 |
| Arbiter rule | `R4` | 19 |
| Arbiter rule | `R5` | 21 |
| Arbiter rule | `R6` | 9 |
| Arbiter rule | `R7` | 0 |
| Fraud signal | `AMOUNT_MISMATCH` | 11 |
| Fraud signal | `ESTIMATE_BEFORE_INCIDENT` | 7 |
| Fraud signal | `DECLARATION_DATE_ORDER` | 1 |
| Fraud signal | `DECLARATION_DELAY` | 2 |
| Cross-modal rule | `X1_INTACT_VS_COLLISION` | 3 |
| Cross-modal rule | `X2_ZONE_MISMATCH` | 6 |

- **Untested items (0 hits)**: arbiter=['R7'], fraud_signals=none, cross_modal=none.

## Supplement — Set D (Development Cases, NOT Independent)

> Development cases visible during rule/threshold design — sanity check only, NOT independent.

- **Cases**: `41` total (`41` clear, `0` borderline)
- **Decision accuracy (clear cases)**: 41/41 (100.0%, 95% CI [91.4%, 100.0%])
- **Routing accuracy (clear cases)**: 41/41 (100.0%, 95% CI [91.4%, 100.0%])
- **Human/manual review rate (clear cases)**: 28/41 (68.3%, 95% CI [53.0%, 80.4%])
- **Decisions without valid citation**: 0/36 (0.0%, 95% CI [0.0%, 9.6%]) (must be 0)
- **Rejected arbiter drafts (citation gate)**: `0`
- **Schema errors / regenerated outputs**: `0` / `0` *(0 by design: deterministic pipeline has no regeneration step)*

### Route Confusion Matrix (Clear Cases Only)

| Expected \\ Predicted | `automatic` | `human_review` | `fraud_review` | `rejected` |
| --- | ---: | ---: | ---: | ---: |
| **`automatic`** | 13 | 0 | 0 | 0 |
| **`human_review`** | 0 | 17 | 0 | 0 |
| **`fraud_review`** | 0 | 0 | 6 | 0 |
| **`rejected`** | 0 | 0 | 0 | 5 |

### Fraud Classification (`fraud_review` Class — Clear Positives & Negatives Only)

- **Precision**: 6/6 (100.0%, 95% CI [61.0%, 100.0%]) (`TP=6, FP=0`)
- **Recall**: 6/6 (100.0%, 95% CI [61.0%, 100.0%]) (`TP=6, FN=0`)
- **F1**: `1.0000` | **2×2 Confusion**: `TP=6, FP=0, TN=35, FN=0`
- **Ambiguous fraud cases (excluded from clear P/R/F1)**: `0`

| Expected Fraud Class | Count | Min Score | Median | Mean | Max Score |
| --- | ---: | ---: | ---: | ---: | ---: |
| `positive` | 6 | 0.5500 | 0.7500 | 0.7388 | 0.8375 |
| `negative` | 30 | 0.0000 | 0.0000 | 0.0343 | 0.4800 |
| `ambiguous` | 0 | n/a | n/a | n/a | n/a |

- **Fraud false positives / false negatives on clear cases**: `0` FP, `0` FN.

### Traceability (Automatic Checks Derivable From Outputs)

- **Cited `evidence_id`s exist in `EvidenceStore`**: 103/103 (100.0%, 95% CI [96.4%, 100.0%])
- **Cited `clause_id`s exist in contract**: 51/51 (100.0%, 95% CI [93.0%, 100.0%])
- **Cited `clause_id`s were in retrieved set**: 51/51 (100.0%, 95% CI [93.0%, 100.0%])
- **Non-accusatory explanations**: 36/36 (100.0%, 95% CI [90.4%, 100.0%])
- **Decisions without valid citation**: 0/36 (0.0%, 95% CI [0.0%, 9.6%])

### Robustness & Specialist Degradation Rate

- **Cases ending in a safe usable state (zero uncaught exceptions)**: 41/41 (100.0%, 95% CI [91.4%, 100.0%]) (`uncaught_exceptions=0`)

| Specialist | Degraded / Failed Runs |
| --- | --- |
| `specialist:crashing_stub` | 1/1 (100.0%, 95% CI [20.7%, 100.0%]) |
| `specialist:document_agent` | 2/37 (5.4%, 95% CI [1.5%, 17.7%]) |
| `specialist:dup_stub` | 0/1 (0.0%, 95% CI [0.0%, 79.3%]) |
| `specialist:form_agent` | 0/37 (0.0%, 95% CI [0.0%, 9.4%]) |
| `specialist:image_agent` | 1/37 (2.7%, 95% CI [0.5%, 13.8%]) |
| `specialist:invalid_ev_stub` | 1/1 (100.0%, 95% CI [20.7%, 100.0%]) |

### Per-Stage First-Divergence Error Analysis (Heuristic)

- **System errors**: `0` | **Label-ambiguity mismatches**: `0`

| First Diverging Stage | Count |
| --- | ---: |
| `validate` | 0 |
| `extract` | 0 |
| `fraud_signals` | 0 |
| `consistency` | 0 |
| `retrieve_clauses` | 0 |
| `arbiter_rule` | 0 |
| `citation_gate` | 0 |
| `label-ambiguity` | 0 |

### Rule & Signal Coverage

| Category | Item | Hits |
| --- | --- | ---: |
| Arbiter rule | `R1` | 6 |
| Arbiter rule | `R2` | 2 |
| Arbiter rule | `R3` | 2 |
| Arbiter rule | `R4` | 12 |
| Arbiter rule | `R5` | 11 |
| Arbiter rule | `R6` | 3 |
| Arbiter rule | `R7` | 0 |
| Fraud signal | `AMOUNT_MISMATCH` | 8 |
| Fraud signal | `ESTIMATE_BEFORE_INCIDENT` | 5 |
| Fraud signal | `DECLARATION_DATE_ORDER` | 0 |
| Fraud signal | `DECLARATION_DELAY` | 0 |
| Cross-modal rule | `X1_INTACT_VS_COLLISION` | 2 |
| Cross-modal rule | `X2_ZONE_MISMATCH` | 6 |

- **Untested items (0 hits)**: arbiter=['R7'], fraud_signals=['DECLARATION_DATE_ORDER', 'DECLARATION_DELAY'], cross_modal=none.

## Supplement — Combined D + T (Contains Development Cases, NOT Independent)

> Combined development + test supplement — contains Set D, NOT independent.

- **Cases**: `109` total (`94` clear, `15` borderline)
- **Decision accuracy (clear cases)**: 92/94 (97.9%, 95% CI [92.6%, 99.4%])
- **Routing accuracy (clear cases)**: 92/94 (97.9%, 95% CI [92.6%, 99.4%])
- **Human/manual review rate (clear cases)**: 62/94 (66.0%, 95% CI [55.9%, 74.7%])
- **Decisions without valid citation**: 0/99 (0.0%, 95% CI [0.0%, 3.7%]) (must be 0)
- **Rejected arbiter drafts (citation gate)**: `0`
- **Schema errors / regenerated outputs**: `0` / `0` *(0 by design: deterministic pipeline has no regeneration step)*

### Route Confusion Matrix (Clear Cases Only)

| Expected \\ Predicted | `automatic` | `human_review` | `fraud_review` | `rejected` |
| --- | ---: | ---: | ---: | ---: |
| **`automatic`** | 32 | 1 | 0 | 0 |
| **`human_review`** | 0 | 39 | 0 | 1 |
| **`fraud_review`** | 0 | 0 | 12 | 0 |
| **`rejected`** | 0 | 0 | 0 | 9 |

### Fraud Classification (`fraud_review` Class — Clear Positives & Negatives Only)

- **Precision**: 12/12 (100.0%, 95% CI [75.8%, 100.0%]) (`TP=12, FP=0`)
- **Recall**: 12/12 (100.0%, 95% CI [75.8%, 100.0%]) (`TP=12, FN=0`)
- **F1**: `1.0000` | **2×2 Confusion**: `TP=12, FP=0, TN=82, FN=0`
- **Ambiguous fraud cases (excluded from clear P/R/F1)**: `15`

| Expected Fraud Class | Count | Min Score | Median | Mean | Max Score |
| --- | ---: | ---: | ---: | ---: | ---: |
| `positive` | 12 | 0.5500 | 0.7288 | 0.7040 | 0.8375 |
| `negative` | 72 | 0.0000 | 0.0000 | 0.0143 | 0.4800 |
| `ambiguous` | 15 | 0.0000 | 0.2000 | 0.2327 | 0.5500 |

- **Fraud false positives / false negatives on clear cases**: `0` FP, `0` FN.

### Borderline Cases (Reported Separately — Excluded from Headline Accuracy)

- **Predicted route inside acceptable set**: 15/15 (100.0%, 95% CI [79.6%, 100.0%])
- **Predicted decision inside acceptable set**: 15/15 (100.0%, 95% CI [79.6%, 100.0%])

| Case | Family | Acceptable Routes | Predicted Route | In Set? | Rule | Score | Signals |
| --- | --- | --- | --- | --- | --- | ---: | --- |
| `T-004` | `normal_collision_amount_sweep` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-005` | `normal_collision_amount_sweep` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-006` | `normal_collision_amount_sweep` | `automatic, human_review` | `human_review` | yes | `R6` | 0.2000 | `AMOUNT_MISMATCH` |
| `T-007` | `normal_collision_amount_sweep` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.2000 | `AMOUNT_MISMATCH` |
| `T-008` | `normal_collision_amount_sweep` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.2000 | `AMOUNT_MISMATCH` |
| `T-014` | `date_order_variants` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.3500 | `ESTIMATE_BEFORE_INCIDENT` |
| `T-015` | `date_order_variants` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.3500 | `ESTIMATE_BEFORE_INCIDENT` |
| `T-016` | `date_order_variants` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.4800 | `AMOUNT_MISMATCH, ESTIMATE_BEFORE_INCIDENT` |
| `T-037` | `intact_image_vs_collision` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-050` | `mechanical_failure_variants` | `automatic, human_review, fraud_review` | `automatic` | yes | `R3` | 0.4800 | `AMOUNT_MISMATCH, ESTIMATE_BEFORE_INCIDENT` |
| `T-060` | `borderline_threshold_edges` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |
| `T-061` | `borderline_threshold_edges` | `human_review, fraud_review` | `fraud_review` | yes | `R1` | 0.5500 | `AMOUNT_MISMATCH` |
| `T-062` | `borderline_threshold_edges` | `automatic, human_review` | `human_review` | yes | `R6` | 0.2000 | `DECLARATION_DELAY` |
| `T-063` | `borderline_threshold_edges` | `human_review, fraud_review` | `human_review` | yes | `R6` | 0.4800 | `ESTIMATE_BEFORE_INCIDENT, DECLARATION_DELAY` |
| `T-065` | `borderline_threshold_edges` | `automatic, human_review` | `automatic` | yes | `R5` | 0.0000 | `none` |

### Extraction Exact Match (Against Generator Ground Truth)

| Specialist | Field | Exact Match |
| --- | --- | --- |
| **`form_agent`** | **overall** | **189/192 (98.4%, 95% CI [95.5%, 99.5%])** |
| `form_agent` | `declared_amount_eur` | 63/64 (98.4%, 95% CI [91.7%, 99.7%]) |
| `form_agent` | `incident_date` | 63/64 (98.4%, 95% CI [91.7%, 99.7%]) |
| `form_agent` | `incident_type` | 63/64 (98.4%, 95% CI [91.7%, 99.7%]) |
| **`document_agent`** | **overall** | **116/116 (100.0%, 95% CI [96.8%, 100.0%])** |
| `document_agent` | `estimate_amount_eur` | 57/57 (100.0%, 95% CI [93.7%, 100.0%]) |
| `document_agent` | `estimate_date` | 59/59 (100.0%, 95% CI [93.9%, 100.0%]) |
| **`image_agent`** | **overall** | **108/110 (98.2%, 95% CI [93.6%, 99.5%])** |
| `image_agent` | `image_zones` | 54/55 (98.2%, 95% CI [90.4%, 99.7%]) |
| `image_agent` | `image_damage_states` | 54/55 (98.2%, 95% CI [90.4%, 99.7%]) |

### Traceability (Automatic Checks Derivable From Outputs)

- **Cited `evidence_id`s exist in `EvidenceStore`**: 286/286 (100.0%, 95% CI [98.7%, 100.0%])
- **Cited `clause_id`s exist in contract**: 137/137 (100.0%, 95% CI [97.3%, 100.0%])
- **Cited `clause_id`s were in retrieved set**: 137/137 (100.0%, 95% CI [97.3%, 100.0%])
- **Non-accusatory explanations**: 99/99 (100.0%, 95% CI [96.3%, 100.0%])
- **Decisions without valid citation**: 0/99 (0.0%, 95% CI [0.0%, 3.7%])

### Robustness & Specialist Degradation Rate

- **Cases ending in a safe usable state (zero uncaught exceptions)**: 109/109 (100.0%, 95% CI [96.6%, 100.0%]) (`uncaught_exceptions=0`)

| Specialist | Degraded / Failed Runs |
| --- | --- |
| `specialist:crashing_stub` | 1/1 (100.0%, 95% CI [20.7%, 100.0%]) |
| `specialist:document_agent` | 6/100 (6.0%, 95% CI [2.8%, 12.5%]) |
| `specialist:dup_stub` | 0/1 (0.0%, 95% CI [0.0%, 79.3%]) |
| `specialist:form_agent` | 0/100 (0.0%, 95% CI [0.0%, 3.7%]) |
| `specialist:image_agent` | 5/100 (5.0%, 95% CI [2.2%, 11.2%]) |
| `specialist:invalid_ev_stub` | 1/1 (100.0%, 95% CI [20.7%, 100.0%]) |

### Per-Stage First-Divergence Error Analysis (Heuristic)

- **System errors**: `2` | **Label-ambiguity mismatches**: `0`

| First Diverging Stage | Count |
| --- | ---: |
| `validate` | 1 |
| `extract` | 0 |
| `fraud_signals` | 0 |
| `consistency` | 1 |
| `retrieve_clauses` | 0 |
| `arbiter_rule` | 0 |
| `citation_gate` | 0 |
| `label-ambiguity` | 0 |

#### Mismatch Details

| Case | Family | Expected | Predicted | Rule | First Stage | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `T-025` | `missing_or_corrupt_estimate` | `undetermined/human_review` | `rejected/rejected` | `None` | `validate` | Validator produced status=rejected (error_state=invalid_input) while expected route was human_review. |
| `T-045` | `zone_mismatch_en_fr` | `covered/automatic` | `undetermined/human_review` | `R4` | `consistency` | Expected covered/automatic but consistency status was 'ambiguous' (issues: X2_ZONE_MISMATCH: Damaged image shows zone 'front_bumper' while incident description mentions 'left_side'; human review required [ev-img-1-zone, ev-form-incident-description]). |

### Rule & Signal Coverage

| Category | Item | Hits |
| --- | --- | ---: |
| Arbiter rule | `R1` | 13 |
| Arbiter rule | `R2` | 4 |
| Arbiter rule | `R3` | 6 |
| Arbiter rule | `R4` | 31 |
| Arbiter rule | `R5` | 32 |
| Arbiter rule | `R6` | 12 |
| Arbiter rule | `R7` | 0 |
| Fraud signal | `AMOUNT_MISMATCH` | 19 |
| Fraud signal | `ESTIMATE_BEFORE_INCIDENT` | 12 |
| Fraud signal | `DECLARATION_DATE_ORDER` | 1 |
| Fraud signal | `DECLARATION_DELAY` | 2 |
| Cross-modal rule | `X1_INTACT_VS_COLLISION` | 5 |
| Cross-modal rule | `X2_ZONE_MISMATCH` | 12 |

- **Untested items (0 hits)**: arbiter=['R7'], fraud_signals=none, cross_modal=none.

## Operational Latency & Cost (Machine-Dependent)

> **Machine-dependent numbers**: Local CPU execution time on this machine only (1 discarded warm-up pass + `20` passes × 4 synthetic claims = `80` samples). Excluded from deterministic test comparisons.

- **Total latency per claim (ms)**: mean = `0.505 ms`, median = `0.503 ms`, p95 = `0.596 ms`
- **Marginal API cost per claim**: **0 EUR** (no LLM, vision model, or paid API is called).
- **Unmeasured projection for future LLM / vision specialists**: Replacing the deterministic SVG reader or adding an LLM/vision specialist would introduce external network latency (typically hundreds of milliseconds to several seconds per claim), non-zero per-token/per-image API costs, rate limits, and stochastic failure modes requiring retries and human fallback. None of those are measured here.

| Stage | Samples | Mean (ms) | Median (ms) | p95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| `validate` | 80 | 0.114 | 0.115 | 0.128 |
| `specialist:form_agent` | 80 | 0.030 | 0.030 | 0.031 |
| `specialist:document_agent` | 80 | 0.050 | 0.062 | 0.065 |
| `specialist:image_agent` | 80 | 0.081 | 0.101 | 0.107 |
| `build_store` | 80 | 0.006 | 0.006 | 0.007 |
| `enrich` | 80 | 0.113 | 0.110 | 0.139 |
| `retrieve_clauses` | 80 | 0.084 | 0.082 | 0.094 |
| `arbitrate_gate` | 80 | 0.027 | 0.028 | 0.031 |
| `finalize` | 80 | 0.001 | 0.001 | 0.001 |

## Limitations & Unmeasured Risks

1. **Small, self-authored evaluation sets**: Even with 68 Set T cases (53 clear, 15 borderline), sample sizes are small and Wilson 95% confidence intervals are wide. Because the same authors wrote both the deterministic rules and the Set T labels, Set T is only partly independent.
2. **Expert-chosen fraud weights and visible development cases**: Fraud signal weights and thresholds (`0.20` watch, `0.50` review) are expert priors chosen while Set D (including `CLM-SYN-004`) was visible. `CLM-SYN-004` sits on a thin margin (`0.48` vs `0.50` review threshold).
3. **No real fraud ground truth**: Fraud precision, recall, and F1 measure agreement with our synthetic contract-derived labels, not real-world insurer investigation outcomes.
4. **Synthetic SVG images, not real photographs**: `image_agent` parses French text labels and red dashed SVG shapes only. Real photographs (e.g., VehiDE `.jpg`/`.png`) return `extraction_failed` and route safely to human review.
5. **English and French keyword matcher limits**: Free-text zone extraction covers EN/FR keywords only and can misfire on non-zone directional phrases (e.g., `T-045`: "Collision while turning left." triggers `X2_ZONE_MISMATCH` -> safe human review) or be overly lenient on overlapping phrases (e.g., "Portiere avant gauche").
6. **Validator 0-byte attachment inconsistency**: An empty (0-byte) estimate file (`T-025`) is rejected as `invalid_input` at validation even when the form and image are valid, whereas a non-empty garbage estimate (`T-026`) reaches `human_review` via `C-03`. Both require manual handling, but the stage behavior is inconsistent.
7. **Arbiter support-set export not exposed**: `src/arbiter/` does not export a machine-readable per-rule support map, so automatic traceability verifies existence, retrieval membership, blindness, and non-accusatory wording, while semantic support ("does the text support the conclusion?") requires the manual checklist in `results/traceability_audit.md`.
8. **Zero-hit rules**: Any arbiter rule or signal with `0` hits in the coverage table above is unexercised by the evaluation set and therefore untested at scale (notably `R7`, the final fail-safe fallback, which is exercised in unit tests when estimate evidence is stripped from an otherwise consistent store).
9. **No concurrency, load, or adversarial testing**: No multi-process load test, latency tail under contention, or adversarial red-teaming beyond the listed malformed/entity/traversal cases has been run.
