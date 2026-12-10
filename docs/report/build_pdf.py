"""Build VeriClaim's picture-style final technical report PDF (docs/report/REPORT.pdf).

Generates a self-contained A4 HTML document with crisp inline SVG diagrams matching
the VeriClaim visual courthouse style, verifies key metrics against `results/`, and
renders `docs/report/REPORT.pdf` via headless Google Chrome (zero extra packages).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
REPORT_DIR = Path(__file__).resolve().parent
REPORT_PDF = REPORT_DIR / "REPORT.pdf"
RESULTS_DIR = REPO_ROOT / "results"


# ==================== INLINE SVG ILLUSTRATIONS ====================

def svg_car(*, damaged: bool = False, width: int = 210) -> str:
    """Clean blue side-profile car illustration (red dashed damage marker optional)."""
    h = int(width * 0.44)
    marker = (
        '<rect x="92" y="34" width="46" height="27" fill="none" '
        'stroke="#dc2626" stroke-width="2.4" stroke-dasharray="5,3"/>'
        if damaged
        else ""
    )
    return f"""<svg viewBox="0 0 230 100" width="{width}" height="{h}" xmlns="http://www.w3.org/2000/svg">
  <path d="M22 66 L26 48 L64 42 L86 18 L152 18 L180 40 L206 46 L212 60 L208 72 L22 72 Z"
        fill="#93b4f0" stroke="#1e293b" stroke-width="2.4" stroke-linejoin="round"/>
  <path d="M76 41 L92 23 L117 23 L117 41 Z" fill="#ffffff" stroke="#1e293b" stroke-width="2"/>
  <path d="M124 23 L148 23 L170 41 L124 41 Z" fill="#ffffff" stroke="#1e293b" stroke-width="2"/>
  {marker}
  <circle cx="66" cy="73" r="16" fill="#1e293b"/>
  <circle cx="66" cy="73" r="6.5" fill="#ffffff"/>
  <circle cx="168" cy="73" r="16" fill="#1e293b"/>
  <circle cx="168" cy="73" r="6.5" fill="#ffffff"/>
</svg>"""


def svg_doc(title: str, color: str, width: int = 92) -> str:
    """Folded-corner document icon with title and placeholder text lines."""
    h = int(width * 1.24)
    return f"""<svg viewBox="0 0 100 124" width="{width}" height="{h}" xmlns="http://www.w3.org/2000/svg">
  <path d="M6 6 L74 6 L94 26 L94 118 L6 118 Z" fill="#ffffff" stroke="{color}" stroke-width="2.5" stroke-linejoin="round"/>
  <path d="M74 6 L74 26 L94 26" fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round"/>
  <text x="48" y="34" text-anchor="middle" font-family="sans-serif" font-size="9.5" font-weight="700" fill="{color}">{title}</text>
  <line x1="16" y1="48" x2="82" y2="48" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/>
  <line x1="16" y1="59" x2="74" y2="59" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/>
  <line x1="16" y1="70" x2="64" y2="70" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/>
  <line x1="16" y1="81" x2="82" y2="81" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/>
  <line x1="16" y1="92" x2="70" y2="92" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/>
  <line x1="16" y1="103" x2="78" y2="103" stroke="#cbd5e1" stroke-width="3" stroke-linecap="round"/>
</svg>"""


def svg_person(color: str, label: str = "", blindfolded: bool = False, size: int = 40) -> str:
    """Friendly geometric role icon matching the reference PDF."""
    eyes = (
        '<rect x="11" y="10" width="18" height="4.5" rx="1" fill="#1e293b"/>'
        if blindfolded
        else '<circle cx="17" cy="12" r="1.4" fill="#ffffff"/><circle cx="23" cy="12" r="1.4" fill="#ffffff"/>'
    )
    txt = (
        f'<text x="20" y="35" text-anchor="middle" font-family="sans-serif" font-size="11" font-weight="700" fill="#ffffff">{label}</text>'
        if label
        else ""
    )
    return f"""<svg viewBox="0 0 40 46" width="{size}" height="{int(size * 1.15)}" xmlns="http://www.w3.org/2000/svg">
  <circle cx="20" cy="12" r="8" fill="{color}"/>
  {eyes}
  <rect x="8" y="22" width="24" height="21" rx="8" fill="{color}"/>
  {txt}
</svg>"""


def svg_brick_wall() -> str:
    """Brick wall separating Paper Side from Courtroom Side."""
    bricks = []
    for row in range(15):
        y = row * 13
        if row % 2 == 0:
            bricks.append(f'<rect x="8" y="{y}" width="18" height="9" fill="#b45338"/>')
            bricks.append(f'<rect x="29" y="{y}" width="18" height="9" fill="#b45338"/>')
        else:
            bricks.append(f'<rect x="0" y="{y}" width="18" height="9" fill="#b45338"/>')
            bricks.append(f'<rect x="21" y="{y}" width="18" height="9" fill="#b45338"/>')
    return (
        '<svg viewBox="0 0 48 195" width="44" height="190" xmlns="http://www.w3.org/2000/svg">'
        + "".join(bricks)
        + "</svg>"
    )


# ==================== VERIFICATION AGAINST RESULTS/ ====================

def verify_sources() -> dict[str, object]:
    """Cross-check live repo metrics against results/ before generating PDF."""
    eval_json = json.loads((RESULTS_DIR / "evaluation.json").read_text(encoding="utf-8"))
    summary_json = json.loads((RESULTS_DIR / "summary.json").read_text(encoding="utf-8"))
    eval_md = (RESULTS_DIR / "evaluation.md").read_text(encoding="utf-8")
    bench_md = (RESULTS_DIR / "bench.md").read_text(encoding="utf-8")

    t = eval_json["headline_set_t"]
    assert t["clear_decision_accuracy"]["k"] == 51 and t["clear_decision_accuracy"]["n"] == 53
    assert t["clear_routing_accuracy"]["k"] == 51 and t["clear_routing_accuracy"]["n"] == 53
    assert t["clear_human_review_rate"]["k"] == 34 and t["clear_human_review_rate"]["n"] == 53
    assert t["borderline_cases"] == 15
    assert t["total_cases"] == 68
    assert len(summary_json) == 4
    assert "0.505" in eval_md and "0 EUR" in bench_md

    return {
        "eval": eval_json,
        "summary": summary_json,
    }


# ==================== PAGE BUILDER ====================

TOTAL_PAGES = 23


def page_shell(
    page_num: int,
    bar_color: str,
    eyebrow: str,
    title: str,
    body_html: str,
    *,
    eyebrow_color: str | None = None,
) -> str:
    ec = eyebrow_color or bar_color
    return f"""
<section class="page">
  <div class="top-bar" style="background:{bar_color};"></div>
  <div class="page-inner">
    <div class="eyebrow" style="color:{ec};">{eyebrow}</div>
    <h1 class="page-title">{title}</h1>
    <div class="page-body">
      {body_html}
    </div>
    <footer class="page-footer">
      <span>VeriClaim — Final Technical Report · Team OR Twins</span>
      <span>{page_num} / {TOTAL_PAGES}</span>
    </footer>
  </div>
