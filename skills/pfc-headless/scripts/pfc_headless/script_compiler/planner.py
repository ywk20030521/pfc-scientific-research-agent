"""HL ExecutionPlan: single-compilation contract from specification to immutable Run.

An ExecutionPlan is produced ONCE by HL before approval/Run preparation. prepare_project_case
given an ExecutionPlan verifies integrity hashes only and never calls compile_spec again."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable

from .spec import PROGRAM_SPEC_SCHEMA, ProgramCompileError, _canonical_sha256, _text_sha256
from .compiler import compile_program_spec, is_program_spec

PLAN_CONTRACT = "pfc.hl.execution_plan/1.0"
PLAN_FILE_NAME = "plan.json"


def is_execution_plan(value: Any) -> bool:
    if isinstance(value, dict):
        return value.get("contract") == PLAN_CONTRACT
    if isinstance(value, (str, Path)):
        p = Path(value)
        if not p.is_file() or p.suffix.lower() != ".json":
            return False
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(doc, dict) and doc.get("contract") == PLAN_CONTRACT
    return False


def command_patch_sha256(config_patch: dict[str, Any]) -> str:
    """Canonical SHA-256 over executable setup + solve commands only.

    Independent of compiler-specific manifest.commands_sha256 conventions, so
    model manifests and ExecutionPlans can be compared apples-to-apples.
    """
    cp = config_patch or {}
    return _canonical_sha256(list(cp.get("setup") or []) + _solve_list(cp.get("solve")))


def _solve_list(solve: Any) -> list[str]:
    return [solve] if isinstance(solve, str) else list(solve or [])


def _core_hash_payload(plan: dict[str, Any]) -> dict[str, Any]:
    compiled = plan.get("compiled") or {}
    cp = compiled.get("config_patch") or {}
    manifest = compiled.get("manifest") or {}
    return {
        "contract": PLAN_CONTRACT,
        "spec_sha256": compiled.get("spec_sha256"),
        "config_patch": cp,
        "script_files": {
            name: info.get("sha256")
            for name, info in ((compiled.get("bundle") or {}).get("scripts") or {}).items()
        },
        "preflight_status": (plan.get("preflight") or {}).get("status"),
        "script_bundle_sha256": manifest.get("script_bundle_sha256"),
    }


def compute_plan_hash(plan: dict[str, Any]) -> str:
    return _canonical_sha256(_core_hash_payload(plan))


def verify_execution_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Verify content-addressed integrity of an ExecutionPlan (never recompiles)."""
    if not isinstance(plan, dict) or plan.get("contract") != PLAN_CONTRACT:
        raise ProgramCompileError(
            "HL_PLAN_INVALID", "object is not a valid HL ExecutionPlan",
            {"expected_contract": PLAN_CONTRACT},
        )
    expected_hash = compute_plan_hash(plan)
    if expected_hash != plan.get("plan_hash"):
        raise ProgramCompileError(
            "HL_PLAN_INTEGRITY_MISMATCH",
            "ExecutionPlan plan_hash mismatch (content was modified after planning)",
            {"expected": plan.get("plan_hash"), "actual": expected_hash},
        )
    compiled = plan["compiled"]
    cp = compiled["config_patch"]
    manifest = compiled["manifest"]
    expected_cmd_sha = command_patch_sha256(cp)
    if manifest.get("commands_sha256") != expected_cmd_sha:
        raise ProgramCompileError("HL_PLAN_INTEGRITY_MISMATCH", "commands_sha256 does not match config_patch")
    if manifest.get("plan_hash") != plan["plan_hash"]:
        raise ProgramCompileError("HL_PLAN_INTEGRITY_MISMATCH", "manifest.plan_hash mismatch")

    script_files = (compiled.get("bundle") or {}).get("scripts") or {}
    for name, info in script_files.items():
        content = info.get("content", "")
        if info.get("language") == "json":
            actual = _canonical_sha256(json.loads(content))
        else:
            actual = _text_sha256(content)
        if actual != info.get("sha256"):
            raise ProgramCompileError("HL_PLAN_INTEGRITY_MISMATCH", f"script_bundle script {name} sha256 mismatch")
    return plan


