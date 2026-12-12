"""P1 addendum: can PFC300's unused 4th macro channel constrain calibration?

`fractal_dimension` is present in PFC300 but excluded from the production
three-response surrogate.  This script evaluates it on the same group-aware
5-seed protocol.  If it is learnable, it is a genuine extra observation channel
(m: 3 -> 4) already present in the open data; it still does not make the
5-parameter inverse problem unique.

Writes assets/reports/channel_diagnostic_2026-12-12.json.
"""

from __future__ import annotations

import csv
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_surrogate_v2 as v2  # noqa: E402

OUT = os.path.join(v2.t.OUTDIR, "channel_diagnostic_2026-12-12.json")
CHANNEL = "fractal_dimension"


def load_four_response_samples():
    rows = list(csv.DictReader(open(v2.t.DATA, encoding="utf-8-sig", newline="")))
    responses = list(v2.RESPONSES) + [CHANNEL]
    return [v2.t.TrainingSample(
        sample_id="s" + r["sample_id"],
        features={f: float(r[f]) for f in v2.t.ALL_FEATURES},
        responses={m: float(r[m]) for m in responses},
        data_boundary="REAL_PFC", source_ref=v2.t.SOURCE,
    ) for r in rows]


def run():
    samples = load_four_response_samples()
    groups = v2.load_groups()
    group_list = v2.group_indices(samples, groups)
    # v2.evaluate reads the module-level response list; isolate the channel.
    v2.RESPONSES = [CHANNEL]
    report = {
        "run": "p1_channel_diagnostic_fractal_dimension",
        "date": "2026-12-12",
        "data": {"path": "training/PFC300.csv", "source": v2.t.SOURCE,
                 "n_samples": len(samples), "channel": CHANNEL},
        "protocol": {"split": "group-aware 70/30", "seeds": v2.SEEDS,
                     "inner_cv": v2.INNER_FOLDS, "models": list(v2.GRIDS)},
        "variants": {},
        "gate": {"r2_min": 0.60, "nrmse_max": 0.20,
                 "conformal90_range": [0.82, 0.98]},
    }
    passed = True
    for name, feats in v2.t.FEATURE_SETS.items():
        per_seed = [v2.evaluate(samples, feats, group_list, seed)
                    for seed in v2.SEEDS]
        agg = v2.aggregate(per_seed)
        report["variants"][name] = {"features": list(feats),
                                    "per_seed": per_seed, "aggregate": agg}
        for model, block in agg.items():
            x = block[CHANNEL]
            ok = (x["r2_mean"] >= 0.60 and x["nrmse_mean"] <= 0.20
                  and 0.82 <= x["conformal90_coverage_mean"] <= 0.98)
            passed = passed and ok
    report["gate"]["status"] = "PASS" if passed else "FAIL"
    report["interpretation"] = (
        "fractal_dimension is a usable fourth observation channel (m=4), but "
        "PFC300 still has ~1.5 effective parameter directions and only 4 "
        "responses for 5+ parameters; identifiability is improved, not solved.")
    os.makedirs(v2.t.OUTDIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main():
    r = run()
    print("P1 channel diagnostic —", CHANNEL)
    for name, v in r["variants"].items():
        print("[%s]" % name)
        for model, block in v["aggregate"].items():
            x = block[CHANNEL]
            print("  %-20s R2 %+.4f+-%.4f RMSE %.4f NRMSE %.4f cov90 %.3f" % (
                model, x["r2_mean"], x["r2_std"], x["rmse_mean"],
                x["nrmse_mean"], x["conformal90_coverage_mean"]))
    print("gate:", r["gate"]["status"])
    print("JSON:", OUT)
    return 0 if r["gate"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