</section>
"""


def build_pages() -> list[str]:
    pages: list[str] = []

    # ---- PAGE 1: COVER & TEAM TABLE ----
    pages.append(
        page_shell(
            1,
            "#2563eb",
            "FINAL TECHNICAL REPORT · FROM ZERO TO CODE",
            "VeriClaim",
            f"""
            <p class="lead">A deterministic, auditable courthouse for automobile insurance claim triage.</p>

            <div class="center-stack" style="margin: 14px 0 12px;">
              {svg_car(damaged=True, width=230)}
              <div class="bold-caption">A vehicle is damaged. A multimodal claim dossier arrives.</div>
              <div class="arrow-down">↓</div>
              <div class="box box-amber center-box" style="width: 310px;">
                <div class="box-title c-amber" style="font-size:15px;">VeriClaim inspects the dossier</div>
                <div class="small-muted">and routes it to exactly one traceable outcome</div>
              </div>
              <svg viewBox="0 0 600 44" width="560" height="42" style="margin: 2px auto 0; display:block;">
                <line x1="300" y1="2" x2="78" y2="38" stroke="#16a34a" stroke-width="2.2"/>
                <polygon points="72,40 84,39 79,31" fill="#16a34a"/>
                <line x1="300" y1="2" x2="226" y2="38" stroke="#dc2626" stroke-width="2.2"/>
                <polygon points="220,40 232,39 227,31" fill="#dc2626"/>
                <line x1="300" y1="2" x2="374" y2="38" stroke="#64748b" stroke-width="2.2"/>
                <polygon points="380,40 373,31 368,39" fill="#64748b"/>
                <line x1="300" y1="2" x2="522" y2="38" stroke="#ea580c" stroke-width="2.2"/>
                <polygon points="528,40 521,31 516,39" fill="#ea580c"/>
              </svg>
              <div class="grid-4" style="width:100%; margin-top:4px;">
                <div class="box box-green center-box">
                  <div class="box-title c-green">COVERED</div>
                  <div class="mono-sm">automatic</div>
                </div>
                <div class="box box-red center-box">
                  <div class="box-title c-red">NOT COVERED</div>
                  <div class="mono-sm">automatic</div>
                </div>
                <div class="box box-slate center-box">
                  <div class="box-title c-slate">HUMAN REVIEW</div>
                  <div class="mono-sm">human_review</div>
                </div>
                <div class="box box-orange center-box">
                  <div class="box-title c-orange">FRAUD REVIEW</div>
                  <div class="mono-sm">fraud_review</div>
                </div>
              </div>
            </div>

            <div class="callout callout-amber" style="margin-top: 12px;">
              <div class="callout-badge" style="background:#d97706;">!</div>
              <div><strong>Core principle:</strong> specialist clerks extract numbered evidence cards from raw files, a blindfolded judge decides strictly from those cards and policy clauses, and an automated gate rejects any decision with an invalid citation.</div>
            </div>

            <h2 class="sec-h2" style="margin-top: 14px;">1. Team &amp; Submission Details</h2>
            <table class="clean-table">
              <thead>
                <tr><th>Field</th><th>Details</th></tr>
              </thead>
              <tbody>
                <tr><td><strong>Team Name</strong></td><td><strong>OR Twins</strong></td></tr>
                <tr><td><strong>Member 1</strong></td><td>Redouane HSSAYN · <span class="mono-inline">hnrdwan751@gmail.com</span></td></tr>
                <tr><td><strong>Member 2</strong></td><td>Oumaima BAKRI · <span class="mono-inline">oumaima.bakri08@gmail.com</span></td></tr>
                <tr><td><strong>Delivery Branch &amp; Date</strong></td><td><span class="mono-inline">BRANCH_ORTwins</span> · December 10, 2026 · 174/174 automated tests passing</td></tr>
              </tbody>
            </table>
            """,
        )
    )

    # ---- PAGE 2: PROJECT DESCRIPTION ----
    pages.append(
        page_shell(
            2,
            "#2563eb",
            "2. PROJECT DESCRIPTION · WHY IT EXISTS",
            "The problem, in one picture",
            f"""
            <div class="row-around" style="margin: 10px 0 8px;">
              {svg_doc("FORM", "#2563eb", 84)}
              {svg_doc("REPAIR QUOTE", "#d97706", 84)}
              <div class="box box-slate" style="padding:14px 18px; display:flex; align-items:center;">
                {svg_car(damaged=True, width=185)}
              </div>
            </div>
            <div class="bold-caption" style="margin-bottom: 10px;">A heterogeneous claim dossier arrives. Who should decide?</div>

            <div class="grid-2">
              <div class="box box-slate" style="min-height: 92px;">
                <div class="box-title c-slate">Option A: Manual review for every claim</div>
                <p>Careful and accountable, but <strong>slow</strong>. Straightforward, well-documented collisions wait in the same queue as complex or suspicious dossiers.</p>
              </div>
              <div class="box box-red" style="min-height: 92px;">
                <div class="box-title c-red">Option B: Unconstrained AI automation</div>
                <p>Fast, but prone to <strong>hallucinating facts</strong>, misquoting contract clauses, or making unsubstantiated fraud accusations against honest policyholders.</p>
              </div>
            </div>

            <div class="arrow-down" style="margin: 4px 0;">↘ &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; ↙</div>

            <div class="box box-green center-box" style="max-width: 480px; margin: 0 auto 14px;">
              <div class="box-title c-green">VeriClaim: Fast where provably safe, human-in-the-loop everywhere else</div>
              <p style="margin:4px 0 0;">Automate only clear, verified cases. Escalate missing, ambiguous, or contradictory dossiers to human adjusters and investigators — with explicit proof on every verdict.</p>
            </div>

            <h2 class="sec-h2">The 4 Architectural Promises</h2>
            <div class="grid-2" style="gap: 10px;">
              <div class="box box-blue">
                <div class="box-title c-blue">1. Zero invented facts or rules</div>
                <p>Every released verdict must cite real <span class="mono-inline">ev-*</span> evidence cards and retrieved contract clauses (<span class="mono-inline">C-01</span>–<span class="mono-inline">C-05</span>). Invalid drafts are blocked by the citation gate.</p>
              </div>
              <div class="box box-blue">
                <div class="box-title c-blue">2. Strict arbiter blindness</div>
                <p>The decision component never opens raw files or sees file paths. Four automated tests (AST, grep, runtime disk-block, argument spy) enforce this wall.</p>
              </div>
              <div class="box box-blue">
                <div class="box-title c-blue">3. No automated fraud accusations</div>
                <p>A high risk score never declares fraud proven; it routes to <span class="mono-inline">fraud_review</span> with explicit signals so a qualified human investigator decides.</p>
              </div>
              <div class="box box-blue">
                <div class="box-title c-blue">4. Safe degradation, zero crashes</div>
                <p>Malformed JSON, path traversal, 0-byte or binary quotes, trick SVGs, and crashing specialists are caught cleanly and routed to manual handling.</p>
              </div>
            </div>
            """,
        )
    )

    # ---- PAGE 3: ARCHITECTURE MAP ----
    stages = [
        ("1", "#64748b", "box-slate", "c-slate", "Input Validator (Door Guard)", "Verifies folder structure, schema fields, file sizes, and allowed-root path safety.", "src/input_validation.py"),
        ("2", "#2563eb", "box-blue", "c-blue", "Three Modality Specialists (Clerks)", "The ONLY components allowed to open raw files; emit typed evidence cards.", "src/agents/{form,document,image}_agent.py"),
        ("3", "#d97706", "box-amber", "c-amber", "EvidenceStore Builder (Card Box)", "Validates all cards against contracts/evidence-store.schema.json; rejects duplicate IDs.", "src/evidence_builder.py · src/evidence_store.py"),
        ("4", "#ea580c", "box-orange", "c-orange", "Fraud Aggregator & Consistency Auditor", "Blind checks over cards only: Noisy-OR risk score + policy dates + X1/X2 cross-modal checks.", "src/fraud/ · src/consistency/"),
        ("5", "#16a34a", "box-green", "c-green", "Clause Retriever (Librarian)", "Selects applicable candidate contract clauses (C-01..C-05) with triggering evidence IDs.", "src/contract/{clauses,retrieval}.py"),
        ("6", "#7c3aed", "box-purple", "c-purple", "Blind Arbiter (Blindfolded Judge)", "Evaluates priority rules R1–R7 using strictly EvidenceStore cards and retrieved clauses.", "src/arbiter/arbiter.py"),
        ("7", "#dc2626", "box-red", "c-red", "Citation Gate (Hall Monitor)", "Verifies every cited ev-* and C-* ID; replaces invalid drafts with a validated fail-safe.", "src/arbiter/gate.py · src/citations.py"),
        ("8", "#1e293b", "box-slate", "c-navy", "Orchestrator & Demo UI Viewer", "Fixed 7-stage coordinator with timing trace, leak-checked writer, and offline 5-step localhost UI.", "src/orchestrator.py · src/ui/server.py"),
    ]
    stage_rows = []
    for idx, (num, col, bcls, tcls, stitle, desc, mod) in enumerate(stages):
        blind = num == "6"
        arrow = '<div class="mini-arrow">↓</div>' if idx < len(stages) - 1 else ""
        stage_rows.append(
            f"""<div class="map-row">
              <div class="map-icon">{svg_person(col, num, blindfolded=blind, size=34)}</div>
              <div class="box {bcls} map-card">
                <div class="map-card-top">
                  <span class="box-title {tcls}">{stitle}</span>
                  <span class="mono-sm">{mod}</span>
                </div>
                <div class="map-desc">{desc}</div>
              </div>
            </div>{arrow}"""
        )
    pages.append(
        page_shell(
            3,
            "#7c3aed",
            "3. IMPLEMENTED ARCHITECTURE & WORKFLOW",
            "The courthouse pipeline on one page",
            "".join(stage_rows)
            + """<p class="foot-note" style="margin-top:8px;"><strong>Fixed execution:</strong> <span class="mono-inline">run_claim()</span> in <span class="mono-inline">src/orchestrator.py</span> walks every dossier through these stages in the exact same order and records a 9-row trace (1 validation row, 3 specialist rows, 1 store build, 1 enrich, 1 retrieve, 1 arbitrate+gate, 1 finalize). Nothing dynamically reorders control flow.</p>""",
        )
    )

    # ---- PAGE 4: INPUTS, RULEBOOK & DATASETS ----
    pages.append(
        page_shell(
            4,
            "#2563eb",
            "4. INPUTS, CONTRACT CLAUSES & DATASETS USED",
            "What goes in — and which datasets we used",
            f"""
            <div class="grid-4" style="margin: 4px 0 10px; text-align:center;">
              <div>{svg_doc("claim.json", "#2563eb", 74)}<div class="doc-cap"><strong>Structured Form</strong><br/>what the driver reports</div></div>
              <div>{svg_doc("estimate.txt", "#d97706", 74)}<div class="doc-cap"><strong>Repair Quote</strong><br/>what the garage bills</div></div>
              <div style="display:flex; flex-direction:column; align-items:center;">
                <div class="box box-slate" style="padding:16px 6px; height:92px; width:96px; display:flex; align-items:center; justify-content:center;">{svg_car(damaged=True, width=82)}</div>
                <div class="doc-cap"><strong>Damage SVG</strong><br/>labeled vector diagram</div>
              </div>
              <div>{svg_doc("contract.md", "#16a34a", 74)}<div class="doc-cap"><strong>Policy Clauses</strong><br/>what is covered</div></div>
            </div>

            <h2 class="sec-h2">The 5 Synthetic Contract Clauses (<span class="mono-inline">auto-policy-synthetic.md</span>)</h2>
            <table class="clean-table compact-table">
              <thead><tr><th style="width:10%;">Clause</th><th style="width:24%;">Title</th><th>Operational Meaning</th></tr></thead>
              <tbody>
                <tr><td><strong>C-01</strong></td><td>Collision damage</td><td>Covered when incident falls inside policy effective dates and damage is consistent.</td></tr>
                <tr><td><strong>C-02</strong></td><td>Mechanical failure</td><td>Mechanical failure without an insured collision is excluded from <span class="mono-inline">collision_damage</span>.</td></tr>
                <tr><td><strong>C-03</strong></td><td>Evidence requirement</td><td>Missing or unclear evidence does <strong>not</strong> prove fraud; it requires human review.</td></tr>
                <tr><td><strong>C-04</strong></td><td>Fraud review</td><td>Material contradictions require fraud review; signals are never proof of fraud.</td></tr>
                <tr><td><strong>C-05</strong></td><td>Deductible</td><td>On an accepted covered claim, the policy deductible is subtracted from eligible repairs.</td></tr>
              </tbody>
            </table>

            <h2 class="sec-h2" style="margin-top: 10px;">Datasets Used vs. Excluded</h2>
            <table class="clean-table compact-table">
              <thead><tr><th>Dataset</th><th style="width:13%;">Status</th><th>Source &amp; Role in VeriClaim</th></tr></thead>
              <tbody>
                <tr><td><strong>Sample Claim</strong></td><td><span class="pill pill-green">Used</span></td><td><span class="mono-inline">data/sample-claim/</span> — 1 dossier (<span class="mono-inline">CLM-DEMO-001</span>), 1 quote, 3 SVGs.</td></tr>
                <tr><td><strong>Synthetic Pack</strong></td><td><span class="pill pill-green">Used</span></td><td><span class="mono-inline">data/synthetic-dataset/</span> — 4 core claims (<span class="mono-inline">CLM-SYN-001..004</span>), 4 policies, 5 clauses.</td></tr>
                <tr><td><strong>Evaluation Set T</strong></td><td><span class="pill pill-green">Used</span></td><td><span class="mono-inline">evaluation/generator.py</span> — 68 deterministic cases (seed <span class="mono-inline">20261210</span>) in temp copies.</td></tr>
                <tr><td><strong>VehiDE &amp; CarDD</strong></td><td><span class="pill pill-red">NOT Used</span></td><td>Real photo datasets excluded due to time-box and no local vision model; real <span class="mono-inline">.jpg</span>/<span class="mono-inline">.png</span> files safely return <span class="mono-inline">extraction_failed</span> → human review.</td></tr>
              </tbody>
            </table>
            <p class="foot-note" style="margin-top:6px;">Both starter folder formats (single <span class="mono-inline">claim.json</span> and multi-claim <span class="mono-inline">claims.json</span> + <span class="mono-inline">policies.json</span>) normalize into one canonical <span class="mono-inline">ClaimInput</span> object. Original files in <span class="mono-inline">data/</span> are never modified; zero personal data is used.</p>
            """,
        )
    )

    # ---- PAGE 5: STEP 1 INPUT VALIDATION ----
    pages.append(
        page_shell(
            5,
            "#64748b",
            "STAGE 1 · INPUT VALIDATION",
            "Step 1: The Door Guard",
            f"""
            <div class="center-stack" style="margin: 2px 0 10px;">
              {svg_person("#64748b", "", size=36)}
              <div class="bold-caption">Four deterministic security &amp; schema checks before any specialist opens a file</div>
            </div>

            <div class="flow-qa">
              <div class="qa-row">
                <div class="box box-blue qa-q"><strong>1. Does the claim JSON exist and parse cleanly?</strong></div>
                <div class="qa-arr c-red">──►</div>
                <div class="box box-red qa-no"><strong>NO:</strong> Missing folder, missing <span class="mono-inline">claim.json</span>, or malformed JSON.</div>
              </div>
              <div class="qa-yes">↓ yes</div>
              <div class="qa-row">
                <div class="box box-blue qa-q"><strong>2. Does it match the strict Pydantic schema?</strong></div>
                <div class="qa-arr c-red">──►</div>
                <div class="box box-red qa-no"><strong>NO:</strong> Missing required fields or forbidden extra keys (<span class="mono-inline">extra="forbid"</span>).</div>
              </div>
              <div class="qa-yes">↓ yes</div>
              <div class="qa-row">
                <div class="box box-blue qa-q"><strong>3. Do all attachment paths stay inside <span class="mono-inline">allowed_root</span>?</strong></div>
                <div class="qa-arr c-red">──►</div>
                <div class="box box-red qa-no"><strong>NO:</strong> Absolute paths (<span class="mono-inline">/etc/passwd</span>), <span class="mono-inline">../</span> traversal, or escaping symlinks.</div>
              </div>
              <div class="qa-yes">↓ yes</div>
              <div class="qa-row">
                <div class="box box-blue qa-q"><strong>4. Are existing files within safe size bounds?</strong></div>
                <div class="qa-arr c-red">──►</div>
                <div class="box box-red qa-no"><strong>NO:</strong> 0-byte empty file or exceeds the 10 MiB safety limit.</div>
              </div>
            </div>

            <div class="grid-2" style="margin-top: 14px;">
              <div class="box box-red">
                <div class="box-title c-red">Rejected (<span class="mono-inline">invalid_input</span>)</div>
                <p>Downstream specialists and the arbiter are skipped. No decision is fabricated. The orchestrator sets <span class="mono-inline">requires_manual_handling = True</span> so a person handles it.</p>
              </div>
              <div class="box box-green">
                <div class="box-title c-green">Partially missing attachments?</div>
                <p>Still passes validation as long as at least one declared attachment exists on disk. Missing filenames are recorded in <span class="mono-inline">missing_files</span> so downstream stages route cleanly to human review.</p>
              </div>
            </div>

            <div class="callout callout-amber" style="margin-top: 12px;">
              <div class="callout-badge" style="background:#d97706;">!</div>
              <div><strong>Known limitation (documented on Page 19):</strong> a 0-byte attachment currently triggers <span class="mono-inline">invalid_input</span> rejection here, whereas a non-empty corrupted file reaches <span class="mono-inline">human_review</span> via Clause <span class="mono-inline">C-03</span>.</div>
            </div>
            """,
        )
    )

    # ---- PAGE 6: STEP 2 SPECIALISTS ----
    pages.append(
        page_shell(
            6,
            "#2563eb",
            "STAGE 2 · THE ONLY READERS OF RAW FILES",
            "Step 2: Three Modality Specialists Write Cards",
            f"""
            <div class="clerk-row">
              {svg_doc("claim.json", "#2563eb", 74)}
              <div class="h-arr">──►</div>
              <div class="clerk-mid">{svg_person("#2563eb", "A", size=38)}<div class="clerk-lbl c-blue">Form Agent</div></div>
              <div class="h-arr">──►</div>
              <div class="box box-amber clerk-out">
                <ul>
                  <li>Incident date, type, description, declared amount</li>
                  <li>Policy ID, effective dates, coverage list, deductible</li>
                  <li>Attachment inventory (<span class="mono-inline">ev-form-attachments-declared</span>)</li>
                </ul>
                <div class="c-amber" style="font-weight:700; font-size:11.5px; margin-top:4px;">9 cards on CLM-SYN-001 · confidence: 1.00 (structured JSON)</div>
              </div>
            </div>

            <div class="clerk-row">
              {svg_doc("estimate.txt", "#d97706", 74)}
              <div class="h-arr">──►</div>
              <div class="clerk-mid">{svg_person("#2563eb", "B", size=38)}<div class="clerk-lbl c-blue">Document Agent</div></div>
              <div class="h-arr">──►</div>
              <div class="box box-amber clerk-out">
                <ul>
                  <li>Anchored regex on <span class="mono-inline">Montant total TTC</span> &amp; <span class="mono-inline">Date du devis</span></li>
                  <li>Conflicting totals → emits no amount card (<span class="mono-inline">extraction_failed</span>)</li>
                  <li>Rejects invalid calendar dates (e.g. <span class="mono-inline">2026-13-45</span>) and binary files</li>
                </ul>
                <div class="c-amber" style="font-weight:700; font-size:11.5px; margin-top:4px;">5 cards on CLM-SYN-001 · confidence: 0.80 to 0.90</div>
              </div>
            </div>

            <div class="clerk-row">
              {svg_doc("damage.svg", "#64748b", 74)}
              <div class="h-arr">──►</div>
              <div class="clerk-mid">{svg_person("#2563eb", "C", size=38)}<div class="clerk-lbl c-blue">Image Agent</div></div>
              <div class="h-arr">──►</div>
              <div class="box box-amber clerk-out">
                <ul>
                  <li>Stdlib XML parse with 2 MiB cap &amp; raw-byte <span class="mono-inline">DOCTYPE/ENTITY</span> refusal</li>
                  <li>Extracts zone &amp; damage state strictly from SVG content, never filenames</li>
                  <li>Raster photos (<span class="mono-inline">.png</span>, <span class="mono-inline">.jpg</span>) return <span class="mono-inline">extraction_failed</span> → human review</li>
                </ul>
                <div class="c-amber" style="font-weight:700; font-size:11.5px; margin-top:4px;">4 cards on CLM-SYN-001 · confidence: 0.70 to 0.75 (0.50 if unknown)</div>
              </div>
            </div>

            <h2 class="sec-h2" style="margin-top: 10px;">How the Image Specialist Classifies Synthetic SVGs</h2>
            <div class="grid-3">
              <div class="box box-red center-box">
                {svg_car(damaged=True, width=130)}
                <div class="box-title c-red" style="margin-top:4px;">damage_detected (0.70)</div>
                <div class="small-muted">Red dashed highlight marker present in SVG shapes</div>
              </div>
              <div class="box box-green center-box">
                {svg_car(damaged=False, width=130)}
                <div class="box-title c-green" style="margin-top:4px;">intact (0.70)</div>
                <div class="small-muted">No red marker AND explicit French intact wording</div>
              </div>
              <div class="box box-slate center-box">
                {svg_car(damaged=False, width=130)}
                <div class="box-title c-slate" style="margin-top:4px;">unknown (0.50)</div>
                <div class="small-muted">Neither marker nor intact wording — never guessed</div>
              </div>
            </div>
            <p class="foot-note" style="margin-top:6px;"><strong>Strict boundary:</strong> specialists only extract facts. They never compare values, score fraud, or decide coverage.</p>
            """,
        )
    )

    # ---- PAGE 7: STEP 3 EVIDENCESTORE & BLIND WALL ----
    pages.append(
        page_shell(
            7,
            "#d97706",
            "STAGE 3 · THE CORE ARCHITECTURAL BOUNDARY",
            "Step 3: The EvidenceStore and the Blind Wall",
            f"""
            <h2 class="sec-h2">Anatomy of One Schema-Validated Evidence Card</h2>
            <div class="box box-amber" style="max-width: 520px; margin: 0 auto 8px; padding: 12px 18px;">
              <table class="card-kv">
                <tr><td class="c-amber"><strong>evidence_id</strong></td><td class="mono-inline">ev-pdf-estimate-amount</td></tr>
                <tr><td class="c-amber"><strong>claim</strong></td><td>Repair estimate total is 1850 EUR.</td></tr>
                <tr><td class="c-amber"><strong>attributes</strong></td><td class="mono-inline">{{"amount": 1850.0, "currency": "EUR"}}</td></tr>
                <tr><td class="c-amber"><strong>source_type</strong></td><td class="mono-inline">pdf</td></tr>
                <tr><td class="c-amber"><strong>source_ref</strong></td><td class="mono-inline">sample-claim/repair-estimate.txt</td></tr>
                <tr><td class="c-amber"><strong>confidence</strong></td><td class="mono-inline">0.90</td></tr>
              </table>
            </div>

            <h2 class="sec-h2" style="margin-top: 10px;">The Blind Wall (Enforced by 4 Automated Tests)</h2>
            <div class="wall-wrap">
              <div class="box box-blue wall-side">
                <div class="box-title c-blue" style="text-align:center;">RAW-FILE SIDE</div>
                <div class="row-around" style="margin: 10px 0 8px;">
                  {svg_doc("form", "#2563eb", 66)}
                  {svg_doc("quote", "#d97706", 66)}
                </div>
                <div style="text-align:center;">{svg_car(damaged=True, width=136)}</div>
                <div class="small-muted" style="text-align:center; margin-top:6px;">Only <span class="mono-inline">src/agents/</span> &amp; <span class="mono-inline">input_validation.py</span> open claim files</div>
              </div>

              <div class="wall-bricks">{svg_brick_wall()}</div>

              <div class="box box-purple wall-side">
                <div class="box-title c-purple" style="text-align:center;">BLIND COURTROOM SIDE</div>
                <div class="box box-amber" style="margin: 18px 8px 12px; text-align:center; padding: 14px;">
                  <div class="mono-inline" style="font-size:13px; font-weight:700;">EvidenceStore (ev-* cards)</div>
                  <div class="small-muted" style="margin-top:4px;">+ Retrieved Clauses (C-01..C-05)</div>
                </div>
                <div style="text-align:center;">{svg_person("#7c3aed", "", blindfolded=True, size=42)}</div>
                <div class="small-muted" style="text-align:center; margin-top:6px;">No raw files, no paths, no raw text</div>
              </div>
            </div>
            <div class="center-stack" style="margin: 4px 0 10px;">
              <div class="c-amber" style="font-weight:700; font-size:12px;">────────────── only validated cards cross ──────────────►</div>
            </div>

            <div class="grid-2">
              <div class="box box-amber">
                <div class="box-title c-amber">Self-Validating Container</div>
                <p>Validated with Pydantic v2 (<span class="mono-inline">extra="forbid"</span>) and Draft 2020-12 JSON Schema (<span class="mono-inline">contracts/evidence-store.schema.json</span>). Duplicate IDs halt safely (<span class="mono-inline">failed_safe</span>); specialist errors are preserved inside <span class="mono-inline">consistency.issues</span>.</p>
              </div>
              <div class="box box-purple">
                <div class="box-title c-purple">How Blindness Is Proved</div>
                <p>(1) Static AST test on <span class="mono-inline">src/arbiter/</span>, (2) repo-wide grep I/O boundary test, (3) runtime disk-blocked <span class="mono-inline">PermissionError</span> test, and (4) orchestrator argument spy verifying only <span class="mono-inline">(EvidenceStore, clauses)</span> are passed.</p>
              </div>
            </div>
            """,
        )
    )

    # ---- PAGE 8: STEP 4A FRAUD SIGNALS ----
    pages.append(
        page_shell(
            8,
            "#ea580c",
            "STAGE 4A · BLIND FRAUD RISK AGGREGATION",
            "Step 4a: The Detective (Noisy-OR Scoring)",
            f"""
            <div class="intro-icon-row">
              {svg_person("#ea580c", "", size=38)}
              <p style="margin:0;">The fraud aggregator reads strictly <span class="mono-inline">ev-*</span> cards and evaluates four independent discrepancy signals. Severity weights are <strong>expert priors</strong> (not learned from real insurer data). Every signal is a <strong>review signal, never proof of fraud</strong>.</p>
            </div>

            <table class="clean-table compact-table" style="margin-top: 8px;">
              <thead><tr><th>Signal / Condition</th><th style="width:26%;">Example</th><th style="width:16%;">Weight</th></tr></thead>
              <tbody>
                <tr><td><strong>AMOUNT_MISMATCH</strong> — symmetric ratio &lt; 1.25×</td><td>100 / 120 EUR</td><td>0.00</td></tr>
                <tr><td><strong>AMOUNT_MISMATCH</strong> — moderate gap [1.25×, 2.0×)</td><td>3100 / 1850 EUR</td><td><strong>0.20</strong></td></tr>
                <tr><td><strong>AMOUNT_MISMATCH</strong> — large gap [2.0×, 4.0×)</td><td>5000 / 2000 EUR</td><td><strong>0.55</strong></td></tr>
                <tr><td><strong>AMOUNT_MISMATCH</strong> — very large gap ≥ 4.0×</td><td>9800 / 1850 EUR</td><td><strong>0.75</strong></td></tr>
                <tr><td><strong>ESTIMATE_BEFORE_INCIDENT</strong> — quote predates crash</td><td>18 Nov vs 25 Nov</td><td><strong>0.35</strong></td></tr>
                <tr><td><strong>DECLARATION_DATE_ORDER</strong> — declared before crash</td><td>impossible order</td><td><strong>0.55</strong></td></tr>
                <tr><td><strong>DECLARATION_DELAY</strong> — declared &gt; 30 days late</td><td>late filing</td><td><strong>0.20</strong></td></tr>
                <tr><td><strong>Missing document</strong> (Clause C-03)</td><td>no repair quote</td><td><strong>never scored</strong></td></tr>
              </tbody>
            </table>

            <h2 class="sec-h2" style="margin-top: 10px;">Combining Independent Signals: Noisy-OR Formula</h2>
            <p class="small-muted" style="margin: 0 0 6px;">Formula: <span class="mono-inline">score = 1 − ∏(1 − w_i)</span> — bounded in <span class="mono-inline">[0.0, 1.0]</span>. Worked example on <span class="mono-inline">CLM-SYN-003</span>:</p>
            <div class="sieve-row">
              <div class="box box-green center-box sieve-box"><div class="small-muted">Start (clean)</div><div class="big-num c-green">1.00</div></div>
              <div class="h-arr">→</div>
              <div class="box box-amber center-box sieve-box"><div class="small-muted">× (1 − 0.75)</div><div class="big-num c-amber">0.25</div></div>
              <div class="h-arr">→</div>
              <div class="box box-orange center-box sieve-box"><div class="small-muted">× (1 − 0.35)</div><div class="big-num c-orange">0.1625</div></div>
              <div class="h-arr">→</div>
              <div class="box box-red center-box sieve-box"><div class="small-muted">1 − 0.1625</div><div class="big-num c-red">0.8375</div></div>
            </div>

            <h2 class="sec-h2" style="margin-top: 10px;">The Risk Thermometer (Thresholds: 0.20 Watch · 0.50 Review)</h2>
            <div class="thermo-wrap">
              <div class="thermo-pins">
                <span style="left:1%;"><strong>001: 0.00</strong><br/>▼</span>
                <span style="left:48%;"><strong>004: 0.48</strong><br/>▼</span>
                <span style="left:83.75%;"><strong>003: 0.84</strong><br/>▼</span>
              </div>
              <div class="thermo-bar">
                <div style="width:20%; background:#16a34a;">low</div>
                <div style="width:30%; background:#d97706;">watch</div>
                <div style="width:50%; background:#dc2626;">fraud review</div>
              </div>
              <div class="thermo-axis">
                <span style="left:0%;">0.00</span>
                <span style="left:20%;">0.20</span>
                <span style="left:50%;">0.50</span>
                <span style="left:100%; transform:translateX(-100%);">1.00</span>
              </div>
            </div>

            <div class="callout callout-amber" style="margin-top: 10px;">
              <div class="callout-badge" style="background:#d97706;">!</div>
              <div><strong>Thin margin note:</strong> a single date anomaly (0.35) stays in the <em>watch</em> zone; fraud review requires corroboration. On <span class="mono-inline">CLM-SYN-004</span>, 0.20 + 0.35 yields <strong>0.48</strong> — only 0.02 below 0.50.</div>
            </div>
            """,
        )
    )

    # ---- PAGE 9: STEP 4B CONSISTENCY & CROSS-MODAL ----
    pages.append(
        page_shell(
            9,
            "#ea580c",
            "STAGE 4B · CONSISTENCY & CROSS-MODAL AUDIT",
            "Step 4b: The Fact Checker",
            f"""
            <div class="status-list">
              <div class="status-row">
                <div class="circle-badge" style="background:#16a34a;">✓</div>
                <div class="box box-green" style="flex:1;"><div class="box-title c-green">consistent</div><p>All extracted cards agree, policy dates cover the incident, and no attachments or specialist checks failed.</p></div>
              </div>
              <div class="status-row">
                <div class="circle-badge" style="background:#64748b;">?</div>
                <div class="box box-slate" style="flex:1;"><div class="box-title c-slate">ambiguous</div><p>Missing quote or image, degraded specialist extraction, or a cross-modal mismatch (<span class="mono-inline">X1</span>/<span class="mono-inline">X2</span>) → routes safely to human review.</p></div>
              </div>
              <div class="status-row">
                <div class="circle-badge" style="background:#dc2626;">✗</div>
                <div class="box box-red" style="flex:1;"><div class="box-title c-red">inconsistent</div><p>Material contradiction: fraud risk score ≥ 0.50, or incident date falls outside the policy <span class="mono-inline">[effective_from, effective_to]</span> window.</p></div>
              </div>
            </div>

            <h2 class="sec-h2" style="margin-top: 14px;">Cross-Modal Consistency Checks (Image Cards vs. Form Cards)</h2>
            <div class="box box-blue" style="margin-bottom: 10px;">
              <div class="box-title c-blue" style="margin-bottom:8px;">X1_INTACT_VS_COLLISION — Collision declared, but every parsed image is intact</div>
              <div class="xmodal-row">
                <div class="box box-blue" style="flex:1; background:#ffffff;"><strong>Form card</strong><br/>"Collision declared" (<span class="mono-inline">ev-form-incident-type</span>)</div>
                <div class="neq-sign">≠</div>
                <div class="center-stack" style="flex:1;">{svg_car(damaged=False, width=155)}<div class="small-muted">every parsed image is intact</div></div>
              </div>
            </div>

            <div class="box box-blue" style="margin-bottom: 10px;">
              <div class="box-title c-blue" style="margin-bottom:8px;">X2_ZONE_MISMATCH — Damaged image zone conflicts with described impact zone</div>
              <div class="xmodal-row">
                <div class="box box-blue" style="flex:1; background:#ffffff;"><strong>Form description (EN/FR)</strong><br/>"Hit on the front bumper." → <span class="mono-inline">front_bumper</span></div>
                <div class="neq-sign">≠</div>
                <div class="center-stack" style="flex:1;">{svg_car(damaged=True, width=155)}<div class="small-muted">damaged image shows <span class="mono-inline">left_side</span></div></div>
              </div>
            </div>

            <div class="callout callout-amber">
              <div class="callout-badge" style="background:#d97706;">!</div>
              <div><strong>Non-accusatory invariant:</strong> <span class="mono-inline">X1</span> and <span class="mono-inline">X2</span> only emit <span class="mono-inline">ambiguous</span> issues for human review — they never add fraud points and never downgrade an <span class="mono-inline">inconsistent</span> status. If no body zone is named, <span class="mono-inline">X2</span> is not evaluated.</div>
            </div>
            """,
        )
    )

    # ---- PAGE 10: STEP 5 CLAUSE RETRIEVAL ----
    ret_rows = [
        ("Card says collision (or collision coverage present)", "C-01", "Collision damage", "box-green", "c-green"),
        ("Card says incident_type = mechanical_failure", "C-02", "Exclusion", "box-red", "c-red"),
        ("Missing file, missing estimate total, or X1 / X2 issue", "C-03", "Evidence requirement", "box-slate", "c-slate"),
        ("Fraud risk ≥ 0.50, fraud signals present, or inconsistent", "C-04", "Fraud review", "box-orange", "c-orange"),
        ("Estimate amount + deductible &gt; 0 (non-mechanical)", "C-05", "Deductible", "box-blue", "c-blue"),
    ]
    ret_html = "".join(
        f"""<div class="ret-row">
          <div class="box box-amber ret-left">{left}</div>
          <div class="h-arr">──►</div>
          <div class="box {bcls} ret-right"><span class="big-clause {tcls}">{cid}</span><span>{cname}</span></div>
        </div>"""
        for left, cid, cname, bcls, tcls in ret_rows
    )
    pages.append(
        page_shell(
            10,
            "#16a34a",
            "STAGE 5 · CANDIDATE CLAUSE RETRIEVAL",
            "Step 5: The Librarian",
            f"""
            <div class="center-stack" style="margin: 2px 0 12px;">
              {svg_person("#16a34a", "", size=36)}
              <div class="bold-caption">Evidence cards in, candidate clauses out — every clause carries its triggering evidence IDs</div>
            </div>
            {ret_html}
            <div class="callout callout-green" style="margin-top: 14px;">
              <div class="callout-badge" style="background:#16a34a;">!</div>
              <div><strong>Candidate set only:</strong> retrieval returns every potentially relevant clause (starter synthetic set: <strong>recall 1.00</strong>, <strong>precision 0.67</strong>). The blind arbiter decides final priority — for example, <span class="mono-inline">C-02</span> exclusion takes precedence over <span class="mono-inline">C-03</span> on a mechanical failure.</div>
            </div>
            """,
        )
    )

    # ---- PAGE 11: STEP 6 BLIND ARBITER ----
    rules = [
        ("R1", "Fraud risk score ≥ 0.50?", "FRAUD REVIEW", "box-orange", "c-orange", "#ea580c"),
        ("R2", "Consistency status is inconsistent (e.g. outside policy dates)?", "HUMAN REVIEW", "box-slate", "c-slate", "#64748b"),
        ("R3", "Mechanical failure AND Clause C-02 retrieved?", "NOT COVERED", "box-red", "c-red", "#dc2626"),
        ("R4", "Missing, degraded, or ambiguous evidence (incl. X1 / X2)?", "HUMAN REVIEW", "box-slate", "c-slate", "#64748b"),
        ("R5", "Collision that passes every strict automatic-payout bar?", "COVERED", "box-green", "c-green", "#16a34a"),
        ("R6", "Collision failing watch-band, policy-period, or confidence bar?", "HUMAN REVIEW", "box-slate", "c-slate", "#64748b"),
        ("R7", "Fail-safe catch-all for any remaining case", "HUMAN REVIEW", "box-slate", "c-slate", "#64748b"),
    ]
    rule_html = "".join(
        f"""<div class="rule-row">
          <div class="rule-badge">{rid}</div>
          <div class="box box-purple rule-cond">{cond}</div>
          <div class="rule-yes" style="color:{acol};">yes ─►</div>
          <div class="box {bcls} rule-out {tcls}"><strong>{out}</strong></div>
        </div>"""
        for rid, cond, out, bcls, tcls, acol in rules
    )
    pages.append(
        page_shell(
            11,
            "#7c3aed",
            "STAGE 6 · SEVEN PRIORITY RULES (FIRST MATCH WINS)",
            "Step 6: The Blindfolded Judge",
            f"""
            <div class="rule-stack">{rule_html}</div>
            <div class="grid-2" style="margin-top: 12px;">
              <div class="box box-green">
                <div class="box-title c-green">R5 Strict Payout Bars (ALL required)</div>
                <ul class="tight-ul">
                  <li>✓ <span class="mono-inline">C-01</span> retrieved &amp; collision incident</li>
                  <li>✓ Consistency status is <span class="mono-inline">consistent</span></li>
                  <li>✓ Repair estimate amount exists</li>
                  <li>✓ Incident date inside verified <span class="mono-inline">[effective_from, effective_to]</span></li>
                  <li>✓ Fraud risk score &lt; 0.20 (low band)</li>
                  <li>✓ Cited confidence ≥ 0.80 (<span class="mono-inline">CONFIDENCE_MIN_AUTOMATIC</span>)</li>
                </ul>
              </div>
              <div class="box box-red">
                <div class="box-title c-red">Conservative Order &amp; R3 Safeguard</div>
                <p><strong>R1/R2 before R3:</strong> even a mechanical failure escalates to fraud review if risk ≥ 0.50.</p>
                <p style="margin-top:6px;"><strong>R3 exception:</strong> if the policy coverage list explicitly includes mechanical failure, <span class="mono-inline">R3</span> routes to <span class="mono-inline">human_review</span> instead of denying automatically.</p>
              </div>
            </div>
            """,
        )
    )

    # ---- PAGE 12: STEP 7 CITATION GATE & STEP 8 PACKAGING ----
    pages.append(
        page_shell(
            12,
            "#dc2626",
            "STAGES 7 & 8 · CITATION GATE & FINAL PACKAGING",
            "Step 7: The Hall Monitor & Confidence Floor",
            """
            <p style="margin:0 0 8px;">Before any draft verdict leaves VeriClaim, <span class="mono-inline">validate_decision_citations()</span> audits every proof reference across two strict namespaces (<span class="mono-inline">^ev-[a-z0-9-]+$</span> and <span class="mono-inline">^C-[0-9]{2}$</span>):</p>

            <div class="gate-grid">
              <div class="box box-purple">
                <div class="box-title c-purple">Arbiter Draft</div>
                <p class="mono-sm">decision: covered<br/>citations: [ev-..., C-01, C-05]</p>
              </div>
              <div class="h-arr">──►</div>
              <div class="box box-red">
                <ul class="tight-ul">
                  <li>✓ Non-empty &amp; no duplicates</li>
                  <li>✓ Every <span class="mono-inline">ev-*</span> exists in store</li>
                  <li>✓ Every <span class="mono-inline">C-*</span> exists in contract</li>
                  <li>✓ Every <span class="mono-inline">C-*</span> was retrieved</li>
                  <li>✓ Covered/not_covered cites both</li>
                </ul>
              </div>
              <div class="h-arr">──►</div>
              <div class="stack-sm" style="flex:1;">
                <div class="box box-green"><div class="box-title c-green">All valid → Released</div><p>Decision accepted (<span class="mono-inline">accepted=True</span>).</p></div>
                <div class="box box-red"><div class="box-title c-red">Invalid → Rejected</div><p>e.g. <span class="mono-inline">ev-fake</span> or <span class="mono-inline">C-99</span>; kept in <span class="mono-inline">rejected_decision</span> for audit.</p></div>
              </div>
            </div>

            <div class="box box-slate" style="margin: 8px 0 12px;">
              <div class="box-title c-slate">Validated Fail-Safe Fallback</div>
              <p>When a draft fails the gate, VeriClaim constructs a <span class="mono-inline">human_review</span> fallback using only relevant valid citations and re-validates it. If no valid citation survives, <span class="mono-inline">decision=None</span> (<span class="mono-inline">failed_safe</span>) — never an arbitrary citation.</p>
            </div>

            <h2 class="sec-h2">Decision Confidence: Weakest-Link Chain (Not a Probability)</h2>
            <div class="chain-row">
              <div class="chain-link chain-green"><strong>1.00</strong><span>form card</span></div>
              <div class="chain-link chain-green"><strong>1.00</strong><span>form card</span></div>
              <div class="chain-link chain-amber"><strong>0.90</strong><span>quote card</span></div>
              <div class="chain-link chain-green"><strong>1.00</strong><span>clause</span></div>
              <div class="chain-eq c-amber">= 0.90</div>
            </div>
            <p class="small-muted" style="margin: 4px 0 10px;">Confidence is deterministically the <strong>minimum confidence of the cited evidence</strong> (clauses count as 1.00) — an evidence-quality floor, <em>not</em> a calibrated probability of correctness.</p>

            <h2 class="sec-h2">Stage 8: Final Pipeline Statuses (<span class="mono-inline">PipelineResult</span>)</h2>
            <table class="clean-table compact-table">
              <thead><tr><th>Outcome</th><th>Status</th><th>Manual Handling?</th></tr></thead>
              <tbody>
                <tr><td>Automatic payout or exclusion</td><td class="mono-inline">decided</td><td>No</td></tr>
                <tr><td>Adjuster review required (R2, R4, R6, R7)</td><td class="mono-inline">human_review</td><td>Yes</td></tr>
                <tr><td>Fraud investigator review required (R1)</td><td class="mono-inline">fraud_review</td><td>Yes</td></tr>
                <tr><td>Dossier rejected at input validation</td><td class="mono-inline">rejected</td><td>Yes</td></tr>
                <tr><td>Internal error or unrecoverable citation failure</td><td class="mono-inline">failed_safe</td><td>Yes</td></tr>
              </tbody>
            </table>
            """,
        )
    )

    # ---- PAGE 13: CASE STUDY 1 (CLM-SYN-001) ----
    pages.append(
        page_shell(
            13,
            "#16a34a",
            "CASE WALKTHROUGH 1 · CLAIM CLM-SYN-001",
            "Story 1: A Clean Automatic Coverage Decision",
            f"""
            <div class="center-stack" style="margin: 4px 0 10px;">
              {svg_car(damaged=True, width=190)}
              <div class="bold-caption">"Lateral impact while parking." · Incident date: 2026-11-17 · Policy POL-SYN-AUTO-001 (2026)</div>
            </div>

            <div class="grid-2" style="gap: 10px;">
              <div class="box box-slate"><div class="box-title c-slate">1. Input Validator</div><p>Both declared attachments exist inside <span class="mono-inline">allowed_root</span> and pass schema/size checks.</p></div>
              <div class="box box-blue"><div class="box-title c-blue">2. Modality Specialists</div><p>18 cards emitted: Form 1850 EUR (9), Quote 1850 EUR dated 2026-11-18 (5), Image <span class="mono-inline">left_side</span> damaged (4).</p></div>
              <div class="box box-orange"><div class="box-title c-orange">3. Fraud &amp; Consistency</div><p>0 fraud signals (risk <strong>0.0000</strong>). Incident inside 2026 policy; <span class="mono-inline">lateral</span> matches <span class="mono-inline">left_side</span> → <strong>consistent</strong>.</p></div>
              <div class="box box-green"><div class="box-title c-green">4. Clause Retrieval</div><p>Retrieved <span class="mono-inline">C-01</span> (collision damage) and <span class="mono-inline">C-05</span> (deductible).</p></div>
              <div class="box box-purple"><div class="box-title c-purple">5. Blind Arbiter (Rule R5)</div><p>Passes all 6 strict payout bars (consistent, risk &lt; 0.20, confidence 0.90 ≥ 0.80, policy period verified).</p></div>
              <div class="box box-red"><div class="box-title c-red">6. Citation Gate</div><p>All 4 evidence IDs and 2 clauses verified (<span class="mono-inline">accepted=True</span>). Released automatically.</p></div>
            </div>

            <h2 class="sec-h2" style="margin-top: 12px;">Eligible Payout Calculation (Clause C-05)</h2>
            <div class="money-row">
              <div class="box box-blue center-box money-box"><div class="big-num c-blue">1,850 EUR</div><div class="small-muted">repair estimate</div></div>
              <div class="money-op">−</div>
              <div class="box box-red center-box money-box"><div class="big-num c-red">300 EUR</div><div class="small-muted">policy deductible</div></div>
              <div class="money-op">=</div>
              <div class="box box-green center-box money-box"><div class="big-num c-green">1,550 EUR</div><div class="small-muted">eligible amount</div></div>
            </div>

            <pre class="code-box" style="margin-top: 10px;">"decision": "covered",  "route": "automatic",  "fired_rule": "R5",
