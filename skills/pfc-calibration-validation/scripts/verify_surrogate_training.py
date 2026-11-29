"""Reproducible verification of the CV surrogate-model training pipeline.

Runs against scripts/pfc_calibration (stdlib only). Covers:
  1. baseline fit + 5-fold CV on the 3-level full-factorial (81 samples)
  2. true hold-out generalisation: train on 3-level grid, test on the
     off-grid midpoints of a 5-level grid
  3. noise robustness: CV quality vs injected relative noise
  4. domain guardrails: IN_DOMAIN / NEAR_BOUNDARY / HIGH_EXTRAPOLATION
  5. EI ranking guardrail: out-of-domain candidates excluded from ranking
  6. persistence round-trip + training-data hash stability
  7. physical-sign sanity of fitted response-surface derivatives

Output: JSON summary to stdout (and optionally a file via argv[1]).

Honesty note: the synthetic mapping is nearly linear (+ a weak interaction
term), so a quadratic surface fitting it to R^2 ~ 1.0 demonstrates that the
pipeline works; it does NOT demonstrate learning of real PFC nonlinearity.
"""

from __future__ import annotations

import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from pfc_calibration.surrogate import (  # noqa: E402
    TrainingSample, fit_surrogate, cross_validate, recommend_candidates,
)
from pfc_calibration.synthetic_data import (  # noqa: E402
    FEATURE_BOUNDS, FEATURE_NAMES, RESPONSE_NAMES,
    generate_synthetic_dataset, synthetic_mapping, dataset_manifest,
    candidate_grid,
)


def _metrics(actual, predicted):
    n = len(actual)
    ss_res = sum((a - p) ** 2 for a, p in zip(actual, predicted))
    mean = sum(actual) / n
    ss_tot = sum((a - mean) ** 2 for a in actual)
    return {
        "n": n,
        "rmse": math.sqrt(ss_res / n),
        "r2": 1.0 - ss_res / ss_tot if ss_tot else 0.0,
        "max_abs_error": max(abs(a - p) for a, p in zip(actual, predicted)),
    }


def evaluate(model, samples):
    out = {}
    for rname in model.response_names:
        actual = [s.responses[rname] for s in samples]
        predicted = [model.predict(s.features).responses[rname] for s in samples]
        m = _metrics(actual, predicted)
        m["rel_rmse"] = m["rmse"] / (sum(actual) / len(actual))
        out[rname] = {k: round(v, 8) for k, v in m.items()}
    return out


