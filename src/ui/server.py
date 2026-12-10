"""Offline localhost HTTP demo server for VeriClaim (Python stdlib only).

Thin viewer strictly bound to 127.0.0.1:
- Calls `run_claim` and `run_degraded_scenarios` strictly in memory (never
  regenerates `results/` and never reimplements pipeline logic).
- Loads allow-listed static UI files and pre-computed `results/*.md` via
  `ui_assets.results_reader` (outside `src/`), preserving all pipeline
  isolation boundaries without modification.
- Accepts only fixed allow-listed case IDs (no arbitrary paths or uploads) and
  sanitizes every returned string against local path or username leaks.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from src.contract.clauses import DEFAULT_SYNTHETIC_CONTRACT_PATH, load_contract_clauses
from src.evidence_builder import DEFAULT_DATA_DIR, DEFAULT_SAMPLE_CLAIM_DIR
from src.fraud.aggregator import (
    FRAUD_REVIEW_THRESHOLD,
    FRAUD_WATCH_THRESHOLD,
    aggregate_fraud_detailed,
)
from src.orchestrator import PipelineResult, run_claim
from src.pipeline_stages import SYNTHETIC_EXPECTED_HIGH_RISK
from src.run_cli import DEGRADED_EXPECTED, run_degraded_scenarios
from ui_assets.results_reader import load_markdown_report, load_static_asset

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RESULTS_DIR = REPO_ROOT / "results"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

_ABS_TMP_RE = re.compile(r"/tmp/[^\s'\",;)\]]+/")

_CORE_DESCRIPTIONS: dict[str, str] = {
    "CLM-SYN-001": "Collision claim with matching repair estimate and left-side damage SVG.",
    "CLM-SYN-002": "Collision claim with missing repair estimate and intact bumper SVG.",
    "CLM-SYN-003": "Collision claim with major declared-vs-estimate discrepancy and pre-incident quote.",
    "CLM-SYN-004": "Mechanical failure claim (excluded under contract clause C-02).",
    "CLM-DEMO-001": "Sample dossier from data/sample-claim/ (collision with 3 SVG views).",
}

_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'"
)


def list_available_cases() -> list[dict[str, str]]:
    """Return the fixed allow-listed catalog of demo cases."""
    cases: list[dict[str, str]] = []
    for cid in SYNTHETIC_EXPECTED_HIGH_RISK:
        cases.append(
            {
                "case_id": cid,
                "group": "Synthetic Dataset (4 core cases)",
                "label": f"{cid} — Synthetic claim",
                "description": _CORE_DESCRIPTIONS.get(cid, "Synthetic claim case."),
            }
        )
    cases.append(
        {
            "case_id": "CLM-DEMO-001",
            "group": "Sample Claim",
            "label": "CLM-DEMO-001 — Sample claim",
            "description": _CORE_DESCRIPTIONS["CLM-DEMO-001"],
        }
    )
    for name, spec in DEGRADED_EXPECTED.items():
        cases.append(
            {
                "case_id": f"degraded:{name}",
                "group": "Degraded & Perturbed Scenarios (13 cases)",
                "label": f"degraded:{name}",
                "description": str(spec.get("note", "Degraded pipeline scenario.")),
            }
        )
    return cases


def _allowed_case_map() -> dict[str, dict[str, str]]:
    return {item["case_id"]: item for item in list_available_cases()}


def sanitize_text(text: str) -> str:
    """Strip repo absolute paths, $HOME, /tmp prefixes, and OS username from text."""
    cleaned = text
    for prefix in (str(REPO_ROOT.resolve()), str(Path.home().resolve())):
        if prefix:
            cleaned = cleaned.replace(prefix + "/", "")
            cleaned = cleaned.replace(prefix, "<repo>")
    cleaned = _ABS_TMP_RE.sub("<tmp>/", cleaned)
    try:
        user = getpass.getuser()
        if user and len(user) >= 3:
            cleaned = cleaned.replace(user, "<user>")
    except Exception:
        pass
    return cleaned


def sanitize_value(value: Any) -> Any:
    """Recursively sanitize every string inside a JSON-serializable structure."""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, list):
        return [sanitize_value(v) for v in value]
    if isinstance(value, dict):
        return {k: sanitize_value(v) for k, v in value.items()}
    return value


def _clauses_payload(
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> dict[str, dict[str, str]]:
    clauses = load_contract_clauses(clauses_path)
    return {
        c.clause_id: {
            "clause_id": c.clause_id,
            "title": c.title,
            "text": c.text,
            "source_ref": c.source_ref,
        }
        for c in clauses
    }


def run_demo_case(
    case_id: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    sample_dir: Path = DEFAULT_SAMPLE_CLAIM_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> dict[str, Any]:
    """Run one allow-listed case strictly in memory via `run_claim`."""
    catalog = _allowed_case_map()
    if case_id not in catalog:
        raise KeyError(f"Unknown case_id: {case_id}")

    meta = catalog[case_id]
    result: PipelineResult | None = None

    if case_id in SYNTHETIC_EXPECTED_HIGH_RISK:
        claims_file = data_dir / "synthetic-dataset" / "claims.json"
        result = run_claim(
            claims_file,
            claim_id=case_id,
            allowed_root=data_dir,
            clauses_path=clauses_path,
        )
    elif case_id == "CLM-DEMO-001":
        result = run_claim(sample_dir, clauses_path=clauses_path)
    elif case_id.startswith("degraded:"):
        scenario_name = case_id.split(":", 1)[1]
        for entry in run_degraded_scenarios(data_dir=data_dir, clauses_path=clauses_path):
            if entry["scenario"] == scenario_name:
                result = entry["result"]
                break

    if result is None:
        raise KeyError(f"Case could not be resolved: {case_id}")

    structured_signals: list[dict[str, Any]] = []
    not_evaluated: list[str] = []
    if result.evidence_store is not None:
        detailed = aggregate_fraud_detailed(result.evidence_store)
        structured_signals = [sig.model_dump(mode="json") for sig in detailed.structured_signals]
        not_evaluated = list(detailed.not_evaluated)

    payload: dict[str, Any] = {
        "case_id": case_id,
        "group": meta["group"],
        "label": meta["label"],
        "description": meta["description"],
        "watch_threshold": FRAUD_WATCH_THRESHOLD,
        "review_threshold": FRAUD_REVIEW_THRESHOLD,
        "pipeline_result": result.model_dump(mode="json"),
        "structured_fraud_signals": structured_signals,
        "fraud_not_evaluated": not_evaluated,
        "clauses": _clauses_payload(clauses_path),
    }
    return sanitize_value(payload)


def get_evaluation_documents(results_dir: Path = DEFAULT_RESULTS_DIR) -> dict[str, Any]:
    """Read pre-computed results/summary.md and results/evaluation.md (never computes)."""

    def _entry(filename: str, command: str) -> dict[str, Any]:
        content = load_markdown_report(results_dir, filename)
        if content is None:
            return {"exists": False, "content": None, "command": command}
        return {
            "exists": True,
            "content": sanitize_text(content),
            "command": command,
        }

    return {
        "summary_md": _entry("summary.md", "make run-all"),
        "evaluation_md": _entry("evaluation.md", "make evaluate"),
    }


def make_handler(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    sample_dir: Path = DEFAULT_SAMPLE_CLAIM_DIR,
    results_dir: Path = DEFAULT_RESULTS_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to explicit read-only directories."""

    class VeriClaimUIHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(
            self,
            status: int,
            content_type: str,
            body: bytes,
            *,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _send_static(self, filename: str) -> None:
            try:
                body, content_type = load_static_asset(filename)
            except (KeyError, FileNotFoundError):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Static asset not found"})
                return
            extra = {"Content-Security-Policy": _CSP_HEADER} if filename == "index.html" else None
            self._send_bytes(HTTPStatus.OK, content_type, body, extra_headers=extra)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path in ("/", "/index.html"):
                self._send_static("index.html")
                return

            if path == "/static/styles.css":
                self._send_static("styles.css")
                return

            if path == "/static/app.js":
                self._send_static("app.js")
                return

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if path == "/api/cases":
                self._send_json(HTTPStatus.OK, {"cases": list_available_cases()})
                return

            if path == "/api/evaluation":
                self._send_json(HTTPStatus.OK, get_evaluation_documents(results_dir))
                return

            if path.startswith("/api/cases/"):
                raw_id = unquote(path[len("/api/cases/") :])
                try:
                    payload = run_demo_case(
                        raw_id,
                        data_dir=data_dir,
                        sample_dir=sample_dir,
                        clauses_path=clauses_path,
                    )
                except KeyError:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": sanitize_text(f"Unknown case_id: {raw_id}")},
                    )
                    return
                except Exception as exc:
                    self._send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": sanitize_text(f"Server error ({type(exc).__name__})")},
                    )
                    return
                self._send_json(HTTPStatus.OK, payload)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

    return VeriClaimUIHandler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    sample_dir: Path = DEFAULT_SAMPLE_CLAIM_DIR,
    results_dir: Path = DEFAULT_RESULTS_DIR,
    clauses_path: Path = DEFAULT_SYNTHETIC_CONTRACT_PATH,
) -> ThreadingHTTPServer:
    """Instantiate a localhost-only ThreadingHTTPServer (host must be loopback)."""
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError(f"Demo UI server must bind to localhost only, got: {host!r}")
    handler_cls = make_handler(
        data_dir=data_dir,
        sample_dir=sample_dir,
        results_dir=results_dir,
        clauses_path=clauses_path,
    )
    return ThreadingHTTPServer((host, port), handler_cls)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.ui.server",
        description="Start the offline VeriClaim localhost demo UI (Python stdlib only).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Localhost port on 127.0.0.1 (default: {DEFAULT_PORT}).",
    )
    args = parser.parse_args(argv)

    server = create_server(host=DEFAULT_HOST, port=args.port)
    actual_port = server.server_address[1]
    print(
        f"VeriClaim Demo UI running at http://{DEFAULT_HOST}:{actual_port} (Ctrl+C to stop)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down VeriClaim Demo UI.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
