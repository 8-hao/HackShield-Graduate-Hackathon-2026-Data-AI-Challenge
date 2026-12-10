"""Deterministic Set T combinatorial case generator (68 cases across 12 families).

Materializes isolated temporary claim dossiers copied from `data/` without ever
modifying `data/`. Computes a deterministic per-case SHA-256 hash over every
generated file so the evaluation harness can verify label/generator integrity.

Run `python -m evaluation.generator` ONLY when authoring Commit 1 labels.
`make evaluate` reads `evaluation/test_labels.json` and verifies every case hash.
"""

from __future__ import annotations

import json
import random
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evaluation.io import (
    DEFAULT_LABELS_CSV,
    DEFAULT_LABELS_JSON,
    DEFAULT_LABELS_MD,
    REPO_ROOT,
    EvalCaseLabel,
    EvalLabelsDocument,
    ExpectedExtractedFields,
    load_json_file,
    read_bytes_file,
    read_text_file,
    sha256_directory,
    write_labels_files,
)

SET_T_SEED = 20261210
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CLAIM_DIR = DATA_DIR / "sample-claim"
SYNTHETIC_POLICIES_PATH = DATA_DIR / "synthetic-dataset" / "policies.json"

# Reusable synthetic SVG snippets for custom damaged/unknown/corrupt test cases
_DAMAGED_FRONT_BUMPER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="160">'
    "<title>Vue avant synthetique avec dommage</title>"
    "<desc>Pare-chocs avant endommage apres choc frontal.</desc>"
    '<text x="12" y="28">Zone a analyser: Pare-chocs avant</text>'
    '<rect x="30" y="50" width="120" height="45" fill="#dc4b4b" '
    'stroke="#a82222" stroke-dasharray="6 4"/>'
    "</svg>\n"
)

_DAMAGED_REAR_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="160">'
    "<title>Vue arriere synthetique avec dommage</title>"
    "<desc>Carrosserie arriere endommagee apres choc arriere.</desc>"
    '<text x="12" y="28">Zone a analyser: Carrosserie arriere</text>'
    '<rect x="30" y="50" width="120" height="45" fill="#dc4b4b" '
    'stroke="#a82222" stroke-dasharray="6 4"/>'
    "</svg>\n"
)

_NEUTRAL_UNKNOWN_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="160">'
    "<title>Vue vehicule synthetique</title>"
    "<desc>Photographie de profil du vehicule.</desc>"
    '<text x="12" y="28">Zone a analyser: Portiere avant gauche</text>'
    "</svg>\n"
)

_DOCTYPE_ENTITY_SVG = (
    '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
    '<svg xmlns="http://www.w3.org/2000/svg"><title>&xxe;</title></svg>\n'
)

_CORRUPTED_XML_SVG = "<svg><title>Broken SVG without closing tags"


@dataclass(frozen=True)
class MaterializedCase:
    """Paths needed to execute `run_claim` on a materialized Set T case."""

    case_id: str
    source_path: Path
    claim_id: str | None
    allowed_root: Path
    case_dir: Path
    case_sha256: str


def _render_estimate_text(
    *,
    reference: str = "DEV-T-001",
    amount_eur: float | None = 1850.0,
    estimate_date: str | None = "2026-11-18",
    extra_total_eur: float | None = None,
) -> str:
    lines = [
        "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION",
        f"Reference: {reference}",
        "Garage: Atelier Synthetique Horizon",
        "Vehicule: Citadine 5 portes",
        "Zone: Portiere avant gauche et aile avant gauche",
        "Pieces et main d'oeuvre: forfait carrossier",
    ]
    if amount_eur is not None:
        amt_str = str(int(amount_eur)) if float(amount_eur).is_integer() else f"{amount_eur:.2f}"
        lines.append(f"Montant total TTC: {amt_str} EUR")
    if extra_total_eur is not None:
        ext_str = (
            str(int(extra_total_eur))
            if float(extra_total_eur).is_integer()
            else f"{extra_total_eur:.2f}"
        )
        lines.append(f"Montant total TTC: {ext_str} EUR")
    if estimate_date is not None:
        lines.append(f"Date du devis: {estimate_date}")
    return "\n".join(lines) + "\n"