def main():
    result = {}
    base = generate_synthetic_dataset(levels_per_feature=3)
    result["dataset"] = dataset_manifest(base)

    # 1. baseline fit + CV
    model = fit_surrogate(base, FEATURE_NAMES, RESPONSE_NAMES, k_folds=5)
    result["baseline"] = {
        "model_id": model.model_id,
        "n_samples": model.n_samples,
        "n_terms": model.n_terms,
        "status": model.status,
        "data_boundary": model.data_boundary,
        "training_data_hash": model.training_data_hash,
        "cv_results": model.cv_results,
        "residual_std": model.residual_std,
        "in_sample": evaluate(model, base),
    }

    # 2. true hold-out: 5-level grid minus the 3-level grid points
    grid5 = generate_synthetic_dataset(levels_per_feature=5)
    lo_axes = {n: (FEATURE_BOUNDS[n][0], FEATURE_BOUNDS[n][1]) for n in FEATURE_NAMES}
    grid3_vals = {n: {round(v, 6) for v in
                      [lo_axes[n][0] + (lo_axes[n][1] - lo_axes[n][0]) * i / 2
                       for i in range(3)]}
                  for n in FEATURE_NAMES}
    unseen = [s for s in grid5
              if not all(round(s.features[n], 6) in grid3_vals[n] for n in FEATURE_NAMES)]
    result["holdout"] = {
        "n_train": len(base),
        "n_test_unseen": len(unseen),
        "metrics": evaluate(model, unseen),
    }

    # 3. noise robustness
    noise = {}
    for frac in (0.0, 0.01, 0.02, 0.05, 0.10):
        noisy = generate_synthetic_dataset(levels_per_feature=3, noise_fraction=frac)
        m = fit_surrogate(noisy, FEATURE_NAMES, RESPONSE_NAMES, k_folds=5)
        hold = evaluate(m, unseen)
        noise["%.2f" % frac] = {
            "cv_r2": {r: m.cv_results[r]["r2"] for r in RESPONSE_NAMES},
            "holdout_r2": {r: hold[r]["r2"] for r in RESPONSE_NAMES},
            "holdout_rel_rmse": {r: hold[r]["rel_rmse"] for r in RESPONSE_NAMES},
        }
        model_for_frac = m
        if frac == 0.05:
            result["noisy_model_05"] = {
                "model_id": model_for_frac.model_id,
                "status": model_for_frac.status,
                "residual_std": model_for_frac.residual_std,
            }
    result["noise_robustness"] = noise

    # 4. domain guardrails
    center = {n: sum(FEATURE_BOUNDS[n]) / 2 for n in FEATURE_NAMES}
    edge = {n: FEATURE_BOUNDS[n][0] + 0.02 * (FEATURE_BOUNDS[n][1] - FEATURE_BOUNDS[n][0])
            for n in FEATURE_NAMES}
    outside = {n: FEATURE_BOUNDS[n][1] * 1.15 if n != "pb_fric" else 0.9
               for n in FEATURE_NAMES}
    guard = {}
    for label, feats in (("center", center), ("edge_2pct", edge), ("outside_15pct", outside)):
        pred = model.predict(feats)
        guard[label] = {
            "domain_status": pred.domain_status,
            "verification_status": pred.verification_status,
            "is_calibration_result": pred.to_dict()["is_calibration_result"],
            "is_independent_validation": pred.to_dict()["is_independent_validation"],
            "ucs": round(pred.responses["ucs"], 3),
        }
    result["domain_guardrails"] = guard

    # 5. EI ranking guardrail
    cands = candidate_grid(5)
    cands.append({"pb_ten": FEATURE_BOUNDS["pb_ten"][1] * 1.3,
                  "pb_coh": 3.0e6, "pb_emod": 40e9, "pb_fric": 0.5})
    recs = recommend_candidates(model, "ucs", 80e6, cands)
    result["ei_ranking"] = {
        "n_candidates": len(cands),
        "top3": [{k: (round(v, 6) if isinstance(v, float) else v)
                  for k, v in r.items() if k != "features"} for r in recs[:3]],
        "out_of_domain_last": recs[-1]["domain_status"],
        "out_of_domain_ranking_allowed": recs[-1]["ranking_allowed"],
        "all_verification_status": sorted({r["verification_status"] for r in recs}),
    }

    # 6. persistence round-trip
    tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_model_roundtrip.json")
    model.save_json(tmp)
    from pfc_calibration.surrogate import SurrogateModel
    reloaded = SurrogateModel.load_json(tmp)
    same = all(
        abs(model.predict(center).responses[r] - reloaded.predict(center).responses[r]) < 1e-12
        for r in RESPONSE_NAMES
    )
    result["persistence"] = {
        "roundtrip_predictions_identical": same,
        "hash_reload_equal": reloaded.training_data_hash == model.training_data_hash,
        "file_bytes": os.path.getsize(tmp),
    }
    os.remove(tmp)

    # 7. derivative magnitudes (dimensionless elasticity at center) + sign
    #    A sign is only reported when |elasticity| exceeds EPS_STRUCT: fitted
    #    coefficients for structurally-irrelevant couplings are ~1e-10, and a
    #    pure sign test would report a false positive (fixed 2026-11-28).
    EPS_STRUCT = 1e-6
    h = {n: (FEATURE_BOUNDS[n][1] - FEATURE_BOUNDS[n][0]) * 1e-4 for n in FEATURE_NAMES}
    base_pred = model.predict(center).responses
    signs = {}
    elasticity = {}
    for rname in RESPONSE_NAMES:
        row, erow = {}, {}
        for n in FEATURE_NAMES:
            plus = dict(center); plus[n] += h[n]
            minus = dict(center); minus[n] -= h[n]
            d = (model.predict(plus).responses[rname]
                 - model.predict(minus).responses[rname]) / (2 * h[n])
            e = (d * (FEATURE_BOUNDS[n][1] - FEATURE_BOUNDS[n][0])) / base_pred[rname]
            erow[n] = round(e, 10)
            row[n] = "+" if e > EPS_STRUCT else ("-" if e < -EPS_STRUCT else "0")
        signs[rname] = row
        elasticity[rname] = erow
    result["derivative_signs"] = signs
    result["elasticity_at_center"] = elasticity
    result["sign_check_eps"] = EPS_STRUCT

    # 8. EI diagnostic: distinctness, monotonicity, fixed incumbent
    ei_vals = [r["ei"] for r in recs if r["ranking_allowed"]]
    allowed = [r for r in recs if r["ranking_allowed"]]
    errs = [r["abs_error"] for r in allowed]
    result["ei_diagnostics"] = {
        "n_in_domain": len(allowed),
        "distinct_ei_values": len({round(v, 9) for v in ei_vals}),
        "max_ei": round(max(ei_vals), 9) if ei_vals else None,
        "min_ei": round(min(ei_vals), 9) if ei_vals else None,
        "all_ei_non_negative": all(v >= 0 for v in ei_vals),
        "ei_non_increasing": all(a >= b for a, b in zip(ei_vals, ei_vals[1:])),
        "top1_has_min_error": bool(errs) and errs[0] == min(errs),
        "incumbent_source": recs[0]["incumbent_source"] if recs else None,
        "incumbent_error": recs[0]["incumbent_error"] if recs else None,
        "note": "修复后（v1.1.0）：incumbent 为固定基线，EI 随 improvement 单调",
    }

    # 9. uncertainty model: floor flag and location dependence
    center_pred = model.predict(center)
    corner_pred = model.predict({n: FEATURE_BOUNDS[n][1] for n in FEATURE_NAMES})
    result["uncertainty_model"] = {
        "basis": dict(model.uncertainty_basis),
        "sigma_center_ucs": round(center_pred.uncertainty["ucs"], 10),
        "sigma_corner_ucs": round(corner_pred.uncertainty["ucs"], 10),
        "leverage_center": round(model.leverage_factor(center), 6),
        "leverage_corner": round(model.leverage_factor(
            {n: FEATURE_BOUNDS[n][1] for n in FEATURE_NAMES}), 6),
        "all_sigmas_positive": all(v > 0 for v in center_pred.uncertainty.values()),
    }

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        print("written:", sys.argv[1])
    else:
        print(text)


if __name__ == "__main__":
    main()
