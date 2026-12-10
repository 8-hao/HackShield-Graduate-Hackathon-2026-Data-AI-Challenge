# VeriClaim Degraded Scenarios Summary

Each scenario runs on an isolated temporary copy of `data/` (originals untouched).

| Scenario | Expected Status | Actual Status | Expected Route | Actual Route | Expected Error | Actual Error | Manual | Match | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `deleted_estimate` | `human_review` | `human_review` | `human_review` | `human_review` | `extraction_failed` | `extraction_failed` | `yes` | **yes** | Missing estimate triggers document_agent extraction_failed -> R4 human review. |
| `empty_estimate` | `rejected` | `rejected` | `none` | `none` | `invalid_input` | `invalid_input` | `yes` | **yes** | 0-byte attachment rejected at validate; requires_manual_handling=True. |
| `binary_garbage_estimate` | `human_review` | `human_review` | `human_review` | `human_review` | `low_quality` | `low_quality` | `yes` | **yes** | Non-UTF-8 binary quote triggers low_quality -> R4 human review. |
| `deleted_image` | `human_review` | `human_review` | `human_review` | `human_review` | `needs_human_review` | `needs_human_review` | `yes` | **yes** | expected error_state depends on no image specialist existing; re-derive when the image agent is added. |
| `estimate_date_after_incident` | `decided` | `decided` | `automatic` | `automatic` | `none` | `none` | `no` | **yes** | Estimate dated after incident is normal; covered/automatic with no false alarm. |
| `changed_declared_amount` | `fraud_review` | `fraud_review` | `fraud_review` | `fraud_review` | `needs_human_review` | `needs_human_review` | `yes` | **yes** | Declared 9800 EUR vs 1850 EUR quote triggers R1 fraud_review. |
| `malformed_claim_json` | `rejected` | `rejected` | `none` | `none` | `invalid_input` | `invalid_input` | `yes` | **yes** | Broken JSON rejected safely with claim_id=None and target label. |
| `missing_claim_folder` | `rejected` | `rejected` | `none` | `none` | `invalid_input` | `invalid_input` | `yes` | **yes** | Missing folder rejected safely with claim_id=None and target label. |
| `incident_outside_policy` | `human_review` | `human_review` | `human_review` | `human_review` | `needs_human_review` | `needs_human_review` | `yes` | **yes** | Incident 2025-12-10 outside 2026 policy period -> auditor inconsistent -> R2 human_review. |
| `specialist_raises_exception` | `human_review` | `human_review` | `human_review` | `human_review` | `extraction_failed` | `extraction_failed` | `yes` | **yes** | Crashing specialist caught -> extraction_failed -> safe R4 human_review. |
| `specialist_invalid_evidence` | `human_review` | `human_review` | `human_review` | `human_review` | `extraction_failed` | `extraction_failed` | `yes` | **yes** | Bad evidence_id ValidationError caught -> extraction_failed -> safe R4 human_review. |
| `duplicate_evidence_id` | `failed_safe` | `failed_safe` | `none` | `none` | `extraction_failed` | `extraction_failed` | `yes` | **yes** | Duplicate evidence_id caught at build_store -> failed_safe + manual handling. |
| `all_attachments_deleted` | `rejected` | `rejected` | `none` | `none` | `invalid_input` | `invalid_input` | `yes` | **yes** | All declared attachments missing on disk -> validator rejects; requires_manual_handling=True. |
