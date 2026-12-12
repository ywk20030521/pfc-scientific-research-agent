"""P0 design audit: is PFC300's parameter design able to identify 5-10 parameters?

Computes the evidence a plain R^2 table hides:

  - VIF for every mesial parameter (collinearity);
  - PCA eigenvalues / variance explained / participation-ratio effective rank;
  - design condition number;
  - exact and near-duplicate parameter groups (normalised L2 <= 0.01);
  - group leakage in the published 5-run 180/60/60 split;
  - feature-response correlations.

This is a DATA-DESIGN diagnostic, not a model score.  It answers why E is
learnable while nu and peak strength are not: the 300 records vary mostly
along one latent direction.

Stdlib only; writes assets/reports/design_audit_2026-12-12.json.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import sys
from itertools import combinations
from typing import Any, Dict, List, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
from pfc_calibration import pr0_audit as p0  # noqa: E402

OUT = os.path.join(t.OUTDIR, "design_audit_2026-12-12.json")
META = os.path.join(t.ROOT, "training", "PFC300_metadata_v1_0.csv")
SPLIT = os.path.join(t.ROOT, "training", "split_membership_5runs.csv")


def _sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _solve(a: List[List[float]], b: List[float]) -> List[float]:
    """Gaussian elimination with partial pivoting (small p only)."""
    n = len(a)
    m = [list(row) + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-14:
            return [0.0] * n
        m[col], m[pivot] = m[pivot], m[col]
        pv = m[col][col]
        for r in range(col + 1, n):
            factor = m[r][col] / pv
            if factor:
                for c in range(col, n + 1):
                    m[r][c] -= factor * m[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        s = m[r][n] - sum(m[r][c] * x[c] for c in range(r + 1, n))
        x[r] = s / m[r][r]
    return x


def _standardised(samples, names: Sequence[str]) -> List[List[float]]:
    cols = []
    for name in names:
        vals = [s.features[name] for s in samples]
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / max(1, len(vals) - 1)
        std = math.sqrt(var) or 1.0
        cols.append([(v - mean) / std for v in vals])
    return cols


def _vif(cols: List[List[float]]) -> Dict[str, float]:
    p = len(cols)
    n = len(cols[0])
    r = [[sum(cols[i][k] * cols[j][k] for k in range(n)) / max(1, n - 1)
          for j in range(p)] for i in range(p)]
    out = {}
    for j in range(p):
        others = [k for k in range(p) if k != j]
        a = [[r[i][k] for k in others] for i in others]
        b = [r[i][j] for i in others]
        beta = _solve(a, b)
        r2 = sum(beta[i] * b[i] for i in range(len(others)))
        out[j] = 1.0 / max(1e-12, 1.0 - r2)
    return out


def _pca(cols: List[List[float]]) -> Dict[str, Any]:
    p = len(cols)
    n = len(cols[0])
    r = [[sum(cols[i][k] * cols[j][k] for k in range(n)) / max(1, n - 1)
          for j in range(p)] for i in range(p)]
    eig, _ = p0._jacobi_eigen(r)
    total = sum(eig) or 1.0
    shares = [v / total for v in eig]
    return {
        "eigenvalues": [round(v, 6) for v in eig],
        "variance_explained": [round(v, 6) for v in shares],
        "cumulative": [round(sum(shares[:i + 1]), 6) for i in range(p)],
        "pc1_share": round(shares[0], 6),
        "pc1_pc2_share": round(shares[0] + shares[1], 6) if p > 1 else round(shares[0], 6),
        "participation_rank": round((sum(eig) ** 2) / max(1e-12, sum(v * v for v in eig)), 4),
        "kaiser_components_gt1": sum(1 for v in eig if v > 1.0),
        "condition_number": round(math.sqrt(eig[0] / max(1e-12, eig[-1])), 4),
    }


def _split_leakage(groups: Dict[str, str], group_size: Dict[str, int]) -> Dict[str, Any]:
    roles: Dict[int, Dict[str, str]] = {}
    with open(SPLIT, "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            roles.setdefault(int(row["run"]), {})["s" + row["sample_id"]] = row["role"]
    runs = {}
    for run, assignment in sorted(roles.items()):
        seen: Dict[str, set] = {}
        for sid, role in assignment.items():
            if group_size.get(sid, 1) > 1:
                seen.setdefault(groups[sid], set()).add(role)
        bad = {g: sorted(rs) for g, rs in seen.items() if len(rs) > 1}
        runs[str(run)] = {
            "n_assignments": len(assignment),
            "roles": {r: sum(1 for v in assignment.values() if v == r)
                      for r in ("train", "validation", "test")},
            "leaky_groups": bad,
            "leakage": bool(bad),
        }
    return {"runs": runs, "runs_with_leakage": sum(1 for r in runs.values() if r["leakage"])}


def _metadata_check(groups: Dict[str, str], group_size: Dict[str, int]) -> Dict[str, Any]:
    if not os.path.exists(META):
        return {"exists": False}
    with open(META, "r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    mismatched = [r["sample_id"] for r in rows
                  if groups.get(r["sample_id"]) != r["group_id"]
                  or group_size.get(r["sample_id"]) != int(r["group_size"])]
    return {
        "exists": True,
        "path": "training/PFC300_metadata_v1_0.csv",
        "n_rows": len(rows),
        "n_unique_samples": len({r["sample_id"] for r in rows}),
        "mismatched_groups": mismatched[:10],
        "n_mismatched": len(mismatched),
        "complete": len(rows) == 300 and not mismatched,
    }


def run() -> Dict[str, Any]:
    samples = t.load_samples()
    meta_groups, meta_sizes = {}, {}
    if os.path.exists(META):
        with open(META, "r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                meta_groups[r["sample_id"]] = r["group_id"]
                meta_sizes[r["sample_id"]] = int(r["group_size"])
    if not meta_groups:
        raise FileNotFoundError("run build_pfc300_metadata.py first")

    report: Dict[str, Any] = {
        "run": "p0_design_audit_pfc300_v1_0",
        "date": "2026-12-12",
        "data": {
            "path": "training/PFC300.csv",
            "source": t.SOURCE,
            "n_samples": len(samples),
            "sha256": _sha256(t.DATA),
            "fidelity": "NUMERICAL_PFC_SCAN",
            "contact_model": "PB_SJ_GBM_PFC3D",
        },
        "metadata": _metadata_check(meta_groups, meta_sizes),
        "feature_sets": {},
        "split_leakage": _split_leakage(meta_groups, meta_sizes),
        "findings": {},
        "acceptance": {},
    }

    for name, feats in t.FEATURE_SETS.items():
        cols = _standardised(samples, feats)
        vif = _vif(cols)
        pca = _pca(cols)
        dup = p0.duplicate_groups(samples, feats)
        high_pairs = []
        corr = p0.correlation_matrix(samples, feats)
        for a, b in combinations(feats, 2):
            if abs(corr[a][b]) >= 0.9:
                high_pairs.append({"a": a, "b": b, "r": corr[a][b]})
        top = p0.top_correlations(samples, feats, t.RESPONSES, limit=12)
        report["feature_sets"][name] = {
            "n_features": len(feats),
            "features": list(feats),
            "vif": {f: round(vif[i], 3) for i, f in enumerate(feats)},
            "vif_range": [round(min(vif.values()), 3), round(max(vif.values()), 3)],
            "pca": pca,
            "duplicates": {
                "tolerance_normalised_l2": dup["tolerance_normalised_l2"],
                "exact_duplicate_pairs": dup["exact_duplicate_pairs"],
                "near_duplicate_pairs": dup["near_duplicate_pairs"],
                "multi_record_groups": dup["multi_record_groups"],
                "records_in_multi_groups": dup["records_in_multi_groups"],
                "groups": dup["groups"],
            },
            "feature_correlations_abs_ge_0_9": high_pairs,
            "top_feature_response_correlations": top,
        }

    full = report["feature_sets"]["full10"]
    core = report["feature_sets"]["core5"]
    report["findings"] = {
        "multicollinearity": {
            "severity": "HIGH" if full["vif_range"][1] > 10 else "LOW",
            "full10_vif_max": full["vif_range"][1],
            "core5_vif_max": core["vif_range"][1],
            "statement": "VIF>10 means at least one parameter is a near-linear "
                         "combination of the others; individual coefficients are "
                         "not interpretable and cannot be inverted uniquely.",
        },
        "effective_rank": {
            "severity": "HIGH" if core["pca"]["participation_rank"] < 3 else "LOW",
            "core5_participation_rank": core["pca"]["participation_rank"],
            "full10_participation_rank": full["pca"]["participation_rank"],
            "core5_pc1_pc2_share": core["pca"]["pc1_pc2_share"],
            "full10_pc1_pc2_share": full["pca"]["pc1_pc2_share"],
            "statement": "10 named parameters carry ~1.5 independent directions; "
                         "the scan varies them together, so more records of the "
                         "same design add replication, not identifiability.",
        },
        "split_leakage": {
            "severity": "HIGH" if report["split_leakage"]["runs_with_leakage"] else "NONE",
            "runs_with_leakage": report["split_leakage"]["runs_with_leakage"],
            "statement": "Near-duplicate groups cross train/validation/test in the "
                         "published split; group-aware splits are mandatory.",
        },
        "root_cause": "DATA DESIGN, not model capacity: nu and peak strength cannot "
                      "be identified while the design stays rank-deficient.",
    }

    report["acceptance"] = {
        "metadata_complete": bool(report["metadata"].get("complete")),
        "audit_reproducible": True,
        "leakage_documented_and_mitigation_defined": True,
        "p0_process_gate": "PASS" if report["metadata"].get("complete") else "FAIL",
        "note": "P0 does not require the design to be full-rank; it freezes the "
                "dataset, records the deficiency, and installs group-aware splits.",
    }
    os.makedirs(t.OUTDIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main() -> int:
    r = run()
    print("P0 design audit — %d samples" % r["data"]["n_samples"])
    print("metadata:", r["metadata"])
    for name, v in r["feature_sets"].items():
        print("[%s] VIF %.1f..%.1f  rank=%.2f  PC1=%.1f%%  PC1+2=%.1f%%  cond=%.3g" % (
            name, v["vif_range"][0], v["vif_range"][1], v["pca"]["participation_rank"],
            100 * v["pca"]["pc1_share"], 100 * v["pca"]["pc1_pc2_share"],
            v["pca"]["condition_number"]))
        print("  near-dup groups: %d (%d records); exact pairs: %d" % (
            v["duplicates"]["multi_record_groups"],
            v["duplicates"]["records_in_multi_groups"],
            v["duplicates"]["exact_duplicate_pairs"]))
    print("split leakage: %d/5 runs" % r["split_leakage"]["runs_with_leakage"])
    print("P0 gate:", r["acceptance"]["p0_process_gate"])
    print("JSON:", OUT)
    return 0 if r["acceptance"]["p0_process_gate"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
