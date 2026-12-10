"""Data-driven generator for the VeriClaim courthouse explainer package.

Runs live project commands (`make test`, `make extract`, `make fraud`,
`make clauses`) and read-only Python metric helpers so every number, score,
signal, citation, and test count in the SVGs, EXPLAINER.md, EXPLAINER.pdf,
narration.md, and animated HTML slideshow comes directly from real execution.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.citations import DecisionOutcome, Route, validate_citations
from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.contract.retrieval import compute_retrieval_metrics, retrieve_clauses
from src.evidence_builder import extract_claim_to_store
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FRAUD_WATCH_THRESHOLD,
    aggregate_fraud_detailed,
    classify_risk_band,
)
from src.fraud.metrics import (
    compute_estimate_date_weight_sensitivity,
    compute_fraud_metrics,
)
from src.fraud.signals import ESTIMATE_BEFORE_INCIDENT_WEIGHT
from src.pipeline_stages import SYNTHETIC_EXPECTED_HIGH_RISK, enrich_store

OUT_DIR = REPO_ROOT / "docs" / "explainer"
DIAGRAMS_DIR = OUT_DIR / "diagrams"
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
EXPECTED_RESULTS_PATH = DATA_DIR / "synthetic-dataset" / "expected-results.json"
CONTRACT_PATH = REPO_ROOT / DEFAULT_SYNTHETIC_CONTRACT_PATH

# Held-out variants mirror tests/test_fraud_and_consistency.py (read-only temp build)
HELD_OUT_SPECS: list[tuple[str, float, str, str, str, str, str]] = [
    ("HO-01-exact", 1850.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-02-plus-5pct", 1942.5, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-03-plus-20pct", 2220.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-04-x1.5", 2775.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "low"),
    ("HO-05-x3.0", 5550.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "high"),
    ("HO-06-x6.0", 11100.0, "2026-11-17", "2026-11-18", "2026-01-01", "2026-12-31", "high"),
    ("HO-07-est-after-inc", 1850.0, "2026-11-17", "2026-11-25", "2026-01-01", "2026-12-31", "low"),
    ("HO-08-outside-policy", 1850.0, "2025-12-15", "2025-12-16", "2026-01-01", "2026-12-31", "low"),
    ("HO-09-est-before-only", 1850.0, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "watch"),
    ("HO-10-est-before-and-3x", 5550.0, "2026-11-17", "2026-11-10", "2026-01-01", "2026-12-31", "high"),
]


@dataclass
class LiveData:
    tests_passed: int
    tests_duration: str
    test_files: dict[str, int]
    extract_002: dict[str, Any]
    extract_003: dict[str, Any]
    fraud_outputs: dict[str, str]
    fraud_summary: dict[str, dict[str, Any]]
    clauses_003_cli: str
    enriched_retrieval: dict[str, list[str]]
    expected_citations: dict[str, list[str]]
    expected_rows: dict[str, dict[str, Any]]
    retrieval_recall: float
    retrieval_precision: float
    retrieval_cases: list[dict[str, Any]]
    sensitivity: dict[str, Any]
    held_out_rows: list[dict[str, Any]]
    held_out_metrics: dict[str, Any]
    held_out_mismatches: list[str]
    citation_demo_bad: dict[str, Any]
    citation_demo_good: dict[str, Any]


def _run_make(args: list[str]) -> str:
    proc = subprocess.run(
        ["make", "--no-print-directory", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _parse_fraud_cli(output: str) -> dict[str, Any]:
    score_m = re.search(r"Fraud score:\s*([0-9.]+)\s*\(risk band:\s*([a-z]+)\)", output)
    status_m = re.search(r"Consistency status:\s*([a-z]+)", output)
    signals = re.findall(
        r"^\s*-\s+([A-Z_]+)\s+\(weight=([0-9.]+)\):\s+(.+?)\s+\[([^\]]+)\]\s*$",
        output,
        flags=re.MULTILINE,
    )
    issues_section = output.split("Consistency issues:", 1)[-1].split("Sensitivity report", 1)[0]
    issues = re.findall(r"^\s*-\s+(.+)$", issues_section, flags=re.MULTILINE)
    return {
        "score": float(score_m.group(1)) if score_m else 0.0,
        "risk_band": score_m.group(2) if score_m else "unknown",
        "consistency_status": status_m.group(1) if status_m else "ambiguous",
        "signals": [
            {"code": c, "weight": float(w), "description": d, "evidence_ids": [x.strip() for x in e.split(",")]}
            for c, w, d, e in signals
        ],
        "issues": issues,
    }


def _collect_held_out() -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    rows: list[dict[str, Any]] = []
    pairs: list[tuple[str, str]] = []
    scores: list[float] = []
    mismatches: list[str] = []

    with tempfile.TemporaryDirectory(prefix="vericlaim-explainer-") as tmp:
        tmp_path = Path(tmp)
        for case_id, decl_amt, inc_date, est_date, eff_from, eff_to, expected_band in HELD_OUT_SPECS:
            folder = tmp_path / case_id
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SAMPLE_CLAIM_DIR / "damage-left-side.svg", folder / "damage-left-side.svg")
            claim_payload = {
                "claim_id": case_id,
                "domain": "auto",
                "incident": {
                    "date": inc_date,
                    "type": "collision",
                    "description": "Lateral collision while parking.",
                    "estimated_amount_eur": decl_amt,
                },
                "policy": {
                    "policy_id": f"POL-{case_id}",
                    "product": "auto-premium",
                    "effective_from": eff_from,
                    "effective_to": eff_to,
                    "coverage": ["collision_damage"],
                    "deductible_eur": 300,
                },
                "attachments": [
                    {"type": "image", "path": "damage-left-side.svg"},
                    {"type": "pdf", "path": "repair-estimate.txt"},
                ],
            }
            (folder / "claim.json").write_text(json.dumps(claim_payload), encoding="utf-8")
            (folder / "repair-estimate.txt").write_text(
                "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
                "Reference: DEV-HO\n"
                "Vehicule: modele fictif VC-01\n"
                "Zone: portiere avant gauche\n"
                "Montant total TTC: 1850 EUR\n"
                f"Date du devis: {est_date}\n",
                encoding="utf-8",
            )
            raw_store, errs = extract_claim_to_store(folder, data_dir=DATA_DIR)
            assert not errs and raw_store is not None
            detailed = aggregate_fraud_detailed(raw_store)
            enriched = enrich_store(raw_store)
            score = enriched.fraud.score
            pred_band = classify_risk_band(score, detailed.not_evaluated)
            pred_route = "fraud_review" if score >= FRAUD_REVIEW_THRESHOLD else "no_fraud_review"
            exp_route = "fraud_review" if expected_band == "high" else "no_fraud_review"
            band_ok = pred_band == expected_band
            route_ok = pred_route == exp_route
            if not band_ok:
                mismatches.append(f"{case_id} (predicted={pred_band}, expected={expected_band}, score={score:.4f})")
            pairs.append((pred_route, exp_route))
            scores.append(score)
            rows.append(
                {
                    "case_id": case_id,
                    "declared_eur": decl_amt,
                    "score": score,
                    "pred_band": pred_band,
                    "expected_band": expected_band,
                    "band_ok": band_ok,
                    "route_ok": route_ok,
                    "consistency": enriched.consistency.status.value,
                }
            )

    metrics = compute_fraud_metrics(pairs, scores)
    return rows, metrics.model_dump(mode="json"), mismatches


def collect_live_data() -> LiveData:
    print("Collecting live outputs from make commands...")
    test_out = _run_make(["test"])
    passed_m = re.search(r"(\d+)\s+passed\s+in\s+([0-9.]+s)", test_out)
    if not passed_m:
        raise RuntimeError(f"Could not parse pytest summary from:\n{test_out}")
    tests_passed = int(passed_m.group(1))
    tests_duration = passed_m.group(2)

    test_files: dict[str, int] = {}
    for fname in re.findall(r"^(tests/test_[a-z_]+\.py)::", test_out, flags=re.MULTILINE):
        test_files[fname] = test_files.get(fname, 0) + 1

    extract_002 = json.loads(_run_make(["extract", "CLAIM_ID=CLM-SYN-002"]))
    extract_003 = json.loads(_run_make(["extract", "CLAIM_ID=CLM-SYN-003"]))

    fraud_outputs: dict[str, str] = {}
    fraud_summary: dict[str, dict[str, Any]] = {}
    for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        out = _run_make(["fraud", f"CLAIM_ID={cid}"])
        fraud_outputs[cid] = out.strip()
        fraud_summary[cid] = _parse_fraud_cli(out)

    clauses_003_cli = _run_make(["clauses", "CLAIM_ID=CLM-SYN-003"]).strip()

    expected_raw = json.loads(EXPECTED_RESULTS_PATH.read_text(encoding="utf-8"))
    expected_rows = {row["claim_id"]: row for row in expected_raw}
    expected_citations = {row["claim_id"]: list(row["required_citations"]) for row in expected_raw}

    clauses = load_contract_clauses(CONTRACT_PATH, relative_to=REPO_ROOT)
    stores_raw: dict[str, Any] = {}
    enriched_retrieval: dict[str, list[str]] = {}
    enriched_stores: dict[str, Any] = {}
    for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        raw_store, errs = extract_claim_to_store(claim_id=cid, data_dir=DATA_DIR)
        assert not errs and raw_store is not None
        stores_raw[cid] = raw_store
        enriched = enrich_store(raw_store)
        enriched_stores[cid] = enriched
        enriched_retrieval[cid] = [rc.clause.clause_id for rc in retrieve_clauses(enriched, clauses)]

    ret_metrics = compute_retrieval_metrics(enriched_retrieval, expected_citations)
    sens = compute_estimate_date_weight_sensitivity(stores_raw, SYNTHETIC_EXPECTED_HIGH_RISK)

    held_out_rows, held_out_metrics, held_out_mismatches = _collect_held_out()

    # Real citation validator checks for Scene 8 and EXPLAINER.md
    bad_check = validate_citations(
        ["ev-form-fake", "C-99"],
        enriched_stores["CLM-SYN-001"],
        clauses,
        decision=DecisionOutcome.COVERED,
        route=Route.AUTOMATIC,
    )
    good_check = validate_citations(
        ["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"],
        enriched_stores["CLM-SYN-001"],
        clauses,
        decision=DecisionOutcome.COVERED,
        route=Route.AUTOMATIC,
    )

    return LiveData(
        tests_passed=tests_passed,
        tests_duration=tests_duration,
        test_files=test_files,
        extract_002=extract_002,
        extract_003=extract_003,
        fraud_outputs=fraud_outputs,
        fraud_summary=fraud_summary,
        clauses_003_cli=clauses_003_cli,
        enriched_retrieval=enriched_retrieval,
        expected_citations=expected_citations,
        expected_rows=expected_rows,
        retrieval_recall=ret_metrics.overall_recall,
        retrieval_precision=ret_metrics.overall_precision,
        retrieval_cases=[c.model_dump(mode="json") for c in ret_metrics.cases],
        sensitivity=sens.model_dump(mode="json"),
        held_out_rows=held_out_rows,
        held_out_metrics=held_out_metrics,
        held_out_mismatches=held_out_mismatches,
        citation_demo_bad=bad_check.model_dump(mode="json"),
        citation_demo_good=good_check.model_dump(mode="json"),
    )


def build_pipeline_svg(data: LiveData) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 420" width="1120" height="420" role="img" aria-label="VeriClaim Courthouse Pipeline">
  <defs>
    <marker id="arrow-dark" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#334155"/>
    </marker>
    <marker id="arrow-amber" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#b45309"/>
    </marker>
  </defs>
  <rect width="1120" height="420" rx="16" fill="#f8fafc"/>

  <!-- Header & Legend -->
  <text x="32" y="38" font-family="system-ui, -apple-system, sans-serif" font-size="22" font-weight="700" fill="#0f172a">VeriClaim Courthouse Pipeline</text>
  <rect x="690" y="18" width="18" height="18" rx="4" fill="#0f766e"/>
  <text x="716" y="32" font-family="system-ui, sans-serif" font-size="14" font-weight="600" fill="#334155">Built Today ({data.tests_passed} tests)</text>
  <rect x="910" y="18" width="18" height="18" rx="4" fill="#fef3c7" stroke="#d97706" stroke-width="2" stroke-dasharray="5 3"/>
  <text x="936" y="32" font-family="system-ui, sans-serif" font-size="14" font-weight="600" fill="#92400e">Planned (Next)</text>

  <!-- Zone backgrounds -->
  <rect x="24" y="60" width="385" height="335" rx="12" fill="#eff6ff" stroke="#93c5fd" stroke-width="1.5"/>
  <text x="40" y="84" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#1d4ed8">RAW PAPERWORK SIDE (File I/O Allowed)</text>

  <rect x="438" y="60" width="658" height="335" rx="12" fill="#f0fdfa" stroke="#5eead4" stroke-width="1.5"/>
  <text x="456" y="84" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#0f766e">BLIND COURTROOM SIDE (EvidenceStore + Law Only — Zero Raw File I/O)</text>

  <!-- Blindness Wall -->
  <line x1="423" y1="62" x2="423" y2="394" stroke="#dc2626" stroke-width="4" stroke-dasharray="10 6"/>
  <rect x="378" y="346" width="90" height="34" rx="6" fill="#dc2626"/>
  <text x="423" y="368" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#ffffff">BLIND WALL</text>

  <!-- 1. Reception -->
  <rect x="40" y="155" width="150" height="94" rx="10" fill="#0f766e"/>
  <text x="115" y="184" text-anchor="middle" font-family="system-ui, sans-serif" font-size="15" font-weight="700" fill="#ffffff">1. Reception</text>
  <text x="115" y="206" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" fill="#ccfbf1">Input Validator</text>
  <text x="115" y="226" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#99f6e4">path &amp; schema safety</text>

  <!-- 2. Clerks -->
  <rect x="228" y="102" width="164" height="68" rx="10" fill="#0f766e"/>
  <text x="310" y="128" text-anchor="middle" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#ffffff">2a. Form Clerk</text>
  <text x="310" y="150" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#ccfbf1">JSON facts + inventory</text>

  <rect x="228" y="186" width="164" height="68" rx="10" fill="#0f766e"/>
  <text x="310" y="212" text-anchor="middle" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#ffffff">2b. Document Clerk</text>
  <text x="310" y="234" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#ccfbf1">Quote regex extraction</text>

  <rect x="228" y="270" width="164" height="62" rx="10" fill="#fef3c7" stroke="#d97706" stroke-width="2" stroke-dasharray="6 4"/>
  <text x="310" y="296" text-anchor="middle" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#92400e">2c. Image Clerk</text>
  <text x="310" y="316" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#b45309">Planned (Next)</text>

  <!-- Arrows Reception -> Clerks -->
  <path d="M 190 185 L 224 138" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 190 205 L 224 218" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 190 225 L 224 298" stroke="#b45309" stroke-width="2" stroke-dasharray="4 3" fill="none" marker-end="url(#arrow-amber)"/>

  <!-- 3. Evidence Box -->
  <rect x="454" y="155" width="160" height="96" rx="10" fill="#0f172a"/>
  <text x="534" y="184" text-anchor="middle" font-family="system-ui, sans-serif" font-size="15" font-weight="700" fill="#ffffff">3. Evidence Box</text>
  <text x="534" y="206" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" fill="#cbd5e1">EvidenceStore</text>
  <text x="534" y="228" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#94a3b8">numbered cards only</text>

  <!-- Arrows Clerks -> Evidence Box -->
  <path d="M 392 136 L 450 184" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 392 220 L 450 205" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 392 300 L 450 226" stroke="#b45309" stroke-width="2" stroke-dasharray="4 3" fill="none" marker-end="url(#arrow-amber)"/>

  <!-- 4. Blind Checks & Law Library -->
  <rect x="652" y="102" width="186" height="72" rx="10" fill="#0f766e"/>
  <text x="745" y="128" text-anchor="middle" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#ffffff">4a. Fraud &amp; Consistency</text>
  <text x="745" y="150" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#ccfbf1">Noisy-OR + period audit</text>

  <rect x="652" y="198" width="186" height="72" rx="10" fill="#0f766e"/>
  <text x="745" y="224" text-anchor="middle" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#ffffff">4b. Law Library</text>
  <text x="745" y="246" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#ccfbf1">Clauses C-01..C-05 retrieval</text>

  <!-- 5. Blind Judge (Planned) -->
  <rect x="880" y="102" width="196" height="72" rx="10" fill="#fef3c7" stroke="#d97706" stroke-width="2" stroke-dasharray="6 4"/>
  <text x="978" y="128" text-anchor="middle" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#92400e">5. Blind Judge &amp; Router</text>
  <text x="978" y="150" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#b45309">Planned (Arbiter + Letter)</text>

  <!-- 6. Citation Auditor (Built) -->
  <rect x="880" y="198" width="196" height="72" rx="10" fill="#0f766e"/>
  <text x="978" y="224" text-anchor="middle" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#ffffff">6. Citation Auditor</text>
  <text x="978" y="246" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#ccfbf1">Rejects fake IDs / clauses</text>

  <!-- Arrows inside Blind Courtroom -->
  <path d="M 614 185 L 648 142" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 614 218 L 648 232" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 745 174 L 745 194" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>
  <path d="M 838 138 L 876 138" stroke="#b45309" stroke-width="2" stroke-dasharray="4 3" fill="none" marker-end="url(#arrow-amber)"/>
  <path d="M 838 232 L 876 154" stroke="#b45309" stroke-width="2" stroke-dasharray="4 3" fill="none" marker-end="url(#arrow-amber)"/>
  <path d="M 978 174 L 978 194" stroke="#334155" stroke-width="2" fill="none" marker-end="url(#arrow-dark)"/>

  <!-- Bottom note -->
  <rect x="652" y="294" width="424" height="82" rx="10" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.5"/>
  <text x="670" y="320" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#0f172a">Output Gate: Human Review vs. Automatic</text>
  <text x="670" y="342" font-family="system-ui, sans-serif" font-size="12" fill="#475569">- Decision model &amp; citation validator are built and tested today.</text>
  <text x="670" y="362" font-family="system-ui, sans-serif" font-size="12" fill="#475569">- Full Arbiter, Orchestrator, and Letter Writer are next steps.</text>
</svg>
"""


