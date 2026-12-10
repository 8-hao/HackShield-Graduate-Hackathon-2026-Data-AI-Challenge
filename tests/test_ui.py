"""Tests for the single-viewport offline VeriClaim localhost demo UI."""

from __future__ import annotations

import ast
import getpass
import json
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from src.evidence_builder import DEFAULT_DATA_DIR
from src.orchestrator import run_claim
from src.ui.server import REPO_ROOT, create_server, list_available_cases

SUMMARY_JSON_PATH = REPO_ROOT / "results" / "summary.json"


def _http_get(url: str) -> tuple[int, dict[str, str], bytes]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, headers, resp.read()
    except urllib.error.HTTPError as err:
        headers = {k.lower(): v for k, v in err.headers.items()}
        return err.code, headers, err.read()


@pytest.fixture()
def live_ui_base_url():
    server = create_server(host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


# 1 & 2. API returns the same decisions as run_claim and matches results/summary.json
def test_api_four_synthetic_cases_match_run_claim_and_summary(live_ui_base_url: str) -> None:
    expected_summary = {
        row["claim_id"]: row
        for row in json.loads(SUMMARY_JSON_PATH.read_text(encoding="utf-8"))
    }
    claims_file = DEFAULT_DATA_DIR / "synthetic-dataset" / "claims.json"

    for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        status, headers, body = _http_get(f"{live_ui_base_url}/api/cases/{cid}")
        assert status == 200
        assert "application/json" in headers["content-type"]
        payload = json.loads(body.decode("utf-8"))

        assert payload["watch_threshold"] == pytest.approx(0.20)
        assert payload["review_threshold"] == pytest.approx(0.50)
        assert payload["description"]

        pr = payload["pipeline_result"]
        direct = run_claim(claims_file, claim_id=cid, allowed_root=DEFAULT_DATA_DIR)
        assert direct.decision is not None
        assert pr["decision"]["decision"] == direct.decision.decision.value
        assert pr["decision"]["route"] == direct.decision.route.value
        assert pr["decision"]["fraud_score"] == pytest.approx(direct.decision.fraud_score)
        assert pr["fired_rule"] == direct.fired_rule
        assert pr["accepted"] == direct.accepted

        row = expected_summary[cid]
        assert pr["decision"]["decision"] == row["decision"]
        assert pr["decision"]["route"] == row["route"]
        assert pr["decision"]["fraud_score"] == pytest.approx(row["fraud_score"])
        assert pr["fired_rule"] == row["fired_rule"]
        assert pr["accepted"] is row["accepted"]
        assert pr["requires_manual_handling"] is row["requires_manual_handling"]
        assert {"C-01", "C-02", "C-03", "C-04", "C-05"}.issubset(payload["clauses"].keys())


# 3. Case catalog and unknown case / path traversal rejection (404)
def test_api_cases_list_and_unknown_case_returns_404(live_ui_base_url: str) -> None:
    status, _, body = _http_get(f"{live_ui_base_url}/api/cases")
    assert status == 200
    cases = json.loads(body.decode("utf-8"))["cases"]
    ids = [c["case_id"] for c in cases]
    assert len(ids) == 18  # 4 synthetic + 1 sample + 13 degraded
    assert all(c.get("description") for c in cases)
    assert "CLM-SYN-001" in ids
    assert "CLM-DEMO-001" in ids
    assert "degraded:deleted_estimate" in ids

    for bad_id in ("DOES-NOT-EXIST", "..%2F..%2Fetc%2Fpasswd", "degraded:not_real"):
        bad_status, _, bad_body = _http_get(f"{live_ui_base_url}/api/cases/{bad_id}")
        assert bad_status == 404
        err_payload = json.loads(bad_body.decode("utf-8"))
        assert "Unknown case_id" in err_payload["error"]

    st_static, _, _ = _http_get(f"{live_ui_base_url}/static/nonexistent.js")
    assert st_static == 404


# 4. Frontend contains all 5 workflow steps, single-viewport CSS, Prev/Next, offline guarantee
def test_frontend_assets_single_viewport_wizard_and_offline(live_ui_base_url: str) -> None:
    st_html, hdr_html, b_html = _http_get(f"{live_ui_base_url}/")
    st_css, hdr_css, b_css = _http_get(f"{live_ui_base_url}/static/styles.css")
    st_js, hdr_js, b_js = _http_get(f"{live_ui_base_url}/static/app.js")

    assert st_html == 200 and "text/html" in hdr_html["content-type"]
    assert hdr_html.get("x-content-type-options") == "nosniff"
    assert "default-src 'self'" in hdr_html.get("content-security-policy", "")
    assert st_css == 200 and "text/css" in hdr_css["content-type"]
    assert st_js == 200 and "javascript" in hdr_js["content-type"]

    html_text = b_html.decode("utf-8")
    css_text = b_css.decode("utf-8")
    js_text = b_js.decode("utf-8")

    # All five workflow step headings in order
    step_headings = [
        "Step 1 — Incoming Claim",
        "Step 2 — Specialists",
        "Step 3 — EvidenceStore",
        "Step 4 — Decision",
        "Step 5 — Fraud and Consistency",
    ]
    positions = [html_text.index(h) for h in step_headings]
    assert positions == sorted(positions), "Workflow steps must appear in order 1..5"

    # Required single-screen navigation, progress indicator, trace drawer, evaluation tab, wording
    for required in (
        "Previous",
        "Next",
        "STEP 01 / 05",
        "Evaluation",
        "Stage Trace",
        "HUMAN REVIEW QUEUE",
        "Manual handling is required.",
        "minimum confidence of the cited evidence, not a probability of being correct",
        "a review signal, not proof of fraud",
    ):
        assert required in html_text, f"Missing required text in index.html: {required}"

    # Viewport lock & internal scrolling rules in CSS
    assert "height: 100vh;" in css_text
    assert "overflow: hidden;" in css_text
    assert "min-height: 0;" in css_text
    assert "overflow-y: auto;" in css_text

    # Cross-step citation jump and clause modal wired in JS
    assert "navigateToEvidenceCard" in js_text
    assert "showClauseModal" in js_text
    assert "scrollIntoView" in js_text

    # Zero external CDN or network URLs anywhere in frontend assets
    for name, content in (("index.html", html_text), ("styles.css", css_text), ("app.js", js_text)):
        assert "http://" not in content, f"Unexpected http:// URL in {name}"
        assert "https://" not in content, f"Unexpected https:// URL in {name}"


# 5. XSS protection: zero unsafe HTML sinks and literal script payload stays inert
def test_xss_script_payload_stays_inert_text(live_ui_base_url: str, tmp_path: Path) -> None:
    _, _, b_js = _http_get(f"{live_ui_base_url}/static/app.js")
    js_text = b_js.decode("utf-8")

    for forbidden_sink in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert forbidden_sink not in js_text, f"Unsafe DOM sink '{forbidden_sink}' in app.js"
    assert "textContent" in js_text

    xss_payload = "<script>alert('xss')</script>"
    tmp_data = tmp_path / "data"
    shutil.copytree(DEFAULT_DATA_DIR, tmp_data)
    claims_path = tmp_data / "synthetic-dataset" / "claims.json"
    records = json.loads(claims_path.read_text(encoding="utf-8"))
    for rec in records:
        if rec["claim_id"] == "CLM-SYN-001":
            rec["incident"]["description"] = f"Lateral impact {xss_payload}"
            break
    claims_path.write_text(json.dumps(records, indent=2), encoding="utf-8")

    srv = create_server(host="127.0.0.1", port=0, data_dir=tmp_data)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        status, headers, body = _http_get(f"http://127.0.0.1:{port}/api/cases/CLM-SYN-001")
        assert status == 200
        assert "application/json" in headers["content-type"]
        assert headers.get("x-content-type-options") == "nosniff"
        data = json.loads(body.decode("utf-8"))
        evs = {ev["evidence_id"]: ev for ev in data["pipeline_result"]["evidence_store"]["evidences"]}
        assert xss_payload in evs["ev-form-incident-description"]["claim"]
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


# 6. Evaluation tab reads pre-computed files read-only or reports CLI commands when missing
def test_api_evaluation_reads_existing_and_handles_missing(
    live_ui_base_url: str, tmp_path: Path
) -> None:
    status, _, body = _http_get(f"{live_ui_base_url}/api/evaluation")
    assert status == 200
    data = json.loads(body.decode("utf-8"))
    assert data["summary_md"]["exists"] is True
    assert "CLM-SYN-001" in data["summary_md"]["content"]
    assert data["evaluation_md"]["exists"] is True
    assert "51/53" in data["evaluation_md"]["content"]

    srv = create_server(host="127.0.0.1", port=0, results_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        st2, _, b2 = _http_get(f"http://127.0.0.1:{port}/api/evaluation")
        assert st2 == 200
        d2 = json.loads(b2.decode("utf-8"))
        assert d2["summary_md"]["exists"] is False
        assert d2["summary_md"]["command"] == "make run-all"
        assert d2["evaluation_md"]["exists"] is False
        assert d2["evaluation_md"]["command"] == "make evaluate"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


# 7. Degraded rejected/failed_safe cases expose manual-handling flags cleanly
def test_api_degraded_rejected_and_failed_safe_flags(live_ui_base_url: str) -> None:
    st1, _, b1 = _http_get(f"{live_ui_base_url}/api/cases/degraded:empty_estimate")
    assert st1 == 200
    pr1 = json.loads(b1.decode("utf-8"))["pipeline_result"]
    assert pr1["status"] == "rejected"
    assert pr1["requires_manual_handling"] is True
    assert pr1["decision"] is None

    st2, _, b2 = _http_get(f"{live_ui_base_url}/api/cases/degraded:duplicate_evidence_id")
    assert st2 == 200
    pr2 = json.loads(b2.decode("utf-8"))["pipeline_result"]
    assert pr2["status"] == "failed_safe"
    assert pr2["requires_manual_handling"] is True
    assert pr2["decision"] is None


# 8. No absolute local paths or username leaks across all 18 cases
def test_no_absolute_paths_or_username_leaks_in_all_api_responses(live_ui_base_url: str) -> None:
    forbidden = {str(REPO_ROOT.resolve()), str(Path.home().resolve())}
    user = getpass.getuser()
    if user and len(user) >= 3:
        forbidden.add(user)

    for item in list_available_cases():
        cid = item["case_id"]
        status, _, body = _http_get(f"{live_ui_base_url}/api/cases/{cid}")
        assert status == 200, f"Case {cid} failed with HTTP {status}"
        text = body.decode("utf-8")
        for token in forbidden:
            assert token not in text, f"Leak '{token}' found in response for {cid}"


# 9. AST isolation: pipeline never imports UI, server never reads raw claim files, localhost only
def test_ast_pipeline_isolation_no_raw_reads_and_localhost_only() -> None:
    src_dir = REPO_ROOT / "src"
    ui_dir = (src_dir / "ui").resolve()
    violations: list[str] = []

    for py_file in sorted(src_dir.rglob("*.py")):
        resolved = py_file.resolve()
        if resolved.is_relative_to(ui_dir):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        rel = py_file.relative_to(REPO_ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if (
                        alias.name == "src.ui"
                        or alias.name.startswith("src.ui.")
                        or alias.name == "ui_assets"
                        or alias.name.startswith("ui_assets.")
                    ):
                        violations.append(f"{rel} imports '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if (
                    mod == "src.ui"
                    or mod.startswith("src.ui.")
                    or mod == "ui_assets"
                    or mod.startswith("ui_assets.")
                ):
                    violations.append(f"{rel} imports from '{mod}'")

    assert violations == [], f"Pipeline imported UI: {violations}"

    # Verify src/ui/server.py performs zero raw file reads itself
    server_src = (ui_dir / "server.py").read_text(encoding="utf-8")
    for token in ("open(", "read_text", "read_bytes"):
        assert token not in server_src, f"src/ui/server.py must not perform file reads ({token})"

    with pytest.raises(ValueError, match="localhost only"):
        create_server(host="0.0.0.0", port=0)
