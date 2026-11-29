#!/usr/bin/env python3
"""Expose the real CV calibration/inversion engine as an exec capability.

Unlike cv_inspect (which reviews one delivery), this command actually runs the
parameter calibration engine and reports identifiability. It answers:
  - Which meso parameters can be identified from the current observation channels?
  - Is the inverse solution unique, or is the problem structurally underdetermined?
  - Which extra observation channels are needed to break the null space?

Honesty: results are candidate sets in a numerical surrogate domain, NOT a real
material calibration. calibration_status stays NOT_VERIFIED unless real PFC runs
and independent validation are supplied.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CV_SCRIPTS = ROOT / "skills" / "pfc-calibration-validation" / "scripts"
sys.path.insert(0, str(CV_SCRIPTS))


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_inversion() -> dict[str, Any]:
    """Run the authoritative Level-2 inversion on real PFC300 scan data."""
    import run_level2_inversion as inv

    return inv.run()


def identifiability_report(result: dict[str, Any]) -> dict[str, Any]:
    po = result.get("pseudo_oracle", {})
    verdict = result.get("level2_verdict", {})
    under = result.get("structural_underdetermination", {})
    n_params = under.get("n_parameters", 0)
    n_channels = under.get("n_observation_channels", 0)
    dof = under.get("null_space_dimension_lower_bound", 0)
    inverse_unique = bool(verdict.get("inverse_unique"))
    return {
        "n_parameters": n_params,
        "n_observation_channels": n_channels,
        "structurally_injective": under.get("structurally_injective"),
        "null_space_dimension_lower_bound": dof,
        "inverse_unique": inverse_unique,
        "response_reproducible": verdict.get("forward_response_reproducible"),
        "equivalent_solution_cases": po.get("n_cases_with_equivalent_solutions"),
        "total_cases": po.get("n_cases"),
        "true_parameter_coverage": po.get("true_parameter_coverage_rate", {}),
        "diagnosis": (
            "OBSERVED_UNDERDETERMINED" if not inverse_unique and dof > 0
            else "IDENTIFIABLE_IN_SURROGATE_DOMAIN"
        ),
        "required_action": (
            "增加区分性观测通道（BTS/峰后/多围压/破坏机制），"
            "不得通过缩小搜索范围制造唯一解"
            if not inverse_unique and dof > 0
            else "可在代理域内继续候选参数反演"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["inversion", "diagnose"], default="diagnose")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    result = run_inversion()
    report = {
        "schema_version": "1.0.0",
        "status": "PASS",
        "engine": "pfc-calibration-validation Level-2 inversion",
        "data_boundary": "REAL_PFC_NUMERICAL_SCAN",
        "is_real_material_calibration": False,
        "calibration_status": "NOT_VERIFIED",
        "identifiability": identifiability_report(result),
        "inversion_report": result,
        "limitations": [
            "代理域内的候选集合反演，非真实岩样标定",
            "等效解存在时不得据单一宏观拟合冻结参数",
            "真实材料标定与独立工况验证需真实 PFC 运行与实验数据",
        ],
    }
    out = Path(args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8", newline="\n")
    ident = report["identifiability"]
    print(json.dumps({
        "status": "PASS",
        "diagnosis": ident["diagnosis"],
        "inverse_unique": ident["inverse_unique"],
        "null_space_dof": ident["null_space_dimension_lower_bound"],
        "required_action": ident["required_action"],
        "output": str(out),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
