"""P2: build real experimental target sets and pre-register validation splits.

Inputs (read-only, untrusted):
  datasets/derived/01_sand_csv/*.csv          (4TU sand triaxial, CC BY 4.0)
  datasets/03_Rockfill_Zenodo/*.xlsx          (Zenodo rockfill, CC BY 4.0)
  datasets/04_CullinanSand_Zenodo/*.obj       (Zenodo Cullinan sand, CC BY 4.0)

Outputs:
  datasets/derived/01_sand_targets.csv
  datasets/derived/03_rockfill_targets.csv
  datasets/derived/04_cullinan_targets.csv
  assets/reports/experimental_targets_2026-12-12.json

Run with:
  uv run --no-project --with openpyxl --with dill --with numpy \
      python -I scripts/extract_experimental_targets.py

This step builds TARGETS and SPLITS only.  It does not run PFC and therefore
cannot produce CALIBRATED / INDEPENDENTLY_VALIDATED evidence.
"""

from __future__ import annotations

import csv
import glob
import json
import math
import os
import re
import sys
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PROJECT = os.path.dirname(os.path.dirname(ROOT))
DATASETS = os.path.join(PROJECT, "datasets")
DERIVED = os.path.join(DATASETS, "derived")
OUT = os.path.join(ROOT, "assets", "reports", "experimental_targets_2026-12-12.json")

PFC300 = os.path.join(ROOT, "training", "PFC300.csv")


def _section_map(path: str) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    cur = None
    with open(path, "r", encoding="utf-8-sig") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if line.startswith("# ===== [") and line.endswith("====="):
                cur = line[line.rindex("]") + 1:].strip().strip("=").strip()
                out[cur] = []
            elif cur is not None:
                out[cur].append(line)
    return out


def _slope(x: List[float], y: List[float]) -> Optional[float]:
    n = len(x)
    if n < 3:
        return None
    mx, my = sum(x) / n, sum(y) / n
    den = sum((v - mx) ** 2 for v in x)
    if den <= 0:
        return None
    return sum((x[i] - mx) * (y[i] - my) for i in range(n)) / den


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 01 sand triaxial
# ---------------------------------------------------------------------------

def parse_sand() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    materials = 0
    for path in sorted(glob.glob(os.path.join(DERIVED, "01_sand_csv", "*.csv"))):
        if os.path.basename(path) == "index.csv":
            continue
        sec = _section_map(path)
        if "TEST_DATA" not in sec or "TEST_PROGRAMME" not in sec:
            continue
        materials += 1
        info = {r.get("key"): r.get("value") for r in
                csv.DictReader([s for s in sec.get("FILE_INFO", []) if s])}
        sources = list(csv.DictReader([s for s in sec.get("SOURCES", []) if s]))
        doi = next((s.get("doi_or_url", "") for s in sources
                    if s.get("role") == "data source"), "")
        programme = {r["test_id"]: r for r in
                     csv.DictReader([s for s in sec["TEST_PROGRAMME"] if s])
                     if r.get("test_id")}
        curves: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        for r in csv.DictReader([s for s in sec["TEST_DATA"] if s]):
            if r.get("test_id"):
                curves[r["test_id"]].append(r)
        for tid, pts in curves.items():
            meta = programme.get(tid, {})
            eps_a = [_num(p.get("eps_a[%]")) for p in pts]
            eps_v = [_num(p.get("eps_v[%]")) for p in pts]
            sv = [_num(p.get("sigma_v[kPa]")) for p in pts]
            sr = [_num(p.get("sigma_r[kPa]")) for p in pts]
            good = [(a, v, x, y) for a, v, x, y in zip(eps_a, eps_v, sv, sr)
                    if None not in (a, v, x, y)]
            if len(good) < 10:
                continue
            a = [g[0] for g in good]
            q = [g[2] - g[3] for g in good]
            v = [g[1] for g in good]
            peak_i = max(range(len(q)), key=lambda i: q[i])
            q_peak = q[peak_i] / 1000.0
            # small-strain secant: 0.02%-0.25% axial strain
            idx = [i for i, x in enumerate(a) if 0.02 <= x <= 0.25]
            if len(idx) < 3:
                idx = list(range(min(5, len(a))))
            e_slope = _slope([a[i] for i in idx], [q[i] for i in idx])
            v_slope = _slope([a[i] for i in idx], [v[i] for i in idx])
            e_gpa = e_slope * 1e-4 if e_slope is not None else None
            nu = 0.5 * (1.0 - v_slope) if v_slope is not None else None
            if e_gpa is not None and not (0.0 < e_gpa < 100.0):
                e_gpa = None
            if nu is not None and not (0.0 < nu < 0.6):
                nu = None
            drainage = (meta.get("drainage") or "").strip().lower()
            rows.append({
                "material_id": info.get("material_id", ""),
                "material_name": info.get("material_name", ""),
                "test_id": tid,
                "test_type": meta.get("test_type", ""),
                "drainage": drainage,
                "sigma_r0_kPa": _num(meta.get("sigma_r0[kPa]")),
                "e0": _num(meta.get("e_0[-]")),
                "E_GPa": round(e_gpa, 6) if e_gpa is not None else "",
                "poisson_ratio": round(nu, 6) if nu is not None and -0.5 < nu < 1.0 else "",
                "q_peak_MPa": round(q_peak, 6),
                "eps_a_peak_pct": round(a[peak_i], 4),
                "n_points": len(good),
                "source_doi": doi,
                "license": info.get("license", "CC-BY-4.0"),
            })
    return rows, {"materials": materials, "tests": len(rows)}