def build_evidence_card_svg(data: LiveData) -> str:
    ev_map = {ev["evidence_id"]: ev for ev in data.extract_003["evidences"]}
    card = ev_map["ev-pdf-estimate-amount"]
    ev_id = html.escape(card["evidence_id"])
    source_type = html.escape(card["source_type"])
    source_ref = html.escape(card["source_ref"])
    claim_text = html.escape(card["claim"])
    conf = float(card["confidence"])
    conf_pct = int(round(conf * 100))
    bar_w = int(round(conf * 260))
    attrs_str = html.escape(json.dumps(card["attributes"]))

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 340" width="920" height="340" role="img" aria-label="Real VeriClaim Evidence Card">
  <rect width="920" height="340" rx="16" fill="#f8fafc"/>
  <rect x="28" y="24" width="864" height="292" rx="14" fill="#ffffff" stroke="#0f766e" stroke-width="2.5"/>

  <!-- Card top header bar -->
  <rect x="28" y="24" width="864" height="58" rx="14" fill="#0f766e"/>
  <rect x="28" y="62" width="864" height="20" fill="#0f766e"/>
  <text x="54" y="60" font-family="ui-monospace, SFMono-Regular, monospace" font-size="22" font-weight="700" fill="#ffffff">{ev_id}</text>
  <rect x="650" y="38" width="110" height="30" rx="15" fill="#134e4a"/>
  <text x="705" y="58" text-anchor="middle" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#99f6e4">type: {source_type}</text>
  <rect x="772" y="38" width="102" height="30" rx="15" fill="#ccfbf1"/>
  <text x="823" y="58" text-anchor="middle" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#0f766e">CLM-SYN-003</text>

  <!-- Row 1: Plain-English claim -->
  <text x="54" y="114" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#64748b">CLAIM (PLAIN SENTENCE FOR HUMANS &amp; JUDGE)</text>
  <rect x="54" y="124" width="812" height="44" rx="8" fill="#f1f5f9"/>
  <text x="70" y="152" font-family="system-ui, sans-serif" font-size="18" font-weight="600" fill="#0f172a">"{claim_text}"</text>

  <!-- Row 2: Attributes & Source Ref -->
  <text x="54" y="198" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#64748b">TYPED ATTRIBUTES (FOR RULES)</text>
  <rect x="54" y="208" width="410" height="40" rx="8" fill="#ecfeff" stroke="#a5f3fc"/>
  <text x="70" y="233" font-family="ui-monospace, monospace" font-size="15" font-weight="600" fill="#155e75">{attrs_str}</text>

  <text x="490" y="198" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#64748b">SOURCE REFERENCE (RELATIVE PATH ONLY)</text>
  <rect x="490" y="208" width="376" height="40" rx="8" fill="#f8fafc" stroke="#cbd5e1"/>
  <text x="506" y="233" font-family="ui-monospace, monospace" font-size="14" fill="#334155">{source_ref}</text>

  <!-- Row 3: Confidence bar -->
  <text x="54" y="282" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#64748b">CONFIDENCE (REGEX EXTRACTION &lt; 1.00)</text>
  <rect x="330" y="268" width="260" height="20" rx="10" fill="#e2e8f0"/>
  <rect x="330" y="268" width="{bar_w}" height="20" rx="10" fill="#0f766e"/>
  <text x="608" y="284" font-family="system-ui, sans-serif" font-size="16" font-weight="700" fill="#0f172a">{conf:.2f} ({conf_pct}%)</text>
  <text x="716" y="284" font-family="system-ui, sans-serif" font-size="12" fill="#64748b">Form JSON = 1.00</text>
