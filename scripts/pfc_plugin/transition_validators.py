"""Executable transition validators.

A transition receipt used to record only validator *IDs*. That made the
``validators`` block a declaration, not a gate. This module runs the named
validator against the signed workflow record and returns an explicit result
that the transition receipt stores:

    PASS            the declared check ran and succeeded
    FAIL            the check ran and found a blocking inconsistency
    NOT_IMPLEMENTED the validator has no runnable implementation yet

``NOT_IMPLEMENTED`` is recorded as such. It is never rewritten to PASS. The
same rule applies to scientific verification: a design-layer review that passes
still carries ``verification=NOT_VERIFIED``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .runtime import file_sha256, read_json

VALIDATOR_VERSION = "1.0.0"
_VERDICT_PASS = {"PASS", "NOT_APPLICABLE", "NOT_VERIFIED", "NOT_CAPTURED"}


class TransitionValidatorError(RuntimeError):
    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


def _binding(record: dict[str, Any], object_type: str) -> dict[str, Any] | None:
    binding = (record.get("objects") or {}).get(object_type)
    if not isinstance(binding, dict) or binding.get("verified") is not True:
        return None
    path = Path(str(binding.get("resolved_path") or ""))
    if not path.is_file():
        return None
    expected = binding.get("content_hash")
    if expected and file_sha256(path) != expected:
        return None
    return {**binding, "path": path}


def _require_objects(record: dict[str, Any], names: list[str]) -> dict[str, Any]:
    missing = [name for name in names if _binding(record, name) is None]
    if missing:
        raise TransitionValidatorError(
            "TRANSITION_OBJECT_NOT_VERIFIED",
            "required objects are missing, stale or unverified: "
            + ", ".join(missing),
            {"missing": missing},
        )
    return {name: _binding(record, name) for name in names}


def _review(record: dict[str, Any], expected_stage: str) -> dict[str, Any]:
    binding = _binding(record, "re_design_review")
    if binding is None:
        raise TransitionValidatorError(
            "RE_DESIGN_REVIEW_NOT_VERIFIED",
            "bind a verified re_design_review before closing this stage",
            {"expected_stage": expected_stage},
        )
    data = read_json(binding["path"])
    stage = str(data.get("stage") or "")
    if stage != expected_stage:
        raise TransitionValidatorError(
            "RE_DESIGN_REVIEW_STAGE_MISMATCH",
            "review stage %r does not match the closing stage %r"
            % (stage, expected_stage),
            {"expected_stage": expected_stage, "review_stage": stage},
        )
    slots = data.get("slots")
    if not isinstance(slots, list) or not slots:
        raise TransitionValidatorError(
            "RE_DESIGN_REVIEW_EMPTY",
            "the design review has no per-topic slots",
            {"stage": stage},
        )
    conflicts = []
    unexpected = []
    for slot in slots:
        if not isinstance(slot, dict):
            unexpected.append({"topic": "<invalid>", "verdict": None})
            continue
        verdict = str(slot.get("verdict") or "")
        if verdict == "CONFLICT":
            conflicts.append(str(slot.get("topic") or ""))
        elif verdict not in _VERDICT_PASS:
            unexpected.append(
                {"topic": slot.get("topic"), "verdict": verdict}
            )
    if conflicts:
        raise TransitionValidatorError(
            "RE_DESIGN_REVIEW_CONFLICT",
            "the design review found conflicts that must return to the user",
            {"conflicts": conflicts, "stage": stage},
        )
    if unexpected:
        raise TransitionValidatorError(
            "RE_DESIGN_REVIEW_VERDICT_INVALID",
            "the design review contains verdicts outside the allowed set",
            {"unexpected": unexpected, "stage": stage},
        )
    baseline = data.get("capability_baseline") or {}
    m1_m6 = str(baseline.get("M1_M6") or "UNKNOWN")
    return {
        "stage": stage,
        "slot_count": len(slots),
        "verdicts": sorted({str(item.get("verdict")) for item in slots}),
        "capability_baseline": baseline,
        "verification": "NOT_VERIFIED",
        "note": (
            "design-layer consistency review; M1-M6=%s" % m1_m6
            if m1_m6 != "IMPLEMENTED"
            else "design-layer consistency review"
        ),
    }


def _execution_bundle(record: dict[str, Any]) -> dict[str, Any]:
    objects = _require_objects(record, ["model", "parameter_set", "run_config"])
    run_config = read_json(objects["run_config"]["path"])
    project_path = str(run_config.get("project_path") or "")
    if not project_path:
        raise TransitionValidatorError(
            "EXECUTION_BUNDLE_PROJECT_PATH_MISSING",
            "run_config.project_path is required for the execution boundary",
        )
    project_root = Path(project_path).expanduser().resolve()
    if not project_root.is_dir():
        raise TransitionValidatorError(
            "EXECUTION_BUNDLE_PROJECT_NOT_FOUND",
            "run_config.project_path does not exist: %s" % project_root,
        )
    workflow_experiment = str(record.get("experiment_id") or "")
    if not workflow_experiment:
        raise TransitionValidatorError(
            "EXECUTION_BUNDLE_EXPERIMENT_UNSET",
            "the workflow has no experiment_id; call workflow_create with "
            "experiment_id before entering P3",
        )
    run_experiment = str(run_config.get("experiment_id") or "")
    if run_experiment != workflow_experiment:
        raise TransitionValidatorError(
            "EXECUTION_BUNDLE_EXPERIMENT_MISMATCH",
            "run_config.experiment_id %r does not match the workflow %r"
            % (run_experiment, workflow_experiment),
            {
                "workflow_experiment_id": workflow_experiment,
                "run_config_experiment_id": run_experiment,
            },
        )
    outside = []
    for name in ("model", "parameter_set"):
        path = Path(objects[name]["path"]).resolve()
        try:
            path.relative_to(project_root)
        except ValueError:
            outside.append({"object_type": name, "path": str(path)})
    if outside:
        raise TransitionValidatorError(
            "EXECUTION_BUNDLE_PATH_OUTSIDE_PROJECT",
            "model/parameter_set must live inside run_config.project_path",
            {"outside": outside, "project_path": str(project_root)},
        )
    return {
        "project_path": str(project_root),
        "experiment_id": workflow_experiment,
        "objects": {
            name: {
                "path": str(objects[name]["path"]),
                "content_hash": objects[name].get("content_hash"),
            }
            for name in objects
        },
        "verification": "NOT_VERIFIED",
        "note": "hash and boundary binding only; not a scientific validation",
    }


def _technical_objects(record: dict[str, Any], names: list[str]) -> dict[str, Any]:
    objects = _require_objects(record, names)
    return {
        "source": "verification_service",
        "note": "artifact contract and hash checks passed; scientific interpretation remains NOT_VERIFIED",
        "objects": {
            name: {
                "path": str(objects[name]["path"]),
                "content_hash": objects[name].get("content_hash"),
            }
            for name in names
        },
        "verification": "NOT_VERIFIED",
    }


_RUNNERS = {
    "research.design.verify": lambda record, _state_dir: _review(record, "P1"),
    "research.p1_p2.readiness.verify": lambda record, _state_dir: _review(
        record, "P2"
    ),
    "research.execution_bundle.verify": lambda record, _state_dir: _execution_bundle(
        record
    ),
    "hl.run_data.verify": lambda record, _state_dir: _technical_objects(
        record, ["simulation_run", "dataset", "artifact_manifest"]
    ),
    "sv.analysis.verify": lambda record, _state_dir: _technical_objects(
        record, ["analysis_result"]
    ),
    "re.evidence.verify": lambda record, _state_dir: _technical_objects(
        record, ["calibration_record", "evidence"]
    ),
    "re.report_scope.verify": lambda record, _state_dir: _technical_objects(
        record, ["report_scope"]
    ),
}


def run_validators(
    validators: list[dict[str, Any]],
    *,
    record: dict[str, Any],
    state_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Run every declared validator and return explicit results."""
    results: list[dict[str, Any]] = []
    for spec in validators or []:
        if not isinstance(spec, dict):
            results.append(
                {
                    "id": str(spec),
                    "version": None,
                    "status": "FAIL",
                    "error": "VALIDATOR_SPEC_INVALID",
                }
            )
            continue
        validator_id = str(spec.get("id") or "")
        version = spec.get("version")
        runner = _RUNNERS.get(validator_id)
        if runner is None or version != VALIDATOR_VERSION:
            results.append(
                {
                    "id": validator_id,
                    "version": version,
                    "status": "NOT_IMPLEMENTED",
                    "verification": "NOT_VERIFIED",
                    "note": "no implementation registered for this validator ID and version",
                }
            )
            continue
        try:
            details = runner(record, state_dir)
        except TransitionValidatorError as exc:
            results.append(
                {
                    "id": validator_id,
                    "version": version or VALIDATOR_VERSION,
                    "status": "FAIL",
                    **exc.as_dict(),
                }
            )
        except (OSError, ValueError, KeyError) as exc:
            results.append(
                {
                    "id": validator_id,
                    "version": version or VALIDATOR_VERSION,
                    "status": "FAIL",
                    "error": "%s: %s" % (type(exc).__name__, exc),
                }
            )
        else:
            results.append(
                {
                    "id": validator_id,
                    "version": version or VALIDATOR_VERSION,
                    "status": "PASS",
                    **details,
                }
            )
    return results


def failed(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in results if item.get("status") != "PASS"]
