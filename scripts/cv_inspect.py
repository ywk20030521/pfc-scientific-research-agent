#!/usr/bin/env python3
"""Thin CV adapter over one verified Headless delivery and SV analysis."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CV_SCRIPTS = ROOT / "skills" / "pfc-calibration-validation" / "scripts"
sys.path.insert(0, str(CV_SCRIPTS))

from pfc_calibration import (  # noqa: E402
    CalibrationProject,
    DataStatus,
    EvidenceGrade,
    FiveLayerRelation,
    FitPhase,
    ModelCondition,
    ParamClass,
)
from pfc_calibration.modules import ParameterCalibrationEngine  # noqa: E402
from pfc_calibration.s4_contracts import CalibrationResult, CalibrationRun  # noqa: E402


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _metric_max(stats: dict[str, Any], key: str) -> tuple[float | None, dict[str, Any]]:
    """Read a numeric peak from one SV statistic without fabricating data.

    SV writes ``{"status": "NOT_CAPTURED"}`` (no numeric fields) for a channel
    it could not derive (see analysis/engine.py::_stats).  The CV adapter must
    not crash with ``KeyError: 'max'`` and must not substitute 0 or any other
    invented number.  Returns ``(value, descriptor)`` where value is None when
    the channel is missing, and descriptor always records status and reason.
    """
    entry = stats.get(key)
    if not isinstance(entry, dict):
        return None, {"status": "NOT_CAPTURED", "reason": "STAT_ENTRY_ABSENT"}
    status = str(entry.get("status") or "NOT_CAPTURED")
    descriptor: dict[str, Any] = {"status": status}
    raw = entry.get("max")
    if status == "GENERATED" and isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw), descriptor
    descriptor["status"] = "NOT_CAPTURED"
    descriptor["reason"] = (
        "NO_NUMERIC_MAX"
        if "max" not in entry
        else "NON_NUMERIC_MAX" if status == "GENERATED" else "CHANNEL_" + status
    )
    return None, descriptor


def inspect(
    delivery: Path,
    analysis: Path,
    task_id: str,
    output: Path,
    *,
    project_id: str | None = None,
    run_id: str | None = None,
    result_id: str | None = None,
) -> dict[str, Any]:
    delivery = delivery.resolve()
    analysis = analysis.resolve()
    source = _read(analysis / "07_metadata" / "source_contract.json")
    analysis_data = _read(analysis / "03_analysis" / "analysis.json")
    case = analysis_data["cases"][0]
    stats = case["statistics"]
    peak_stress, stress_desc = _metric_max(stats, "axial_stress_pa")
    peak_strain, strain_desc = _metric_max(stats, "axial_strain")
    missing_channels = [
        name for name, value in (
            ("axial_stress_pa", peak_stress),
            ("axial_strain", peak_strain),
        )
        if value is None
    ]
    condition = ModelCondition(
        contact_model="LINEAR_PARALLEL_BOND",
        pfc_version="9.0.0",
        dimension="3D",
        material_class="numerical acceptance specimen",
        particle_shape="sphere",
        gradation="0.04-0.05 m",
        porosity=0.42,
        preparation="distribute, parallel-bond, 0.05 s settle",
        boundary="rigid six-wall box; fixed lateral walls; axial top platen",
        loading="constant top-wall velocity -0.02 m/s along z",
    )
    project_dir = delivery.parents[1]
    project_record = _read(project_dir / "project.json")
    source_project_id = str(project_record.get("project_id") or "pfc_project")
    project = CalibrationProject(
        project_id=project_id or f"cv_{source_project_id}",
        title="Uniaxial compression same-source capability check",
        condition=condition,
    )
    engine = ParameterCalibrationEngine(project)

    emod = engine.mapping.register_parameter(
        "parallel_bond_emod",
        ParamClass.NUMERICAL_CONTROL,
        condition.contact_model,
        unit="Pa",
        current_value=1.0e9,
        bounds=[1.0e8, 1.0e10],
        physical_meaning="Parallel-bond effective modulus.",
        source="real acceptance case input",
    )
    # Never register a numeric target from a NOT_CAPTURED channel.  A fabricated
    # 0.0 would silently turn a missing scientific channel into a "measured"
    # calibration target and launder NOT_CAPTURED into a computed result.
    target = None
    relation = None
    if peak_stress is not None:
        target = engine.mapping.register_target(
            "peak_nominal_axial_stress",
            peak_stress,
            "Pa",
            tolerance=1.0,
            priority="soft",
            role=FitPhase.FIT,
            source="same-source SV analysis",
        )
        target.data_status = DataStatus.computed
        relation = engine.mapping.add_relation(
            emod.parameter_id,
            target.target_id,
            FiveLayerRelation(
                macro_goal="Peak nominal axial stress",
                micro_mechanism="Parallel-bond deformability controls bonded-contact stiffness.",
                micro_parameter="parallel_bond_emod",
                structure_condition=condition.fingerprint,
                evidence="Mechanism inferred from PFC linear parallel-bond formulation; not calibrated by this run.",
            ),
            relation_type="positive",
            contact_model=condition.contact_model,
            evidence_grade=EvidenceGrade.E0,
            limitations=["One parameter setting and one run cannot identify the relation."],
        )

    metrics: dict[str, float] = {}
    if peak_stress is not None:
        metrics["peak_nominal_axial_stress_pa"] = peak_stress
    if peak_strain is not None:
        metrics["max_engineering_strain"] = peak_strain

    run_id = run_id or f"calrun_{delivery.name}"
    run = CalibrationRun(
        run_id=run_id,
        parameter_version_ref=f"{emod.parameter_id}:v1",
        condition_ref=condition.fingerprint,
        tool_task_id=task_id,
        data_ref=str(delivery),
        phase=FitPhase.FIT,
        metrics=metrics,
    )
    project.runs[run.run_id] = run

    diagnostics = [
        "One real PFC run is recorded for capability and provenance testing.",
        "No target-vs-experiment error is computed because no laboratory target was supplied.",
        "No sensitivity, identifiability, parameter optimization or independent validation is claimed.",
    ]
    if missing_channels:
        diagnostics.append(
            "NOT_CAPTURED SV channels: " + ", ".join(missing_channels)
            + ". No numeric target or metric was registered for them; values were not fabricated."
        )
        data_status = DataStatus.inferred
    else:
        data_status = DataStatus.computed
    physics_gate = case.get("physics_gate")
    bond_channel = case.get("bond_event_channel")
    if isinstance(physics_gate, dict) and physics_gate.get("status") not in {
        "PASS",
        "SKIPPED",
    }:
        diagnostics.append(
            "PHYSICS_GATE_NOT_PASS: the run did not pass the pre-load physical "
            "plausibility gate; its stress basis is not trustworthy."
        )
    if isinstance(bond_channel, dict) and bond_channel.get("status") in {
        "EVENT_CHANNEL_INCONSISTENT",
        "FILE_WRITE_MISMATCH",
    }:
        diagnostics.append(
            "BOND_EVENT_CHANNEL_%s: the bond-break event channel disagrees with "
            "the bonded-contact transition." % bond_channel.get("status")
        )

    result = CalibrationResult(
        result_id=result_id or f"calresult_{task_id}",
        run_ref=run.run_id,
        errors={},
        weighted_error=None,
        diagnostics=diagnostics,
        data_status=data_status,
        quality="NOT_VERIFIED",
    )
    project.results[result.result_id] = result

    report = {
        "schema_version": "1.0.0",
        "status": "PASS",
        "generation_status": "GENERATED",
        "verification_status": "NOT_VERIFIED",
        "calibration_status": "NOT_VERIFIED",
        "independent_validation": "NOT_RUN",
        "observation_channels": {
            "axial_stress_pa": stress_desc,
            "axial_strain": strain_desc,
        },
        "missing_channels": missing_channels,
        "physics_gate": physics_gate,
        "bond_event_channel": bond_channel,
        "target_registered": target is not None,
        "source": {
            "delivery": str(delivery),
            "delivery_manifest_sha256": source["manifest_sha256"],
            "analysis": str(analysis),
            "analysis_file_sha256": _sha256(analysis / "03_analysis" / "analysis.json"),
            "task_id": task_id,
        },
        "engine": engine.describe(),
        "project": project.to_dict(),
        "selected_relation": relation.to_dict() if relation is not None else None,
        "limitations": [
            "The specimen is a numerical acceptance model, not a laboratory material.",
            "Lateral boundaries are fixed; the loading condition is not a free-lateral uniaxial stress test.",
            "A single parameter set cannot establish sensitivity or identifiability.",
            "No laboratory macro target or held-out condition was supplied.",
        ] + (
            ["NOT_CAPTURED scientific channels were left unset rather than zero-filled: "
             + ", ".join(missing_channels)]
            if missing_channels else []
        ),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--analysis", required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--project-id")
    parser.add_argument("--run-id")
    parser.add_argument("--result-id")
    args = parser.parse_args()
    result = inspect(
        Path(args.delivery),
        Path(args.analysis),
        args.task_id,
        Path(args.output),
        project_id=args.project_id,
        run_id=args.run_id,
        result_id=args.result_id,
    )
    print(json.dumps({
        "status": result["status"],
        "verification_status": result["verification_status"],
        "calibration_status": result["calibration_status"],
        "missing_channels": result["missing_channels"],
        "target_registered": result["target_registered"],
        "output": str(Path(args.output).resolve()),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