"fraud_score": 0.0,  "eligible_amount_eur": 1550.0,  "confidence": 0.9,
"citations": ["ev-form-incident-date", "ev-form-policy-id",
  "ev-pdf-estimate-amount", "ev-form-policy-deductible", "C-01", "C-05"]</pre>
            """,
        )
    )

    # ---- PAGE 14: CASE STUDY 2 (CLM-SYN-003) ----
    pages.append(
        page_shell(
            14,
            "#ea580c",
            "CASE WALKTHROUGH 2 · CLAIM CLM-SYN-003",
            "Story 2: Contradicting Numbers and Dates",
            """
            <div class="grid-2" style="margin-bottom: 10px;">
              <div class="box box-blue">
                <div class="box-title c-blue">Driver's Form (<span class="mono-inline">ev-form-*</span>)</div>
                <p>Incident date: <strong>2026-11-25</strong><br/>Declared damage: <strong>9,800 EUR</strong><br/>Deductible: 750 EUR</p>
              </div>
              <div class="box box-amber">
                <div class="box-title c-amber">Garage Repair Quote (<span class="mono-inline">ev-pdf-*</span>)</div>
                <p>Estimate date: <strong>2026-11-18</strong><br/>Estimate total TTC: <strong>1,850 EUR</strong><br/>Zone: Left front area</p>
              </div>
            </div>

            <div class="subpanel">
              <div class="bold-caption" style="margin-bottom: 6px;">Discrepancy 1 — Declared Amount vs. Repair Quote (EUR)</div>
              <div class="bar-row"><span class="bar-lbl">Form</span><div class="bar-track"><div class="bar-fill" style="width:94%; background:#2563eb;"></div></div><span class="mono-sm">9,800</span></div>
              <div class="bar-row"><span class="bar-lbl">Quote</span><div class="bar-track"><div class="bar-fill" style="width:18%; background:#d97706;"></div></div><span class="mono-sm">1,850</span></div>
              <div class="c-red" style="text-align:center; font-weight:700; font-size:12px; margin-top:4px;">9800 / 1850 = 5.30× ratio (≥ 4.0×) → AMOUNT_MISMATCH weight 0.75</div>
            </div>

            <div class="subpanel" style="margin-top: 8px;">
              <div class="bold-caption" style="margin-bottom: 8px;">Discrepancy 2 — Quote Written Before the Incident</div>
              <div class="timeline-box">
                <div class="tl-line"></div>
                <div class="tl-dot" style="left:22%; background:#d97706;">
                  <span class="tl-top c-amber">18 Nov</span><span class="tl-bot">quote written</span>
                </div>
                <div class="tl-dot" style="left:76%; background:#dc2626;">
                  <span class="tl-top c-red">25 Nov</span><span class="tl-bot">crash declared</span>
                </div>
              </div>
              <div class="c-red" style="text-align:center; font-weight:700; font-size:12px; margin-top:26px;">Estimate precedes incident by 7 days → ESTIMATE_BEFORE_INCIDENT weight 0.35</div>
            </div>

            <div class="pipe-mini" style="margin-top: 10px;">
              <div class="box box-orange"><strong>Detective:</strong> Noisy-OR combines 0.75 and 0.35 → risk score <strong>0.8375</strong> (≥ 0.50).</div>
              <div class="mini-arrow">↓</div>
              <div class="box box-slate"><strong>Fact Checker:</strong> Marks consistency <strong>inconsistent</strong> citing all 4 discrepancy cards.</div>
              <div class="mini-arrow">↓</div>
              <div class="box box-green"><strong>Librarian:</strong> Retrieves candidate clauses <span class="mono-inline">C-01</span>, <span class="mono-inline">C-04</span>, <span class="mono-inline">C-05</span>.</div>
              <div class="mini-arrow">↓</div>
              <div class="box box-purple"><strong>Blind Judge:</strong> Rule <strong>R1</strong> fires; cites <span class="mono-inline">C-01</span>, <span class="mono-inline">C-04</span> + 4 evidence cards (<span class="mono-inline">C-05</span> omitted since no payout).</div>
            </div>

            <div class="box box-orange" style="margin-top: 10px;">
              <div class="box-title c-orange">Final Verdict: undetermined / fraud_review (confidence 0.90, accepted=True)</div>
              <p>Escalated to a human fraud investigator. The explanation states verbatim: <em>"This score is a review signal, not proof of fraud."</em></p>
            </div>
            """,
        )
    )

    # ---- PAGE 15: FOUR STARTER CLAIMS SIDE BY SIDE ----
    pages.append(
        page_shell(
            15,
            "#2563eb",
            "STARTER SYNTHETIC PACK · SIDE BY SIDE",
            "Four Claims, Four Verified Outcomes",
            f"""
            <div class="case-card box box-green">
              <div class="case-left">
                <div class="box-title c-green">CLM-SYN-001 — Clean Collision</div>
                <p>Collision 1850 EUR · Quote 1850 EUR · Left-side damaged SVG.</p>
                <p class="small-muted">Risk: <strong>0.0000</strong> (consistent) · Rule: <strong>R5</strong> · Confidence: <strong>0.90</strong> · Citations: <span class="mono-inline">4 ev-* + C-01, C-05</span></p>
              </div>
              <div class="case-right">{svg_car(damaged=True, width=130)}<div class="outcome-pill c-green" style="border-color:#16a34a;">COVERED · 1,550 EUR</div></div>
            </div>

            <div class="case-card box box-slate">
              <div class="case-left">
                <div class="box-title c-slate">CLM-SYN-002 — Missing Quote &amp; Intact Image</div>
                <p>Collision 4200 EUR · No repair estimate · Intact front-bumper SVG (<span class="mono-inline">X1</span>).</p>
                <p class="small-muted">Risk: <strong>0.0000</strong> (ambiguous) · Rule: <strong>R4</strong> · Confidence: <strong>0.70</strong> · Missing proof is not fraud (<span class="mono-inline">C-03</span>).</p>
              </div>
              <div class="case-right">{svg_car(damaged=False, width=130)}<div class="outcome-pill c-slate" style="border-color:#64748b;">HUMAN REVIEW</div></div>
            </div>

            <div class="case-card box box-orange">
              <div class="case-left">
                <div class="box-title c-orange">CLM-SYN-003 — Strong Amount &amp; Date Contradictions</div>
                <p>Collision 9800 EUR · Quote 1850 EUR (5.30×) dated 7 days before crash.</p>
                <p class="small-muted">Risk: <strong>0.8375</strong> (inconsistent) · Rule: <strong>R1</strong> · Confidence: <strong>0.90</strong> · Citations: <span class="mono-inline">4 ev-* + C-01, C-04</span></p>
              </div>
              <div class="case-right">{svg_car(damaged=True, width=130)}<div class="outcome-pill c-orange" style="border-color:#ea580c;">FRAUD REVIEW</div></div>
            </div>

            <div class="case-card box box-red">
              <div class="case-left">
                <div class="box-title c-red">CLM-SYN-004 — Excluded Mechanical Failure</div>
                <p>Engine failure 3100 EUR · Quote 1850 EUR (10 days early) · No image.</p>
                <p class="small-muted">Risk: <strong>0.4800</strong> (ambiguous, below 0.50) · Rule: <strong>R3</strong> · Confidence: <strong>1.00</strong> · <span class="mono-inline">C-02</span> exclusion precedes <span class="mono-inline">R4</span>.</p>
              </div>
              <div class="case-right"><div class="circle-q">?</div><div class="outcome-pill c-red" style="border-color:#dc2626;">NOT COVERED</div></div>
            </div>

            <p class="foot-note" style="margin-top: 8px;">All 4 starter synthetic claims match <span class="mono-inline">expected-results.json</span> (4/4 exact decision and route match; verified in <span class="mono-inline">results/summary.md</span>).</p>
            """,
        )
    )

    # ---- PAGE 16: FAILURE HANDLING ----
    fail_rows = [
        ("Malformed JSON, path traversal, or all attachments missing", "Stopped at Stage 1 (validate). No decision fabricated; flagged for manual handling.", "rejected", "box-red", "c-red"),
        ("A specialist raises an unexpected runtime exception", "Retried once for transient OSError; otherwise converted to extraction_failed and continued.", "human_review", "box-slate", "c-slate"),
        ("Binary garbage quote, real .png/.jpg photo, or unsafe SVG", "Specialist reports low_quality or extraction_failed cleanly without crashing.", "human_review", "box-slate", "c-slate"),
        ("Duplicate evidence_id or corrupt contract clause file", "Caught by EvidenceStore builder or orchestrator; pipeline halts cleanly.", "failed_safe", "box-orange", "c-orange"),
        ("Arbiter draft cites an invented or unretrieved ID", "Citation gate rejects draft (kept for audit) and emits a validated fail-safe.", "human_review / failed_safe", "box-purple", "c-purple"),
    ]
    fail_html = "".join(
        f"""<div class="fail-row">
          <div class="circle-badge" style="background:#dc2626;">✗</div>
          <div class="box box-slate fail-left"><strong>{cause}</strong></div>
          <div class="h-arr">─►</div>
          <div class="box {bcls} fail-right"><div>{effect}</div><div class="mono-sm {tcls}" style="font-weight:700; margin-top:4px;">{status}</div></div>
        </div>"""
        for cause, effect, status, bcls, tcls in fail_rows
    )
    pages.append(
        page_shell(
            16,
            "#dc2626",
            "RESILIENCE & DEGRADED SCENARIOS",
            "When Things Go Wrong: Safe Degradation",
            f"""
            {fail_html}
            <div class="box box-red" style="margin-top: 12px;">
              <div class="box-title c-red">Security Note: Blocking Unsafe SVGs (XXE / Entity Expansion)</div>
              <p>An SVG drawing is XML text. Hidden <span class="mono-inline">&lt;!DOCTYPE&gt;</span> or <span class="mono-inline">&lt;!ENTITY&gt;</span> declarations can attempt local file reads or memory-exhaustion attacks. <span class="mono-inline">image_agent</span> enforces a 2 MiB <span class="mono-inline">stat</span> limit and rejects <span class="mono-inline">&lt;!doctype</span>/<span class="mono-inline">&lt;!entity</span> case-insensitively on raw bytes <strong>before</strong> XML parsing.</p>
            </div>
            <p class="foot-note" style="margin-top: 8px;">Verified across all <strong>13 degraded scenarios</strong> (<span class="mono-inline">make degraded</span> → <span class="mono-inline">results/degraded/summary.md</span>) and <strong>109/109</strong> combined evaluation cases with zero uncaught crashes.</p>
            """,
        )
    )

    # ---- PAGE 17: CODE MAP & MODIFICATIONS TO STARTER PROJECT ----
    pages.append(
        page_shell(
            17,
            "#1e293b",
            "5 & 6. STACK, CODE MAP & STARTER MODIFICATIONS",
            "Where Everything Lives in the Repository",
            """
            <div class="box box-slate" style="text-align:center; padding:8px; margin-bottom:8px;">
              <strong><span class="mono-inline">run_claim()</span> in <span class="mono-inline">src/orchestrator.py</span> coordinates every stage below · 100% deterministic Python 3.10+ (zero LLMs / zero external APIs)</strong>
            </div>

            <table class="clean-table compact-table">
              <thead><tr><th>Module Group</th><th>Key Files &amp; Entrypoints</th><th>Role</th></tr></thead>
              <tbody>
                <tr><td><strong>Schema &amp; Errors</strong></td><td class="mono-sm">src/evidence_store.py, src/errors.py</td><td>Strict Pydantic v2 EvidenceStore &amp; 5 ErrorStates</td></tr>
                <tr><td><strong>Input Validation</strong></td><td class="mono-sm">src/input_validation.py</td><td>Dual-shape ClaimInput normalizer &amp; path safety</td></tr>
                <tr><td><strong>Specialists</strong></td><td class="mono-sm">src/agents/{form,document,image}_agent.py</td><td>Only raw-file readers (JSON, regex quote, SVG)</td></tr>
                <tr><td><strong>Store Builder</strong></td><td class="mono-sm">src/evidence_builder.py</td><td>Assembles cards, rejects duplicate IDs</td></tr>
                <tr><td><strong>Fraud &amp; Consistency</strong></td><td class="mono-sm">src/fraud/*, src/consistency/{auditor,zones}.py</td><td>Blind Noisy-OR risk score, policy dates, X1/X2</td></tr>
                <tr><td><strong>Contracts &amp; Gate</strong></td><td class="mono-sm">src/contract/*, src/citations.py</td><td>Clause parser (C-01..C-05), retrieval, citation check</td></tr>
                <tr><td><strong>Blind Arbiter</strong></td><td class="mono-sm">src/arbiter/{arbiter,gate,metrics}.py</td><td>Priority rules R1–R7 &amp; validated fail-safe gate</td></tr>
                <tr><td><strong>Orchestrator &amp; CLI</strong></td><td class="mono-sm">src/orchestrator.py, run_cli.py, results_writer.py</td><td>7-stage trace, 13 degraded tests, leak-safe writer</td></tr>
                <tr><td><strong>Evaluation</strong></td><td class="mono-sm">evaluation/{io,generator}.py, src/evaluation/*</td><td>Pre-committed Set T generator, SHA-256 &amp; metrics</td></tr>
                <tr><td><strong>Offline Demo UI</strong></td><td class="mono-sm">src/ui/server.py, ui_assets/static/*</td><td>Stdlib 127.0.0.1 server + 5-step single-screen UI</td></tr>
              </tbody>
            </table>

            <h2 class="sec-h2" style="margin-top: 10px;">How Data Transforms Across the Pipeline</h2>
            <div class="shape-grid">
              <div class="box box-blue center-box mono-sm">Raw Files</div><div class="h-arr">→</div>
              <div class="box box-blue center-box mono-sm">ValidationResult</div><div class="h-arr">→</div>
              <div class="box box-blue center-box mono-sm">list[AgentResult]</div>
              <div class="box box-amber center-box mono-sm">EvidenceStore</div><div class="h-arr">→</div>
              <div class="box box-amber center-box mono-sm">Enriched Store</div><div class="h-arr">→</div>
              <div class="box box-green center-box mono-sm">list[RetrievedClause]</div>
              <div class="box box-purple center-box mono-sm">ArbiterDraft</div><div class="h-arr">→</div>
              <div class="box box-red center-box mono-sm">ArbiterOutcome</div><div class="h-arr">→</div>
              <div class="box box-slate center-box mono-sm">PipelineResult</div>
            </div>

            <p class="foot-note" style="margin-top: 8px;"><strong>Starter-kit delta:</strong> Starter repo contained only specification Markdown, <span class="mono-inline">contracts/</span>, and <span class="mono-inline">data/</span> (all left untouched). We added 40+ Python/UI/test modules, <span class="mono-inline">pyproject.toml</span> (<span class="mono-inline">pydantic&gt;=2,&lt;3</span>; dev: <span class="mono-inline">pytest</span>, <span class="mono-inline">jsonschema</span>), <span class="mono-inline">uv.lock</span>, <span class="mono-inline">Makefile</span>, and 174 automated tests.</p>
            """,
        )
    )

    # ---- PAGE 18: EXPERIMENTAL PROTOCOL (SECTION 7) ----
    pages.append(
        page_shell(
            18,
            "#2563eb",
            "7. TEST CASES & EXPERIMENTAL PROTOCOL",
            "Honest Separation: Set D vs. Pre-Committed Set T",
            """
            <div class="grid-2" style="margin-bottom: 10px;">
              <div class="box box-slate">
                <div class="box-title c-slate">Set D — Development Supplement (41 cases)</div>
                <p>All cases visible during rule and threshold design: 5 starter claims, 10 arbiter sweep variants, 13 degraded scenarios, and 13 cross-modal perturbations. Reported strictly as <strong>regression sanity checks</strong>, never generalization performance.</p>
              </div>
              <div class="box box-blue">
                <div class="box-title c-blue">Set T — Pre-Committed Test Set (68 cases)</div>
                <p>Generated deterministically (seed <span class="mono-inline">20261210</span>) in temporary copies of <span class="mono-inline">data/</span>. Split into <strong>53 clear cases</strong> (headline accuracy) and <strong>15 borderline cases</strong> (acceptable route sets, reported separately).</p>
              </div>
            </div>

            <div class="callout callout-green" style="margin-bottom: 10px;">
              <div class="callout-badge" style="background:#16a34a;">✓</div>
              <div><strong>Two-commit SHA-256 pre-commitment:</strong> Commit <span class="mono-inline">876c4a2</span> locked <span class="mono-inline">docs/EVALUATION_PROTOCOL.md</span>, <span class="mono-inline">evaluation/generator.py</span>, and <span class="mono-inline">evaluation/test_labels.json</span> (with per-case SHA-256 hashes) <em>before</em> the harness existed. Commit <span class="mono-inline">90e4500</span> ran <span class="mono-inline">make evaluate</span>, which verifies all 68 hashes on every run. Post-commit label edits: <strong>0</strong>. <em>Caveat: same team wrote rules and labels, so Set T is only partly independent.</em></div>
            </div>

            <h2 class="sec-h2">Set T — 12 Combinatorial Families (68 Cases Total)</h2>
            <table class="clean-table compact-table">
              <thead><tr><th>Family</th><th>Total</th><th>Clear</th><th>Borderline</th><th>Coverage Focus</th></tr></thead>
              <tbody>
                <tr><td class="mono-sm">normal_collision_amount_sweep</td><td>10</td><td>5</td><td>5</td><td>Exact, ±5%, +15%..2.0× gray zone, 3.0× &amp; 5.5×</td></tr>
                <tr><td class="mono-sm">date_order_variants</td><td>8</td><td>5</td><td>3</td><td>Normal +1d/+7d/same-day, predated alone/corroborated, declared_at</td></tr>
                <tr><td class="mono-sm">zone_mismatch_en_fr</td><td>8</td><td>8</td><td>0</td><td>EN/FR mismatches, compatible side, zero-zone, directional FP (T-045)</td></tr>
                <tr><td class="mono-sm">borderline_threshold_edges</td><td>6</td><td>1</td><td>5</td><td>1.24×, 2.00×, late filing, missing policy dates, overlapping FR phrase</td></tr>
                <tr><td class="mono-sm">mechanical_failure_variants</td><td>6</td><td>5</td><td>1</td><td>Exclusion with/without image, covered policy, 0.48 edge, high-fraud R1</td></tr>
                <tr><td class="mono-sm">missing_or_corrupt_estimate</td><td>6</td><td>6</td><td>0</td><td>Absent, deleted, 0-byte (T-025), binary garbage, missing/conflicting totals</td></tr>
                <tr><td class="mono-sm">missing_or_corrupt_image</td><td>5</td><td>5</td><td>0</td><td>Absent, deleted, corrupt XML, .png raster, DOCTYPE entity attack</td></tr>
                <tr><td class="mono-sm">intact_image_vs_collision</td><td>4</td><td>3</td><td>1</td><td>1–2 intact SVGs, intact + missing quote, unknown-state SVG</td></tr>
                <tr><td class="mono-sm">multi_attachment_variants</td><td>4</td><td>4</td><td>0</td><td>Damaged + intact reference angles, multi-zone text</td></tr>
                <tr><td class="mono-sm">policy_period_variants</td><td>4</td><td>4</td><td>0</td><td>Exact effective_from/effective_to edges and ±1 day outside</td></tr>
                <tr><td class="mono-sm">unreadable_or_malformed_claims</td><td>4</td><td>4</td><td>0</td><td>Malformed JSON, missing incident, ../../ traversal, all missing</td></tr>
                <tr><td class="mono-sm">under_declaration_and_deductible</td><td>3</td><td>3</td><td>0</td><td>5× under-declaration, estimate &lt; deductible (0 EUR), 0 deductible</td></tr>
              </tbody>
            </table>
            """,
        )
    )

    # ---- PAGE 19: EVALUATION METRICS & ERROR ANALYSIS (SECTIONS 8 & 9) ----
    pages.append(
        page_shell(
            19,
            "#16a34a",
            "8 & 9. EVALUATION METRICS & ERROR ANALYSIS",
            "Verified Results on Set T (Headline) and Set D",
            """
            <div class="grid-4" style="margin-bottom: 10px;">
              <div class="box box-blue center-box"><div class="kpi-big c-blue">174</div><div class="small-muted">pytest tests passing</div></div>
              <div class="box box-blue center-box"><div class="kpi-big c-blue">51/53</div><div class="small-muted">Set T clear accuracy</div></div>
              <div class="box box-blue center-box"><div class="kpi-big c-blue">15/15</div><div class="small-muted">borderline in-set</div></div>
              <div class="box box-blue center-box"><div class="kpi-big c-blue">0/63</div><div class="small-muted">invalid citations</div></div>
            </div>

            <table class="clean-table compact-table">
              <thead><tr><th>Metric (verbatim from <span class="mono-inline">results/evaluation.md</span>)</th><th>Set T Clear (n=53)</th><th>Set D Dev (n=41)</th><th>Combined (n=94)</th></tr></thead>
              <tbody>
                <tr><td><strong>Decision &amp; Routing Accuracy</strong></td><td><strong>51/53 (96.2%)</strong> [87.2–99.0%]</td><td>41/41 (100.0%)</td><td>92/94 (97.9%)</td></tr>
                <tr><td><strong>Invalid-Citation Decisions</strong></td><td><strong>0/63 (0.0%)</strong> [0.0–5.7%]</td><td>0/36 (0.0%)</td><td>0/99 (0.0%)</td></tr>
                <tr><td><strong>Cited Evidences Exist / Clauses Retrieved</strong></td><td>183/183 · 86/86 (100%)</td><td>103/103 · 51/51</td><td>286/286 · 137/137</td></tr>
                <tr><td><strong>Safe Usable State (0 crashes)</strong></td><td>68/68 (100.0%)</td><td>41/41 (100.0%)</td><td>109/109 (100.0%)</td></tr>
                <tr><td><strong>Extraction Exact Match (Form / Doc / Image)</strong></td><td colspan="3">Form <strong>189/192</strong> (98.4%) · Document <strong>116/116</strong> (100%) · Image <strong>108/110</strong> (98.2%)</td></tr>
              </tbody>
            </table>

            <div class="grid-2" style="margin-top: 10px;">
              <div>
                <h2 class="sec-h2">Set T Clear Route Confusion Matrix</h2>
                <table class="clean-table compact-table">
                  <thead><tr><th>Expected \ Pred</th><th>auto</th><th>human</th><th>fraud</th><th>reject</th></tr></thead>
                  <tbody>
                    <tr><td><strong>automatic</strong></td><td>19</td><td><strong>1</strong> (T-045)</td><td>0</td><td>0</td></tr>
                    <tr><td><strong>human_review</strong></td><td>0</td><td>22</td><td>0</td><td><strong>1</strong> (T-025)</td></tr>
                    <tr><td><strong>fraud_review</strong></td><td>0</td><td>0</td><td>6</td><td>0</td></tr>
                    <tr><td><strong>rejected</strong></td><td>0</td><td>0</td><td>0</td><td>4</td></tr>
                  </tbody>
                </table>
              </div>
              <div>
                <h2 class="sec-h2">Per-Stage Errors &amp; Rule Coverage</h2>
                <table class="clean-table compact-table">
                  <thead><tr><th>Stage / Category</th><th>Observed in Set T</th></tr></thead>
                  <tbody>
                    <tr><td>First diverging stage</td><td><span class="mono-inline">validate</span>: 1 (T-025) · <span class="mono-inline">consistency</span>: 1 (T-045) · others: 0</td></tr>
                    <tr><td>Arbiter rules hit</td><td>R1(7), R2(2), R3(4), R4(19), R5(21), R6(9), <strong>R7(0)</strong></td></tr>
                    <tr><td>Signals &amp; X-modal hit</td><td>All 4 fraud signals + X1(3) + X2(6) exercised</td></tr>
                  </tbody>
                </table>
              </div>
            </div>

            <h2 class="sec-h2" style="margin-top: 10px;">Detailed Analysis of Both Set T Clear Errors (0 Wrongful Payouts/Denials)</h2>
            <div class="grid-2">
              <div class="box box-red">
                <div class="box-title c-red">T-025 · 0-Byte Quote Rejected at Validate</div>
                <p>Valid collision form + damaged SVG, but 0-byte <span class="mono-inline">repair-estimate.txt</span>. Expected <span class="mono-inline">human_review</span> (C-03); got <span class="mono-inline">rejected</span> (<span class="mono-inline">invalid_input</span>) because validator rejects any 0-byte file before specialists run.</p>
              </div>
              <div class="box box-amber">
                <div class="box-title c-amber">T-045 · Directional Keyword False Positive</div>
                <p>Description <em>"Collision while turning left."</em> + damaged <span class="mono-inline">front_bumper</span> SVG. Keyword <span class="mono-inline">left</span> triggered <span class="mono-inline">X2_ZONE_MISMATCH</span> → safe <span class="mono-inline">human_review</span> (R4, fraud 0.00) instead of automatic coverage.</p>
              </div>
            </div>
            """,
        )
    )

    # ---- PAGE 20: FRAUD PERFORMANCE & HUMAN-REVIEW RATE (SECTIONS 10 & 11) ----
    pages.append(
        page_shell(
            20,
            "#ea580c",
            "10 & 11. FRAUD PERFORMANCE & HUMAN-REVIEW RATE",
            "Fraud Metrics (With Honest Caveats) & Review Split",
            """
            <h2 class="sec-h2">Fraud Review Classification on Set T Clear Cases</h2>
            <div class="grid-4" style="margin-bottom: 10px;">
              <div class="box box-orange center-box"><div class="kpi-big c-orange">6/6</div><div class="small-muted">Precision (100%)</div></div>
              <div class="box box-orange center-box"><div class="kpi-big c-orange">6/6</div><div class="small-muted">Recall (100%)</div></div>
              <div class="box box-orange center-box"><div class="kpi-big c-orange">1.000</div><div class="small-muted">F1 (CI [61–100%])</div></div>
              <div class="box box-green center-box"><div class="kpi-big c-green">100%</div><div class="small-muted">non-accusatory text</div></div>
            </div>

            <div class="box box-amber" style="margin-bottom: 12px;">
              <div class="box-title c-amber">Critical Caveats That Must Be Read Alongside F1 = 1.000</div>
              <ul class="tight-ul">
                <li><strong>Structurally easy positives &amp; small sample:</strong> only 6 clear positives (3×–5.5× gaps, 5× under-declaration, impossible declaration date) → wide Wilson 95% CI <strong>[61.0%, 100.0%]</strong>. Subtle real-world fraud is not tested.</li>
                <li><strong>No real insurer fraud labels:</strong> measures agreement with synthetic contract-grounded labels, not confirmed SIU investigations. 15 ambiguous borderline cases are excluded from clear P/R/F1 (median score 0.2000).</li>
                <li><strong>Expert-chosen weights &amp; CLM-SYN-004 margin:</strong> Option B weights (<span class="mono-inline">ESTIMATE_BEFORE_INCIDENT=0.35</span>) were set while <span class="mono-inline">CLM-SYN-004</span> was known. Its score is <strong>0.4800</strong> (margin +0.02 below 0.50); sensitivity sweep shows valid weight range <strong>[0.00, 0.35]</strong> across all 4 starter cases (0.40 flips 004 to R1).</li>
              </ul>
            </div>

            <h2 class="sec-h2">Decision Accuracy &amp; Human/Manual Review Rate (Set T Clear, n = 53)</h2>
            <p class="small-muted" style="margin: 0 0 6px;">Defined strictly as <strong>every claim NOT resolved automatically</strong> (union of <span class="mono-inline">human_review</span>, <span class="mono-inline">fraud_review</span>, and <span class="mono-inline">rejected</span> — all setting <span class="mono-inline">requires_manual_handling = True</span>):</p>
            <table class="clean-table compact-table">
              <thead><tr><th>Outcome Category</th><th>Count</th><th>Share</th><th>Wilson 95% CI</th><th>Operational Meaning</th></tr></thead>
              <tbody>
                <tr><td><strong>Automatic</strong> (<span class="mono-inline">covered</span> + <span class="mono-inline">not_covered</span>)</td><td><strong>19/53</strong></td><td><strong>35.8%</strong></td><td>[24.3%, 49.3%]</td><td>R5 verified collisions &amp; R3 mechanical exclusions</td></tr>
                <tr><td>↳ <span class="mono-inline">human_review</span> (R2, R4, R6)</td><td>23/53</td><td>43.4%</td><td>[31.0%, 56.7%]</td><td>Missing/corrupt docs, X1/X2, policy dates, T-045 FP</td></tr>
                <tr><td>↳ <span class="mono-inline">fraud_review</span> (R1)</td><td>6/53</td><td>11.3%</td><td>[5.3%, 22.6%]</td><td>Material contradictions (score ≥ 0.50) for SIU review</td></tr>
                <tr><td>↳ <span class="mono-inline">rejected</span> (<span class="mono-inline">invalid_input</span>)</td><td>5/53</td><td>9.4%</td><td>[4.1%, 20.3%]</td><td>4 malformed/traversal dossiers + T-025 (0-byte quote)</td></tr>
                <tr><td><strong>Total Non-Automatic (Manual)</strong></td><td><strong>34/53</strong></td><td><strong>64.2%</strong></td><td><strong>[50.7%, 75.7%]</strong></td><td><strong>Zero wrongful automatic payouts or denials</strong></td></tr>
              </tbody>
            </table>
            """,
        )
    )

    # ---- PAGE 21: LATENCY, COST, DEMO UI & LIMITATIONS (SECTION 12) ----
    pages.append(
        page_shell(
            21,
            "#16a34a",
            "12. LATENCY, COST, DEMO UI & HONEST LIMITS",
            "Performance, Offline Workspace & System Limits",
            """
            <div class="grid-2" style="margin-bottom: 10px;">
              <div class="box box-green">
                <div class="box-title c-green">✓ Built &amp; Verified Today</div>
                <ul class="tight-ul">
                  <li>Fixed 7-stage deterministic pipeline + 9-row trace</li>
                  <li>3 specialists (form JSON, regex quote, safe SVG)</li>
                  <li>Noisy-OR fraud score + X1/X2 cross-modal checks</li>
                  <li>Clause retrieval, blind arbiter (R1–R7), citation gate</li>
                  <li>13 degraded scenarios, evaluation harness &amp; audit kit</li>
                  <li><strong>Offline 5-step single-screen Demo UI (<span class="mono-inline">make ui</span>)</strong></li>
                </ul>
              </div>
              <div class="box box-red">
                <div class="box-title c-red">✗ Not Built (Out of Scope)</div>
                <ul class="tight-ul">
                  <li>No LLM, embeddings, vector DB, or chunking</li>
                  <li>No computer-vision model for real car photos</li>
                  <li>No audio transcript specialist</li>
                  <li>No customer notification letters or email dispatch</li>
                  <li>No persistent database, auth, or load testing</li>
                  <li>No adversarial red-teaming beyond malformed tests</li>
                </ul>
              </div>
            </div>

            <h2 class="sec-h2">Local CPU Latency &amp; Cost (<span class="mono-inline">results/evaluation.md</span> · 80 samples, machine-dependent)</h2>
            <table class="clean-table compact-table">
              <thead><tr><th>Measurement</th><th>Value</th><th>Notes</th></tr></thead>
              <tbody>
                <tr><td><strong>Mean / Median / p95 Total Latency</strong></td><td><strong>0.505 ms</strong> / 0.503 ms / <strong>0.596 ms</strong></td><td>1 warm-up + 20 passes × 4 synthetic claims on local CPU only</td></tr>
                <tr><td><strong>Slowest Stages (Mean)</strong></td><td><span class="mono-inline">validate</span> 0.114 ms · <span class="mono-inline">enrich</span> 0.113 ms · <span class="mono-inline">image</span> 0.081 ms</td><td><span class="mono-inline">arbitrate_gate</span> 0.027 ms · <span class="mono-inline">build_store</span> 0.006 ms</td></tr>
                <tr><td><strong>Marginal API Cost per Claim</strong></td><td><strong>0 EUR</strong></td><td>No LLM or paid API called; future ML models will add latency &amp; cost</td></tr>
              </tbody>
            </table>

            <h2 class="sec-h2" style="margin-top: 10px;">Known Limitations &amp; Concrete Fixes</h2>
            <table class="clean-table compact-table">
              <thead><tr><th>Observed Limit</th><th>Impact &amp; Next Fix</th></tr></thead>
              <tbody>
                <tr><td>0-byte quote rejects whole dossier (<span class="mono-inline">T-025</span>)</td><td>Move empty-attachment check to <span class="mono-inline">document_agent</span> (<span class="mono-inline">low_quality</span> → C-03).</td></tr>
                <tr><td>EN/FR bag-of-keywords zone matching (<span class="mono-inline">T-045</span>)</td><td>"turning left" triggers <span class="mono-inline">X2</span> (safe human review); add syntactic parsing.</td></tr>
                <tr><td>Synthetic SVGs only (no real photos)</td><td>Plug a VehiDE/CarDD vision specialist into <span class="mono-inline">SpecialistSpec</span>.</td></tr>
                <tr><td>Hand-picked weights &amp; thin 0.02 margin on 004</td><td>Calibrate weights on real labeled SIU data.</td></tr>
                <tr><td>Rule R7 had 0 end-to-end hits; confidence ≠ probability</td><td>Add end-to-end R7 test case; keep confidence clearly labeled as a floor.</td></tr>
              </tbody>
            </table>
            """,
        )
    )

    # ---- PAGE 22: STRENGTHS, WEAKNESSES & ROADMAP (SECTIONS 13 & 14) ----
    pages.append(
        page_shell(
            22,
            "#7c3aed",
            "13 & 14. CHALLENGES, SELF-ASSESSMENT & ROADMAP",
            "Candid Assessment & Prioritized Next Steps",
            """
            <div class="grid-2" style="margin-bottom: 10px;">
              <div class="box box-green">
                <div class="box-title c-green">Strengths (Verified by Code &amp; Tests)</div>
                <ul class="tight-ul">
                  <li><strong>Hard, test-enforced blindness &amp; traceability:</strong> 4 automated blindness tests and <strong>0/99</strong> invalid citations across D + T.</li>
                  <li><strong>Zero-crash resilience:</strong> 109/109 evaluation cases and 13/13 degraded scenarios end in a safe usable state.</li>
                  <li><strong>Honest, reproducible evaluation:</strong> two-commit SHA-256 pre-committed Set T with Wilson 95% CIs and zero hidden tuning.</li>
                  <li><strong>Zero-dependency offline Demo UI:</strong> guided 5-step localhost review workspace (<span class="mono-inline">make ui</span>) with clickable citation jumps &amp; XSS safety.</li>
                </ul>
              </div>
              <div class="box box-red">
                <div class="box-title c-red">Weaknesses (Honestly Observed)</div>
                <ul class="tight-ul">
                  <li><strong>No real visual perception:</strong> parses synthetic SVG labels/markers only; real photographs route to human review.</li>
                  <li><strong>Fragile margin &amp; keyword edge cases:</strong> <span class="mono-inline">CLM-SYN-004</span> sits 0.02 below 0.50; <span class="mono-inline">T-025</span> &amp; <span class="mono-inline">T-045</span> caused our 2 clear errors.</li>
                  <li><strong>Limited external validity:</strong> small self-authored test set (53 clear, 6 fraud positives), wide CIs, no real insurer data.</li>
                  <li><strong>High manual review rate (64.2%):</strong> conservative by design; richer specialists are needed to reduce adjuster volume.</li>
                </ul>
              </div>
            </div>

            <h2 class="sec-h2">Key Engineering Challenges Solved</h2>
            <div class="grid-3" style="margin-bottom: 10px;">
              <div class="box box-purple"><div class="box-title c-purple">No Confidence Leakage</div><p>Image confidences (0.70–0.75) stay below 0.80 so adding SVG evidence never silently altered <span class="mono-inline">CLM-SYN-001</span>'s R5 payout.</p></div>
              <div class="box box-purple"><div class="box-title c-purple">Strict Yet Practical Paths</div><p>Replaced naive <span class="mono-inline">no ..</span> checks with canonical <span class="mono-inline">is_relative_to(allowed_root)</span>, supporting <span class="mono-inline">../sample-claim/</span> while blocking escapes.</p></div>
              <div class="box box-purple"><div class="box-title c-purple">Clean Isolation Boundaries</div><p>Root-level <span class="mono-inline">evaluation/</span> and <span class="mono-inline">ui_assets/</span> kept pipeline raw-file I/O and AST isolation tests 100% untouched.</p></div>
            </div>

            <h2 class="sec-h2">Prioritized Roadmap for Production Evolution</h2>
            <table class="clean-table compact-table">
              <thead><tr><th style="width:8%;">#</th><th style="width:32%;">Improvement</th><th>Expected Value</th></tr></thead>
              <tbody>
                <tr><td><strong>1</strong></td><td>Fix 0-byte quote rejection (<span class="mono-inline">T-025</span>)</td><td>Handle empty files in <span class="mono-inline">document_agent</span> (<span class="mono-inline">low_quality</span> → C-03 human review).</td></tr>
                <tr><td><strong>2</strong></td><td>Upgrade zone extraction (<span class="mono-inline">T-045</span>)</td><td>Syntactic parsing distinguishing driving maneuvers from vehicle body parts + more languages.</td></tr>
                <tr><td><strong>3</strong></td><td>Plug in real vision specialist</td><td>Add VehiDE/CarDD model behind <span class="mono-inline">SpecialistSpec</span> with calibrated confidences &lt; 1.0.</td></tr>
                <tr><td><strong>4</strong></td><td>Calibrate fraud weights on real data</td><td>Replace Option B priors using confirmed insurer SIU labels.</td></tr>
                <tr><td><strong>5</strong></td><td>Optional LLM document/audio clerks</td><td>Extract unstructured PDFs/audio behind the exact same blind wall &amp; citation gate.</td></tr>
                <tr><td><strong>6</strong></td><td>Persistent adjuster sign-off queue</td><td>Extend the offline Demo UI with audit sign-off storage and feedback loops.</td></tr>
              </tbody>
            </table>
            """,
        )
    )

    # ---- PAGE 23: REPRODUCTION, AUDIT KIT & GLOSSARY (SECTION 15) ----
    pages.append(
        page_shell(
            23,
            "#7c3aed",
            "15. APPENDIX · REPRODUCTION, AUDIT & GLOSSARY",
            "Reproduce Every Number & Key Terms",
            """
            <h2 class="sec-h2">Exact Commands to Reproduce Everything (Python ≥ 3.10, uv, Make — Zero API Keys)</h2>
            <pre class="code-box">make install                     # Sync dependencies into local .venv (uv sync)
make test                        # Run all 174 pytest tests (blindness, boundaries, UI, e2e)
make ui                          # Launch offline 5-step single-screen Demo UI on 127.0.0.1:8000
make run-all                     # Run CLM-SYN-001..004 -> results/summary.{md,json}, results/cases/*
make degraded                    # Run all 13 degraded scenarios -> results/degraded/summary.md
make bench                       # Local CPU latency benchmark (80 samples) -> results/bench.md
make evaluate                    # Verify 68 SHA-256 hashes &amp; score Set T/D -> results/evaluation.md
make audit-kit                   # Build 13-decision traceability audit kit -> results/traceability_audit.md</pre>

            <h2 class="sec-h2" style="margin-top: 10px;">Manual Traceability Audit Summary (<span class="mono-inline">results/traceability_audit.md</span> · 13 Stratified Decisions)</h2>
            <table class="clean-table compact-table">
              <thead><tr><th>Verification Check</th><th>Automated Result</th><th>Human Sign-Off</th></tr></thead>
              <tbody>
                <tr><td>1. Every cited <span class="mono-inline">evidence_id</span> exists in EvidenceStore</td><td><strong>PASS (13/13)</strong></td><td class="mono-sm">MANUAL_AUDIT_EV_EXISTS_TALLY</td></tr>
                <tr><td>2. Cited evidence text semantically supports conclusion</td><td><em>Manual check only</em></td><td class="mono-sm">MANUAL_AUDIT_SUPPORTS_TALLY</td></tr>
                <tr><td>3. Arbiter received only EvidenceStore + retrieved clauses</td><td><strong>PASS (13/13, AST + spy)</strong></td><td class="mono-sm">MANUAL_AUDIT_BLIND_TALLY</td></tr>
                <tr><td>4. Every cited <span class="mono-inline">clause_id</span> exists &amp; was retrieved</td><td><strong>PASS (13/13)</strong></td><td class="mono-sm">MANUAL_AUDIT_CLAUSE_TALLY</td></tr>
                <tr><td>5. Explanation uses non-accusatory wording</td><td><strong>PASS (13/13)</strong></td><td class="mono-sm">MANUAL_AUDIT_LANGUAGE_TALLY</td></tr>
              </tbody>
            </table>

            <h2 class="sec-h2" style="margin-top: 10px;">Plain-Language Glossary</h2>
            <table class="clean-table compact-table">
              <thead><tr><th style="width:24%;">Term</th><th>Plain Meaning</th></tr></thead>
              <tbody>
                <tr><td><strong>EvidenceStore</strong></td><td>The central schema-validated box holding numbered <span class="mono-inline">ev-*</span> fact cards — never raw files.</td></tr>
                <tr><td><strong>Blind Arbiter</strong></td><td>The rule engine (<span class="mono-inline">R1–R7</span>) physically isolated from raw claim files and paths.</td></tr>
                <tr><td><strong>Citation Gate</strong></td><td>Automated verifier rejecting any verdict that references a missing card or unretrieved clause.</td></tr>
                <tr><td><strong>Noisy-OR</strong></td><td>Bounded union formula (<span class="mono-inline">1 − ∏(1 − w_i)</span>) combining risk signals inside <span class="mono-inline">[0, 1]</span>.</td></tr>
                <tr><td><strong>Deterministic</strong></td><td>Identical input always produces the exact same output (100% of VeriClaim today).</td></tr>
                <tr><td><strong>SHA-256 / Wilson CI</strong></td><td>Cryptographic file fingerprint for Set T integrity / honest statistical uncertainty range.</td></tr>
              </tbody>
            </table>
            """,
        )
    )

    return pages


CSS = """
@page {
  size: A4 portrait;
  margin: 0;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: #ffffff;
  color: #1e293b;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: 11.2px;
  line-height: 1.42;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
.page {
  width: 210mm;
  height: 297mm;
  position: relative;
  display: flex;
  flex-direction: column;
  page-break-after: always;
  break-after: page;
  overflow: hidden;
  background: #ffffff;
}
.page:last-child { page-break-after: auto; break-after: auto; }
.top-bar { height: 7px; width: 100%; flex-shrink: 0; }
.page-inner {
  flex: 1;
  padding: 13mm 15mm 10mm 15mm;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.eyebrow {
  font-size: 9.5px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  margin-bottom: 3px;
}
.page-title {
  margin: 0 0 10px 0;
  font-size: 22px;
  font-weight: 800;
  color: #0f172a;
  line-height: 1.15;
}
.page-body { flex: 1; min-height: 0; }
.page-footer {
  margin-top: auto;
  padding-top: 6px;
  border-top: 1px solid #e2e8f0;
  display: flex;
  justify-content: space-between;
  font-size: 9px;
  color: #64748b;
}
.lead { margin: 0 0 8px; font-size: 13.5px; color: #475569; }
.sec-h2 { margin: 0 0 6px; font-size: 13px; font-weight: 800; color: #0f172a; }
.bold-caption { text-align: center; font-weight: 700; font-size: 12px; color: #0f172a; margin-top: 4px; }
.small-muted { font-size: 10px; color: #475569; }
.foot-note { font-size: 10px; color: #475569; margin: 0; }
.mono-inline { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10.2px; background: #f1f5f9; padding: 1px 4px; border-radius: 3px; }
.mono-sm { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 9.8px; color: #334155; }

.c-blue { color: #2563eb; }
.c-amber { color: #b45309; }
.c-green { color: #15803d; }
.c-red { color: #dc2626; }
.c-orange { color: #ea580c; }
.c-purple { color: #7c3aed; }
.c-slate { color: #475569; }
.c-navy { color: #0f172a; }

.box {
  border-radius: 10px;
  padding: 9px 12px;
  border: 1.5px solid #cbd5e1;
  background: #f8fafc;
}
.box p { margin: 3px 0 0; }
.box-title { font-weight: 800; font-size: 11.8px; margin-bottom: 2px; }
.box-blue { background: #eff6ff; border-color: #3b82f6; }
.box-amber { background: #fffbeb; border-color: #d97706; }
.box-green { background: #ecfdf5; border-color: #16a34a; }
.box-red { background: #fef2f2; border-color: #dc2626; }
.box-orange { background: #fff7ed; border-color: #ea580c; }
.box-purple { background: #f5f3ff; border-color: #7c3aed; }
.box-slate { background: #f1f5f9; border-color: #64748b; }

.center-stack { display: flex; flex-direction: column; align-items: center; }
.center-box { text-align: center; }
.arrow-down { text-align: center; font-size: 18px; font-weight: 700; color: #475569; line-height: 1.1; margin: 3px 0; }
.mini-arrow { text-align: center; font-size: 12px; font-weight: 700; color: #64748b; line-height: 1; margin: 1px 0; }
.h-arr { font-size: 15px; font-weight: 700; color: #475569; align-self: center; flex-shrink: 0; }

.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 9px; }
.grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 9px; }
.row-around { display: flex; align-items: center; justify-content: space-around; gap: 12px; }
.stack-sm { display: flex; flex-direction: column; gap: 6px; }

.callout {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border-radius: 10px;
  border: 1.5px solid #d97706;
  background: #fffbeb;
  font-size: 10.8px;
}
.callout-green { border-color: #16a34a; background: #ecfdf5; }
.callout-badge {
  width: 24px; height: 24px; border-radius: 50%; color: #ffffff;
  font-weight: 800; font-size: 13px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}

.clean-table { width: 100%; border-collapse: collapse; font-size: 10.5px; }
.clean-table th {
  background: #1e293b; color: #ffffff; text-align: left; padding: 6px 8px; font-weight: 700;
}
.clean-table th .mono-inline {
  background: rgba(255, 255, 255, 0.16); color: #ffffff;
}
.clean-table td { padding: 5.5px 8px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }
.clean-table tbody tr:nth-child(even) { background: #f8fafc; }
.compact-table th { padding: 5px 7px; font-size: 10px; }
.compact-table td { padding: 4.3px 7px; font-size: 10px; }

.pill { display: inline-block; padding: 1.5px 7px; border-radius: 999px; font-size: 9.2px; font-weight: 700; }
.pill-green { background: #dcfce7; color: #15803d; }
.pill-red { background: #fee2e2; color: #b91c1c; }

.map-row { display: flex; align-items: center; gap: 10px; }
.map-icon { width: 38px; display: flex; justify-content: center; flex-shrink: 0; }
.map-card { flex: 1; padding: 7px 11px; }
.map-card-top { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }
.map-desc { font-size: 10.3px; color: #334155; margin-top: 2px; }

.doc-cap { font-size: 10px; color: #475569; margin-top: 4px; line-height: 1.3; }

.flow-qa { display: flex; flex-direction: column; gap: 3px; }
.qa-row { display: flex; align-items: center; gap: 8px; }
.qa-q { flex: 1.35; padding: 10px 12px; }
.qa-no { flex: 1; padding: 10px 12px; font-size: 10.3px; }
.qa-arr { font-weight: 800; font-size: 13px; }
.qa-yes { padding-left: 110px; font-weight: 700; font-size: 10.5px; color: #16a34a; line-height: 1.2; }

.clerk-row { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.clerk-mid { width: 74px; text-align: center; flex-shrink: 0; }
.clerk-lbl { font-size: 10px; font-weight: 800; margin-top: 2px; }
.clerk-out { flex: 1; padding: 8px 12px; }
.clerk-out ul, .tight-ul { margin: 2px 0 0; padding-left: 15px; }
.clerk-out li, .tight-ul li { margin: 2px 0; font-size: 10.3px; }

.card-kv { width: 100%; border-collapse: collapse; font-size: 10.8px; }
.card-kv td { padding: 3px 6px; }
.card-kv td:first-child { width: 115px; }

.wall-wrap { display: flex; align-items: center; gap: 10px; }
.wall-side { flex: 1; min-height: 192px; padding: 10px 12px; }
.wall-bricks { flex-shrink: 0; display: flex; align-items: center; }

.intro-icon-row { display: flex; align-items: center; gap: 12px; }
.sieve-row { display: flex; align-items: center; gap: 6px; }
.sieve-box { flex: 1; padding: 8px 6px; }
.big-num { font-size: 17px; font-weight: 800; margin-top: 2px; }
.kpi-big { font-size: 22px; font-weight: 800; line-height: 1.1; }

.thermo-wrap { margin-top: 4px; }
.thermo-pins { position: relative; height: 26px; font-size: 9.5px; }
.thermo-pins span { position: absolute; transform: translateX(-50%); text-align: center; line-height: 1.1; white-space: nowrap; }
.thermo-bar { display: flex; height: 22px; border-radius: 6px; overflow: hidden; color: #ffffff; font-weight: 800; font-size: 10.5px; }
.thermo-bar div { display: flex; align-items: center; justify-content: center; }
.thermo-axis { position: relative; height: 15px; font-size: 9.5px; color: #64748b; margin-top: 2px; }
.thermo-axis span { position: absolute; transform: translateX(-50%); }

.status-list { display: flex; flex-direction: column; gap: 8px; }
.status-row { display: flex; align-items: center; gap: 10px; }
.circle-badge {
  width: 34px; height: 34px; border-radius: 50%; color: #ffffff;
  font-weight: 800; font-size: 16px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}
.xmodal-row { display: flex; align-items: center; gap: 12px; }
.neq-sign { font-size: 26px; font-weight: 800; color: #dc2626; }

.ret-row { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.ret-left { flex: 1.3; padding: 11px 12px; font-weight: 600; }
.ret-right { flex: 1; padding: 11px 12px; display: flex; align-items: center; gap: 10px; }
.big-clause { font-size: 16px; font-weight: 800; }

.rule-stack { display: flex; flex-direction: column; gap: 7px; }
.rule-row { display: flex; align-items: center; gap: 8px; }
.rule-badge {
  width: 30px; height: 30px; border-radius: 50%; background: #7c3aed; color: #ffffff;
  font-weight: 800; font-size: 11px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}
.rule-cond { flex: 1.7; padding: 8px 11px; font-weight: 600; }
.rule-yes { font-size: 10px; font-weight: 800; white-space: nowrap; }
.rule-out { width: 126px; text-align: center; padding: 8px 6px; font-size: 10.5px; }

.gate-grid { display: flex; align-items: center; gap: 8px; }
.chain-row { display: flex; align-items: center; justify-content: center; gap: 4px; margin: 6px 0; }
.chain-link {
  width: 102px; padding: 7px 6px; border-radius: 999px; text-align: center; background: #ffffff;
  border: 4px solid #16a34a; display: flex; flex-direction: column;
}
.chain-link strong { font-size: 13px; color: #0f172a; }
.chain-link span { font-size: 9px; color: #64748b; }
.chain-amber { border-color: #d97706; }
.chain-eq { font-size: 16px; font-weight: 800; margin-left: 8px; }

.money-row { display: flex; align-items: center; justify-content: center; gap: 12px; }
.money-box { width: 145px; padding: 10px; }
.money-op { font-size: 22px; font-weight: 800; color: #0f172a; }

.code-box {
  background: #f1f5f9; border: 1.5px solid #334155; border-radius: 8px;
  padding: 8px 11px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 9.6px; line-height: 1.45; white-space: pre-wrap; margin: 0; color: #0f172a;
}

.subpanel { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 9px 14px; }
.bar-row { display: flex; align-items: center; gap: 8px; margin: 4px 0; }
.bar-lbl { width: 42px; font-weight: 700; font-size: 10.5px; text-align: right; }
.bar-track { flex: 1; height: 18px; background: #e2e8f0; border-radius: 4px; overflow: hidden; }
.bar-fill { height: 100%; }

.timeline-box { position: relative; height: 34px; margin: 14px 20px 0; }
.tl-line { position: absolute; top: 16px; left: 0; right: 0; height: 3px; background: #0f172a; }
.tl-dot { position: absolute; top: 8px; width: 18px; height: 18px; border-radius: 50%; transform: translateX(-50%); }
.tl-top { position: absolute; top: -18px; left: 50%; transform: translateX(-50%); font-weight: 800; font-size: 10.5px; white-space: nowrap; }
.tl-bot { position: absolute; top: 22px; left: 50%; transform: translateX(-50%); font-size: 10px; color: #475569; white-space: nowrap; }

.pipe-mini { display: flex; flex-direction: column; gap: 2px; }
.pipe-mini .box { padding: 6px 11px; font-size: 10.5px; }

.case-card { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 10px; padding: 11px 14px; }
.case-left { flex: 1; }
.case-right { width: 165px; display: flex; flex-direction: column; align-items: center; gap: 6px; flex-shrink: 0; }
.outcome-pill {
  width: 100%; text-align: center; padding: 5px 8px; border-radius: 8px; background: #ffffff;
  border: 1.5px solid #64748b; font-weight: 800; font-size: 10.5px;
}
.circle-q {
  width: 48px; height: 48px; border-radius: 50%; background: #64748b; color: #ffffff;
  font-size: 24px; font-weight: 800; display: flex; align-items: center; justify-content: center;
}

.fail-row { display: flex; align-items: center; gap: 8px; margin-bottom: 9px; }
.fail-left { flex: 1.1; padding: 10px 12px; }
.fail-right { flex: 1.2; padding: 10px 12px; font-size: 10.3px; }

.shape-grid {
  display: grid; grid-template-columns: 1fr auto 1fr auto 1fr; gap: 6px; align-items: center;
}
"""


def build_pdf() -> int:
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        raise RuntimeError("Headless Chrome not found on PATH.")

    verify_sources()
    pages = build_pages()
    assert len(pages) == TOTAL_PAGES, f"Expected {TOTAL_PAGES} pages, got {len(pages)}"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>VeriClaim — Final Technical Report (Team OR Twins)</title>
<style>{CSS}</style>
</head>
<body>
{"".join(pages)}
</body>
</html>
"""

    with tempfile.TemporaryDirectory(prefix="vericlaim-final-report-") as tmp_dir:
        html_path = Path(tmp_dir) / "report.html"
        html_path.write_text(html, encoding="utf-8")
        subprocess.run(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--allow-file-access-from-files",
                "--no-pdf-header-footer",
                f"--print-to-pdf={REPORT_PDF}",
                str(html_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    print(f"Built {REPORT_PDF} ({REPORT_PDF.stat().st_size} bytes, {TOTAL_PAGES} pages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(build_pdf())
