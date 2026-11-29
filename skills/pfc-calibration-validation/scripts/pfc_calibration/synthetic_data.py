"""Deterministic synthetic dataset generator for surrogate-model training.

Produces (micro parameters -> macro responses) samples from explicit, documented
mapping functions. Used ONLY to demonstrate and test the training pipeline;
it is NOT real material data and never supports a calibration claim.

Data boundary is explicitly SYNTHETIC (05 spec §11: data status must separate
observed / computed / predicted / inferred / expert_prior; synthetic is not
observed and cannot be upgraded to validated).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from .surrogate import TrainingSample

# Documented synthetic mapping (illustrative physics, not measured granite data).
#
# Inputs (PBM-like linear parallel bond, ranges within a plausible granite-like domain):
#   pb_ten   tensile strength        [0.5e6, 4.0e6] Pa
#   pb_coh   cohesion                [1.0e6, 6.0e6] Pa
#   pb_emod  effective modulus       [20e9, 60e9]   Pa
#   pb_fric  friction coefficient    [0.3, 0.7]     -
#
# Outputs:
#   ucs          uniaxial compressive strength (Pa)
#   emod         macroscopic Young's modulus (Pa)
#   nu           Poisson's ratio (-)
#   peak_strain  axial strain at peak (-)
#
# Mapping is intentionally smooth and mildly nonlinear (quadratic + interaction)
# so a quadratic response surface can learn it, while keeping signs physical:
#   ucs increases with pb_ten / pb_coh, emod scales with pb_emod,
#   nu mildly increases with friction, peak_strain drops as strength rises.

FEATURE_NAMES = ["pb_ten", "pb_coh", "pb_emod", "pb_fric"]
RESPONSE_NAMES = ["ucs", "emod", "nu", "peak_strain"]
FEATURE_BOUNDS = {
    "pb_ten": [0.5e6, 4.0e6],
    "pb_coh": [1.0e6, 6.0e6],
    "pb_emod": [20e9, 60e9],
    "pb_fric": [0.3, 0.7],
}


def synthetic_mapping(features: Dict[str, float]) -> Dict[str, float]:
    """Explicit deterministic mapping micro -> macro (illustrative only)."""
    t = features["pb_ten"] / 1e6      # in MPa-ish scale
    c = features["pb_coh"] / 1e6
    e = features["pb_emod"] / 1e9     # in GPa-ish scale
    f = features["pb_fric"]

    ucs = 10e6 + 12e6 * t + 4e6 * c + 2e6 * (t * c) / 10.0
    emod = 2e9 + 0.9e9 * e + 0.05e9 * c
    nu = 0.16 + 0.12 * f + 0.01 * (e / 40.0)
    peak_strain = 0.006 - 0.0004 * t - 0.0002 * c + 0.0003 * f
    peak_strain = max(peak_strain, 1e-4)
    return {
        "ucs": float(ucs), "emod": float(emod),
        "nu": float(nu), "peak_strain": float(peak_strain),
    }


def generate_synthetic_dataset(levels_per_feature: int = 3,
                               noise_fraction: float = 0.0) -> List[TrainingSample]:
    """Generate a deterministic dataset by a full-factorial grid.

    levels_per_feature=3 -> 3^4=81 samples (>= 15 response-surface terms),
    which satisfies the least-squares sample requirement. noise_fraction adds
    reproducible pseudo-random relative noise (0 = exact mapping).
    """
    if levels_per_feature < 3:
        raise ValueError("每个特征至少需要 3 个水平")
    axes: List[List[float]] = []
    for name in FEATURE_NAMES:
        lo, hi = FEATURE_BOUNDS[name]
        if levels_per_feature == 1:
            axes.append([(lo + hi) / 2])
        else:
            axes.append([lo + (hi - lo) * i / (levels_per_feature - 1)
                         for i in range(levels_per_feature)])

    samples: List[TrainingSample] = []
    for i_ten, ten in enumerate(axes[0]):
        for i_coh, coh in enumerate(axes[1]):
            for i_emod, emod in enumerate(axes[2]):
                for i_fric, fric in enumerate(axes[3]):
                    features = {
                        "pb_ten": ten, "pb_coh": coh,
                        "pb_emod": emod, "pb_fric": fric,
                    }
                    responses = synthetic_mapping(features)
                    if noise_fraction:
                        key = "%d%d%d%d" % (i_ten, i_coh, i_emod, i_fric)
                        h = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)
                        for r in RESPONSE_NAMES:
                            sign = 1.0 if h & 1 else -1.0
                            responses[r] *= (1.0 + sign * noise_fraction *
                                             ((h % 100) / 100.0))
                    sid = "syn-%02d%02d%02d%02d" % (i_ten, i_coh, i_emod, i_fric)
                    samples.append(TrainingSample(
                        sample_id=sid, features=features, responses=responses,
                        data_boundary="SYNTHETIC",
                        source_ref="synthetic_mapping@v1; not real PFC/measurement",
                    ))
    return samples


def dataset_manifest(samples: List[TrainingSample]) -> Dict[str, Any]:
    """Provenance record for a generated dataset."""
    blob = json.dumps([s.to_dict() for s in samples], sort_keys=True,
                      ensure_ascii=False)
    return {
        "data_boundary": "SYNTHETIC",
        "generator": "synthetic_mapping@v1",
        "n_samples": len(samples),
        "features": list(FEATURE_NAMES),
        "responses": list(RESPONSE_NAMES),
        "feature_bounds": {k: list(v) for k, v in FEATURE_BOUNDS.items()},
        "sha256": hashlib.sha256(blob.encode("utf-8")).hexdigest(),
        "note": "合成数据仅用于训练管线演示；不得作为标定或独立验证证据",
    }


def candidate_grid(levels: int = 5) -> List[Dict[str, float]]:
    """Deterministic candidate grid inside the training domain for EI ranking."""
    out: List[Dict[str, float]] = []
    for i in range(levels):
        frac = i / (levels - 1)
        ten = FEATURE_BOUNDS["pb_ten"][0] + frac * (
            FEATURE_BOUNDS["pb_ten"][1] - FEATURE_BOUNDS["pb_ten"][0])
        coh = FEATURE_BOUNDS["pb_coh"][0] + frac * (
            FEATURE_BOUNDS["pb_coh"][1] - FEATURE_BOUNDS["pb_coh"][0])
        emod = FEATURE_BOUNDS["pb_emod"][0] + frac * (
            FEATURE_BOUNDS["pb_emod"][1] - FEATURE_BOUNDS["pb_emod"][0])
        fric = FEATURE_BOUNDS["pb_fric"][0] + frac * (
            FEATURE_BOUNDS["pb_fric"][1] - FEATURE_BOUNDS["pb_fric"][0])
        out.append({"pb_ten": ten, "pb_coh": coh,
                    "pb_emod": emod, "pb_fric": fric})
    return out