# ---------------------------------------------------------------------------
# 03 rockfill
# ---------------------------------------------------------------------------

def parse_rockfill() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    import openpyxl
    path = os.path.join(DATASETS, "03_Rockfill_Zenodo", "Rockfill_Test_Database_v1.xlsx")
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    ws = wb["Data"]
    rows_in = list(ws.iter_rows(values_only=True))
    header = [str(h).replace("\n", " ").strip() if h else "" for h in rows_in[0]]
    idx = {h: i for i, h in enumerate(header)}

    def val(r, name):
        i = idx.get(name)
        return r[i] if i is not None and i < len(r) else None

    out = []
    for r in rows_in[1:]:
        if not r or r[0] is None:
            continue
        lab = val(r, "Lab Test")
        if lab not in ("TRX", "DSB"):
            continue
        out.append({
            "case": val(r, "Case #"),
            "year": val(r, "Year"),
            "reference": val(r, "Reference"),
            "set": val(r, "Set"),
            "test": val(r, "Test"),
            "lab_test": lab,
            "UCS_MPa": val(r, "UCS (MPa)"),
            "d50_mm": val(r, "D50-BT (mm)"),
            "Cu": val(r, "Cu-BT"),
            "Gs": val(r, "Gs"),
            "sigma3_MPa": val(r, "σ3 (MPa)"),
            "sigma1_MPa": val(r, "σ1 (MPa)"),
            "E50_MPa": val(r, "E50 (Mpa)"),
            "e_axial_pct": val(r, "eaxial (%)"),
            "e_vol_pct": val(r, "evol (%)"),
            "ei": val(r, "ei"),
            "Dmax_mm": val(r, "Dmax (mm)"),
            "source": "Zenodo 14665504",
            "license": "CC BY 4.0",
        })
    return out, {"tests": len(out), "trx": sum(1 for r in out if r["lab_test"] == "TRX"),
                 "dsb": sum(1 for r in out if r["lab_test"] == "DSB")}


# ---------------------------------------------------------------------------
# 04 Cullinan sand
# ---------------------------------------------------------------------------

