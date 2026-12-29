"""Analysis feedback validation and new-Run proposal generation."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Callable

from .common import (
    HeadlessError,
    append_audit,
    atomic_write_json,
    ensure_within,
    read_json,
    sha256_file,
    utc_now,
    validate_id,
)
from .contracts import validate_document
from .data import verify_delivery
from .preflight import preflight_config
from .project import FEEDBACK_DIR, LEGACY_FEEDBACK_DIR, Project
from .script_compiler.compiler import is_program_spec
from .script_compiler.planner import (
    build_execution_plan,
    load_execution_plan,
)
from .script_compiler.spec import ProgramCompileError


SCALAR_TYPES = (str, int, float, bool)


def _feedback_path(project: Project, feedback_id: str) -> Path:
    feedback_id = validate_id(feedback_id, "feedback_id")
    primary = project.root / FEEDBACK_DIR / f"{feedback_id}.json"
    legacy = project.root / LEGACY_FEEDBACK_DIR / f"{feedback_id}.json"
    if not primary.exists() and legacy.exists():
        return legacy
    return primary


def ingest_feedback(project: Project, source_path: str | Path) -> dict[str, Any]:
    source = Path(source_path).resolve()
    feedback = read_json(source)
    validate_document("feedback", feedback)
    if "visualization" not in str(feedback.get("source", "")).lower():
        raise HeadlessError(
            "Feedback source must identify pfc-scientific-visualization"
        )
    run_id = str(feedback["run_id"])
    run_record = project.get_run(run_id)
    delivery_root = project.root / run_record["output_path"]
    delivery = verify_delivery(delivery_root)
    if delivery["status"] != "PASS":
        raise HeadlessError(
            f"Reference delivery is invalid: {delivery['errors']}"
        )
    source_contract = feedback.get("source_contract")
    if not isinstance(source_contract, dict):
        raise HeadlessError("Feedback source_contract is required")
    current_manifest_sha = sha256_file(delivery_root / "delivery_manifest.json")
    expected_manifest_sha = str(source_contract.get("manifest_sha256") or "")
    normalize = lambda value: str(value or "").lower().removeprefix("sha256:")
    if normalize(current_manifest_sha) != normalize(expected_manifest_sha):
        raise HeadlessError("Feedback delivery manifest hash does not match")
    delivery_experiment_id = str(
        (delivery.get("experiment") or {}).get("experiment_id") or ""
    )
    if str(source_contract.get("experiment_id") or "") != delivery_experiment_id:
        raise HeadlessError("Feedback experiment_id does not match the delivery")
    artifact_hashes = source_contract.get("artifact_sha256")
    if not isinstance(artifact_hashes, dict):
        raise HeadlessError("Feedback artifact_sha256 map is required")
    referenced_paths: dict[str, Path] = {}
    for relative in feedback.get("referenced_artifacts", []):
        path = Path(relative)
        if not path.is_absolute():
            path = project.root / path
        path = path.resolve()
        allowed = False
        for name in ("results", "analysis", "deliveries"):
            try:
                ensure_within(project.root / name, path, "Feedback artifact")
                allowed = True
                break
            except HeadlessError:
                continue
        if not allowed:
            raise HeadlessError(
                "Feedback artifact must be inside results/, analysis/ or deliveries/"
            )
        if not path.is_file() and not path.is_dir():
            raise HeadlessError(f"Feedback artifact does not exist: {path}")
        if not path.is_file():
            raise HeadlessError(
                f"Feedback artifact hash requires a file: {path}"
            )
        relative_path = path.relative_to(project.root).as_posix()
        referenced_paths[relative_path] = path
    if set(artifact_hashes) != set(referenced_paths):
        raise HeadlessError(
            "Feedback artifact hash map does not match referenced_artifacts"
        )
    for relative, path in referenced_paths.items():
        if normalize(sha256_file(path)) != normalize(artifact_hashes.get(relative)):
            raise HeadlessError(
                f"Feedback artifact hash mismatch: {relative}"
            )

    metadata = delivery["metadata"]
    channels = {
        str(channel["id"]): channel
        for case in delivery["experiment"].get("cases", [])
        for channel in case.get("channels", [])
    }
    unknown = sorted(set(feedback.get("missing_data", [])) - set(channels))
    if unknown:
        raise HeadlessError(
            f"Feedback references unknown data channels: {unknown}"
        )
    time_range = feedback.get("recommended_time_range")
    if time_range is not None:
        start, end = float(time_range[0]), float(time_range[1])
        original_start, original_end = [
            float(value) for value in metadata["time_range"]
        ]
        if end < start:
            raise HeadlessError("Recommended time range is reversed")
        if start < original_start or end > original_end:
            raise HeadlessError(
                "Recommended time range is outside the referenced Run: "
                f"[{start}, {end}] not within [{original_start}, {original_end}]"
            )
    sampling = feedback.get("recommended_sampling") or {}
    mode = str(sampling.get("mode", "cycle"))
    interval = float(sampling.get("interval", metadata["sampling_configuration"].get("value") or 1))
    if mode not in {"cycle", "time", "event"}:
        raise HeadlessError(f"Unsupported recommended sampling mode: {mode}")
    if mode in {"cycle", "time"} and interval <= 0:
        raise HeadlessError("Recommended Cycle/time sampling interval must be positive")
    for name, value in (feedback.get("recommended_parameters") or {}).items():
        if not isinstance(value, SCALAR_TYPES):
            raise HeadlessError(
                f"Recommended parameter {name!r} must be a scalar; arbitrary values are forbidden"
            )
    model_source, validated_plan_hash = _validate_feedback_model_source(project, feedback)
    feedback["status"] = "PENDING_APPROVAL"
    feedback.setdefault("attempts", [])
    feedback.setdefault("active_attempt_run_id", None)
    feedback["review"] = {
        "status": "PENDING",
        "model_source": model_source,
        "validated_plan_hash": validated_plan_hash,
        "checks": {
            "schema": "PASS",
            "run_exists": "PASS",
            "delivery_valid": "PASS",
            "referenced_artifacts": "PASS",
            "missing_channels_declared": "PASS",
            "time_range_valid": "PASS",
            "sampling_rule_valid": "PASS",
            "parameters_are_scalar": "PASS",
            "model_source_valid": "PASS",
            "arbitrary_code_forbidden": True,
        },
        "received_utc": utc_now(),
    }
    output = _feedback_path(project, str(feedback["feedback_id"]))
    if output.exists():
        raise FileExistsError(f"Feedback already exists: {output}")
    atomic_write_json(output, feedback)
    append_audit(
        project.audit_path,
        "FEEDBACK_RECEIVED",
        feedback_id=feedback["feedback_id"],
        run_id=run_id,
    )
    return {"path": str(output), "feedback": feedback}


def approve_feedback(
    project: Project,
    feedback_id: str,
    *,
    approved_by: str,
    rationale: str,
) -> dict[str, Any]:
    path = _feedback_path(project, feedback_id)
    feedback = read_json(path)
    if feedback.get("status") != "PENDING_APPROVAL":
        raise HeadlessError("Only PENDING_APPROVAL feedback can be approved")
    if not approved_by.strip() or not rationale.strip():
        raise HeadlessError("Approval requires an approver and rationale")
    feedback["status"] = "APPROVED"
    feedback["review"] = {
        **(feedback.get("review") or {}),
        "status": "APPROVED",
        "approved_by": approved_by,
        "rationale": rationale,
        "approved_utc": utc_now(),
    }
    validate_document("feedback", feedback)
    atomic_write_json(path, feedback)
    append_audit(
        project.audit_path,
        "FEEDBACK_APPROVED",
        feedback_id=feedback_id,
        approved_by=approved_by,
    )
    return {"path": str(path), "feedback": feedback}


def _validate_feedback_model_source(
    project: Project, feedback: dict[str, Any]
) -> tuple[str, str | None]:
    new_spec = feedback.get("recommended_program_spec")
    new_plan = feedback.get("recommended_execution_plan")
    if new_spec is not None and new_plan is not None:
        raise HeadlessError(
            "Specify at most one of recommended_program_spec or recommended_execution_plan"
        )
    run_record = project.get_run(str(feedback["run_id"]))
    case_dim = int(project.get_case(int(run_record["case_id"]))["engine_dimension"])
    plan: dict[str, Any] | None = None
    if new_plan is not None:
        try:
            plan = load_execution_plan(new_plan)
        except ProgramCompileError as exc:
            raise HeadlessError(f"Invalid recommended_execution_plan: {exc}") from exc
        model_source = "recommended_execution_plan"
    elif new_spec is not None:
        if not isinstance(new_spec, dict) or not is_program_spec(new_spec):
            raise HeadlessError(
                "recommended_program_spec must be a program specification (program_spec schema or stages without recipe_id)"
            )
        try:
            # Review the exact key order atomic_write_json persists for prepare-run.
            stored_spec = json.loads(json.dumps(new_spec, sort_keys=True, allow_nan=False))
            plan = build_execution_plan(stored_spec)
        except ProgramCompileError as exc:
            raise HeadlessError(f"recommended_program_spec failed compile/preflight: {exc}") from exc
        model_source = "recommended_program_spec"
    else:
        return "inherited_run_config", None
    plan_dim = int(plan["compiled"]["manifest"]["dimension"])
    if plan_dim != case_dim:
        raise HeadlessError(
            f"MODEL_RECIPE_ENGINE_MISMATCH: plan compiles PFC{plan_dim}D but case is PFC{case_dim}D"
        )
    return model_source, plan["plan_hash"]


def prepare_feedback_run(
    project: Project,
    feedback_id: str,
    *,
    run_id: str | None = None,
    instance_id: str | None = None,
) -> dict[str, Any]:
    return plan_feedback_run(project, feedback_id, run_id=run_id, instance_id=instance_id)()


def plan_feedback_run(
    project: Project,
    feedback_id: str,
    *,
    run_id: str | None = None,
    instance_id: str | None = None,
) -> Callable[[], dict[str, Any]]:
    """Resolve the model once before the CLI consumes the single-use credential.

    Model provenance rules:
    - recommended_execution_plan: verify plan_hash and use compiled patch without recompiling;
    - recommended_program_spec: compile ONCE into a fresh ExecutionPlan (re-transcription from
      an explicit new design spec) and verify plan_hash still matches the approved review hash;
    - otherwise inherit the original Run's compiled input config so the model is never lost.

    All resolution, dimension checks and static preflight run BEFORE project.new_run so a
    rejected proposal never leaves an orphaned Run directory on disk.
    """
    path = _feedback_path(project, feedback_id)
    feedback = read_json(path)
    if feedback.get("status") not in {"APPROVED", "FAILED"}:
        raise HeadlessError(
            "Only APPROVED or retryable FAILED feedback may create a new Run"
        )
    if feedback.get("active_attempt_run_id"):
        raise HeadlessError(
            "Feedback already has an active Run attempt: "
            f"{feedback['active_attempt_run_id']}"
        )
    original = project.get_run(str(feedback["run_id"]))
    case_id = int(original["case_id"])
    case = project.get_case(case_id)
    case_dim = int(case["engine_dimension"])
    review = feedback.get("review") or {}
    expected_plan_hash = review.get("validated_plan_hash")
    new_spec = feedback.get("recommended_program_spec")
    new_plan = feedback.get("recommended_execution_plan")

    source = ("recommended_execution_plan" if new_plan is not None else
              "recommended_program_spec" if new_spec is not None else "inherited_run_config")
    if (new_plan is not None and new_spec is not None) or review.get("model_source", source) != source:
        raise HeadlessError("FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL: model source changed")

    build_patch: dict[str, Any] | None = None
    build_manifest: dict[str, Any] | None = None
    base_config: dict[str, Any] | None = None
    plan_hash: str | None = None

    if new_plan is not None:
        try:
            verified = load_execution_plan(new_plan)
        except ProgramCompileError as exc:
            raise HeadlessError(f"Invalid recommended_execution_plan: {exc}") from exc
        plan_hash = verified["plan_hash"]
        if expected_plan_hash and plan_hash != expected_plan_hash:
            raise HeadlessError(
                f"FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL: expected {expected_plan_hash}, got {plan_hash}"
            )
        compiled = verified["compiled"]
        build_patch = compiled["config_patch"]
        build_manifest = compiled["manifest"]
    elif new_spec is not None:
        if not isinstance(new_spec, dict) or not is_program_spec(new_spec):
            raise HeadlessError("recommended_program_spec is not a valid program specification")
        try:
            planned = build_execution_plan(new_spec)
        except ProgramCompileError as exc:
            raise HeadlessError(f"recommended_program_spec failed compile/preflight: {exc}") from exc
        plan_hash = planned["plan_hash"]
        if expected_plan_hash and plan_hash != expected_plan_hash:
            raise HeadlessError(
                f"FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL: expected {expected_plan_hash}, got {plan_hash}"
            )
        compiled = planned["compiled"]
        build_patch = compiled["config_patch"]
        build_manifest = compiled["manifest"]
    else:
        original_config_path = project.run_root(str(original["run_id"])) / "input" / "config.json"
        if original_config_path.is_file():
            base_config = read_json(original_config_path)
            build_manifest = (
                original.get("build_provenance")
                or base_config.get("build_provenance")
            )

    if build_patch is not None:
        preview_cfg = dict(read_json(project.root / case["config_path"]))
        preview_cfg.update(build_patch)
        if build_manifest is not None:
            preview_cfg["build_provenance"] = build_manifest
            if plan_hash:
                preview_cfg["execution_plan_hash"] = plan_hash
    elif base_config is not None:
        preview_cfg = copy.deepcopy(base_config)
    else:
        preview_cfg = read_json(project.root / case["config_path"])
    preflight_report = preflight_config(preview_cfg)
    if build_manifest is not None and build_manifest.get("dimension") is not None:
        compiled_dim = int(build_manifest["dimension"])
        if compiled_dim != case_dim:
            raise HeadlessError(
                f"MODEL_RECIPE_ENGINE_MISMATCH: build compiles PFC{compiled_dim}D but case is PFC{case_dim}D"
            )

    sampling = feedback.get("recommended_sampling") or {}
    collection_plan = sampling.get("collection_plan")
    if not isinstance(collection_plan, dict):
        collection_plan = original.get("collection_plan")

    def create() -> dict[str, Any]:
        if read_json(path) != feedback:
            raise HeadlessError("FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL: feedback changed during authorization")
        created = project.new_run(
            case_id,
            run_id=run_id,
            parameters=feedback.get("recommended_parameters") or {},
            sampling=sampling,
            instance_id=instance_id,
            collection_plan=(
                collection_plan if isinstance(collection_plan, dict) else None
            ),
            feedback_id=feedback_id,
            build_patch=build_patch,
            build_manifest=build_manifest,
            base_config=base_config,
        )
        new_run_id = str(created["record"]["run_id"])
        project.update_run(new_run_id, preflight=preflight_report)
        attempt = {
            "run_id": created["record"]["run_id"],
            "status": "PROPOSED",
            "created_utc": utc_now(),
            "started_utc": None,
            "ended_utc": None,
            "error": None,
        }
        feedback["status"] = "PROPOSED"
        feedback["active_attempt_run_id"] = created["record"]["run_id"]
        feedback.setdefault("attempts", []).append(attempt)
        feedback["review"] = {
            **(feedback.get("review") or {}),
            "proposed_run_id": created["record"]["run_id"],
            "proposed_utc": utc_now(),
        }
        validate_document("feedback", feedback)
        atomic_write_json(path, feedback)
        append_audit(
            project.audit_path,
            "FEEDBACK_NEW_RUN_CREATED",
            feedback_id=feedback_id,
            original_run_id=feedback["run_id"],
            new_run_id=created["record"]["run_id"],
        )
        return {
            "run": created["record"],
            "run_root": str(created["run_root"]),
            "config_path": str(created["config_path"]),
            "feedback_path": str(path),
        }

    return create


def mark_feedback_running(
    project: Project,
    feedback_id: str,
    *,
    run_id: str,
) -> dict[str, Any]:
    path = _feedback_path(project, feedback_id)
    feedback = read_json(path)
    active = str(feedback.get("active_attempt_run_id") or "")
    if active != run_id:
        raise HeadlessError(
            f"Feedback active attempt {active!r} does not match Run {run_id!r}"
        )
    if feedback.get("status") != "PROPOSED":
        raise HeadlessError(
            f"Only PROPOSED feedback can enter RUNNING; current={feedback.get('status')}"
        )
    feedback["status"] = "RUNNING"
    for attempt in feedback.get("attempts", []):
        if attempt.get("run_id") == run_id:
            attempt["status"] = "RUNNING"
            attempt["started_utc"] = utc_now()
    validate_document("feedback", feedback)
    atomic_write_json(path, feedback)
    append_audit(
        project.audit_path,
        "FEEDBACK_RUN_STARTED",
        feedback_id=feedback_id,
        run_id=run_id,
    )
    return {"path": str(path), "feedback": feedback}


def finalize_feedback_attempt(
    project: Project,
    feedback_id: str,
    *,
    run_id: str,
    status: str,
    error: dict[str, Any] | None = None,
    delivery: str | Path | None = None,
) -> dict[str, Any]:
    if status not in {"VALIDATED", "FAILED"}:
        raise HeadlessError("Feedback attempt terminal status must be VALIDATED or FAILED")
    path = _feedback_path(project, feedback_id)
    feedback = read_json(path)
    if str(feedback.get("active_attempt_run_id") or "") != run_id:
        raise HeadlessError(
            f"Feedback active attempt {feedback.get('active_attempt_run_id')!r} "
            f"does not match Run {run_id!r}"
        )
    missing_checks: dict[str, str] = {}
    if status == "VALIDATED":
        if delivery is None:
            raise HeadlessError("VALIDATED feedback requires a delivery")
        verification = verify_delivery(delivery)
        if verification["status"] != "PASS":
            status = "FAILED"
            error = {
                "type": "DeliveryValidationError",
                "message": "; ".join(verification["errors"]),
            }
        else:
            channels = {
                str(channel["id"]): channel
                for case in verification["experiment"].get("cases", [])
                for channel in case.get("channels", [])
            }
            for channel_id in feedback.get("missing_data", []):
                channel_status = str(
                    channels.get(str(channel_id), {}).get("status")
                    or channels.get(str(channel_id), {}).get("source")
                    or "NOT_CAPTURED"
                )
                missing_checks[str(channel_id)] = channel_status
                if channel_status in {"NOT_CAPTURED", "NOT_SUPPORTED", "UNKNOWN"}:
                    status = "FAILED"
                    error = {
                        "type": "MissingDataUnresolved",
                        "message": f"Feedback channel is still unavailable: {channel_id}",
                    }
                    break
    feedback["status"] = status
    feedback["active_attempt_run_id"] = None
    for attempt in feedback.get("attempts", []):
        if attempt.get("run_id") == run_id:
            attempt["status"] = status
            attempt["ended_utc"] = utc_now()
            attempt["error"] = error
            attempt["missing_channel_status"] = missing_checks
    feedback["review"] = {
        **(feedback.get("review") or {}),
        "last_attempt_run_id": run_id,
        "last_validation_status": status,
        "last_validation_utc": utc_now(),
        "missing_channel_status": missing_checks,
    }
    validate_document("feedback", feedback)
    atomic_write_json(path, feedback)
    append_audit(
        project.audit_path,
        f"FEEDBACK_{status}",
        feedback_id=feedback_id,
        run_id=run_id,
    )
    return {"path": str(path), "feedback": feedback}


def make_plotting_feedback_example(run_id: str) -> dict[str, Any]:
    """Return a schema-valid template; it is not experimental evidence."""
    return {
        "schema_version": "1.0.0",
        "contract": "pfc.analysis-findings@1.0.0",
        "feedback_id": "feedback_template",
        "run_id": run_id,
        "source": "pfc-scientific-visualization",
        "referenced_artifacts": [],
        "findings": [],
        "missing_data": [],
        "recommended_sampling": {
            "mode": "cycle",
            "interval": 1,
            "capture_contacts": False,
        },
        "recommended_parameters": {},
        "recommended_actions": [],
        "status": "RECEIVED",
        "attempts": [],
        "active_attempt_run_id": None,
        "review": None,
        "produced_utc": utc_now(),
    }