def load_execution_plan(source: dict[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(source, (str, Path)):
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise ProgramCompileError("HL_PLAN_NOT_FOUND", f"ExecutionPlan file not found: {path}")
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProgramCompileError("HL_PLAN_INVALID", f"cannot read plan.json: {exc}") from exc
    elif isinstance(source, dict):
        plan = source
    else:
        raise ProgramCompileError("HL_PLAN_INVALID", "ExecutionPlan source must be dict or path")
    return verify_execution_plan(plan)


def apply_execution_plan_to_config(config: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Expand verified plan into a case config WITHOUT calling compile_spec."""
    verified = load_execution_plan(plan)
    result = dict(config)
    result.update(verified["compiled"]["config_patch"])
    result["build_provenance"] = verified["compiled"]["manifest"]
    result["execution_plan_hash"] = verified["plan_hash"]
    return result


def plan_from_compiled(
    spec_source: dict[str, Any] | None,
    compiled: dict[str, Any],
    *,
    run_preflight: bool = True,
) -> dict[str, Any]:
    """Wrap an already-compiled build (program_spec OR legacy recipe) into an ExecutionPlan.

    Never calls compile_spec: callers that already compiled once (e.g. gateway
    adapter pre-checks) use this to avoid recompiling during Run preparation.
    """
    import copy

    from ..preflight import preflight_config

    compiled_copy = copy.deepcopy(compiled)
    cp = compiled_copy["config_patch"]
    cmd_sha = command_patch_sha256(cp)
    # Uniform canonical command hash inside ExecutionPlan copy (does not touch caller's dict).
    compiled_copy["manifest"]["commands_sha256"] = cmd_sha
    if "commands_sha256" in compiled_copy:
        compiled_copy["commands_sha256"] = cmd_sha
    if run_preflight:
        test_cfg = {
            "run_id": "placeholder", "case_id": 0, "setup": [], "solve": "",
            "sample_mode": "cycle",
            "sample_stride_cycles": cp.get("sample_stride_cycles") or 0,
        }
        test_cfg.update(cp)
        preflight = preflight_config(test_cfg)
        if preflight.get("status") not in ("PASS", "PASS_WITH_WARNINGS"):
            raise ProgramCompileError(
                "HL_PLAN_PREFLIGHT_FAILED",
                "ExecutionPlan failed HL static preflight before approval",
                preflight,
            )
    else:
        preflight = {"status": "SKIPPED"}

    manifest = compiled_copy["manifest"]
    spec_info = spec_source if isinstance(spec_source, dict) else {}
    plan_id = (
        spec_info.get("plan_id")
        or spec_info.get("experiment_type")
        or manifest.get("recipe_id")
        or "custom_plan"
    )
    plan: dict[str, Any] = {
        "contract": PLAN_CONTRACT,
        "plan_hash": "",
        "plan_id": str(plan_id),
        "compiler_role": str(manifest.get("compiler_role") or "HL_SCRIPT_COMPILER"),
        "compiled": compiled_copy,
        "preflight": preflight,
        "fidelity": {
            "compiled_once": True,
            "unreferenced_numeric_parameters": manifest.get("unreferenced_numeric_parameters") or [],
            "manual_verification_status": manifest.get("manual_verification_status"),
        },
    }
    plan_hash = compute_plan_hash(plan)
    plan["plan_hash"] = plan_hash
    compiled_copy["manifest"]["plan_hash"] = plan_hash
    return verify_execution_plan(plan)


def build_execution_plan(
    program_spec: dict[str, Any],
    *,
    manual_docs: Any = None,
    manual_lookup: Callable[..., Any] | None = None,
    strict_manual: bool = False,
    strict_parameters: bool = False,
    run_preflight: bool = True,
) -> dict[str, Any]:
    """Compile specification ONCE into a verified HL ExecutionPlan."""
    compiled = compile_program_spec(
        program_spec,
        manual_docs=manual_docs,
        manual_lookup=manual_lookup,
        strict_manual=strict_manual,
        strict_parameters=strict_parameters,
    )
    return plan_from_compiled(program_spec, compiled, run_preflight=run_preflight)


def compile_to_plan(
    spec: dict[str, Any],
    *,
    strict_manual: bool = False,
    strict_parameters: bool = False,
) -> dict[str, Any]:
    """Single compile-to-ExecutionPlan entry for HL callers (any build spec kind)."""
    if not isinstance(spec, dict):
        raise ProgramCompileError("HL_PLAN_INVALID", "spec must be a dict")
    if is_program_spec(spec):
        return build_execution_plan(
            spec,
            strict_manual=strict_manual,
            strict_parameters=strict_parameters,
        )
    from ..model_build import compile_spec

    compiled = compile_spec(spec)
    return plan_from_compiled(spec, compiled)


def write_execution_plan(plan: dict[str, Any], directory: str | Path) -> dict[str, str]:
    """Atomically write plan.json plus readable script_bundle script files to directory."""
    verified = load_execution_plan(plan)
    out = Path(directory).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}

    plan_path = out / PLAN_FILE_NAME
    tmp = plan_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(verified, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, plan_path)
    written["plan_json"] = str(plan_path)

    scripts = verified["compiled"]["bundle"]["scripts"]
    for name, info in scripts.items():
        target = out / name
        stmp = target.with_suffix(target.suffix + ".tmp")
        stmp.write_text(info["content"], encoding="utf-8", newline="\n")
        os.replace(stmp, target)
        written[name] = str(target)
    return written
