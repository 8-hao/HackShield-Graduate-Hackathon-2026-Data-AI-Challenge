"""Read-only asset loader for VeriClaim demo UI (`results/*.md` and `ui_assets/static/*`).

Lives outside `src/` so the pipeline's raw-file I/O boundary (`tests/test_extraction.py`)
and evaluation-isolation boundary (`tests/test_evaluation.py`) stay untouched.
Restricted strictly to allow-listed UI static files and top-level `.md` files inside
the configured `results_dir` — never reads raw claim files.
"""

from __future__ import annotations

from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent / "static"

ALLOWED_STATIC_ASSETS: dict[str, str] = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}


def load_static_asset(filename: str) -> tuple[bytes, str]:
    """Return `(bytes, content_type)` for an allow-listed UI static file."""
    if filename not in ALLOWED_STATIC_ASSETS:
        raise KeyError(f"Static asset not allowed: {filename!r}")
    root_resolved = STATIC_DIR.resolve()
    target = (STATIC_DIR / filename).resolve()
    if not target.is_relative_to(root_resolved) or not target.is_file():
        raise FileNotFoundError(f"Static asset missing: {filename!r}")
    return target.read_bytes(), ALLOWED_STATIC_ASSETS[filename]


def load_markdown_report(results_dir: Path, filename: str) -> str | None:
    """Return UTF-8 text of `results_dir/filename` if it is a safe `.md` file, else None."""
    if Path(filename).name != filename or not filename.endswith(".md"):
        raise ValueError(f"Only top-level .md report files are allowed, got: {filename!r}")
    root_resolved = results_dir.resolve()
    target = (results_dir / filename).resolve()
    if not target.is_relative_to(root_resolved):
        raise ValueError(f"Refused path outside results directory: {filename!r}")
    if not target.exists() or not target.is_file():
        return None
    return target.read_text(encoding="utf-8")