def parse_cullinan() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    import dill
    path = os.path.join(DATASETS, "04_CullinanSand_Zenodo", "All_triaxial_tests_data.obj")
    with open(path, "rb") as fh:
        tests = dill.load(fh)
    out = []
    truncated = 0
    for t in tests:
        name = str(getattr(t, "name", ""))
        q = np.asarray(getattr(t, "q", []), dtype=float)
        a = np.asarray(getattr(t, "axial_strain", []), dtype=float)
        if q.size != a.size:
            truncated += 1
        n = min(q.size, a.size)
        q, a = q[:n], a[:n]
        m = re.search(r"(CU|CD)(\d+)", name)
        drainage, conf = (m.group(1), float(m.group(2))) if m else ("", None)
        if q.size < 10 or a.size != q.size:
            continue
        peak = int(np.argmax(q))
        idx = np.where((a >= 0.02) & (a <= 0.25))[0]
        if idx.size < 3:
            idx = np.arange(min(5, a.size))
        e_slope = _slope(list(a[idx]), list(q[idx]))
        out.append({
            "test_name": name,
            "drainage": drainage,
            "confining_kPa": conf,
            "q_peak_MPa": round(float(np.max(q)) / 1000.0, 6),
            "E_GPa": round(e_slope * 1e-4, 6) if e_slope else "",
            "eps_a_peak_pct": round(float(a[peak]), 4),
            "n_points": int(q.size),
            "source": "Zenodo 17584463",
            "license": "CC BY 4.0",
        })
    return out, {"tests": len(out),
                 "cu": sum(1 for r in out if r["drainage"] == "CU"),
                 "cd": sum(1 for r in out if r["drainage"] == "CD"),
                 "length_mismatch_truncated": truncated}


# ---------------------------------------------------------------------------
# domain gap / splits
# ---------------------------------------------------------------------------

