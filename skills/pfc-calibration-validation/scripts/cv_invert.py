#!/usr/bin/env python3
"""CV-PR3 command-line target-driven inversion on a registered surrogate model.

Example:
  python scripts/cv_invert.py \
    --registry assets/reports/model_registry_2026-12-16.json \
    --model-id pfc300-core5-quadratic_ridge \
    --targets '{"E_GPa": 69.19, "poisson_ratio": 0.145, "peak_strength_MPa": 220.58}' \
    --out assets/reports/inversion_example.json

Outputs a candidate SET (never a calibration result), equivalent-solution
analysis, solution-set identifiability and model-card provenance. A target
outside a supplied response domain returns OUT_OF_DOMAIN without solving.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from pfc_calibration import inverse as inv  # noqa: E402
from pfc_calibration.model_registry import ModelRegistry  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_REGISTRY = os.path.join(ROOT, "assets", "reports", "model_registry_2026-12-16.json")


def _parse_json_arg(value: Optional[str], name: str) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("%s 不是合法 JSON: %s" % (name, exc)) from exc
    if not isinstance(parsed, dict):
        raise ValueError("%s 必须是 JSON object" % name)
    return parsed


def run(registry_path: str, model_id: str, targets: Dict[str, float],
        channels: Optional[List[str]] = None,
        weights: Optional[Dict[str, float]] = None,
        bounds: Optional[Dict[str, List[float]]] = None,
        target_roles: Optional[Dict[str, str]] = None,
        response_domain: Optional[Dict[str, List[float]]] = None,
        tol_scale: Optional[Dict[str, float]] = None,
        n_starts: int = 12, max_iter: int = 120,
        accept_error: float = 0.35, seed: int = 42,
        out_path: Optional[str] = None) -> Dict[str, Any]:
    registry = ModelRegistry.load(registry_path)
    model = registry.load_model(model_id)
    spec = inv.InversionSpec(
        targets={str(k): float(v) for k, v in targets.items()},
        channels=list(channels) if channels else None,
        response_weights=dict(weights or {}),
        parameter_bounds=bounds,
        target_roles=dict(target_roles or {}),
    )
    result = inv.invert(
        model, spec, n_starts=n_starts, seed=seed, max_iter=max_iter,
        accept_error=accept_error, tol_scale=tol_scale,
        response_domain=response_domain,
    )
    report = result.to_dict()
    report["identifiability"] = inv.identifiability_from_solutions(result)
    report["model_card"] = registry.get_card(model_id).to_dict()
    report["run"] = "cv_pr3_cli_inversion"
    report["registry_path"] = registry_path
    report["honesty"] = {
        **report.get("honesty", {}),
        "is_calibration_result": False,
        "is_independent_validation": False,
        "requires_real_pfc_confirmation": True,
    }
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default=DEFAULT_REGISTRY)
    parser.add_argument("--model-id", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--targets", help="JSON object response -> target value")
    group.add_argument("--targets-file", help="JSON file with response -> target")
    parser.add_argument("--channels", default=None, help="comma-separated response channels")
    parser.add_argument("--weights", default=None, help="JSON object channel -> weight")
    parser.add_argument("--bounds", default=None, help="JSON object feature -> [lo, hi]")
    parser.add_argument("--roles", default=None, help="JSON object channel -> calibration/auxiliary/validation")
    parser.add_argument("--response-domain", default=None, help="JSON object response -> [lo, hi]")
    parser.add_argument("--tol-scale", default=None, help="JSON object response -> scale")
    parser.add_argument("--n-starts", type=int, default=12)
    parser.add_argument("--max-iter", type=int, default=120)
    parser.add_argument("--accept-error", type=float, default=0.35)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    targets = _parse_json_arg(args.targets, "--targets")
    if targets is None:
        with open(args.targets_file, "r", encoding="utf-8") as fh:
            targets = json.load(fh)
    channels = [c.strip() for c in args.channels.split(",") if c.strip()] if args.channels else None
    report = run(
        registry_path=args.registry, model_id=args.model_id, targets=targets,
        channels=channels, weights=_parse_json_arg(args.weights, "--weights"),
        bounds=_parse_json_arg(args.bounds, "--bounds"),
        target_roles=_parse_json_arg(args.roles, "--roles"),
        response_domain=_parse_json_arg(args.response_domain, "--response-domain"),
        tol_scale=_parse_json_arg(args.tol_scale, "--tol-scale"),
        n_starts=args.n_starts, max_iter=args.max_iter,
        accept_error=args.accept_error, seed=args.seed, out_path=args.out,
    )
    print("CV-PR3 inversion — model=%s status=%s accepted=%d" % (
        report["model_id"], report["status"], report["n_accepted"]))
    if report.get("domain_check", {}).get("out_of_domain_channels"):
        print("  out-of-domain channels:", report["domain_check"]["out_of_domain_channels"])
    if report["accepted_solutions"]:
        best = report["accepted_solutions"][0]
        print("  best weighted_error=%.6f domain=%s" % (
            best["weighted_error"], best["domain_status"]))
    if args.out:
        print("JSON:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