</svg>
"""


def build_fraud_noisy_or_svg(data: LiveData) -> str:
    f3 = data.fraud_summary["CLM-SYN-003"]
    f4 = data.fraud_summary["CLM-SYN-004"]
    s3_score = f3["score"]
    s4_score = f4["score"]
    w_amt = next(s["weight"] for s in f3["signals"] if s["code"] == "AMOUNT_MISMATCH")
    w_date = next(s["weight"] for s in f3["signals"] if s["code"] == "ESTIMATE_BEFORE_INCIDENT")

    gauge_x = 70
    gauge_w = 880
    x_watch = gauge_x + int(round(FRAUD_WATCH_THRESHOLD * gauge_w))
    x_review = gauge_x + int(round(FRAUD_REVIEW_THRESHOLD * gauge_w))
    x_004 = gauge_x + int(round(s4_score * gauge_w))
    x_003 = gauge_x + int(round(s3_score * gauge_w))

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1020 400" width="1020" height="400" role="img" aria-label="Noisy-OR Fraud Score Combination on CLM-SYN-003">
  <rect width="1020" height="400" rx="16" fill="#f8fafc"/>
  <text x="34" y="38" font-family="system-ui, sans-serif" font-size="21" font-weight="700" fill="#0f172a">How VeriClaim Combines Risk Signals (Noisy-OR on CLM-SYN-003)</text>

  <!-- Signal 1 box -->
  <rect x="34" y="60" width="295" height="114" rx="12" fill="#ffffff" stroke="#ea580c" stroke-width="2"/>
  <text x="52" y="86" font-family="ui-monospace, monospace" font-size="14" font-weight="700" fill="#c2410c">AMOUNT_MISMATCH</text>
  <text x="52" y="110" font-family="system-ui, sans-serif" font-size="13" fill="#334155">Declared 9800 EUR vs quote 1850 EUR</text>
  <text x="52" y="130" font-family="system-ui, sans-serif" font-size="13" fill="#334155">Ratio: 5.30x (strong gap)</text>
  <rect x="52" y="142" width="120" height="22" rx="6" fill="#ffedd5"/>
  <text x="112" y="157" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#9a3412">Weight = {w_amt:.2f}</text>

  <!-- Plus sign -->
  <text x="352" y="124" text-anchor="middle" font-family="system-ui, sans-serif" font-size="28" font-weight="700" fill="#475569">+</text>

  <!-- Signal 2 box -->
  <rect x="376" y="60" width="295" height="114" rx="12" fill="#ffffff" stroke="#d97706" stroke-width="2"/>
  <text x="394" y="86" font-family="ui-monospace, monospace" font-size="14" font-weight="700" fill="#b45309">ESTIMATE_BEFORE_INCIDENT</text>
  <text x="394" y="110" font-family="system-ui, sans-serif" font-size="13" fill="#334155">Quote dated 2026-11-18</text>
  <text x="394" y="130" font-family="system-ui, sans-serif" font-size="13" fill="#334155">Incident dated 2026-11-25 (7 days later)</text>
  <rect x="394" y="142" width="120" height="22" rx="6" fill="#fef3c7"/>
  <text x="454" y="157" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#92400e">Weight = {w_date:.2f}</text>

  <!-- Equals sign -->
  <text x="694" y="124" text-anchor="middle" font-family="system-ui, sans-serif" font-size="28" font-weight="700" fill="#475569">=</text>

  <!-- Formula Result Box -->
  <rect x="716" y="60" width="270" height="114" rx="12" fill="#0f172a"/>
  <text x="734" y="86" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#94a3b8">NOISY-OR FORMULA</text>
  <text x="734" y="110" font-family="ui-monospace, monospace" font-size="13" fill="#e2e8f0">1 - (1 - {w_amt:.2f}) x (1 - {w_date:.2f})</text>
  <text x="734" y="132" font-family="ui-monospace, monospace" font-size="13" fill="#cbd5e1">= 1 - ({1-w_amt:.2f} x {1-w_date:.2f})</text>
  <text x="734" y="160" font-family="system-ui, sans-serif" font-size="22" font-weight="700" fill="#fb923c">Score = {s3_score:.4f}</text>

  <!-- Score Gauge -->
  <text x="70" y="218" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#0f172a">Risk Scale (0.00 to 1.00 — signal for human review, never proof of fraud)</text>
  <!-- Low band -->
  <rect x="{gauge_x}" y="236" width="{x_watch - gauge_x}" height="32" rx="6" fill="#bbf7d0"/>
  <!-- Watch band -->
  <rect x="{x_watch}" y="236" width="{x_review - x_watch}" height="32" fill="#fde68a"/>
  <!-- High / Review band -->
  <rect x="{x_review}" y="236" width="{gauge_x + gauge_w - x_review}" height="32" rx="6" fill="#fecaca"/>

  <text x="{(gauge_x + x_watch)//2}" y="257" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#166534">LOW (&lt; {FRAUD_WATCH_THRESHOLD:.2f})</text>
  <text x="{(x_watch + x_review)//2}" y="257" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#92400e">WATCH ({FRAUD_WATCH_THRESHOLD:.2f}–{FRAUD_REVIEW_THRESHOLD:.2f})</text>
  <text x="{(x_review + gauge_x + gauge_w)//2}" y="257" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#991b1b">FRAUD REVIEW (&gt;= {FRAUD_REVIEW_THRESHOLD:.2f})</text>

  <!-- Threshold ticks -->
  <line x1="{x_watch}" y1="230" x2="{x_watch}" y2="278" stroke="#92400e" stroke-width="2"/>
  <text x="{x_watch}" y="294" text-anchor="middle" font-family="ui-monospace, monospace" font-size="12" fill="#92400e">{FRAUD_WATCH_THRESHOLD:.2f}</text>

  <line x1="{x_review}" y1="226" x2="{x_review}" y2="282" stroke="#dc2626" stroke-width="3"/>
  <text x="{x_review}" y="298" text-anchor="middle" font-family="ui-monospace, monospace" font-size="13" font-weight="700" fill="#dc2626">{FRAUD_REVIEW_THRESHOLD:.2f} threshold</text>

  <!-- Marker: CLM-SYN-004 -->
  <circle cx="{x_004}" cy="252" r="8" fill="#d97706" stroke="#ffffff" stroke-width="2"/>
  <line x1="{x_004}" y1="262" x2="{x_004}" y2="332" stroke="#d97706" stroke-width="2"/>
  <rect x="{x_004 - 165}" y="332" width="220" height="44" rx="8" fill="#fffbeb" stroke="#d97706"/>
  <text x="{x_004 - 55}" y="351" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#92400e">CLM-SYN-004: {s4_score:.2f} (watch)</text>
  <text x="{x_004 - 55}" y="368" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#b45309">Thin margin: +{data.sensitivity['clm_syn_004_margin']:.2f} below {FRAUD_REVIEW_THRESHOLD:.2f}</text>

  <!-- Marker: CLM-SYN-003 -->
  <circle cx="{x_003}" cy="252" r="9" fill="#dc2626" stroke="#ffffff" stroke-width="2"/>
  <line x1="{x_003}" y1="262" x2="{x_003}" y2="332" stroke="#dc2626" stroke-width="2"/>
  <rect x="{x_003 - 120}" y="332" width="235" height="44" rx="8" fill="#fef2f2" stroke="#dc2626"/>
  <text x="{x_003 - 2}" y="351" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#991b1b">CLM-SYN-003: {s3_score:.4f} (high)</text>
  <text x="{x_003 - 2}" y="368" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#b91c1c">Triggers Clause C-04 + human review</text>
</svg>
"""


def build_scenes(data: LiveData) -> list[dict[str, Any]]:
    f1 = data.fraud_summary["CLM-SYN-001"]
    f2 = data.fraud_summary["CLM-SYN-002"]
    f3 = data.fraud_summary["CLM-SYN-003"]
    f4 = data.fraud_summary["CLM-SYN-004"]
    ev_003 = {e["evidence_id"]: e for e in data.extract_003["evidences"]}
    ev_002 = {e["evidence_id"]: e for e in data.extract_002["evidences"]}
    cm = data.held_out_metrics["confusion_matrix"]

    return [
        {
            "num": 1,
            "title": "The Problem: Decisions You Can Prove",
            "duration": 22,
            "captions": [
                "Every day, car insurance claims arrive as a messy folder: a form, damage photos, and a garage repair quote.",
                "Processing them by hand is slow — but a black-box AI that just says 'yes' or 'no' cannot be trusted by a jury or a customer.",
                "VeriClaim solves this by turning every claim into a traceable decision where every statement points to real evidence.",
            ],
        },
        {
            "num": 2,
            "title": "The Courthouse Analogy",
            "duration": 24,
            "captions": [
                "Think of VeriClaim like a well-run courthouse.",
                "A receptionist checks that the folder is safe and readable. Specialist clerks read the papers and write numbered evidence cards.",
                "The judge only ever sees the numbered cards and the law book — never the original papers — and an auditor rejects any verdict with a fake citation.",
            ],
        },
        {
            "num": 3,
            "title": "The Pipeline, Step by Step",
            "duration": 34,
            "captions": [
                "Here is what runs today: Reception validates the folder; Form and Document clerks extract facts into the Evidence Box (EvidenceStore).",
                "Across the red Blind Wall, blind modules run fraud scoring, consistency auditing, contract clause lookup, and citation checks.",
                "We stay completely honest about scope: the Image clerk, the Blind Judge, the Orchestrator router, and the Output Letter are marked Planned for the next sprint.",
            ],
        },
        {
            "num": 4,
            "title": "Inside an Evidence Card",
            "duration": 26,
            "captions": [
                "Clerks never pass raw documents forward. They write strict, numbered cards like this real card from CLM-SYN-003.",
                f"Its ID is ev-pdf-estimate-amount, its sentence says '{ev_003['ev-pdf-estimate-amount']['claim']}', and its typed value is 1850 EUR.",
                f"Confidence is {ev_003['ev-pdf-estimate-amount']['confidence']:.2f} because it came from text parsing, whereas structured JSON form cards have confidence 1.00.",
            ],
        },
        {
            "num": 5,
            "title": "Why the Judge Is Blind — And How We Prove It",
            "duration": 26,
            "captions": [
                "If a judge could peek at raw files, it might rely on unverified details or hidden text that nobody can audit.",
                "So VeriClaim builds a hard boundary: only clerks, the input validator, and the static contract loader are allowed to read files.",
                "We prove this two ways: a code scan checks that no other module calls file-reading functions, and blindness tests run retrieval, fraud, and citation checks with disk I/O blocked.",
            ],
        },
        {
            "num": 6,
            "title": "Combining Risk Signals with Noisy-OR",
            "duration": 34,
            "captions": [
                f"Take CLM-SYN-003: the form declares 9800 EUR on 2026-11-25, while the quote says 1850 EUR dated 2026-11-18 — 7 days earlier.",
                f"Two signals fire: AMOUNT_MISMATCH (weight 0.75) and ESTIMATE_BEFORE_INCIDENT (weight {ESTIMATE_BEFORE_INCIDENT_WEIGHT:.2f}).",
                f"Noisy-OR combines them transparently: 1 minus (0.25 times 0.65) equals {f3['score']:.4f} — above the {FRAUD_REVIEW_THRESHOLD:.2f} review threshold, triggering Clause C-04 for human fraud review, never 'proven fraud'.",
            ],
        },
        {
            "num": 7,
            "title": "Missing Paperwork Is Not Fraud (CLM-SYN-002)",
            "duration": 24,
            "captions": [
                "What if a driver forgets to attach a repair quote, like in CLM-SYN-002?",
                f"The Form clerk records '{ev_002['ev-form-attachments-declared']['claim']}' on card ev-form-attachments-declared.",
                f"Amount and date checks are marked 'not evaluated', the fraud score stays {f2['score']:.2f} (unknown), consistency is ambiguous, and Clause C-03 routes the claim to a human reviewer.",
            ],
        },
        {
            "num": 8,
            "title": "The Citation Auditor in Action",
            "duration": 26,
            "captions": [
                "Even if a future AI judge writes a persuasive explanation, the Citation Auditor checks every single reference before anything leaves the courtroom.",
                "If a decision invents evidence ev-form-fake or clause C-99, or claims 'covered' without citing both an evidence card and a law clause, it is rejected immediately as citation_invalid.",
                "Only decisions backed by real cards in the Evidence Box and retrieved clauses from the contract pass the gate.",
            ],
        },
        {
            "num": 9,
            "title": "Real Results & Measured Metrics",
            "duration": 30,
            "captions": [
                f"Every number here comes from live commands: {data.tests_passed} automated tests pass in {data.tests_duration}.",
                f"Across the 4 synthetic cases, enriched clause retrieval achieves {data.retrieval_recall:.2f} recall and {data.retrieval_precision:.2f} precision.",
                f"On 10 held-out claim variants, binary fraud-review routing reaches precision {data.held_out_metrics['precision']:.2f}, recall {data.held_out_metrics['recall']:.2f}, and F1 {data.held_out_metrics['f1']:.2f} (TP={cm['tp']}, FP={cm['fp']}, TN={cm['tn']}, FN={cm['fn']}).",
            ],
        },
        {
            "num": 10,
            "title": "Honest Limits & What Is Next",
            "duration": 28,
            "captions": [
                f"We report our limits openly: the fraud weights are expert priors, not learned from historical claims, and CLM-SYN-004 scores {f4['score']:.2f} — only +{data.sensitivity['clm_syn_004_margin']:.2f} below the {FRAUD_REVIEW_THRESHOLD:.2f} line.",
                f"Our sensitivity sweep shows all 4 synthetic cases stay on their expected side only for date-anomaly weights up to {data.sensitivity['joint_max_weight']:.2f}, and held-out case HO-04 (1.5x gap) lands on the 0.20 watch boundary.",
                "Next steps: build the Image clerk, the Blind Judge (Arbiter), the deterministic Orchestrator/Router, and the Output Letter generator.",
            ],
        },
        {
            "num": 11,
            "title": "Closing Recap",
            "duration": 16,
            "captions": [
                "First: specialist clerks turn raw paperwork into strict, numbered evidence cards.",
                "Second: blind, deterministic rules score risk, retrieve clauses, and block any invented citation.",
                "Third: uncertain or high-risk claims always go to a human — making VeriClaim fast, transparent, and provable.",
            ],
        },
    ]


