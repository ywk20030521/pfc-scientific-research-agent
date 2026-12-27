#!/usr/bin/env python3
"""Register one same-source artifact chain in the formal RE ledger."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RE_SCRIPTS = ROOT / "skills" / "pfc-research-evidence" / "scripts"
SCRIPTS = ROOT / "scripts"
for _path in (RE_SCRIPTS, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from pfc_plugin.execution_parameters import (  # noqa: E402
    assess_run_loading,
    velocity_token,
)

from pfc_re import (  # noqa: E402
    Analysis,
    Dataset,
    DatasetKind,
    Dimension,
    Evidence,
    EvidenceDirection,
    EvidenceSourceType,
    Experiment,
    FieldSpec,
    FileRef,
    Hypothesis,
    LifecycleStatus,
    ModelVersion,
    ResearchLedger,
    ResearchProject,
    ResearchQuestion,
    Run,
    Validation,
    VerificationStatus,
    new_id,
)


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _file_ref(path: Path) -> FileRef:
    return FileRef(path=str(path.resolve()), size_bytes=path.stat().st_size, sha256=_sha256(path))


def _verify_manifest(delivery: Path) -> dict[str, Any]:
    manifest_path = delivery / "delivery_manifest.json"
    manifest = _read(manifest_path)
    errors = []
    for artifact in manifest.get("artifacts", []):
        path = delivery / artifact["path"]
        if not path.is_file():
            errors.append(f"missing:{artifact['path']}")
            continue
        if path.stat().st_size != int(artifact["size_bytes"]):
            errors.append(f"size:{artifact['path']}")
        if _sha256(path) != artifact["sha256"]:
            errors.append(f"sha256:{artifact['path']}")
    if manifest.get("contract", {}).get("name") != "pfc.standardized-experiment":
        errors.append("contract_name")
    if manifest.get("integrity", {}).get("status") != "PASS_AT_CONVERSION_TIME":
        errors.append("conversion_integrity")
    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "manifest_path": manifest_path,
        "manifest_sha256": _sha256(manifest_path),
        "artifact_count": len(manifest.get("artifacts", [])),
        "manifest": manifest,
    }


def _scope_limitations(analysis: dict[str, Any]) -> list[str]:
    """List approved P4 items that were not computed, without inventing values."""
    scope = analysis.get("requested_metrics") or {}
    if not isinstance(scope, dict):
        return []
    gaps: list[str] = []
    for case in scope.get("cases", []):
        for item in case.get("items", []):
            if item.get("status") != "COMPUTED":
                gaps.append("%s:%s" % (item.get("id"), item.get("status")))
    for metric in scope.get("unsupported_metrics", []):
        gaps.append("%s:UNSUPPORTED" % metric)
    if not gaps:
        return []
    return [
        "Approved P4 analysis items not computed (see analysis.requested_metrics): "
        + ", ".join(dict.fromkeys(gaps))
        + "."
    ]


def register(
    delivery: Path,
    analysis_dir: Path,
    cv_result: Path,
    task_id: str,
    ledger_path: Path,
    summary_path: Path,
    *,
    project_id: str | None = None,
    excluded_runs: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    delivery = delivery.resolve()
    analysis_dir = analysis_dir.resolve()
    cv_result = cv_result.resolve()
    manifest_check = _verify_manifest(delivery)
    if manifest_check["status"] != "PASS":
        raise RuntimeError("Delivery manifest verification failed")

    source_contract_path = analysis_dir / "07_metadata" / "source_contract.json"
    source_contract = _read(source_contract_path)
    if source_contract.get("manifest_sha256") != manifest_check["manifest_sha256"]:
        raise RuntimeError("SV source-contract manifest hash does not match delivery manifest")
    cv = _read(cv_result)
    if cv.get("source", {}).get("task_id") != task_id:
        raise RuntimeError("CV result task_id does not match the RE task")
    if cv.get("source", {}).get("delivery_manifest_sha256") != manifest_check["manifest_sha256"]:
        raise RuntimeError("CV result delivery hash does not match the RE delivery")

    project_dir = delivery.parents[1]
    project_record = _read(project_dir / "project.json")
    delivery_metadata = _read(delivery / "metadata.json")
    run_dir = project_dir / "runs" / delivery.name
    run_record = _read(run_dir / "metadata" / "run.json")
    if str(run_record.get("mcp_task_id")) != task_id:
        raise RuntimeError("RE task_id does not match the Headless Run")
    loading_assessment = assess_run_loading(run_dir)
    if loading_assessment.get("status") == "CONFLICT":
        raise RuntimeError(
            "LOADING_PARAMETER_CONFLICT:"
            + json.dumps(loading_assessment.get("issues") or [], ensure_ascii=False)
        )
    analysis_json_path = analysis_dir / "03_analysis" / "analysis.json"
    analysis_json = _read(analysis_json_path)
    scope_limitations = _scope_limitations(analysis_json)
    stats = analysis_json["cases"][0]["statistics"]
    case = analysis_json["cases"][0]
    build = run_record.get("build_provenance") or {}
    contact = build.get("contact_model") or {}
    loading = build.get("loading") or {}
    particles = build.get("particles") or {}
    recipe = str(build.get("recipe_id") or "numerical-test")
    dimension = str(case.get("dimension") or 3)
    pfc_version = str(
        delivery_metadata.get("engine_version")
        or build.get("engine_version")
        or "NOT_RECORDED"
    )
    seed = build.get("seed")
    model_parameters = dict(contact)
    for target, source, key in (
        ("particle_radius_m", particles, "radius_m"),
        ("particle_density_kg_m3", particles, "density_kg_m3"),
        ("particle_damping", particles, "damping"),
    ):
        if source.get(key) is not None:
            model_parameters[target] = source[key]
    axis = str(loading.get("axis") or loading_assessment.get("axis") or "")
    velocity = loading.get("top_velocity_m_s")
    target_strain = loading.get("target_strain")
    duration = loading.get("duration_s")
    loading_text = "NOT_RECORDED"
    executed_magnitude = (
        (loading_assessment.get("executed") or {}).get("velocity_magnitude_m_s")
        if loading_assessment.get("status") == "PASS"
        else None
    )
    actual_length = (
        (loading_assessment.get("executed") or {}).get("actual_length_m")
        if loading_assessment.get("status") == "PASS"
        else None
    )
    if (
        axis
        and executed_magnitude is not None
        and target_strain is not None
        and duration is not None
    ):
        loading_text = (
            "executed top platen velocity magnitude %s along %s; design %s mm/s; "
            "actual loaded length %s m; target strain %s; duration %s s"
            % (
                velocity_token(float(executed_magnitude)),
                axis,
                "%g" % (float(velocity) * 1000.0) if velocity is not None else "NOT_RECORDED",
                "%g" % float(actual_length) if actual_length is not None else "NOT_RECORDED",
                target_strain,
                duration,
            )
        )
    elif axis and velocity is not None and target_strain is not None and duration is not None:
        loading_text = (
            "top platen velocity magnitude %s m/s along %s; target strain %s; "
            "duration %s s" % (velocity, axis, target_strain, duration)
        )
    loading_execution = {
        "status": loading_assessment.get("status"),
        "velocity_magnitude_m_s": (
            float(executed_magnitude) if executed_magnitude is not None else None
        ),
        "velocity_signed_m_s": (
            (loading_assessment.get("executed") or {}).get("velocity_signed_m_s")
            if loading_assessment.get("status") == "PASS"
            else None
        ),
        "actual_length_m": float(actual_length) if actual_length is not None else None,
        "design_velocity_m_s": float(velocity) if velocity is not None else None,
        "observed_velocity_magnitude_m_s": (
            (loading_assessment.get("observed") or {}).get("velocity_magnitude_m_s")
            if loading_assessment.get("observed")
            else None
        ),
        "checks": loading_assessment.get("checks") or {},
        "source": loading_assessment.get("result_path"),
    }
    sampling = delivery_metadata.get("sampling_configuration") or {}
    sampling_interval = "NOT_RECORDED"
    if sampling.get("mode") and sampling.get("value") is not None:
        sampling_interval = "%s %s" % (
            sampling["mode"],
            sampling["value"],
        )

    project_id = project_id or f"re_{project_record['project_id']}"
    ledger = ResearchLedger(ledger_path)
    project = ResearchProject(
        id=new_id("proj"),
        project_id=project_id,
        name="PFC3D %s same-source acceptance" % recipe,
        description="Technical and provenance validation of one real PFC run.",
        status=LifecycleStatus.ACTIVE.value,
    )
    question = ResearchQuestion(
        id=new_id("rq"),
        project_id=project_id,
        statement="Can one real PFC run carry identical provenance through HL, SV, CV and RE?",
        status=LifecycleStatus.ACTIVE.value,
    )
    hypothesis = Hypothesis(
        id=new_id("hyp"),
        project_id=project_id,
        statement="The same Run and manifest hashes are sufficient to establish a technical same-source chain.",
        rationale="Each downstream artifact explicitly references the upstream manifest and task ID.",
        scope="Single PFC3D numerical acceptance run under recorded conditions.",
        observables=["task_id", "manifest_sha256", "artifact_sha256", "analysis_source_contract"],
        acceptance_criteria=[
            "Every listed delivery artifact matches its manifest hash.",
            "SV references the same delivery manifest.",
            "CV uses the same task_id and delivery manifest.",
        ],
        falsification_criteria=[
            "Any artifact hash mismatch.",
            "Any downstream task_id or manifest reference mismatch.",
        ],
        assumptions=["The project boundary grant applies to the local PFC3D runtime."],
        status=LifecycleStatus.ACTIVE.value,
        source_refs=[question.id],
    )
    model = ModelVersion(
        id=new_id("mv"),
        project_id=project_id,
        experiment_ref="",
        model_script_ref=str(project_dir / "runs" / delivery.name / "entry" / "capture_case.py"),
        script_hash=str(run_record.get("script_version") or ""),
        parameters=model_parameters,
        pfc_version=pfc_version,
        dimension=Dimension.D3.value if dimension == "3" else Dimension.D2.value,
        frozen=True,
        status=LifecycleStatus.FROZEN.value,
    )
    experiment = Experiment(
        id=new_id("exp"),
        project_id=project_id,
        question_ref=question.id,
        hypothesis_ref=hypothesis.id,
        conditions={
            "boundary": (
                "top and bottom Wall platens; loading along %s" % axis
                if axis
                else "NOT_RECORDED"
            ),
            "loading": loading_text,
            "loading_execution": loading_execution,
        },
        parameter_snapshot=model.parameters,
        model_version_ref=model.id,
        design="single real PFC3D %s run" % recipe,
        status=LifecycleStatus.ACTIVE.value,
    )
    model.experiment_ref = experiment.id

    output_files = [
        _file_ref(delivery / artifact["path"])
        for artifact in manifest_check["manifest"].get("artifacts", [])
    ]
    run = Run(
        id=new_id("run"),
        project_id=project_id,
        experiment_ref=experiment.id,
        model_version_ref=model.id,
        pfc_version=pfc_version,
        dimension=Dimension.D3.value if dimension == "3" else Dimension.D2.value,
        seed=int(seed) if isinstance(seed, (int, float)) and not isinstance(seed, bool) else None,
        environment={
            "transport": "itasca-mcp",
            "runtime": "PFC3D Console",
            "task_id": task_id,
            "runtime_pid": run_record.get("instance_snapshot", {}).get("pid"),
        },
        started_at=str(run_record.get("start_time") or ""),
        ended_at=str(run_record.get("end_time") or ""),
        termination_reason="completed",
        data_collection_config=run_record.get("collection_plan") or {},
        output_files=output_files,
        status=LifecycleStatus.FROZEN.value,
    )
    dataset = Dataset(
        id=new_id("ds"),
        project_id=project_id,
        run_ref=run.id,
        kind=DatasetKind.NORMALIZED.value,
        fields=[
            FieldSpec("cycle", "cycle", "frame"),
            FieldSpec("mechanical_time_total", "s", "frame"),
            FieldSpec("top_force_n", "N", "frame"),
            FieldSpec("bottom_force_n", "N", "frame"),
            FieldSpec("platen_distance_m", "m", "frame"),
        ],
        time_base="PFC mechanical time and same-cycle frame index",
        sampling_interval=sampling_interval,
        file_ref=_file_ref(delivery / "delivery_manifest.json"),
        row_count=int(analysis_json["cases"][0].get("frame_count", 0)),
        quality_flags=["REAL_PFC", "MANIFEST_PASS", "CONTACT_NETWORK_NOT_CAPTURED"],
        status=LifecycleStatus.FROZEN.value,
        source_refs=[run.id],
    )
    analysis_record = Analysis(
        id=new_id("an"),
        project_id=project_id,
        dataset_refs=[dataset.id],
        method="pfc-scientific-visualization pipeline",
        algorithm_version="analysis@1.0.0",
        parameters={"max_frames": 0, "source_contract": "pfc.standardized-experiment@1.0.0"},
        metrics={
            "peak_nominal_axial_stress_pa": stats["axial_stress_pa"]["max"],
            "max_engineering_strain": stats["axial_strain"]["max"],
        },
        outputs=[
            _file_ref(analysis_json_path),
            _file_ref(analysis_dir / "04_viewer" / "scientific_viewer.html"),
        ],
        verification_status=VerificationStatus.NOT_RUN.value,
        status=LifecycleStatus.FROZEN.value,
        source_refs=[dataset.id],
        metadata={
            "source_contract": str(source_contract_path),
            "cv_result": str(cv_result),
            "cv_status": cv.get("verification_status"),
        },
    )
    evidence = Evidence(
        id=new_id("ev"),
        project_id=project_id,
        source_type=EvidenceSourceType.DATA.value,
        source_ref=analysis_record.id,
        source_version="1",
        direction=EvidenceDirection.SUPPORTS.value,
        location=str(delivery / "delivery_manifest.json"),
        claim="Delivery, analysis and CV outputs refer to the same real PFC task and manifest hash.",
        status=LifecycleStatus.ACTIVE.value,
        source_refs=[run.id, dataset.id, analysis_record.id],
        metadata={
            "task_id": task_id,
            "delivery_manifest_sha256": manifest_check["manifest_sha256"],
        },
    )
    validation = Validation(
        id=new_id("val"),
        project_id=project_id,
        target_ref=run.id,
        criterion="Manifest hashes, task_id, delivery reference and analysis source contract agree.",
        method="Independent deterministic hash/reference verification.",
        observed=(
            f"task_id={task_id}; artifacts={manifest_check['artifact_count']}; "
            f"manifest_sha256={manifest_check['manifest_sha256']}; mismatches=0"
        ),
        result=VerificationStatus.PASS.value,
        scope="Technical same-source chain only; not a scientific or material validation.",
        limitations="Single run with platen loading; no laboratory target, no independent condition or repeatability study.",
        status=LifecycleStatus.FROZEN.value,
        source_refs=[evidence.id],
    )

    ledger.add(project, dedupe_key=f"{project_id}:project")
    ledger.add(question, dedupe_key=f"{project_id}:question")
    ledger.add(hypothesis, dedupe_key=f"{project_id}:hypothesis")
    ledger.add(model, dedupe_key=f"{project_id}:model")
    ledger.add(experiment, dedupe_key=f"{project_id}:experiment")
    ledger.add(run, dedupe_key=f"{project_id}:run:{task_id}")
    ledger.add(dataset, dedupe_key=f"{project_id}:dataset")
    ledger.add(analysis_record, dedupe_key=f"{project_id}:analysis")
    ledger.add(evidence, dedupe_key=f"{project_id}:evidence")
    ledger.add(validation, dedupe_key=f"{project_id}:technical-validation")
    ledger.add_provenance(project.id, experiment.id, "CONTAINS", project_id=project_id)
    ledger.add_provenance(run.id, dataset.id, "PRODUCED", project_id=project_id)
    ledger.add_provenance(dataset.id, analysis_record.id, "ANALYZED_BY", project_id=project_id)
    ledger.add_provenance(analysis_record.id, evidence.id, "SUPPORTS", project_id=project_id)
    ledger.add_provenance(evidence.id, validation.id, "REVIEWED_BY", project_id=project_id)
    issues = ledger.validate_all()
    if issues:
        raise RuntimeError("RE ledger validation failed: " + json.dumps([i.to_dict() for i in issues]))
    ledger.save()

    summary = {
        "schema_version": "1.0.0",
        "status": "PASS",
        "scope": "TECHNICAL_SAME_SOURCE_CHAIN_ONLY",
        "scientific_validation": "NOT_VERIFIED",
        "formal_findings": "NOT_IMPLEMENTED",
        "task_id": task_id,
        "accepted_run": delivery.name,
        "delivery_manifest_sha256": manifest_check["manifest_sha256"],
        "artifact_count": manifest_check["artifact_count"],
        "ledger": str(ledger_path.resolve()),
        "project_id": project_id,
        "objects": {
            "project": project.id,
            "question": question.id,
            "hypothesis": hypothesis.id,
            "experiment": experiment.id,
            "model_version": model.id,
            "run": run.id,
            "dataset": dataset.id,
            "analysis": analysis_record.id,
            "evidence": evidence.id,
            "validation": validation.id,
        },
        "limitations": [
            "The run is a numerical acceptance specimen, not a laboratory sample.",
            "No independent condition or repeatability study was performed.",
            "No material calibration, UCS claim or formal Finding is made.",
            "scientific_validation=NOT_VERIFIED; not a laboratory tensile-strength measurement.",
        ]
        + scope_limitations,
        "excluded_runs": list(excluded_runs or []),
    }
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--analysis", required=True)
    parser.add_argument("--cv-result", required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--summary", required=True)
    parser.add_argument("--project-id")
    parser.add_argument(
        "--exclude-run",
        action="append",
        default=[],
        help="Explicit excluded Run in run_id:reason form; omitted means no exclusion.",
    )
    args = parser.parse_args()
    excluded = []
    for value in args.exclude_run:
        run_id, separator, reason = value.partition(":")
        if not separator or not run_id.strip() or not reason.strip():
            parser.error("--exclude-run must use run_id:reason")
        excluded.append({
            "run_id": run_id.strip(),
            "reason": reason.strip(),
            "status": "NOT_ACCEPTED",
        })
    ledger_target = Path(args.ledger)
    summary_target = Path(args.summary)

    def _fingerprint(path: Path) -> tuple[bool, int, int]:
        try:
            st = path.stat()
            return (True, st.st_size, st.st_mtime_ns)
        except OSError:
            return (False, 0, 0)

    before_fp = (_fingerprint(ledger_target), _fingerprint(summary_target))
    try:
        result = register(
            Path(args.delivery),
            Path(args.analysis),
            Path(args.cv_result),
            args.task_id,
            ledger_target,
            summary_target,
            project_id=args.project_id,
            excluded_runs=excluded,
        )
    except Exception as exc:  # noqa: BLE001 - emit structured JSON so runner never guesses
        after_fp = (_fingerprint(ledger_target), _fingerprint(summary_target))
        # If neither RE output file was created or modified, no write side effect occurred.
        untouched = before_fp == after_fp
        print(json.dumps({
            "status": "FAIL",
            "error_type": type(exc).__name__,
            "error": str(exc),
            "side_effects": "NONE" if untouched else "POSSIBLE",
            "outcome_unknown": not untouched,
        }, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
