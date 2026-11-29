"""PR0-gated retraining: CV surrogate on REAL PFC300 data (Zenodo 21868039).

This is the successor to ``second_training_real_pfc300``. It keeps the same
quadratic-response-surface pipeline (surrogate.py v1.1.0) as the required
BASELINE, but adds the PR0 deep-audit gate described in the CV 6.0 review:

  - data profile, feature/response correlation and duplicate groups;
  - out-of-sample residual structure and full error distribution
    (MAE / RMSE / NRMSE / max / quantiles / skew / fitted bands);
  - Jacobian + SVD identifiability verdicts instead of importance ranking;
  - EI mathematical audit (closed form vs Monte-Carlo, fixed incumbent,
    pre-run predicted error explicitly labelled);
  - leakage gate: split disjointness, duplicate groups across splits,
    nested feature-set selection and SEEDED 5-fold CV.

The published 180/60/60 split (run 1, seed 42) remains the untouched holdout.
The script is stdlib-only and reproducible; it writes one machine-readable
JSON report to assets/reports/.

HONESTY: results are TESTED_NOT_REAL_ENV / REAL_DATA_TRAINED. PR0 diagnoses
the baseline; it does NOT add nonlinear models, does NOT prove parameter
inversion, and is NOT a calibration or independent validation. Active-learning
efficiency (eta) is PLANNED because it needs a real PFC oracle.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
import zipfile
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pfc_calibration.surrogate import (  # noqa: E402
    SurrogateModel, TrainingSample, cross_validate, fit_surrogate,
)
from pfc_calibration.spec_contracts import (  # noqa: E402
    EvidenceLabel, SplitStrategy, assert_no_group_leakage, promote_evidence,
    SplitRecord,
)
from pfc_calibration import pr0_audit as p0  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "training", "PFC300.csv")
OUTDIR = os.path.join(ROOT, "assets", "reports")
OUT = os.path.join(OUTDIR, "pfc300_training_2026-11-28.json")
SPLIT_LOCAL = os.path.join(ROOT, "training", "split_membership_5runs.csv")
SPLIT_ZIP = os.path.join(
    os.path.dirname(ROOT), "data", "external", "raw", "zenodo",
    "GBM_GA-BP", "GA-BP.zip")

FEATURE_SETS = {
    "core5": ["PB_c1_MPa", "PB_E_GPa", "PB_sigma_t_MPa",
              "PB_kn_ks_ratio", "PB_phi_deg"],
    "full10": ["PB_c1_MPa", "PB_c2_MPa", "PB_c3_MPa", "PB_c4_MPa",
               "PB_E_GPa", "PB_sigma_t_MPa", "PB_kn_ks_ratio", "PB_phi_deg",
               "SJ_kn_1e9_Pa_per_m", "SJ_phi_deg"],
}
RESPONSES = ["E_GPa", "poisson_ratio", "peak_strength_MPa"]
ALL_FEATURES = FEATURE_SETS["full10"]
SOURCE = "Zenodo21868039/PFC300.csv"
SEED = 42


def _sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def load_samples() -> List[TrainingSample]:
    if not os.path.exists(DATA):
        raise FileNotFoundError("训练数据缺失：%s" % DATA)
    with open(DATA, "r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != 300:
        raise ValueError("PFC300 应为 300 条记录，实际 %d" % len(rows))
    return [TrainingSample(
        sample_id="s%s" % r["sample_id"],
        features={f: float(r[f]) for f in ALL_FEATURES},
        responses={m: float(r[m]) for m in RESPONSES},
        data_boundary="REAL_PFC", source_ref=SOURCE,
    ) for r in rows]


def load_official_split() -> Optional[Dict[str, List[str]]]:
    """Read the published 180/60/60 split (run 1, seed 42) from the skill folder."""
    text: Optional[str] = None
    if os.path.exists(SPLIT_LOCAL):
        with open(SPLIT_LOCAL, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    elif os.path.exists(SPLIT_ZIP):
        try:
            with zipfile.ZipFile(SPLIT_ZIP) as z:
                text = z.read("GA-BP/splits/split_membership_5runs.csv").decode("utf-8-sig")
        except (KeyError, OSError, zipfile.BadZipFile):
            return None
    if text is None:
        return None
    roles: Dict[str, List[str]] = {"train": [], "validation": [], "test": []}
    for line in text.splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 4 and parts[0] == "1" and parts[1] == "42" and parts[2] in roles:
            roles[parts[2]].append("s%s" % parts[3])
    return roles if all(roles.values()) else None


def holdout_metrics(model: SurrogateModel, samples: List[TrainingSample],
                    roles: Dict[str, List[str]]) -> Dict[str, object]:
    """Official 180 train vs 60 test, with a PR0 group-clean variant.

    PR0 found near-duplicate parameter vectors spanning the published split.
    We report the raw holdout AND a group-clean holdout where test records
    sharing a near-duplicate group with training records are excluded.
    """
    by_id = {s.sample_id: s for s in samples}
    train = [by_id[i] for i in roles["train"] if i in by_id]
    test_raw = [by_id[i] for i in roles["test"] if i in by_id]
    tr_keys = {SplitRecord(s.sample_id).record_id for s in train}
    te_keys = {SplitRecord(s.sample_id).record_id for s in test_raw}
    assert_no_group_leakage(
        [SplitRecord(k) for k in tr_keys], [SplitRecord(k) for k in te_keys],
        SplitStrategy.RANDOM_WITHIN_CONDITION)
    groups = p0.duplicate_groups(samples, model.feature_names)["groups"]
    train_ids = {s.sample_id for s in train}
    contaminated = set()
    for g in groups:
        if train_ids.intersection(g):
            contaminated.update(g)
    test_clean = [s for s in test_raw if s.sample_id not in contaminated]
    sub = fit_surrogate(train, model.feature_names, model.response_names,
                        data_boundary="REAL_PFC")

    def metrics_for(test: List[TrainingSample], label: str) -> Dict[str, object]:
        actual = {n: [s.responses[n] for s in test] for n in model.response_names}
        predicted = {n: [sub.predict(s.features).responses[n] for s in test]
                     for n in model.response_names}
        sigma = {n: [sub.predict(s.features).uncertainty[n] for s in test]
                 for n in model.response_names}
        audit: Dict[str, object] = p0.residual_audit(actual, predicted)
        for n in model.response_names:
            audit[n]["interval_coverage"] = p0.interval_coverage(
                actual[n], predicted[n], sigma[n])
        return {"n_test": len(test), "per_response": audit, "label": label}

    return {
        "raw_official_split": metrics_for(test_raw, "official 180/60/60"),
        "group_clean_split": metrics_for(test_clean, "near-duplicate groups excluded"),
        "excluded_test_records": sorted(set(s.sample_id for s in test_raw)
                                        - set(s.sample_id for s in test_clean)),
    }


def ei_check(model: SurrogateModel) -> Dict[str, object]:
    """PR0 EI audit: real math, fixed incumbent, PRE-RUN predicted errors only."""
    center = {f: (model.feature_ranges[f][0] + model.feature_ranges[f][1]) / 2
              for f in model.feature_names}
    upper = {f: model.feature_ranges[f][1] for f in model.feature_names}
    lower = {f: model.feature_ranges[f][0] for f in model.feature_names}
    far = {f: model.feature_ranges[f][1] * 1.5 for f in model.feature_names}
    candidates = [center, upper, lower, far]
    target = 35.0
    # Hypothetical fixed incumbent supplied by the caller (a prior run's
    # 8 GPa error). It is NOT derived from any candidate's true response;
    # 3.5 GPa was also tested but makes every EI degenerate to zero.
    incumbent = 8.0
    audit = p0.ei_audit(model, "E_GPa", target, candidates,
                        incumbent_error=incumbent)
    audit["n_candidates"] = len(candidates)
    audit["incumbent_error_supplied"] = incumbent
    audit["incumbent_is_hypothetical"] = True
    audit["degenerate_incumbent_check"] = p0.ei_audit(
        model, "E_GPa", target, candidates, incumbent_error=3.5)["ei_non_negative"]
    return audit


def domain_check(model: SurrogateModel) -> Dict[str, str]:
    center = {f: (model.feature_ranges[f][0] + model.feature_ranges[f][1]) / 2
              for f in model.feature_names}
    edge = {f: hi for f, (_, hi) in model.feature_ranges.items()}
    far = {f: hi * 2 for f, (_, hi) in model.feature_ranges.items()}
    return {
        "center": model.domain_status(center),
        "training_edge": model.domain_status(edge),
        "far_outside": model.domain_status(far),
    }


def run() -> Dict[str, object]:
    samples = load_samples()
    split = load_official_split()
    all_names = ALL_FEATURES + RESPONSES
    dup = p0.duplicate_groups(samples, ALL_FEATURES)
    report: Dict[str, object] = {
        "run": "pr0_gated_retraining_real_pfc300",
        "date": "2026-11-28",
        "predecessor": "second_training_real_pfc300 (REAL_DATA_TRAINED)",
        "data": {
            "path": "training/PFC300.csv", "source": SOURCE,
            "n_samples": len(samples), "data_boundary": "REAL_PFC",
            "fidelity": "NUMERICAL_PFC_SCAN", "sha256": _sha256(DATA),
            "profile": p0.profile_data(samples, all_names),
            "feature_response_top_correlations": p0.top_correlations(
                samples, ALL_FEATURES, RESPONSES, limit=10),
            "parameter_correlation_matrix": p0.correlation_matrix(samples, ALL_FEATURES),
            "duplicates": dup,
        },
        "pipeline": "surrogate.py v1.1.0 quadratic response surface (BASELINE, stdlib)",
        "pr0_gate": {
            "seed": SEED,
            "split_available": split is not None,
            "split_disjointness": p0.split_disjointness(split, dup["groups"]) if split else None,
            "nested_feature_selection": p0.nested_feature_selection(
                samples, FEATURE_SETS, RESPONSES, k=5, seed=SEED),
        },
        "official_split_available": split is not None,
        "variants": {},
    }
    for name, feats in FEATURE_SETS.items():
        model = fit_surrogate(samples, feats, RESPONSES, data_boundary="REAL_PFC")
        variant: Dict[str, object] = {
            "features": feats,
            "n_terms": model.n_terms,
            "cv_5fold_legacy_order": cross_validate(
                samples, feats, RESPONSES, k=5),
            "cv_5fold_seeded": p0.cross_validate_seeded(
                samples, feats, RESPONSES, k=5, seed=SEED),
            "split_disjointness_per_features": p0.split_disjointness(
                split, p0.duplicate_groups(samples, feats)["groups"]) if split else None,
            "holdout_180_60": holdout_metrics(model, samples, split) if split else None,
            "identifiability": p0.identify(model, samples),
            "ei": ei_check(model),
            "domain": domain_check(model),
            "model_status": model.status,
            "training_data_hash": model.training_data_hash,
            "uncertainty_basis": model.uncertainty_basis,
        }
        # evidence label cannot be promoted to a real-material result by decree
        variant["evidence_label"] = promote_evidence(
            EvidenceLabel.REAL_DATA_TRAINED, EvidenceLabel.REAL_DATA_TRAINED).value
        report["variants"][name] = variant  # type: ignore[index]
    report["honesty"] = {
        "is_real_material_calibration": False,
        "is_parameter_inversion": False,
        "is_independent_validation": False,
        "reason": "PR0 diagnoses a numerical PFC parameter scan; no real rock "
                  "micro-macro ground truth; quadratic surface misses DEM "
                  "nonlinearity in nu and peak strength; forward prediction "
                  "does not prove inverse identifiability",
        "promotion_blocked": True,
        "pr0_gate_status": "COMPLETED",
        "next_allowed_step": "PR1 multi-model A/B comparison on the same split "
                             "with identical compute budget (not yet run)",
    }
    os.makedirs(OUTDIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main() -> None:
    r = run()
    print("PR0-gated retraining on REAL PFC300 — %d samples" % r["data"]["n_samples"])
    dup = r["data"]["duplicates"]
    print("  near-duplicate groups: %s (cross-split: %s)" % (
        dup["multi_record_groups"],
        len(r["pr0_gate"]["split_disjointness"]["duplicate_groups_crossing_splits"])))
    for name, v in r["variants"].items():  # type: ignore[union-attr]
        ident = v["identifiability"]
        print("\n[%s] terms=%s  weak_directions=%s  condition=%.3g" %
              (name, v["n_terms"], ident["weak_direction_count"],
               ident["condition_number"]))
        print("  verdicts:", {k: x["verdict"] for k, x in ident["per_parameter"].items()})
        for metric, m in v["cv_5fold_seeded"].items():
            print("  CV-seeded %-18s R2=%+.4f RMSE=%.4f MAE=%.4f NRMSE=%.4f" %
                  (metric, m["r2"], m["rmse"], m["mae"], m["nrmse"]))
        if v.get("holdout_180_60"):
            ho = v["holdout_180_60"]
            print("  HOLD excluded near-duplicate test records:", ho["excluded_test_records"])
            for tag in ("raw_official_split", "group_clean_split"):
                block = ho[tag]
                print("  %s n=%d" % (tag, block["n_test"]))
                for metric, m in block["per_response"].items():
                    print("    %-18s R2=%+.4f RMSE=%.4f p95=%.4f" %
                          (metric, m["r2"], m["rmse"], m["p95_abs_error"]))
        ei = v["ei"]
        print("  EI closed=%.6f MC=%.6f gap=%.4f pre-run-min=%s" % (
            ei["closed_form_ei_top"], ei["monte_carlo_ei_top"],
            ei["closed_form_mc_relative_gap"],
            ei["top1_min_error_claim"]["is_min_predicted_error"]))
    print("\nJSON report:", OUT)


if __name__ == "__main__":
    main()