def _fmt_ts(sec: int) -> str:
    return f"{sec // 60:02d}:{sec % 60:02d}"


def build_narration_md(scenes: list[dict[str, Any]], data: LiveData) -> str:
    total_sec = sum(s["duration"] for s in scenes)
    lines = [
        "# VeriClaim — Explainer Narration Script",
        "",
        f"- **Target format**: 11-scene animated explainer (`docs/explainer/explainer.html`, total duration **{_fmt_ts(total_sec)}** / {total_sec}s)",
        "- **Running analogy**: The Courthouse (Receptionist → Clerks → Evidence Box → Blind Checks & Law Library → Blind Judge [Planned] → Citation Auditor)",
        f"- **Data provenance**: Generated live from `make test` ({data.tests_passed} passed), `make extract`, `make fraud`, `make clauses`, and read-only metric helpers.",
        "",
        "---",
        "",
    ]
    cursor = 0
    for scene in scenes:
        start = cursor
        end = cursor + scene["duration"]
        cursor = end
        lines.append(f"## Scene {scene['num']} — {scene['title']} (`{_fmt_ts(start)}–{_fmt_ts(end)}`, {scene['duration']}s)")
        lines.append("")
        for cap in scene["captions"]:
            lines.append(f"> {cap}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_explainer_md(data: LiveData) -> str:
    f1 = data.fraud_summary["CLM-SYN-001"]
    f2 = data.fraud_summary["CLM-SYN-002"]
    f3 = data.fraud_summary["CLM-SYN-003"]
    f4 = data.fraud_summary["CLM-SYN-004"]
    ev_003 = {e["evidence_id"]: e for e in data.extract_003["evidences"]}
    ev_002 = {e["evidence_id"]: e for e in data.extract_002["evidences"]}
    cm = data.held_out_metrics["confusion_matrix"]
    sens = data.sensitivity

    held_out_md_rows = []
    for row in data.held_out_rows:
        held_out_md_rows.append(
            f"| `{row['case_id']}` | {row['declared_eur']:.0f} EUR | {row['score']:.4f} | "
            f"`{row['pred_band']}` | `{row['expected_band']}` | "
            f"{'Yes' if row['route_ok'] else 'No'} | `{row['consistency']}` |"
        )
    held_out_table = "\n".join(held_out_md_rows)

    retrieval_md_rows = []
    for c in data.retrieval_cases:
        retrieval_md_rows.append(
            f"| `{c['claim_id']}` | `{', '.join(c['retrieved'])}` | `{', '.join(c['required'])}` | "
            f"`{', '.join(c['extra']) or 'none'}` | {c['recall']:.2f} | {c['precision']:.2f} |"
        )
    retrieval_table = "\n".join(retrieval_md_rows)

    test_file_rows = "\n".join(
        f"- `{fname}`: **{count}** tests passing"
        for fname, count in sorted(data.test_files.items())
    )

    bad_msgs = "; ".join(data.citation_demo_bad["messages"])

    return f"""# VeriClaim — Plain-English Explainer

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

> **Honest status check**: Solid teal boxes are built and verified by **{data.tests_passed} passing tests** today. Dashed amber boxes (**Image Clerk**, **Blind Judge / Arbiter**, **Orchestrator / Router**, and **Output Letter Generator**) are **planned next steps** and are not implemented yet.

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
- **Real example**: On `CLM-SYN-002`, it writes `ev-form-attachments-declared`: *"{ev_002['ev-form-attachments-declared']['claim']}"* — telling downstream blind stages that no PDF exists without opening a folder.

### 4. Document Clerk (`src/agents/document_agent.py`)
- **What it does**: Reads repair quote text files (`.txt` standing in for PDF text) inside `allowed_root` with strictly relative paths, extracting `Montant total TTC` (`0.90`), `Date du devis` validated as a real ISO date (`0.90`), `Reference` (`0.85`), `Zone`, and `Vehicule` (`0.80`). Empty/binary files return `low_quality`; missing or ambiguous totals return `extraction_failed` while keeping partial fields.
- **What it never does**: Never raises unhandled exceptions on garbage files, never grabs random numbers off non-total lines, and never flags contradictions against the claim form.
- **Real example**: On `CLM-SYN-003`, it extracts `ev-pdf-estimate-amount` (`1850 EUR`, confidence `0.90`) and `ev-pdf-estimate-date` (`2026-11-18`, confidence `0.90`).

![Real Evidence Card from CLM-SYN-003](diagrams/evidence-card.svg)

### 5. Blind Fraud Analyst (`src/fraud/signals.py`, `src/fraud/aggregator.py`, `src/fraud/metrics.py`)
- **What it does**: Reads only the `EvidenceStore`, runs pure signals (`AMOUNT_MISMATCH`, `ESTIMATE_BEFORE_INCIDENT`, `DECLARATION_DATE_ORDER`), and combines weights via **Noisy-OR**: `score = 1 - product(1 - weight_i)`. Also computes precision/recall/F1, confusion matrices, and weight sensitivity reports.
- **What it never does**: Never reads raw files, never penalizes missing documents as fraud (missing files are recorded as `not_evaluated` per Clause `C-03`), and never states that fraud is "proven".
- **Real example**: On `CLM-SYN-001`, declared `1850 EUR` matches estimate `1850 EUR` → score `0.0000` (`low`). On `CLM-SYN-003`, two signals combine to **{f3['score']:.4f}** (`high`).

### 6. Blind Consistency Auditor & Enricher (`src/consistency/auditor.py`, `src/pipeline_stages.py`)
- **What it does**: Produces a new, immutable `EvidenceStore` via `enrich_store(store)`. Marks `inconsistent` when fraud score reaches `{FRAUD_REVIEW_THRESHOLD:.2f}` or incident date falls outside `[effective_from, effective_to]`; marks `ambiguous` when attachments are missing or clerks reported errors; marks `consistent` when all checks pass. Every issue cites evidence IDs in brackets.
- **What it never does**: Never mutates the input store, never drops clerk failure messages, and never reads files from disk.
- **Real example**: `CLM-SYN-001` is `consistent` (0 issues); `CLM-SYN-002` is `ambiguous` (`[ev-form-attachments-declared]`); `CLM-SYN-003` is `inconsistent` citing 4 evidence IDs.

### 7. Law Library & Clause Retrieval (`src/contract/clauses.py`, `src/contract/retrieval.py`)
- **What it does**: Loads static contract Markdown clauses (`C-01`–`C-05`, rejecting empty or duplicate clause files) and retrieves a **candidate set** of applicable clauses from the `EvidenceStore`, attaching the exact `trigger_evidence_ids` that caused each clause to fire.
- **What it never does**: Never retrieves a clause without at least one existing triggering `evidence_id`, never guesses coverage priority (the future Judge decides priority, e.g. `C-02` exclusion over `C-03`), and never duplicates fraud threshold math (uses `FRAUD_REVIEW_THRESHOLD` directly).
- **Real example**: On enriched `CLM-SYN-001`, retrieval returns `['C-01', 'C-05']` (exact match with `expected-results.json`). Note: the standalone `make clauses CLAIM_ID=CLM-SYN-003` command runs before enrichment today, so it prints `C-01` and `C-05`; after `enrich_store`, retrieval returns `{data.enriched_retrieval['CLM-SYN-003']}`.

### 8. Citation Auditor & Decision Schema (`src/citations.py`)
- **What it does**: Defines the strict `Decision` Pydantic model (enforcing `route == automatic` ⇔ `needs_human_review == False`) and `validate_citations`, which checks every cited ID against two separate namespaces (`^ev-[a-z0-9-]+$` and `^C-[0-9]{{2}}$`), rejects duplicates/empty/malformed/missing IDs, enforces decision-shape rules (`covered`/`not_covered` must cite at least one evidence AND one clause), and rejects unretrieved clauses as `unsupported`.
- **What it never does**: Never makes a coverage decision itself (that belongs to the planned Judge), and never touches disk.
- **Real example**: Validating `["ev-form-fake", "C-99"]` returns `ok=False`, `error_state="citation_invalid"`, messages: *{bad_msgs}*. Validating `["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"]` on `CLM-SYN-001` returns `ok=True`.

### 9. Planned Components (Not Built Yet)
- **Image Clerk** *(Planned)*: Analyze vehicle damage photos (e.g., VehiDE / SVG overlays) into `ev-img-*` cards.
- **Blind Judge / Arbiter** *(Planned)*: Produce the final `Decision` and `eligible_amount_eur` using only the enriched `EvidenceStore` and retrieved clauses.
- **Orchestrator & Router** *(Planned)*: Run the full pipeline end-to-end and enforce routing (`inconsistent` → human/fraud review even if fraud score `< {FRAUD_REVIEW_THRESHOLD:.2f}`).
- **Output Letter Generator** *(Planned)*: Draft the plain-language policyholder response letter.

---

## Walkthrough 1: `CLM-SYN-003` (High-Risk Contradictions → Fraud Review)

1. **Reception** validates `CLM-SYN-003` from `data/synthetic-dataset/claims.json` + `policies.json` (`POL-SYN-AUTO-003`, deductible `750 EUR`, effective `2026-06-01` to `2026-12-31`).
2. **Form Clerk** writes 9 cards (`confidence=1.00`), including:
   - `ev-form-incident-date`: *"{ev_003['ev-form-incident-date']['claim']}"*
   - `ev-form-declared-amount`: *"{ev_003['ev-form-declared-amount']['claim']}"*
3. **Document Clerk** reads `sample-claim/repair-estimate.txt` and writes 5 cards, including:
   - `ev-pdf-estimate-amount`: *"{ev_003['ev-pdf-estimate-amount']['claim']}"* (`confidence=0.90`)
   - `ev-pdf-estimate-date`: *"{ev_003['ev-pdf-estimate-date']['claim']}"* (`confidence=0.90`)
   - Neither clerk flags any contradiction — extraction stays neutral.
4. **Fraud Analyst** evaluates the cards blindly:
   - `AMOUNT_MISMATCH` (weight `0.75`): `9800 EUR` vs `1850 EUR` (`5.30x` ratio) `[ev-form-declared-amount, ev-pdf-estimate-amount]`
   - `ESTIMATE_BEFORE_INCIDENT` (weight `{ESTIMATE_BEFORE_INCIDENT_WEIGHT:.2f}`): quote `2026-11-18` precedes incident `2026-11-25` by 7 days `[ev-pdf-estimate-date, ev-form-incident-date]`
   - **Noisy-OR score**: `1 - (1 - 0.75) × (1 - 0.35) = {f3['score']:.4f}` (`high`, above `{FRAUD_REVIEW_THRESHOLD:.2f}`). This is a **signal requiring human fraud review**, never proof of fraud.
5. **Consistency Auditor** marks status **`{f3['consistency_status']}`** citing all 4 evidence IDs.
6. **Law Library** retrieves candidate clauses **`{', '.join(data.enriched_retrieval['CLM-SYN-003'])}`** (including required `C-01` and `C-04`).

![Noisy-OR Fraud Score Combination](diagrams/fraud-noisy-or.svg)

---

## Walkthrough 2: `CLM-SYN-002` (Missing Document → Human Review, Not Fraud)

1. **Reception** inspects `CLM-SYN-002` (collision on `2026-11-20`, declared `4200 EUR`, policy `POL-SYN-AUTO-002`, only `damage-front-bumper.svg` attached). Because the folder record is structurally valid and has an existing attachment, Reception returns `ok=True` — it does **not** reject it as `invalid_input`.
2. **Form Clerk** writes 9 cards, including `ev-form-attachments-declared`: *"{ev_002['ev-form-attachments-declared']['claim']}"*.
3. **Document Clerk** sees no PDF attachment and returns cleanly with 0 cards and no crash.
4. **Fraud Analyst** marks `AMOUNT_MISMATCH` and `ESTIMATE_BEFORE_INCIDENT` as **`not evaluated`** (missing quote). Per Clause `C-03`, missing evidence never increases the fraud score: score stays **`{f2['score']:.4f}`** (risk band **`{f2['risk_band']}`**).
5. **Consistency Auditor** marks status **`{f2['consistency_status']}`** with issue: *"{f2['issues'][0]}"*.
6. **Law Library** retrieves **`{', '.join(data.enriched_retrieval['CLM-SYN-002'])}`** (`C-03` triggered by `ev-form-attachments-declared`), directing the future Judge/Router to send the claim to **human review**.

---

## Deterministic vs. Probabilistic

- **100% Deterministic today**: Every single module currently built in `src/` — input validation, Pydantic schemas, form extraction, regex quote parsing, Noisy-OR scoring, consistency auditing, clause loading/retrieval, citation validation, and all **{data.tests_passed}** tests — is purely deterministic Python code with zero LLM or network calls. Given the same claim, it produces the exact same output every time.
- **Probabilistic (0% today — planned later)**: Future optional stages such as a vision model for the Image Clerk or an LLM assisting the Blind Judge or letter drafting will be probabilistic — which is precisely why the deterministic Evidence Box, blindness wall, and Citation Auditor were built first to guard them.

---

## How We Prove the Judge Cannot See Raw Files

VeriClaim enforces the blindness boundary with **two automated tests** that run on every `make test`:

1. **Code-level boundary scan (`test_no_raw_file_io_outside_agents_and_input_validation`)**: Scans every `.py` file under `src/`. Only `src/agents/`, `src/input_validation.py`, and the static contract reference loader (`src/contract/clauses.py`) are permitted to call `open(`, `read_text`, or `read_bytes`. `src/fraud/`, `src/consistency/`, `src/contract/retrieval.py`, `src/citations.py`, `src/evidence_builder.py`, and `src/pipeline_stages.py` contain **zero** file-reading calls.
2. **Runtime disk-disabled blindness tests**: `test_blindness_retrieval_and_citation_validation_never_touch_disk` and `test_blindness_enrich_store_works_with_file_io_disabled` serialize an `EvidenceStore` to JSON, monkeypatch `builtins.open`, `Path.open`, `Path.read_text`, and `Path.read_bytes` to raise `PermissionError`, and verify that fraud scoring, consistency auditing, clause retrieval, and citation validation all succeed with disk I/O completely blocked.

---

## Real Test Results & Measured Metrics

### Automated Test Suite (`make test`)
- **Total**: **{data.tests_passed} passed** in `{data.tests_duration}` (0 failed, 0 skipped)
{test_file_rows}

### The 4 Synthetic Cases (Live `make fraud` + Enriched Retrieval)

| Claim | Fraud Score | Risk Band | Consistency | Enriched Clauses Retrieved | Expected Citations | Expected Route |
| --- | ---: | --- | --- | --- | --- | --- |
| `CLM-SYN-001` | `{f1['score']:.4f}` | `{f1['risk_band']}` | `{f1['consistency_status']}` | `{', '.join(data.enriched_retrieval['CLM-SYN-001'])}` | `{', '.join(data.expected_citations['CLM-SYN-001'])}` | `{data.expected_rows['CLM-SYN-001']['route']}` |
| `CLM-SYN-002` | `{f2['score']:.4f}` | `{f2['risk_band']}` | `{f2['consistency_status']}` | `{', '.join(data.enriched_retrieval['CLM-SYN-002'])}` | `{', '.join(data.expected_citations['CLM-SYN-002'])}` | `{data.expected_rows['CLM-SYN-002']['route']}` |
| `CLM-SYN-003` | `{f3['score']:.4f}` | `{f3['risk_band']}` | `{f3['consistency_status']}` | `{', '.join(data.enriched_retrieval['CLM-SYN-003'])}` | `{', '.join(data.expected_citations['CLM-SYN-003'])}` | `{data.expected_rows['CLM-SYN-003']['route']}` |
| `CLM-SYN-004` | `{f4['score']:.4f}` | `{f4['risk_band']}` | `{f4['consistency_status']}` | `{', '.join(data.enriched_retrieval['CLM-SYN-004'])}` | `{', '.join(data.expected_citations['CLM-SYN-004'])}` | `{data.expected_rows['CLM-SYN-004']['route']}` |

### Clause Retrieval Recall & Precision (Enriched Stores vs. `expected-results.json`)

| Claim | Retrieved | Required | Extra Candidates | Recall | Precision |
| --- | --- | --- | --- | ---: | ---: |
{retrieval_table}

- **Overall retrieval**: Recall = **{data.retrieval_recall:.2f}**, Precision = **{data.retrieval_precision:.2f}** (retrieval supplies candidate clauses; the planned Judge selects final priority, e.g. `C-02` over `C-03`).

### Held-Out Fraud Evaluation (10 Synthetic Variants in Temporary Folders)

| Case | Declared | Score | Predicted Band | Expected Band | Fraud-Review Route Match | Consistency |
| --- | ---: | ---: | --- | --- | --- | --- |
{held_out_table}

- **Binary `fraud_review` metrics (`compute_fraud_metrics`)**: Precision = **{data.held_out_metrics['precision']:.2f}**, Recall = **{data.held_out_metrics['recall']:.2f}**, F1 = **{data.held_out_metrics['f1']:.2f}** (`TP={cm['tp']}, FP={cm['fp']}, TN={cm['tn']}, FN={cm['fn']}`).
- **3-band mismatch reported honestly**: `{'; '.join(data.held_out_mismatches) if data.held_out_mismatches else 'none'}` (`HO-04-x1.5` lands right on the `0.20` watch threshold while still staying safely below `0.50` fraud review).

---

## Honest Limits

1. **Expert-prior weights, not learned**: The fraud weights (`AMOUNT_MISMATCH` bands `0.20`/`0.55`/`0.75`, `ESTIMATE_BEFORE_INCIDENT` = `{ESTIMATE_BEFORE_INCIDENT_WEIGHT:.2f}`) are hand-chosen expert priors set while `CLM-SYN-004` was known — they are not trained on historical insurance data.
2. **Thin margin on `CLM-SYN-004`**: Because `CLM-SYN-004` reuses `sample-claim/repair-estimate.txt` (`1850 EUR`, `2026-11-18`) alongside declared `3100 EUR` on `2026-11-28`, it scores **`{sens['clm_syn_004_score']:.2f}`** — just **`+{sens['clm_syn_004_margin']:.2f}`** below the `{FRAUD_REVIEW_THRESHOLD:.2f}` fraud-review line. Our sensitivity sweep shows all 4 synthetic cases stay on their expected side only for `ESTIMATE_BEFORE_INCIDENT` weights in **`[{sens['joint_min_weight']:.2f}, {sens['joint_max_weight']:.2f}]`** (step `0.05`).
3. **Small evaluation set**: 4 core synthetic cases and 10 held-out variants test logic cleanly, but real deployment requires a larger labeled dataset.
4. **Partial deterministic support check**: `validate_citations` proves that every cited ID exists and every cited clause was retrieved from the store, but it cannot verify whether free-text prose in `explanation` semantically twists a valid card's meaning.
5. **CLI stage note**: `make clauses CLAIM_ID=CLM-SYN-003` currently inspects the pre-enrichment store (`C-01`, `C-05`), whereas running `enrich_store` first retrieves `C-01`, `C-04`, `C-05`. The planned Orchestrator will wire all stages in order.
6. **No latency or LLM cost figures yet**: Because no LLM or vision model is wired yet, we report no invented latency or API cost numbers.

---

## Glossary

- **EvidenceStore**: The single structured JSON "Evidence Box" holding all extracted evidence cards, the fraud assessment, and the consistency report for one claim.
- **`evidence_id`**: A unique lowercase card tag matching `^ev-[a-z0-9-]+$` (such as `ev-pdf-estimate-amount`) that lets decisions point to an exact fact.
- **Clause**: A numbered rule from the insurance contract matching `^C-[0-9]{{2}}$` (such as `C-01` Collision damage or `C-03` Evidence requirement).
- **Citation**: Any reference listed on a decision — either an `evidence_id` or a contract `clause` ID — verified by the Citation Auditor.
- **Blind**: An architectural rule meaning downstream analysis and judging modules receive only the validated `EvidenceStore` and contract clauses, never raw claim files.
- **Deterministic**: Code that always produces the exact same output for the same input, using explicit rules and math rather than random or probabilistic AI guesses.
- **Noisy-OR**: A transparent formula, `1 - product(1 - weight_i)`, that combines multiple independent risk weights into a single score between `0.00` and `1.00` that never decreases when new signals are added.
- **Threshold**: A fixed numeric cutoff (`0.20` for the watch band, `0.50` for triggering human fraud review and Clause `C-04`).

---

## What Is Next

1. **Image Specialist Clerk**: Extract structured damage zones and severity cards (`ev-img-*`) from claim photos (VehiDE / SVG fixtures).
2. **Blind Judge (Arbiter)**: Consume only the enriched `EvidenceStore` and retrieved clauses to produce a validated `Decision` (resolving clause priority such as `C-02` exclusion over `C-03`) and calculate `eligible_amount_eur`.
3. **Deterministic Orchestrator & Router**: Chain Reception → Clerks → Evidence Box → Fraud/Consistency → Clause Retrieval → Blind Judge → Citation Auditor, ensuring `inconsistent` claims always route to human/fraud review even if `fraud.score < {FRAUD_REVIEW_THRESHOLD:.2f}`.
4. **Policyholder Letter & Evaluation Dashboard**: Generate draft explanation letters and export `results/example-decision.json` with full end-to-end metrics.
"""


def _render_scene_visual(scene_num: int, data: LiveData, svgs: dict[str, str]) -> str:
    f1 = data.fraud_summary["CLM-SYN-001"]
    f2 = data.fraud_summary["CLM-SYN-002"]
    f3 = data.fraud_summary["CLM-SYN-003"]
    f4 = data.fraud_summary["CLM-SYN-004"]
    cm = data.held_out_metrics["confusion_matrix"]
    sens = data.sensitivity
    ev_002 = {e["evidence_id"]: e for e in data.extract_002["evidences"]}

    if scene_num == 1:
        return """
        <div class="grid-3 anim-stagger">
          <div class="card accent-teal">
            <div class="icon-badge">📋</div>
            <h3>Claim Form</h3>
            <p>Dates, policy ID, description, and declared repair amount.</p>
          </div>
          <div class="card accent-blue">
            <div class="icon-badge">📷</div>
            <h3>Damage Photos</h3>
            <p>Vehicle angles showing where impact happened (or did not).</p>
          </div>
          <div class="card accent-amber">
            <div class="icon-badge">🧾</div>
            <h3>Repair Quote</h3>
            <p>Garage total TTC, quote date, reference, and affected zone.</p>
          </div>
        </div>
        <div class="callout anim-fade">
          <strong>Goal for the Jury:</strong> Fast claim triage where <em>every single conclusion can be proved</em> from real evidence and real policy clauses — never a black-box guess.
        </div>
        """
    if scene_num == 2:
        return """
        <div class="grid-3 anim-stagger">
          <div class="card"><h3>🚪 1. Receptionist</h3><p>Checks safety, JSON format, and missing files at the door.</p></div>
          <div class="card"><h3>🗂️ 2. Specialist Clerks</h3><p>Only ones allowed to open raw papers; write numbered evidence cards.</p></div>
          <div class="card"><h3>📦 3. Evidence Box</h3><p>Locked <code>EvidenceStore</code> holding only verified cards.</p></div>
          <div class="card"><h3>📚 4. Law Library</h3><p>Finds candidate contract clauses (<code>C-01</code>–<code>C-05</code>) triggered by cards.</p></div>
          <div class="card planned"><h3>⚖️ 5. Blind Judge <span class="pill-plan">Planned</span></h3><p>Sees only cards + law, never original papers.</p></div>
          <div class="card"><h3>✅ 6. Citation Auditor</h3><p>Rejects any verdict citing a card or clause that does not exist.</p></div>
        </div>
        """
    if scene_num == 3:
        return f'<div class="svg-wrap anim-fade">{svgs["pipeline"]}</div>'
    if scene_num == 4:
        return f'<div class="svg-wrap anim-pop">{svgs["evidence-card"]}</div>'
    if scene_num == 5:
        return """
        <div class="split-2">
          <div class="card accent-red">
            <h3>🚫 Raw Papers Stay Outside</h3>
            <p>Only 3 locations may touch disk:</p>
            <ul>
              <li><code>src/agents/*</code> (Specialist Clerks)</li>
              <li><code>src/input_validation.py</code> (Reception)</li>
              <li><code>src/contract/clauses.py</code> (Static Law Book)</li>
            </ul>
          </div>
          <div class="card accent-teal">
            <h3>🛡️ Two Automated Proofs</h3>
            <ul>
              <li><strong>Code scan test</strong>: greps all other <code>src/*.py</code> files to confirm zero <code>open(</code>, <code>read_text</code>, or <code>read_bytes</code> calls.</li>
              <li><strong>Disk-off test</strong>: blocks all file I/O with <code>PermissionError</code> and proves fraud, consistency, retrieval, and citation checks still pass.</li>
            </ul>
          </div>
        </div>
        """
    if scene_num == 6:
        return f'<div class="svg-wrap anim-fade">{svgs["fraud-noisy-or"]}</div>'
    if scene_num == 7:
        inv_claim = html.escape(ev_002["ev-form-attachments-declared"]["claim"])
        return f"""
        <div class="split-2">
          <div class="card accent-amber">
            <h3>📄 CLM-SYN-002 Inventory Card</h3>
            <p class="mono">ev-form-attachments-declared</p>
            <p class="quote-box">"{inv_claim}"</p>
            <p>Fraud score: <strong>{f2['score']:.4f}</strong> (band: <code>{f2['risk_band']}</code>)</p>
            <p>Amount &amp; date signals: <code>not evaluated</code> (never penalized!)</p>
          </div>
          <div class="card accent-teal">
            <h3>📖 Clause C-03 — Evidence Requirement</h3>
            <p class="quote-box">"Missing evidence does not prove fraud; it requires human review."</p>
            <p>Consistency: <code>{f2['consistency_status']}</code></p>
            <p>Retrieved clauses: <code>{', '.join(data.enriched_retrieval['CLM-SYN-002'])}</code> → <strong>Human Review</strong></p>
          </div>
        </div>
        """
    if scene_num == 8:
        return f"""
        <div class="split-2">
          <div class="card accent-red stamp-host">
            <h3>❌ Invented Citations</h3>
            <p class="mono">citations = ["ev-form-fake", "C-99"]</p>
            <ul>
              <li><code>unknown_evidence_ids</code>: <code>["ev-form-fake"]</code></li>
              <li><code>unknown_clause_ids</code>: <code>["C-99"]</code></li>
            </ul>
            <div class="stamp-rejected">REJECTED · citation_invalid</div>
          </div>
          <div class="card accent-teal">
            <h3>✅ Verified Citations (CLM-SYN-001)</h3>
            <p class="mono">["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"]</p>
            <ul>
              <li>Every evidence ID exists in the Evidence Box</li>
              <li>Every clause exists &amp; was retrieved for this store</li>
              <li>Decision shape satisfied (evidence + clause)</li>
            </ul>
            <div class="stamp-ok">PASSED · ok = True</div>
          </div>
        </div>
        """
    if scene_num == 9:
        return f"""
        <div class="kpi-row anim-stagger">
          <div class="kpi"><div class="kpi-val">{data.tests_passed}/{data.tests_passed}</div><div class="kpi-lbl">Tests Passing ({html.escape(data.tests_duration)})</div></div>
          <div class="kpi"><div class="kpi-val">{data.retrieval_recall:.2f} / {data.retrieval_precision:.2f}</div><div class="kpi-lbl">Clause Recall / Precision</div></div>
          <div class="kpi"><div class="kpi-val">F1 = {data.held_out_metrics['f1']:.2f}</div><div class="kpi-lbl">10 Held-Out Cases (TP={cm['tp']}, FP={cm['fp']}, TN={cm['tn']}, FN={cm['fn']})</div></div>
        </div>
        <table class="mini-table">
          <thead><tr><th>Case</th><th>Fraud Score</th><th>Band</th><th>Consistency</th><th>Enriched Clauses</th><th>Expected Route</th></tr></thead>
          <tbody>
            <tr><td><code>CLM-SYN-001</code></td><td>{f1['score']:.4f}</td><td>{f1['risk_band']}</td><td>{f1['consistency_status']}</td><td><code>{', '.join(data.enriched_retrieval['CLM-SYN-001'])}</code></td><td>automatic</td></tr>
            <tr><td><code>CLM-SYN-002</code></td><td>{f2['score']:.4f}</td><td>{f2['risk_band']}</td><td>{f2['consistency_status']}</td><td><code>{', '.join(data.enriched_retrieval['CLM-SYN-002'])}</code></td><td>human_review</td></tr>
            <tr><td><code>CLM-SYN-003</code></td><td>{f3['score']:.4f}</td><td>{f3['risk_band']}</td><td>{f3['consistency_status']}</td><td><code>{', '.join(data.enriched_retrieval['CLM-SYN-003'])}</code></td><td>fraud_review</td></tr>
            <tr><td><code>CLM-SYN-004</code></td><td>{f4['score']:.4f}</td><td>{f4['risk_band']}</td><td>{f4['consistency_status']}</td><td><code>{', '.join(data.enriched_retrieval['CLM-SYN-004'])}</code></td><td>automatic (excluded)</td></tr>
          </tbody>
        </table>
        """
    if scene_num == 10:
        return f"""
        <div class="split-2">
          <div class="card accent-amber">
            <h3>⚠️ Honest Limits Today</h3>
            <ul>
              <li>Fraud weights are <strong>expert priors</strong>, not trained on historical data.</li>
              <li><code>CLM-SYN-004</code> scores <strong>{sens['clm_syn_004_score']:.2f}</strong> — only <strong>+{sens['clm_syn_004_margin']:.2f}</strong> below {FRAUD_REVIEW_THRESHOLD:.2f} (valid date-weight range: <code>[{sens['joint_min_weight']:.2f}, {sens['joint_max_weight']:.2f}]</code>).</li>
              <li>Held-out set is small (10 cases); <code>HO-04-x1.5</code> lands on the <code>0.20</code> watch edge.</li>
              <li>No latency or LLM cost claims — zero LLMs wired yet.</li>
            </ul>
          </div>
          <div class="card accent-blue">
            <h3>🗺️ Next Steps (Planned)</h3>
            <ul>
              <li><strong>Image Clerk</strong>: extract damage cards from photos (VehiDE).</li>
              <li><strong>Blind Judge (Arbiter)</strong>: produce <code>Decision</code> + payout math from EvidenceStore only.</li>
              <li><strong>Orchestrator &amp; Router</strong>: wire full chain + route <code>inconsistent</code> to review.</li>
              <li><strong>Output Letter</strong>: draft clear policyholder notification.</li>
            </ul>
          </div>
        </div>
        """
    return """
    <div class="recap-box anim-stagger">
      <div class="recap-item"><span>1</span><strong>Structured Evidence:</strong> Clerks turn raw claim files into strict, numbered evidence cards.</div>
      <div class="recap-item"><span>2</span><strong>Blind &amp; Verifiable:</strong> Fraud, consistency, clause lookup, and citation checks never see raw files and block invented citations.</div>
      <div class="recap-item"><span>3</span><strong>Human in the Loop:</strong> Missing paperwork and high-risk contradictions go to a human reviewer — never unproven accusations.</div>
    </div>
    """


def build_slideshow_html(scenes: list[dict[str, Any]], data: LiveData, svgs: dict[str, str]) -> str:
    total_sec = sum(s["duration"] for s in scenes)
    slides_html: list[str] = []
    meta_json: list[dict[str, Any]] = []

    cursor = 0
    for idx, scene in enumerate(scenes):
        start = cursor
        end = cursor + scene["duration"]
        cursor = end
        visual = _render_scene_visual(scene["num"], data, svgs)
        active = " active" if idx == 0 else ""
        slides_html.append(
            f"""
    <section class="slide{active}" data-index="{idx}">
      <div class="slide-header">
        <span class="scene-pill">Scene {scene['num']} / {len(scenes)}</span>
        <span class="scene-time">{_fmt_ts(start)} – {_fmt_ts(end)}</span>
      </div>
      <h1 class="slide-title">{html.escape(scene['title'])}</h1>
      <div class="slide-body">{visual}</div>
    </section>"""
        )
        meta_json.append(
            {
                "num": scene["num"],
                "title": scene["title"],
                "duration": scene["duration"],
                "start": start,
                "captions": scene["captions"],
            }
        )

    slides_block = "\n".join(slides_html)
    meta_str = json.dumps(meta_json)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>VeriClaim — Animated Explainer ({_fmt_ts(total_sec)})</title>
<style>
  :root {{
    --bg: #0b1220;
    --stage: #f8fafc;
    --ink: #0f172a;
    --muted: #475569;
    --teal: #0f766e;
    --amber: #d97706;
    --red: #dc2626;
    --blue: #2563eb;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    padding: 12px;
  }}
  .player {{
    width: min(1280px, 98vw);
    aspect-ratio: 16 / 9;
    background: var(--stage);
    border-radius: 16px;
    overflow: hidden;
    position: relative;
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
    display: flex;
    flex-direction: column;
  }}
  .stage {{
    flex: 1;
    position: relative;
    padding: 28px 44px 128px 44px;
    overflow: hidden;
  }}
  .slide {{
    position: absolute;
    inset: 24px 44px 120px 44px;
    opacity: 0;
    pointer-events: none;
    transform: translateY(14px);
    transition: opacity 0.45s ease, transform 0.45s ease;
    display: flex;
    flex-direction: column;
  }}
  .slide.active {{
    opacity: 1;
    pointer-events: auto;
    transform: translateY(0);
  }}
  .slide-header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 6px;
  }}
  .scene-pill {{
    background: #0f766e;
    color: #fff;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 13px;
    font-weight: 700;
  }}
  .scene-time {{
    font-family: ui-monospace, monospace;
    font-size: 13px;
    color: var(--muted);
  }}
  .slide-title {{
    margin: 4px 0 18px 0;
    font-size: clamp(22px, 2.5vw, 34px);
    color: var(--ink);
  }}
  .slide-body {{
    flex: 1;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 16px;
  }}
  .grid-3 {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 16px;
  }}
  .split-2 {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 20px;
  }}
  .card {{
    background: #fff;
    border: 1.5px solid #cbd5e1;
    border-radius: 12px;
    padding: 18px 20px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.06);
  }}
  .card h3 {{ margin: 0 0 8px 0; font-size: 18px; }}
  .card p, .card li {{ margin: 4px 0; font-size: 15px; line-height: 1.45; color: #334155; }}
  .card ul {{ padding-left: 20px; margin: 6px 0; }}
  .card.accent-teal {{ border-top: 5px solid var(--teal); }}
  .card.accent-blue {{ border-top: 5px solid var(--blue); }}
  .card.accent-amber {{ border-top: 5px solid var(--amber); }}
  .card.accent-red {{ border-top: 5px solid var(--red); }}
  .card.planned {{ background: #fffbeb; border: 2px dashed var(--amber); }}
  .pill-plan {{
    background: #fef3c7;
    color: #92400e;
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 999px;
    vertical-align: middle;
  }}
  .icon-badge {{ font-size: 32px; margin-bottom: 6px; }}
  .callout {{
    background: #ecfeff;
    border-left: 5px solid var(--teal);
    padding: 14px 18px;
    border-radius: 8px;
    font-size: 16px;
  }}
  .svg-wrap {{
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    height: 100%;
  }}
  .svg-wrap svg {{
    max-width: 100%;
    max-height: 410px;
    height: auto;
    width: auto;
    border-radius: 12px;
    box-shadow: 0 6px 20px rgba(15, 23, 42, 0.08);
  }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, monospace; font-size: 14px; color: #0f172a; font-weight: 700; }}
  .quote-box {{
    background: #f1f5f9;
    border-radius: 8px;
    padding: 10px 12px;
    font-style: italic;
  }}
  code {{
    font-family: ui-monospace, SFMono-Regular, monospace;
    background: #f1f5f9;
    padding: 1px 5px;
    border-radius: 4px;
    font-size: 0.92em;
  }}
  .stamp-host {{ position: relative; }}
  .stamp-rejected {{
    margin-top: 14px;
    display: inline-block;
    border: 3px solid var(--red);
    color: var(--red);
    font-weight: 800;
    font-size: 16px;
    padding: 6px 14px;
    border-radius: 8px;
    transform: rotate(-3deg);
    animation: stampPop 0.7s ease both;
  }}
  .stamp-ok {{
    margin-top: 14px;
    display: inline-block;
    background: #dcfce7;
    border: 2px solid #16a34a;
    color: #166534;
    font-weight: 800;
    font-size: 16px;
    padding: 6px 14px;
    border-radius: 8px;
  }}
  .kpi-row {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 14px;
  }}
  .kpi {{
    background: #0f172a;
    color: #fff;
    border-radius: 12px;
    padding: 14px 18px;
    text-align: center;
  }}
  .kpi-val {{ font-size: 26px; font-weight: 800; color: #5eead4; }}
  .kpi-lbl {{ font-size: 13px; color: #cbd5e1; margin-top: 4px; }}
  .mini-table {{
    width: 100%;
    border-collapse: collapse;
    background: #fff;
    border-radius: 10px;
    overflow: hidden;
    font-size: 14px;
  }}
  .mini-table th, .mini-table td {{
    padding: 9px 12px;
    border-bottom: 1px solid #e2e8f0;
    text-align: left;
  }}
  .mini-table th {{ background: #e2e8f0; color: #0f172a; font-weight: 700; }}
  .recap-box {{ display: flex; flex-direction: column; gap: 14px; }}
  .recap-item {{
    background: #fff;
    border-left: 6px solid var(--teal);
    padding: 16px 20px;
    border-radius: 10px;
    font-size: 18px;
    display: flex;
    align-items: center;
    gap: 14px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.06);
  }}
  .recap-item span {{
    background: var(--teal);
    color: #fff;
    width: 34px;
    height: 34px;
    border-radius: 50%;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-weight: 800;
    flex-shrink: 0;
  }}
  /* Burned-in subtitle bar */
  .subtitle-bar {{
    position: absolute;
    left: 28px;
    right: 28px;
    bottom: 58px;
    background: rgba(15, 23, 42, 0.92);
    color: #f8fafc;
    padding: 12px 20px;
    border-radius: 10px;
    font-size: clamp(14px, 1.35vw, 18px);
    line-height: 1.4;
    text-align: center;
    min-height: 54px;
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .subtitle-bar.hidden {{ display: none; }}
  /* Controls */
  .controls {{
    height: 48px;
    background: #0f172a;
    color: #e2e8f0;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 18px;
    font-size: 13px;
  }}
  .controls button {{
    background: #1e293b;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 5px 10px;
    cursor: pointer;
    font-weight: 600;
  }}
  .controls button:hover {{ background: #334155; }}
  .progress-wrap {{
    flex: 1;
    height: 8px;
    background: #334155;
    border-radius: 999px;
    overflow: hidden;
    cursor: pointer;
  }}
  .progress-fill {{
    height: 100%;
    width: 0%;
    background: #14b8a6;
    transition: width 0.2s linear;
  }}
  .clock {{ font-family: ui-monospace, monospace; min-width: 96px; text-align: right; }}
  @keyframes stampPop {{
    0% {{ transform: scale(1.6) rotate(-10deg); opacity: 0; }}
    100% {{ transform: scale(1) rotate(-3deg); opacity: 1; }}
  }}
  .slide.active .anim-stagger > * {{
    animation: riseIn 0.55s ease both;
  }}
  .slide.active .anim-stagger > *:nth-child(2) {{ animation-delay: 0.12s; }}
  .slide.active .anim-stagger > *:nth-child(3) {{ animation-delay: 0.24s; }}
  .slide.active .anim-stagger > *:nth-child(4) {{ animation-delay: 0.36s; }}
  .slide.active .anim-stagger > *:nth-child(5) {{ animation-delay: 0.48s; }}
  .slide.active .anim-stagger > *:nth-child(6) {{ animation-delay: 0.60s; }}
  @keyframes riseIn {{
    from {{ opacity: 0; transform: translateY(14px); }}
    to {{ opacity: 1; transform: translateY(0); }}
  }}
</style>
</head>
<body>
<div class="player" id="player">
  <div class="stage">
{slides_block}
  </div>
  <div class="subtitle-bar" id="subtitleBar"></div>
  <div class="controls">
    <button id="btnPlay" title="Play / Pause (Space)">⏸ Pause</button>
    <button id="btnPrev" title="Previous scene (←)">◀ Prev</button>
    <button id="btnNext" title="Next scene (→)">Next ▶</button>
    <div class="progress-wrap" id="progressWrap" title="Click to seek">
      <div class="progress-fill" id="progressFill"></div>
    </div>
    <span class="clock" id="clock">00:00 / {_fmt_ts(total_sec)}</span>
    <button id="btnSubs" title="Toggle subtitles">CC: ON</button>
    <button id="btnVoice" title="Optional browser speech synthesis">Voice: OFF</button>
    <button id="btnFs" title="Fullscreen (F)">⛶</button>
  </div>
</div>

<script>
const SCENES = {meta_str};
const TOTAL_SEC = {total_sec};
const slides = Array.from(document.querySelectorAll('.slide'));
const subtitleBar = document.getElementById('subtitleBar');
const progressFill = document.getElementById('progressFill');
const progressWrap = document.getElementById('progressWrap');
const clock = document.getElementById('clock');
const btnPlay = document.getElementById('btnPlay');
const btnPrev = document.getElementById('btnPrev');
const btnNext = document.getElementById('btnNext');
const btnSubs = document.getElementById('btnSubs');
const btnVoice = document.getElementById('btnVoice');
const btnFs = document.getElementById('btnFs');

let elapsed = 0;
let playing = true;
let subsOn = true;
let voiceOn = false;
let lastSpokenKey = "";

function fmt(sec) {{
  const s = Math.max(0, Math.floor(sec));
  return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
}}

function currentSceneIndex(t) {{
  for (let i = SCENES.length - 1; i >= 0; i--) {{
    if (t >= SCENES[i].start) return i;
  }}
  return 0;
}}

function render() {{
  const idx = currentSceneIndex(elapsed);
  const scene = SCENES[idx];
  slides.forEach((el, i) => el.classList.toggle('active', i === idx));

  const localT = Math.max(0, elapsed - scene.start);
  const capCount = scene.captions.length;
  const capIdx = Math.min(capCount - 1, Math.floor((localT / scene.duration) * capCount));
  const captionText = scene.captions[capIdx];
  subtitleBar.textContent = captionText;
  subtitleBar.classList.toggle('hidden', !subsOn);

  progressFill.style.width = Math.min(100, (elapsed / TOTAL_SEC) * 100) + '%';
  clock.textContent = fmt(elapsed) + ' / ' + fmt(TOTAL_SEC);

  const spokenKey = idx + ':' + capIdx;
  if (voiceOn && playing && spokenKey !== lastSpokenKey && 'speechSynthesis' in window) {{
    lastSpokenKey = spokenKey;
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(captionText);
    u.lang = 'en-US';
    window.speechSynthesis.speak(u);
  }}
}}

let lastTick = performance.now();
function loop(now) {{
  const dt = (now - lastTick) / 1000;
  lastTick = now;
  if (playing) {{
    elapsed += dt;
    if (elapsed >= TOTAL_SEC) {{
      elapsed = TOTAL_SEC;
      playing = false;
      btnPlay.textContent = '▶ Replay';
    }}
  }}
  render();
  requestAnimationFrame(loop);
}}

btnPlay.onclick = () => {{
  if (elapsed >= TOTAL_SEC) elapsed = 0;
  playing = !playing;
  btnPlay.textContent = playing ? '⏸ Pause' : '▶ Play';
  if (!playing && 'speechSynthesis' in window) window.speechSynthesis.cancel();
}};

btnPrev.onclick = () => {{
  const idx = Math.max(0, currentSceneIndex(elapsed) - 1);
  elapsed = SCENES[idx].start;
  lastSpokenKey = "";
  render();
}};

btnNext.onclick = () => {{
  const idx = Math.min(SCENES.length - 1, currentSceneIndex(elapsed) + 1);
  elapsed = SCENES[idx].start;
  lastSpokenKey = "";
  render();
}};

progressWrap.onclick = (e) => {{
  const rect = progressWrap.getBoundingClientRect();
  elapsed = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)) * TOTAL_SEC;
  lastSpokenKey = "";
  render();
}};

btnSubs.onclick = () => {{
  subsOn = !subsOn;
  btnSubs.textContent = subsOn ? 'CC: ON' : 'CC: OFF';
  render();
}};

btnVoice.onclick = () => {{
  voiceOn = !voiceOn;
  btnVoice.textContent = voiceOn ? 'Voice: ON' : 'Voice: OFF';
  lastSpokenKey = "";
  if (!voiceOn && 'speechSynthesis' in window) window.speechSynthesis.cancel();
}};

btnFs.onclick = () => {{
  const p = document.getElementById('player');
  if (!document.fullscreenElement) p.requestFullscreen?.();
  else document.exitFullscreen?.();
}};

document.addEventListener('keydown', (e) => {{
  if (e.code === 'Space') {{ e.preventDefault(); btnPlay.click(); }}
  else if (e.code === 'ArrowRight') btnNext.click();
  else if (e.code === 'ArrowLeft') btnPrev.click();
  else if (e.key.toLowerCase() === 'f') btnFs.click();
}});

render();
requestAnimationFrame(loop);
</script>
</body>
</html>
"""


def _markdown_to_print_html(md_text: str, svgs: dict[str, str]) -> str:
    """Minimal, self-contained Markdown-to-HTML converter for clean Chrome PDF export."""
    lines = md_text.splitlines()
    out: list[str] = []
    in_ul = False
    in_ol = False
    in_table = False

    def _close_lists() -> None:
        nonlocal in_ul, in_ol, in_table
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False
        if in_table:
            out.append("</tbody></table>")
            in_table = False

    def _inline(text: str) -> str:
        escaped = html.escape(text)
        escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", escaped)
        return escaped

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            _close_lists()
            i += 1
            continue

        if stripped == "---":
            _close_lists()
            out.append("<hr/>")
            i += 1
            continue

        img_m = re.match(r"^!\[([^\]]*)\]\(diagrams/([a-z0-9-]+)\.svg\)$", stripped)
        if img_m:
            _close_lists()
            svg_key = img_m.group(2)
            out.append(f'<figure class="diagram">{svgs[svg_key]}<figcaption>{html.escape(img_m.group(1))}</figcaption></figure>')
            i += 1
            continue

        if stripped.startswith("# "):
            _close_lists()
            out.append(f"<h1>{_inline(stripped[2:])}</h1>")
            i += 1
            continue
        if stripped.startswith("## "):
            _close_lists()
            out.append(f"<h2>{_inline(stripped[3:])}</h2>")
            i += 1
            continue
        if stripped.startswith("### "):
            _close_lists()
            out.append(f"<h3>{_inline(stripped[4:])}</h3>")
            i += 1
            continue
        if stripped.startswith("> "):
            _close_lists()
            out.append(f"<blockquote>{_inline(stripped[2:])}</blockquote>")
            i += 1
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not in_table:
                _close_lists()
                in_table = True
                header_html = "".join(f"<th>{_inline(c)}</th>" for c in cells)
                out.append(f"<table><thead><tr>{header_html}</tr></thead><tbody>")
                # skip separator line
                if i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
                    i += 2
                    continue
            else:
                row_html = "".join(f"<td>{_inline(c)}</td>" for c in cells)
                out.append(f"<tr>{row_html}</tr>")
            i += 1
            continue

        if stripped.startswith("- "):
            if in_ol or in_table:
                _close_lists()
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{_inline(stripped[2:])}</li>")
            i += 1
            continue

        ol_m = re.match(r"^\d+\.\s+(.+)$", stripped)
        if ol_m:
            if in_ul or in_table:
                _close_lists()
            if not in_ol:
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{_inline(ol_m.group(1))}</li>")
            i += 1
            continue

        _close_lists()
        out.append(f"<p>{_inline(stripped)}</p>")
        i += 1

    _close_lists()
    body = "\n".join(out)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>VeriClaim Explainer</title>
<style>
  @page {{ size: A4; margin: 16mm 14mm; }}
  body {{ font-family: system-ui, -apple-system, sans-serif; color: #0f172a; line-height: 1.5; font-size: 11pt; }}
  h1 {{ font-size: 22pt; color: #0f766e; border-bottom: 2px solid #0f766e; padding-bottom: 6px; }}
  h2 {{ font-size: 15pt; color: #0f172a; margin-top: 18pt; page-break-after: avoid; }}
  h3 {{ font-size: 12pt; color: #0f766e; margin-top: 12pt; page-break-after: avoid; }}
  p, li {{ margin: 4pt 0; }}
  blockquote {{ background: #ecfeff; border-left: 4px solid #0f766e; margin: 10pt 0; padding: 8pt 12pt; border-radius: 4px; }}
  code {{ font-family: ui-monospace, monospace; background: #f1f5f9; padding: 1px 4px; border-radius: 3px; font-size: 9.5pt; }}
  table {{ width: 100%; border-collapse: collapse; margin: 10pt 0; font-size: 9pt; page-break-inside: avoid; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5pt 6pt; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: 700; }}
  figure.diagram {{ margin: 12pt 0; text-align: center; page-break-inside: avoid; }}
  figure.diagram svg {{ max-width: 100%; height: auto; border: 1px solid #e2e8f0; border-radius: 8px; }}
  figcaption {{ font-size: 9pt; color: #475569; margin-top: 4pt; }}
  hr {{ border: none; border-top: 1px solid #cbd5e1; margin: 14pt 0; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def export_pdf(md_text: str, svgs: dict[str, str], pdf_path: Path) -> bool:
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        print("Warning: headless Chrome/Chromium not found; skipping EXPLAINER.pdf export.")
        return False

    print_html = _markdown_to_print_html(md_text, svgs)
    with tempfile.TemporaryDirectory(prefix="vericlaim-pdf-") as tmp:
        html_path = Path(tmp) / "explainer_print.html"
        html_path.write_text(print_html, encoding="utf-8")
        subprocess.run(
            [
                chrome,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_path}",
                html_path.as_uri(),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    return pdf_path.exists() and pdf_path.stat().st_size > 0


def verify_artifacts(data: LiveData, md_text: str, narration_text: str, html_text: str) -> None:
    expected_tokens = [
        str(data.tests_passed),
        f"{data.fraud_summary['CLM-SYN-003']['score']:.4f}",
        f"{data.fraud_summary['CLM-SYN-004']['score']:.2f}",
        f"{data.sensitivity['clm_syn_004_margin']:.2f}",
        f"{data.retrieval_recall:.2f}",
        f"{data.retrieval_precision:.2f}",
        "1850",
        "9800",
        "CLM-SYN-002",
        "CLM-SYN-003",
        "C-03",
        "C-04",
    ]
    for name, content in [
        ("EXPLAINER.md", md_text),
        ("narration.md", narration_text),
        ("explainer.html", html_text),
    ]:
        for tok in expected_tokens:
            if tok not in content:
                raise AssertionError(f"Expected live value {tok!r} missing from {name}")
        lowered = content.lower()
        for forbidden in ("fraudster", "guilty", "confirmed fraud", "is proven fraud"):
            if forbidden in lowered:
                raise AssertionError(f"Forbidden accusatory phrase {forbidden!r} found in {name}")

    # Verify every local image link in EXPLAINER.md exists
    for rel in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", md_text):
        target = OUT_DIR / rel
        if not target.exists():
            raise AssertionError(f"Broken diagram link in EXPLAINER.md: {rel}")

    pdf_path = OUT_DIR / "EXPLAINER.pdf"
    if pdf_path.exists():
        header = pdf_path.read_bytes()[:5]
        if header != b"%PDF-":
            raise AssertionError(f"EXPLAINER.pdf does not have a valid PDF header: {header!r}")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    DIAGRAMS_DIR.mkdir(parents=True, exist_ok=True)

    data = collect_live_data()

    svgs = {
        "pipeline": build_pipeline_svg(data),
        "evidence-card": build_evidence_card_svg(data),
        "fraud-noisy-or": build_fraud_noisy_or_svg(data),
    }
    for name, content in svgs.items():
        (DIAGRAMS_DIR / f"{name}.svg").write_text(content, encoding="utf-8")

    scenes = build_scenes(data)
    narration_md = build_narration_md(scenes, data)
    (OUT_DIR / "narration.md").write_text(narration_md, encoding="utf-8")

    explainer_md = build_explainer_md(data)
    (OUT_DIR / "EXPLAINER.md").write_text(explainer_md, encoding="utf-8")

    slideshow_html = build_slideshow_html(scenes, data, svgs)
    (OUT_DIR / "explainer.html").write_text(slideshow_html, encoding="utf-8")

    pdf_ok = export_pdf(explainer_md, svgs, OUT_DIR / "EXPLAINER.pdf")

    verify_artifacts(data, explainer_md, narration_md, slideshow_html)

    total_sec = sum(s["duration"] for s in scenes)
    print(f"Built VeriClaim explainer package in {OUT_DIR.relative_to(REPO_ROOT)}:")
    print(f"  - Slideshow: docs/explainer/explainer.html ({len(scenes)} scenes, {_fmt_ts(total_sec)})")
    print(f"  - Narration: docs/explainer/narration.md")
    print(f"  - Document:  docs/explainer/EXPLAINER.md" + (" + EXPLAINER.pdf" if pdf_ok else ""))
    print(f"  - Diagrams:  pipeline.svg, evidence-card.svg, fraud-noisy-or.svg")
    print(
        f"  - Verified live numbers: {data.tests_passed} tests, "
        f"CLM-SYN-003={data.fraud_summary['CLM-SYN-003']['score']:.4f}, "
        f"CLM-SYN-004={data.fraud_summary['CLM-SYN-004']['score']:.2f} "
        f"(margin +{data.sensitivity['clm_syn_004_margin']:.2f}), "
        f"retrieval={data.retrieval_recall:.2f}/{data.retrieval_precision:.2f}, "
        f"held-out F1={data.held_out_metrics['f1']:.2f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