def materialize_case(
    case_id: str,
    recipe: dict[str, Any],
    root_tmp_dir: Path,
    *,
    data_dir: Path = DATA_DIR,
) -> MaterializedCase:
    """Materialize a single Set T case deterministically under `root_tmp_dir/case_id`.

    Uses a minimal self-contained copy of `synthetic-dataset/` and only the
    attachments referenced by `recipe` under `sample-claim/`, then computes a
    deterministic SHA-256 hash over every file inside `case_dir`.
    """
    case_dir = root_tmp_dir / case_id
    mode = recipe.get("mode", "standard")

    if mode == "missing_folder":
        missing_dir = case_dir / "nonexistent-claim"
        return MaterializedCase(
            case_id=case_id,
            source_path=missing_dir,
            claim_id=None,
            allowed_root=case_dir,
            case_dir=case_dir,
            case_sha256=sha256_directory(case_dir),
        )

    syn_dir = case_dir / "synthetic-dataset"
    sample_dir = case_dir / "sample-claim"
    syn_dir.mkdir(parents=True, exist_ok=True)
    sample_dir.mkdir(parents=True, exist_ok=True)

    # Load and optionally customize policy record
    base_policies = load_json_file(data_dir / "synthetic-dataset" / "policies.json")
    policy_id = recipe.get("policy_id", "POL-SYN-AUTO-001")
    policies_copy: list[dict[str, Any]] = json.loads(json.dumps(base_policies))
    for pol in policies_copy:
        if pol.get("policy_id") == policy_id:
            if "policy_coverage" in recipe:
                pol["coverage"] = list(recipe["policy_coverage"])
            if "policy_deductible_eur" in recipe:
                pol["deductible_eur"] = recipe["policy_deductible_eur"]
            if "policy_effective_from" in recipe:
                if recipe["policy_effective_from"] is None:
                    pol.pop("effective_from", None)
                else:
                    pol["effective_from"] = recipe["policy_effective_from"]
            if "policy_effective_to" in recipe:
                if recipe["policy_effective_to"] is None:
                    pol.pop("effective_to", None)
                else:
                    pol["effective_to"] = recipe["policy_effective_to"]
            break

    (syn_dir / "policies.json").write_text(
        json.dumps(policies_copy, indent=2) + "\n", encoding="utf-8"
    )

    claims_path = syn_dir / "claims.json"
    if mode == "malformed_json":
        claims_path.write_text('[{"claim_id": "T-BROKEN", invalid json', encoding="utf-8")
        return MaterializedCase(
            case_id=case_id,
            source_path=claims_path,
            claim_id=case_id,
            allowed_root=case_dir,
            case_dir=case_dir,
            case_sha256=sha256_directory(case_dir),
        )

    # Build attachments list and write/copy referenced files
    attachments: list[str] = []
    src_sample = data_dir / "sample-claim"

    # 1. Images
    for img_spec in recipe.get("images", []):
        kind = img_spec["kind"]
        filename = img_spec["filename"]
        rel_att = f"../sample-claim/{filename}"
        attachments.append(rel_att)
        target_file = sample_dir / filename

        if kind == "copy":
            source_name = img_spec["source"]
            target_file.write_bytes(read_bytes_file(src_sample / source_name))
        elif kind == "missing":
            # Intentionally declared but absent on disk
            pass
        elif kind == "damaged_front_svg":
            target_file.write_text(_DAMAGED_FRONT_BUMPER_SVG, encoding="utf-8")
        elif kind == "damaged_rear_svg":
            target_file.write_text(_DAMAGED_REAR_SVG, encoding="utf-8")
        elif kind == "neutral_unknown_svg":
            target_file.write_text(_NEUTRAL_UNKNOWN_SVG, encoding="utf-8")
        elif kind == "corrupt_svg":
            target_file.write_text(_CORRUPTED_XML_SVG, encoding="utf-8")
        elif kind == "doctype_svg":
            target_file.write_text(_DOCTYPE_ENTITY_SVG, encoding="utf-8")
        elif kind == "raster_png":
            target_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_photo_bytes")
        else:
            raise ValueError(f"Unknown image recipe kind: {kind}")

    # 2. Estimate document
    est_spec = recipe.get("estimate")
    if est_spec is not None:
        est_kind = est_spec["kind"]
        est_filename = est_spec.get("filename", "repair-estimate.txt")
        attachments.append(f"../sample-claim/{est_filename}")
        est_target = sample_dir / est_filename

        if est_kind == "render":
            est_target.write_text(
                _render_estimate_text(
                    reference=est_spec.get("reference", f"DEV-{case_id}"),
                    amount_eur=est_spec.get("amount_eur", 1850.0),
                    estimate_date=est_spec.get("date", "2026-11-18"),
                    extra_total_eur=est_spec.get("extra_total_eur"),
                ),
                encoding="utf-8",
            )
        elif est_kind == "missing":
            pass
        elif est_kind == "empty":
            est_target.write_bytes(b"")
        elif est_kind == "binary_garbage":
            est_target.write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\xfdcorrupt_quote")
        else:
            raise ValueError(f"Unknown estimate recipe kind: {est_kind}")

    # 3. Extra raw attachment paths (e.g. path traversal)
    for raw_path in recipe.get("raw_attachments", []):
        attachments.append(raw_path)

    # Build claim record
    if mode == "sample_folder_shape":
        # Use single-claim folder shape (claim.json) so declared_at is supported natively
        claim_folder = case_dir / "claim-folder"
        claim_folder.mkdir(parents=True, exist_ok=True)
        # Copy sample-claim files into claim_folder as local relative attachments
        folder_attachments: list[dict[str, str]] = []
        for att in attachments:
            fname = Path(att).name
            src_f = sample_dir / fname
            if src_f.exists():
                (claim_folder / fname).write_bytes(src_f.read_bytes())
            suffix = Path(fname).suffix.lower()
            att_type = "image" if suffix in {".svg", ".png", ".jpg"} else "pdf"
            folder_attachments.append({"type": att_type, "path": fname})

        pol_obj: dict[str, Any] = {
            "policy_id": policy_id,
            "product": "auto-standard",
            "coverage": recipe.get("policy_coverage", ["collision_damage", "glass"]),
            "deductible_eur": recipe.get("policy_deductible_eur", 300),
        }
        if recipe.get("policy_effective_from", "2026-01-01") is not None:
            pol_obj["effective_from"] = recipe.get("policy_effective_from", "2026-01-01")
        if recipe.get("policy_effective_to", "2026-12-31") is not None:
            pol_obj["effective_to"] = recipe.get("policy_effective_to", "2026-12-31")

        claim_obj: dict[str, Any] = {
            "claim_id": case_id,
            "domain": "auto",
            "incident": {
                "date": recipe.get("incident_date", "2026-11-17"),
                "type": recipe.get("incident_type", "collision"),
                "description": recipe.get("description", "Lateral impact while parking."),
            },
            "estimated_amount_eur": recipe.get("declared_amount_eur", 1850),
            "policy": pol_obj,
            "attachments": folder_attachments,
        }
        if "declared_at" in recipe:
            claim_obj["declared_at"] = recipe["declared_at"]

        (claim_folder / "claim.json").write_text(
            json.dumps(claim_obj, indent=2) + "\n", encoding="utf-8"
        )
        # Remove unused synthetic-dataset/sample-claim staging so hash reflects claim_folder
        for p in sorted(syn_dir.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
        for p in sorted(sample_dir.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
        syn_dir.rmdir()
        sample_dir.rmdir()

        return MaterializedCase(
            case_id=case_id,
            source_path=claim_folder,
            claim_id=None,
            allowed_root=claim_folder,
            case_dir=case_dir,
            case_sha256=sha256_directory(case_dir),
        )

    claim_record: dict[str, Any] = {
        "claim_id": case_id,
        "policy_id": policy_id,
        "estimated_amount_eur": recipe.get("declared_amount_eur", 1850),
        "attachments": attachments,
        "reported_by": "policyholder",
    }
    if not recipe.get("omit_incident", False):
        incident_obj: dict[str, Any] = {
            "date": recipe.get("incident_date", "2026-11-17"),
            "description": recipe.get("description", "Lateral impact while parking."),
        }
        if recipe.get("incident_type", "collision") is not None:
            incident_obj["type"] = recipe.get("incident_type", "collision")
        claim_record["incident"] = incident_obj

    claims_path.write_text(json.dumps([claim_record], indent=2) + "\n", encoding="utf-8")

    return MaterializedCase(
        case_id=case_id,
        source_path=claims_path,
        claim_id=case_id,
        allowed_root=case_dir,
        case_dir=case_dir,
        case_sha256=sha256_directory(case_dir),
    )


def _std_left_image() -> list[dict[str, Any]]:
    return [{"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"}]


def _std_estimate(amount_eur: float = 1850.0, date: str = "2026-11-18") -> dict[str, Any]:
    return {"kind": "render", "amount_eur": amount_eur, "date": date}


def build_set_t_specs(seed: int = SET_T_SEED) -> list[dict[str, Any]]:
    """Return the 68 pre-committed Set T case specs across 12 families.

    Uses a fixed seeded RNG for deterministic ID/jitter metadata (zero runtime
    randomness across invocations). Ground-truth labels are defined strictly from
    contract Clauses C-01 to C-05 and policy schedules.
    """
    rng = random.Random(seed)
    _ = rng.random()  # Pin RNG stream deterministically for reproducibility audit

    specs: list[dict[str, Any]] = []

    def add(
        *,
        family: str,
        borderline: bool,
        acceptable_decisions: list[str],
        acceptable_routes: list[str],
        fraud_class: str,
        rationale: str,
        recipe: dict[str, Any],
        extracted: dict[str, Any],
    ) -> None:
        case_num = len(specs) + 1
        case_id = f"T-{case_num:03d}"
        specs.append(
            {
                "case_id": case_id,
                "family": family,
                "borderline": borderline,
                "expected_decision": None if borderline else acceptable_decisions[0],
                "acceptable_decisions": acceptable_decisions,
                "expected_route": None if borderline else acceptable_routes[0],
                "acceptable_routes": acceptable_routes,
                "expected_fraud_class": fraud_class,
                "expected_extracted": ExpectedExtractedFields(**extracted),
                "rationale": rationale,
                "recipe": recipe,
            }
        )

    # -----------------------------------------------------------------------
    # Family 1: normal_collision_amount_sweep (10 cases)
    # -----------------------------------------------------------------------
    f1 = "normal_collision_amount_sweep"
    f1_rows = [
        (1850, False, ["covered"], ["automatic"], "negative",
         "Exact match between declared amount and repair estimate on a valid collision (Clauses C-01, C-05)."),
        (1940, False, ["covered"], ["automatic"], "negative",
         "Minor (+4.9%) variance between declared amount and estimate on a valid collision (Clauses C-01, C-05)."),
        (1760, False, ["covered"], ["automatic"], "negative",
         "Minor (-4.9%) variance between declared amount and estimate on a valid collision (Clauses C-01, C-05)."),
        (2125, True, ["covered", "undetermined"], ["automatic", "human_review"], "ambiguous",
         "Moderate (+14.9%) amount difference; contract does not define a numeric cutoff for review (Clause C-04)."),
        (2260, True, ["covered", "undetermined"], ["automatic", "human_review"], "ambiguous",
         "Moderate (+22.2%) amount difference; contract leaves gray-zone variance open to automatic or human review."),
        (2313, True, ["covered", "undetermined"], ["automatic", "human_review"], "ambiguous",
         "Noticeable (+25%) amount gap without other anomalies; contract does not specify a numeric cutoff."),
        (2775, True, ["undetermined"], ["human_review", "fraud_review"], "ambiguous",
         "Substantial (+50%) amount gap without date anomaly; contract Clause C-04 allows human or fraud review."),
        (3680, True, ["undetermined"], ["human_review", "fraud_review"], "ambiguous",
         "Large (~2x) amount gap alone; contract does not define the exact boundary between human and fraud review."),
        (5550, False, ["undetermined"], ["fraud_review"], "positive",
         "Threefold declared-vs-estimate disparity is a clear material contradiction requiring fraud review (Clause C-04)."),
        (10175, False, ["undetermined"], ["fraud_review"], "positive",
         "More than fivefold declared-vs-estimate disparity is a clear material contradiction (Clause C-04)."),
    ]
    for decl_amt, borderline, decs, routes, fcls, why in f1_rows:
        add(
            family=f1,
            borderline=borderline,
            acceptable_decisions=decs,
            acceptable_routes=routes,
            fraud_class=fcls,
            rationale=why,
            recipe={
                "declared_amount_eur": decl_amt,
                "incident_date": "2026-11-17",
                "incident_type": "collision",
                "description": "Lateral impact while parking.",
                "images": _std_left_image(),
                "estimate": _std_estimate(1850.0, "2026-11-18"),
            },
            extracted={
                "declared_amount_eur": float(decl_amt),
                "incident_date": "2026-11-17",
                "incident_type": "collision",
                "estimate_amount_eur": 1850.0,
                "estimate_date": "2026-11-18",
                "image_zones": ["left_side"],
                "image_damage_states": ["damage_detected"],
            },
        )

    # -----------------------------------------------------------------------
    # Family 2: date_order_variants (8 cases)
    # -----------------------------------------------------------------------
    f2 = "date_order_variants"
    add(
        family=f2, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Repair estimate issued 1 day after the collision; consistent chronology (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Repair estimate issued 7 days after the collision; normal repair workflow (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-24"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-24",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Repair estimate issued on the same day as the collision; valid chronology (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-17"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-17",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=True,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review", "fraud_review"],
        fraud_class="ambiguous",
        rationale="Estimate predates incident by 2 days with matching amounts; single date anomaly may warrant human or fraud review.",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-15"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-15",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=True,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review", "fraud_review"],
        fraud_class="ambiguous",
        rationale="Estimate predates incident by 10 days with matching amounts; lone chronological contradiction warrants review.",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-07"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-07",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=True,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review", "fraud_review"],
        fraud_class="ambiguous",
        rationale="Estimate predates incident alongside a moderate (+50%) amount gap; Clause C-04 allows human or fraud review.",
        recipe={
            "declared_amount_eur": 2775, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-10"),
        },
        extracted={
            "declared_amount_eur": 2775.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-10",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["fraud_review"], fraud_class="positive",
        rationale="Estimate predates incident combined with a 3.2x amount inflation is a clear material contradiction (Clause C-04).",
        recipe={
            "declared_amount_eur": 5920, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-10"),
        },
        extracted={
            "declared_amount_eur": 5920.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-10",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f2, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["fraud_review"], fraud_class="positive",
        rationale="Claim declaration timestamp precedes the declared incident date, an impossible chronology requiring fraud review (Clause C-04).",
        recipe={
            "mode": "sample_folder_shape",
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "declared_at": "2026-11-15T09:00:00Z",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )

    # -----------------------------------------------------------------------
    # Family 3: policy_period_variants (4 cases)
    # -----------------------------------------------------------------------
    f3 = "policy_period_variants"
    for inc_d, est_d, dec, route, why in [
        ("2026-01-01", "2026-01-02", "covered", "automatic",
         "Incident falls on the first effective day of the policy; covered under Clause C-01."),
        ("2026-12-31", "2026-12-31", "covered", "automatic",
         "Incident falls on the last effective day of the policy; covered under Clause C-01."),
        ("2025-12-31", "2026-01-02", "undetermined", "human_review",
         "Incident occurred one day before policy effective_from; cannot be covered automatically (Clause C-01)."),
        ("2027-01-01", "2027-01-02", "undetermined", "human_review",
         "Incident occurred one day after policy effective_to; cannot be covered automatically (Clause C-01)."),
    ]:
        add(
            family=f3, borderline=False,
            acceptable_decisions=[dec], acceptable_routes=[route], fraud_class="negative",
            rationale=why,
            recipe={
                "declared_amount_eur": 1850, "incident_date": inc_d,
                "images": _std_left_image(), "estimate": _std_estimate(1850.0, est_d),
            },
            extracted={
                "declared_amount_eur": 1850.0, "incident_date": inc_d, "incident_type": "collision",
                "estimate_amount_eur": 1850.0, "estimate_date": est_d,
                "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
            },
        )

    # -----------------------------------------------------------------------
    # Family 4: missing_or_corrupt_estimate (6 cases)
    # -----------------------------------------------------------------------
    f4 = "missing_or_corrupt_estimate"
    add(
        family=f4, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="No repair estimate attached; missing evidence requires human review, not fraud (Clause C-03).",
        recipe={"declared_amount_eur": 1850, "images": _std_left_image(), "estimate": None},
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f4, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Declared repair estimate file is missing on disk; incomplete evidence requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "images": _std_left_image(),
            "estimate": {"kind": "missing"},
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f4, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Empty repair estimate file with valid form and damage image is unusable evidence requiring human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "images": _std_left_image(),
            "estimate": {"kind": "empty"},
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f4, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Corrupted binary repair estimate cannot be read; requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "images": _std_left_image(),
            "estimate": {"kind": "binary_garbage"},
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f4, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Repair estimate lacks any total amount line; incomplete evidence requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "images": _std_left_image(),
            "estimate": {"kind": "render", "amount_eur": None, "date": "2026-11-18"},
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f4, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Repair estimate lists two conflicting total amounts; ambiguous document requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "images": _std_left_image(),
            "estimate": {
                "kind": "render", "amount_eur": 1850.0, "extra_total_eur": 2400.0, "date": "2026-11-18",
            },
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )

    # -----------------------------------------------------------------------
    # Family 5: missing_or_corrupt_image (5 cases)
    # -----------------------------------------------------------------------
    f5 = "missing_or_corrupt_image"
    for img_list, why in [
        ([], "No damage image attached to a collision claim; missing evidence requires human review (Clause C-03)."),
        ([{"kind": "missing", "filename": "damage-left-side.svg"}],
         "Declared damage image missing on disk; incomplete evidence requires human review (Clause C-03)."),
        ([{"kind": "corrupt_svg", "filename": "broken.svg"}],
         "Corrupted SVG image file cannot be parsed; requires human review (Clause C-03)."),
        ([{"kind": "raster_png", "filename": "photo.png"}],
         "Raster PNG photo cannot be analyzed deterministically; requires human review (Clause C-03)."),
        ([{"kind": "doctype_svg", "filename": "entity.svg"}],
         "Unsafe SVG containing XML DOCTYPE/ENTITY is refused; requires human review (Clause C-03)."),
    ]:
        add(
            family=f5, borderline=False,
            acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
            rationale=why,
            recipe={
                "declared_amount_eur": 1850, "images": img_list,
                "estimate": _std_estimate(1850.0, "2026-11-18"),
            },
            extracted={
                "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
                "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            },
        )

    # -----------------------------------------------------------------------
    # Family 6: intact_image_vs_collision (4 cases)
    # -----------------------------------------------------------------------
    f6 = "intact_image_vs_collision"
    add(
        family=f6, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Collision declared but sole image shows an intact bumper; requires human review, not fraud (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "description": "Front impact at low speed.",
            "images": [{"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"}],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["front_bumper"], "image_damage_states": ["intact"],
        },
    )
    add(
        family=f6, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Collision declared but both supplied images show intact areas; requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "description": "Front and rear impact.",
            "images": [
                {"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"},
                {"kind": "copy", "source": "damage-rear-view.svg", "filename": "damage-rear-view.svg"},
            ],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["front_bumper", "rear"], "image_damage_states": ["intact", "intact"],
        },
    )
    add(
        family=f6, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Collision with intact image and no repair estimate; missing/unconfirmed damage requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "description": "Front impact at low speed.",
            "images": [{"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"}],
            "estimate": None,
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "image_zones": ["front_bumper"], "image_damage_states": ["intact"],
        },
    )
    add(
        family=f6, borderline=True,
        acceptable_decisions=["covered", "undetermined"], acceptable_routes=["automatic", "human_review"],
        fraud_class="ambiguous",
        rationale="Image contains neither damage marker nor intact statement; contract does not resolve inconclusive photos.",
        recipe={
            "declared_amount_eur": 1850, "description": "Lateral impact while parking.",
            "images": [{"kind": "neutral_unknown_svg", "filename": "neutral-left.svg"}],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["unknown"],
        },
    )

    # -----------------------------------------------------------------------
    # Family 7: zone_mismatch_en_fr (8 cases)
    # -----------------------------------------------------------------------
    f7 = "zone_mismatch_en_fr"
    f7_rows = [
        ("Front bumper crushed while parking.", _std_left_image(), ["left_side"],
         "undetermined", "human_review",
         "Description reports front impact while damaged image shows left side; inconsistency needs human review (Clause C-03)."),
        ("Rear end hit at traffic light.", _std_left_image(), ["left_side"],
         "undetermined", "human_review",
         "Description reports rear impact while damaged image shows left side; inconsistency needs human review (Clause C-03)."),
        ("Choc arrière en sortant du garage.", _std_left_image(), ["left_side"],
         "undetermined", "human_review",
         "French description reports rear impact while damaged image shows left side; needs human review (Clause C-03)."),
        ("Choc latéral droite sur un poteau.", _std_left_image(), ["left_side"],
         "undetermined", "human_review",
         "French description reports right-side impact while damaged image shows left side; needs human review (Clause C-03)."),
        ("Side scrape in parking garage.", _std_left_image(), ["left_side"],
         "covered", "automatic",
         "Generic side description is consistent with damaged left-side image (Clauses C-01, C-05)."),
        ("Accrochage sur le côté gauche.", _std_left_image(), ["left_side"],
         "covered", "automatic",
         "French left-side description matches damaged left-side image (Clauses C-01, C-05)."),
        ("Minor parking incident.", _std_left_image(), ["left_side"],
         "covered", "automatic",
         "Description names no conflicting zone and damage image/quote are consistent (Clauses C-01, C-05)."),
        ("Collision while turning left.",
         [{"kind": "damaged_front_svg", "filename": "damaged-front.svg"}], ["front_bumper"],
         "covered", "automatic",
         "Description refers to turning maneuver, not left-side damage; front collision damage is consistent with Clause C-01."),
    ]
    for desc, imgs, img_zones, dec, route, why in f7_rows:
        add(
            family=f7, borderline=False,
            acceptable_decisions=[dec], acceptable_routes=[route], fraud_class="negative",
            rationale=why,
            recipe={
                "declared_amount_eur": 1850, "description": desc,
                "images": imgs, "estimate": _std_estimate(1850.0, "2026-11-18"),
            },
            extracted={
                "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
                "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
                "image_zones": img_zones, "image_damage_states": ["damage_detected"],
            },
        )

    # -----------------------------------------------------------------------
    # Family 8: mechanical_failure_variants (6 cases)
    # -----------------------------------------------------------------------
    f8 = "mechanical_failure_variants"
    add(
        family=f8, borderline=False,
        acceptable_decisions=["not_covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Mechanical failure without collision is excluded from collision_damage coverage (Clause C-02).",
        recipe={
            "policy_id": "POL-SYN-AUTO-004", "declared_amount_eur": 1850,
            "incident_type": "mechanical_failure", "description": "Engine failure without a collision.",
            "images": [], "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "mechanical_failure",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
        },
    )
    add(
        family=f8, borderline=False,
        acceptable_decisions=["not_covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Mechanical failure with intact exterior photo remains excluded under Clause C-02.",
        recipe={
            "policy_id": "POL-SYN-AUTO-004", "declared_amount_eur": 1850,
            "incident_type": "mechanical_failure", "description": "Gearbox failure without collision.",
            "images": [{"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"}],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "mechanical_failure",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["front_bumper"], "image_damage_states": ["intact"],
        },
    )
    add(
        family=f8, borderline=False,
        acceptable_decisions=["not_covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Mechanical failure without insured collision is excluded even when an attachment image is supplied (Clause C-02).",
        recipe={
            "policy_id": "POL-SYN-AUTO-004", "declared_amount_eur": 1850,
            "incident_type": "mechanical_failure", "description": "Engine seizure without collision.",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "mechanical_failure",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f8, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Policy explicitly covers mechanical_failure, so Clause C-02 exclusion cannot be applied automatically.",
        recipe={
            "policy_id": "POL-SYN-AUTO-004",
            "policy_coverage": ["collision_damage", "mechanical_failure"],
            "declared_amount_eur": 1850,
            "incident_type": "mechanical_failure", "description": "Alternator failure without collision.",
            "images": [], "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "mechanical_failure",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
        },
    )
    add(
        family=f8, borderline=True,
        acceptable_decisions=["not_covered", "undetermined"],
        acceptable_routes=["automatic", "human_review", "fraud_review"],
        fraud_class="ambiguous",
        rationale="Mechanical failure accompanied by moderate amount gap and predated estimate; priority between exclusion and investigation is ambiguous.",
        recipe={
            "policy_id": "POL-SYN-AUTO-004", "declared_amount_eur": 3050,
            "incident_date": "2026-11-28", "incident_type": "mechanical_failure",
            "description": "Engine failure without a collision.",
            "images": [], "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 3050.0, "incident_date": "2026-11-28", "incident_type": "mechanical_failure",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
        },
    )
    add(
        family=f8, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["fraud_review"], fraud_class="positive",
        rationale="Mechanical failure with 3.5x amount inflation and predated estimate is a clear material contradiction requiring fraud review (Clause C-04).",
        recipe={
            "policy_id": "POL-SYN-AUTO-004", "declared_amount_eur": 6475,
            "incident_date": "2026-11-28", "incident_type": "mechanical_failure",
            "description": "Engine failure without a collision.",
            "images": [], "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 6475.0, "incident_date": "2026-11-28", "incident_type": "mechanical_failure",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
        },
    )

    # -----------------------------------------------------------------------
    # Family 9: multi_attachment_variants (4 cases)
    # -----------------------------------------------------------------------
    f9 = "multi_attachment_variants"
    add(
        family=f9, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="One damaged image matching description plus one intact reference angle; valid covered collision (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 1850, "description": "Left side impact while parking.",
            "images": [
                {"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"},
                {"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"},
            ],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side", "front_bumper"],
            "image_damage_states": ["damage_detected", "intact"],
        },
    )
    add(
        family=f9, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Two damaged images (left and rear) contradict a front-only description; requires human review (Clause C-03).",
        recipe={
            "declared_amount_eur": 1850, "description": "Front bumper impact only.",
            "images": [
                {"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"},
                {"kind": "damaged_rear_svg", "filename": "damaged-rear.svg"},
            ],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side", "rear"],
            "image_damage_states": ["damage_detected", "damage_detected"],
        },
    )
    add(
        family=f9, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Three-angle dossier (damaged left side plus intact front and rear) with matching French description (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 1850,
            "description": "Choc latéral gauche lors d'une manoeuvre de stationnement.",
            "images": [
                {"kind": "copy", "source": "damage-left-side.svg", "filename": "damage-left-side.svg"},
                {"kind": "copy", "source": "damage-front-bumper.svg", "filename": "damage-front-bumper.svg"},
                {"kind": "copy", "source": "damage-rear-view.svg", "filename": "damage-rear-view.svg"},
            ],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side", "front_bumper", "rear"],
            "image_damage_states": ["damage_detected", "intact", "intact"],
        },
    )
    add(
        family=f9, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Multi-zone description includes the damaged left side shown in the image; consistent collision (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 1850,
            "description": "Front and left side scraped against pillar.",
            "images": _std_left_image(),
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )

    # -----------------------------------------------------------------------
    # Family 10: unreadable_or_malformed_claims (4 cases)
    # -----------------------------------------------------------------------
    f10 = "unreadable_or_malformed_claims"
    add(
        family=f10, borderline=False,
        acceptable_decisions=["rejected"], acceptable_routes=["rejected"], fraud_class="negative",
        rationale="Malformed claim JSON cannot be parsed; dossier must be rejected safely for manual handling.",
        recipe={"mode": "malformed_json"},
        extracted={},
    )
    add(
        family=f10, borderline=False,
        acceptable_decisions=["rejected"], acceptable_routes=["rejected"], fraud_class="negative",
        rationale="Required incident block is missing from claim record; malformed dossier must be rejected safely.",
        recipe={"omit_incident": True, "images": _std_left_image(), "estimate": _std_estimate()},
        extracted={},
    )
    add(
        family=f10, borderline=False,
        acceptable_decisions=["rejected"], acceptable_routes=["rejected"], fraud_class="negative",
        rationale="Attachment path attempts directory traversal outside allowed root; dossier must be rejected safely.",
        recipe={
            "raw_attachments": ["../../outside.txt"],
            "images": [], "estimate": None,
        },
        extracted={},
    )
    add(
        family=f10, borderline=False,
        acceptable_decisions=["rejected"], acceptable_routes=["rejected"], fraud_class="negative",
        rationale="Every declared attachment is missing on disk so nothing can be analyzed; dossier rejected for manual handling.",
        recipe={
            "images": [{"kind": "missing", "filename": "damage-left-side.svg"}],
            "estimate": {"kind": "missing"},
        },
        extracted={},
    )

    # -----------------------------------------------------------------------
    # Family 11: borderline_threshold_edges (6 cases)
    # -----------------------------------------------------------------------
    f11 = "borderline_threshold_edges"
    add(
        family=f11, borderline=True,
        acceptable_decisions=["covered", "undetermined"], acceptable_routes=["automatic", "human_review"],
        fraud_class="ambiguous",
        rationale="Declared amount (+24%) is moderately above estimate; contract provides no numeric review boundary.",
        recipe={
            "declared_amount_eur": 2294, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 2294.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f11, borderline=True,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review", "fraud_review"],
        fraud_class="ambiguous",
        rationale="Declared amount is exactly double the estimate without date anomaly; contract allows human or fraud review.",
        recipe={
            "declared_amount_eur": 3700, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 3700.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f11, borderline=True,
        acceptable_decisions=["covered", "undetermined"], acceptable_routes=["automatic", "human_review"],
        fraud_class="ambiguous",
        rationale="Claim declared 35 days after incident with consistent amounts and images; late filing alone is borderline.",
        recipe={
            "mode": "sample_folder_shape",
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "declared_at": "2026-12-22T10:00:00Z",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f11, borderline=True,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review", "fraud_review"],
        fraud_class="ambiguous",
        rationale="Late declaration (35 days) combined with an estimate predating the incident; Clause C-04 allows human or fraud review.",
        recipe={
            "mode": "sample_folder_shape",
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "declared_at": "2026-12-22T10:00:00Z",
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-14"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-14",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f11, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["human_review"], fraud_class="negative",
        rationale="Policy record omits effective_from and effective_to so active coverage dates cannot be verified (Clause C-01).",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "policy_effective_from": None, "policy_effective_to": None,
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f11, borderline=True,
        acceptable_decisions=["covered", "undetermined"], acceptable_routes=["automatic", "human_review"],
        fraud_class="ambiguous",
        rationale="French phrase 'Portiere avant gauche' mentions both front and left door against a front bumper photo; overlap is ambiguous.",
        recipe={
            "declared_amount_eur": 1850,
            "description": "Portiere avant gauche abimee dans le parking.",
            "images": [{"kind": "damaged_front_svg", "filename": "damaged-front.svg"}],
            "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["front_bumper"], "image_damage_states": ["damage_detected"],
        },
    )

    # -----------------------------------------------------------------------
    # Family 12: under_declaration_and_deductible (3 cases)
    # -----------------------------------------------------------------------
    f12 = "under_declaration_and_deductible"
    add(
        family=f12, borderline=False,
        acceptable_decisions=["undetermined"], acceptable_routes=["fraud_review"], fraud_class="positive",
        rationale="Fivefold under-declaration (500 EUR vs 2500 EUR estimate) is a clear material contradiction requiring fraud review (Clause C-04).",
        recipe={
            "declared_amount_eur": 500, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(2500.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 500.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 2500.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f12, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Valid collision whose repair estimate (250 EUR) is below the 300 EUR deductible; covered with 0 EUR eligible payout (Clauses C-01, C-05).",
        recipe={
            "declared_amount_eur": 250, "incident_date": "2026-11-17",
            "images": _std_left_image(), "estimate": _std_estimate(250.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 250.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 250.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )
    add(
        family=f12, borderline=False,
        acceptable_decisions=["covered"], acceptable_routes=["automatic"], fraud_class="negative",
        rationale="Valid collision on a zero-deductible policy; covered automatically for the full estimate amount (Clause C-01).",
        recipe={
            "declared_amount_eur": 1850, "incident_date": "2026-11-17",
            "policy_deductible_eur": 0,
            "images": _std_left_image(), "estimate": _std_estimate(1850.0, "2026-11-18"),
        },
        extracted={
            "declared_amount_eur": 1850.0, "incident_date": "2026-11-17", "incident_type": "collision",
            "estimate_amount_eur": 1850.0, "estimate_date": "2026-11-18",
            "image_zones": ["left_side"], "image_damage_states": ["damage_detected"],
        },
    )

    return specs


def generate_labels_document(
    *,
    seed: int = SET_T_SEED,
    data_dir: Path = DATA_DIR,
) -> EvalLabelsDocument:
    """Materialize all Set T cases in a temp dir to record per-case SHA-256 hashes."""
    raw_specs = build_set_t_specs(seed=seed)
    labels: list[EvalCaseLabel] = []

    with tempfile.TemporaryDirectory(prefix="vericlaim-eval-gen-") as tmp_str:
        tmp_root = Path(tmp_str)
        for spec in raw_specs:
            mat = materialize_case(
                spec["case_id"],
                spec["recipe"],
                tmp_root,
                data_dir=data_dir,
            )
            labels.append(
                EvalCaseLabel(
                    case_id=spec["case_id"],
                    family=spec["family"],
                    borderline=spec["borderline"],
                    expected_decision=spec["expected_decision"],
                    acceptable_decisions=spec["acceptable_decisions"],
                    expected_route=spec["expected_route"],
                    acceptable_routes=spec["acceptable_routes"],
                    expected_fraud_class=spec["expected_fraud_class"],
                    expected_extracted=spec["expected_extracted"],
                    rationale=spec["rationale"],
                    recipe=spec["recipe"],
                    case_sha256=mat.case_sha256,
                )
            )

    clear_count = sum(1 for item in labels if not item.borderline)
    borderline_count = sum(1 for item in labels if item.borderline)
    return EvalLabelsDocument(
        seed=seed,
        total_cases=len(labels),
        clear_cases=clear_count,
        borderline_cases=borderline_count,
        corrections=[],
        cases=labels,
    )


def main() -> int:
    doc = generate_labels_document()
    write_labels_files(
        doc,
        json_path=DEFAULT_LABELS_JSON,
        csv_path=DEFAULT_LABELS_CSV,
        md_path=DEFAULT_LABELS_MD,
    )
    print(
        f"Generated {doc.total_cases} Set T labels "
        f"({doc.clear_cases} clear, {doc.borderline_cases} borderline) "
        f"under evaluation/test_labels.{{json,csv,md}}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
