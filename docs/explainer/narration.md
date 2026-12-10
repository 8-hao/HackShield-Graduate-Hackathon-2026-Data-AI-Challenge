# VeriClaim — Explainer Narration Script

- **Target format**: 11-scene animated explainer (`docs/explainer/explainer.html`, total duration **04:50** / 290s)
- **Running analogy**: The Courthouse (Receptionist → Clerks → Evidence Box → Blind Checks & Law Library → Blind Judge [Planned] → Citation Auditor)
- **Data provenance**: Generated live from `make test` (96 passed), `make extract`, `make fraud`, `make clauses`, and read-only metric helpers.

---

## Scene 1 — The Problem: Decisions You Can Prove (`00:00–00:22`, 22s)

> Every day, car insurance claims arrive as a messy folder: a form, damage photos, and a garage repair quote.

> Processing them by hand is slow — but a black-box AI that just says 'yes' or 'no' cannot be trusted by a jury or a customer.

> VeriClaim solves this by turning every claim into a traceable decision where every statement points to real evidence.

## Scene 2 — The Courthouse Analogy (`00:22–00:46`, 24s)

> Think of VeriClaim like a well-run courthouse.

> A receptionist checks that the folder is safe and readable. Specialist clerks read the papers and write numbered evidence cards.

> The judge only ever sees the numbered cards and the law book — never the original papers — and an auditor rejects any verdict with a fake citation.

## Scene 3 — The Pipeline, Step by Step (`00:46–01:20`, 34s)

> Here is what runs today: Reception validates the folder; Form and Document clerks extract facts into the Evidence Box (EvidenceStore).

> Across the red Blind Wall, blind modules run fraud scoring, consistency auditing, contract clause lookup, and citation checks.

> We stay completely honest about scope: the Image clerk, the Blind Judge, the Orchestrator router, and the Output Letter are marked Planned for the next sprint.

## Scene 4 — Inside an Evidence Card (`01:20–01:46`, 26s)

> Clerks never pass raw documents forward. They write strict, numbered cards like this real card from CLM-SYN-003.

> Its ID is ev-pdf-estimate-amount, its sentence says 'Repair estimate total amount is 1850 EUR.', and its typed value is 1850 EUR.

> Confidence is 0.90 because it came from text parsing, whereas structured JSON form cards have confidence 1.00.

## Scene 5 — Why the Judge Is Blind — And How We Prove It (`01:46–02:12`, 26s)

> If a judge could peek at raw files, it might rely on unverified details or hidden text that nobody can audit.

> So VeriClaim builds a hard boundary: only clerks, the input validator, and the static contract loader are allowed to read files.

> We prove this two ways: a code scan checks that no other module calls file-reading functions, and blindness tests run retrieval, fraud, and citation checks with disk I/O blocked.

## Scene 6 — Combining Risk Signals with Noisy-OR (`02:12–02:46`, 34s)

> Take CLM-SYN-003: the form declares 9800 EUR on 2026-11-25, while the quote says 1850 EUR dated 2026-11-18 — 7 days earlier.

> Two signals fire: AMOUNT_MISMATCH (weight 0.75) and ESTIMATE_BEFORE_INCIDENT (weight 0.35).

> Noisy-OR combines them transparently: 1 minus (0.25 times 0.65) equals 0.8375 — above the 0.50 review threshold, triggering Clause C-04 for human fraud review, never 'proven fraud'.

## Scene 7 — Missing Paperwork Is Not Fraud (CLM-SYN-002) (`02:46–03:10`, 24s)

> What if a driver forgets to attach a repair quote, like in CLM-SYN-002?

> The Form clerk records 'Declared attachments: 1 image; no pdf. Missing on disk: none.' on card ev-form-attachments-declared.

> Amount and date checks are marked 'not evaluated', the fraud score stays 0.00 (unknown), consistency is ambiguous, and Clause C-03 routes the claim to a human reviewer.

## Scene 8 — The Citation Auditor in Action (`03:10–03:36`, 26s)

> Even if a future AI judge writes a persuasive explanation, the Citation Auditor checks every single reference before anything leaves the courtroom.

> If a decision invents evidence ev-form-fake or clause C-99, or claims 'covered' without citing both an evidence card and a law clause, it is rejected immediately as citation_invalid.

> Only decisions backed by real cards in the Evidence Box and retrieved clauses from the contract pass the gate.

## Scene 9 — Real Results & Measured Metrics (`03:36–04:06`, 30s)

> Every number here comes from live commands: 96 automated tests pass in 0.19s.

> Across the 4 synthetic cases, enriched clause retrieval achieves 1.00 recall and 0.67 precision.

> On 10 held-out claim variants, binary fraud-review routing reaches precision 1.00, recall 1.00, and F1 1.00 (TP=3, FP=0, TN=7, FN=0).

## Scene 10 — Honest Limits & What Is Next (`04:06–04:34`, 28s)

> We report our limits openly: the fraud weights are expert priors, not learned from historical claims, and CLM-SYN-004 scores 0.48 — only +0.02 below the 0.50 line.

> Our sensitivity sweep shows all 4 synthetic cases stay on their expected side only for date-anomaly weights up to 0.35, and held-out case HO-04 (1.5x gap) lands on the 0.20 watch boundary.

> Next steps: build the Image clerk, the Blind Judge (Arbiter), the deterministic Orchestrator/Router, and the Output Letter generator.

## Scene 11 — Closing Recap (`04:34–04:50`, 16s)

> First: specialist clerks turn raw paperwork into strict, numbered evidence cards.

> Second: blind, deterministic rules score risk, retrieve clauses, and block any invented citation.

> Third: uncertain or high-risk claims always go to a human — making VeriClaim fast, transparent, and provable.
