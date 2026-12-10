# VeriClaim Local CPU Benchmark

> **Machine-dependent numbers**: Timings below measure local CPU execution on this machine only after 1 discarded warm-up pass. Do not treat them as hardware-independent SLA figures.

- **Passes (`N`)**: `20` (plus 1 discarded warm-up pass)
- **Total samples**: `80` (`20` passes × `4` synthetic cases)
- **Total latency per claim (ms)**: mean = `0.363 ms`, median = `0.376 ms`, p95 = `0.412 ms`
- **Marginal API cost per claim**: **0 EUR** (no LLM or paid API is called; local CPU time on this machine only).

## Per-Stage Latency (ms, machine-dependent)

| Stage | Samples | Mean (ms) | Median (ms) | p95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| `validate` | 80 | 0.106 | 0.107 | 0.121 |
| `specialist:form_agent` | 80 | 0.030 | 0.030 | 0.032 |
| `specialist:document_agent` | 80 | 0.049 | 0.061 | 0.064 |
| `build_store` | 80 | 0.006 | 0.006 | 0.006 |
| `enrich` | 80 | 0.064 | 0.069 | 0.078 |
| `retrieve_clauses` | 80 | 0.080 | 0.079 | 0.087 |
| `arbitrate_gate` | 80 | 0.027 | 0.027 | 0.032 |
| `finalize` | 80 | 0.001 | 0.001 | 0.001 |

## Specialist Failure / Degradation Rate

| Specialist | Runs | Failures/Degradations | Rate |
| --- | ---: | ---: | ---: |
| `specialist:form_agent` | 80 | 0 | 0.00% |
| `specialist:document_agent` | 80 | 0 | 0.00% |