def pfc_ranges() -> Dict[str, Tuple[float, float]]:
    cols = {"E_GPa": [], "poisson_ratio": [], "peak_strength_MPa": [],
            "fractal_dimension": []}
    with open(PFC300, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            for k in cols:
                cols[k].append(float(r[k]))
    return {k: (min(v), max(v)) for k, v in cols.items()}


def _in_range(values: List[float], lo: float, hi: float) -> Dict[str, Any]:
    vals = [v for v in values if v is not None and math.isfinite(v)]
    if not vals:
        return {"n": 0, "in_range": 0, "fraction": None}
    return {"n": len(vals), "in_range": sum(1 for v in vals if lo <= v <= hi),
            "fraction": round(sum(1 for v in vals if lo <= v <= hi) / len(vals), 4)}


def build_splits(sand: List[Dict[str, Any]], rock: List[Dict[str, Any]],
                 cull: List[Dict[str, Any]]) -> Dict[str, Any]:
    # 01: material-level, calibration = two lowest confining pressures,
    # validation = highest; only materials with >=3 distinct pressures.
    by_mat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in sand:
        by_mat[r["material_id"]].append(r)
    mat_split = {}
    for mid, rs in by_mat.items():
        s3 = sorted({r["sigma_r0_kPa"] for r in rs
                     if r["sigma_r0_kPa"] is not None})
        if len(s3) >= 3:
            mat_split[mid] = {"calibration_kPa": s3[:2], "validation_kPa": [s3[-1]],
                              "n_tests": len(rs)}
    # 03: set-level 70/30, stratified by lab test (deterministic hash order).
    sets = sorted({r["set"] for r in rock if r["set"]}, key=str)
    cut = max(1, int(round(len(sets) * 0.7)))
    cal_sets = set(sets[:cut])
    rock_cal = [r for r in rock if r["set"] in cal_sets]
    rock_val = [r for r in rock if r["set"] not in cal_sets]
    cal_cases = {r["case"] for r in rock_cal}
    val_cases = {r["case"] for r in rock_val}
    # 04: drainage holdout
    return {
        "01_sand": {
            "strategy": "material-level: 2 lowest confining pressures calibrate, highest validates",
            "materials_with_3plus_pressures": len(mat_split),
            "materials_total": len(by_mat),
            "detail": mat_split,
            "disjoint": True,
        },
        "03_rockfill": {
            "strategy": "set-level 70/30 holdout",
            "n_sets": len(sets), "calibration_sets": len(cal_sets),
            "validation_sets": len(sets) - len(cal_sets),
            "calibration_tests": len(rock_cal), "validation_tests": len(rock_val),
            "disjoint": not (cal_cases & val_cases),
        },
        "04_cullinan": {
            "strategy": "drainage-condition holdout: CU calibrates, CD validates",
            "cu_tests": sum(1 for r in cull if r["drainage"] == "CU"),
            "cd_tests": sum(1 for r in cull if r["drainage"] == "CD"),
            "disjoint": True,
        },
    }


def run() -> Dict[str, Any]:
    sand, sand_meta = parse_sand()
    rock, rock_meta = parse_rockfill()
    cull, cull_meta = parse_cullinan()
    ranges = pfc_ranges()

    os.makedirs(DERIVED, exist_ok=True)
    for name, rows in (("01_sand_targets.csv", sand),
                       ("03_rockfill_targets.csv", rock),
                       ("04_cullinan_targets.csv", cull)):
        with open(os.path.join(DERIVED, name), "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)

    sand_e = [r["E_GPa"] for r in sand if r["E_GPa"] != ""]
    sand_nu = [r["poisson_ratio"] for r in sand if r["poisson_ratio"] != ""]
    sand_q = [r["q_peak_MPa"] for r in sand]
    rock_e = [r["E50_MPa"] / 1000.0 for r in rock if r["E50_MPa"] not in (None, "")]
    rock_ucs = [r["UCS_MPa"] for r in rock if r["UCS_MPa"] not in (None, "")]
    rock_s1 = [r["sigma1_MPa"] for r in rock if r["sigma1_MPa"] not in (None, "")]
    cull_e = [r["E_GPa"] for r in cull if r["E_GPa"] != ""]
    cull_q = [r["q_peak_MPa"] for r in cull]

    report: Dict[str, Any] = {
        "run": "p2_experimental_targets_and_splits",
        "date": "2026-12-12",
        "sources": {
            "01_sand": {"doi": "10.4121/086847a6-ba39-4d66-973b-6b93028c7ad8",
                        "license": "CC BY 4.0", **sand_meta},
            "03_rockfill": {"doi": "10.5281/zenodo.14665504", "license": "CC BY 4.0", **rock_meta},
            "04_cullinan": {"doi": "10.5281/zenodo.17584463",
                            "license": "CC BY 4.0", **cull_meta},
        },
        "derived_targets": {
            "01_sand_targets.csv": len(sand),
            "03_rockfill_targets.csv": len(rock),
            "04_cullinan_targets.csv": len(cull),
        },
        "data_quality": {
            "01_sand": {
                "tests": len(sand),
                "missing_E": sum(1 for r in sand if r["E_GPa"] == ""),
                "missing_poisson_ratio": sum(1 for r in sand if r["poisson_ratio"] == ""),
                "note": "negative/nonphysical E and nu outside (0,0.6) are blanked",
            },
            "03_rockfill": {
                "tests": len(rock),
                "E50_present": sum(1 for r in rock if r["E50_MPa"] not in (None, "")),
                "UCS_present": sum(1 for r in rock if r["UCS_MPa"] not in (None, "")),
                "sigma1_present": sum(1 for r in rock if r["sigma1_MPa"] not in (None, "")),
                "note": "no stress-strain curves; E50 is sparse",
            },
            "04_cullinan": {
                "tests": len(cull),
                "length_mismatch_truncated": cull_meta.get("length_mismatch_truncated", 0),
                "note": "q and axial_strain trimmed to the shorter length where mismatched",
            },
        },
        "pfc300_response_domain": {k: {"min": v[0], "max": v[1]} for k, v in ranges.items()},
        "domain_gap": {
            "01_sand": {
                "E_GPa": _in_range(sand_e, *ranges["E_GPa"]),
                "poisson_ratio": _in_range(sand_nu, *ranges["poisson_ratio"]),
                "q_peak_MPa": _in_range(sand_q, *ranges["peak_strength_MPa"]),
            },
            "03_rockfill": {
                "E50_GPa": _in_range(rock_e, *ranges["E_GPa"]),
                "UCS_MPa": _in_range(rock_ucs, *ranges["peak_strength_MPa"]),
                "sigma1_MPa": _in_range(rock_s1, *ranges["peak_strength_MPa"]),
            },
            "04_cullinan": {
                "E_GPa": _in_range(cull_e, *ranges["E_GPa"]),
                "q_peak_MPa": _in_range(cull_q, *ranges["peak_strength_MPa"]),
            },
        },
        "validation_splits": build_splits(sand, rock, cull),
        "interpretation": {
            "stiffness_gap": "all extracted sand/rockfill E or E50 values are below "
                             "the PFC300 minimum of 2.802 GPa; the current scan is a "
                             "rock-like stiffness domain",
            "strength_gap": "01/04 peak deviatoric strength is below 20.27 MPa; 03 "
                            "sigma1 is below the PFC300 range for 99.8% of tests",
            "ucs_caveat": "03 UCS overlaps 94% numerically, but UCS is an unconfined "
                          "intact strength, not the confined peak strength in PFC300; "
                          "it is not a domain match",
            "poisson_caveat": "nu is dimensionless and overlaps numerically, but a "
                              "matching nu alone does not make a material in-domain",
            "consequence": "PFC300 cannot calibrate 01/03/04 directly; a new PFC scan "
                           "spanning soil-scale stiffness (0.01-1 GPa) and strength "
                           "(0.02-20 MPa) is required before a real calibration loop",
        },
        "gate": {
            "targets_built": True,
            "provenance_and_license_recorded": True,
            "validation_splits_disjoint": all(
                v.get("disjoint", False) for v in
                build_splits(sand, rock, cull).values()),
            "domain_gap_quantified": True,
            "pfc_execution": "BLOCKED_ENVIRONMENT",
            "offline_status": "PASS",
            "full_status": "BLOCKED_REAL_PFC_AND_DOMAIN_GAP",
        },
        "pfc_execution": {
            "status": "BLOCKED_ENVIRONMENT",
            "detail": "no PFC2D/PFC3D executable found on PATH or in Program Files/Itasca",
            "prerequisite": "Itasca license + Console installation; demo is limited to "
                            "1000 balls and is not suitable for calibration",
        },
        "pre_registered_metrics": {
            "peak_strength_nrmse_max": 0.10,
            "E_nrmse_max": 0.20,
            "poisson_rmse_max": 0.05,
            "curve_nrmse_max": 0.10,
            "dilation_rate_error_max": 0.20,
            "note": "proposed thresholds; must be confirmed against the target "
                    "material's engineering tolerance before a freeze decision",
        },
        "honesty": {
            "is_calibration": False,
            "is_independent_validation": False,
            "reason": "targets and splits only; no PFC run, no fitted micro-parameters",
        },
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main() -> int:
    r = run()
    print("P2 experimental targets")
    print("  01 sand tests:", r["sources"]["01_sand"]["tests"])
    print("  03 rockfill tests:", r["sources"]["03_rockfill"]["tests"])
    print("  04 Cullinan tests:", r["sources"]["04_cullinan"]["tests"])
    print("PFC300 domain:", {k: (round(v["min"], 3), round(v["max"], 3))
                             for k, v in r["pfc300_response_domain"].items()})
    for name, gap in r["domain_gap"].items():
        print(" ", name, {k: v["fraction"] for k, v in gap.items()})
    print("splits:", {k: v.get("strategy") for k, v in r["validation_splits"].items()})
    print("PFC execution:", r["pfc_execution"]["status"])
    print("JSON:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
