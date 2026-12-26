"""MCP tool schemas and argument validation shared by listing and dispatch."""

from __future__ import annotations

from typing import Any


def _object_schema(
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            **(properties or {}),
        },
        "required": [*(required or [])],
        "additionalProperties": False,
    }


_TYPE_MAP: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
    "null": type(None),
}


def _type_ok(value: Any, spec: dict[str, Any]) -> bool:
    expected = spec.get("type")
    if isinstance(expected, list):
        return any(_type_ok(value, {"type": item}) for item in expected)
    if expected not in _TYPE_MAP:
        return True
    wanted = _TYPE_MAP[expected]
    if expected == "boolean":
        return isinstance(value, bool)
    if expected in {"integer", "number"} and isinstance(value, bool):
        return False
    return isinstance(value, wanted)


def validate_tool_arguments(name: str, args: dict[str, Any]) -> str | None:
    """Return a stable error code, or None when the call matches its schema."""
    tool = next((item for item in TOOLS if item.get("name") == name), None)
    if tool is None:
        return "UNKNOWN_TOOL:%s" % name
    schema = tool.get("inputSchema") or {}
    properties = schema.get("properties") or {}
    missing = [key for key in schema.get("required") or [] if key not in args]
    if missing:
        return "MISSING_REQUIRED_ARGUMENT:%s" % ",".join(sorted(missing))
    if name == "bridge_session":
        action = str(args.get("action") or "")
        conditional_required = {
            "connect": ("evidence", "output"),
            "status": ("run_id",),
            "watch": ("run_id", "evidence", "output"),
        }.get(action, ())
        conditional_missing = [
            key for key in conditional_required if key not in args
        ]
        if conditional_missing:
            return "MISSING_REQUIRED_ARGUMENT:%s" % ",".join(
                sorted(conditional_missing)
            )
    if name == "ask_user":
        sources = [
            bool(args.get("questions")),
            bool(args.get("cards")),
            bool(args.get("factory")),
        ]
        if sum(sources) != 1:
            return "ASK_USER_ONE_SOURCE_REQUIRED"
        if args.get("factory") and not isinstance(
            args.get("factory_args", {}),
            dict,
        ):
            return "INVALID_ARGUMENT_TYPE:factory_args"
        fallback = str(args.get("fallback") or "auto").strip().lower()
        if fallback not in {"auto", "agent", "fail"}:
            return "ASK_USER_FALLBACK_INVALID"
    if name == "workflow_decide":
        action = str(args.get("action") or "")
        conditional_required = {
            "propose": ("topic", "question"),
            "answer": ("interaction_id", "response"),
            "authorize": (
                "interaction_id",
                "operation",
                "target",
                "scope",
                "project_path",
                "experiment_id",
                "model_ref",
                "model_hash",
                "parameter_set_ref",
                "parameter_set_hash",
                "run_config_hash",
            ),
        }.get(action, ())
        conditional_missing = [
            key for key in conditional_required if key not in args
        ]
        if conditional_missing:
            return "MISSING_REQUIRED_ARGUMENT:%s" % ",".join(
                sorted(conditional_missing)
            )
    if name == "workflow_verify":
        kind = str(args.get("kind") or "")
        conditional_required = {
            "run_data": ("project", "run_id", "package"),
            "analysis": ("package", "analysis"),
            "evidence": (
                "package",
                "analysis",
                "cv_result",
                "re_ledger",
                "re_summary",
            ),
            "report_scope": ("re_summary", "decision_id"),
        }.get(kind, ())
        conditional_missing = [
            key for key in conditional_required if key not in args
        ]
        if conditional_missing:
            return "MISSING_REQUIRED_ARGUMENT:%s" % ",".join(
                sorted(conditional_missing)
            )
    if name == "hl_prepare_run":
        if args.get("build_spec") is not None and args.get("build_spec_file") is not None:
            return "MUTUALLY_EXCLUSIVE_ARGUMENTS:build_spec,build_spec_file"
    unknown = [key for key in args if key not in properties]
    if unknown:
        return "UNKNOWN_ARGUMENT:%s" % ",".join(sorted(unknown))
    invalid = [
        key for key, value in args.items()
        if not _type_ok(value, properties.get(key) or {})
    ]
    if invalid:
        return "INVALID_ARGUMENT_TYPE:%s" % ",".join(sorted(invalid))
    return None


TOOLS: list[dict[str, Any]] = [
    {
        "name": "common_list_capabilities",
        "description": "List the five installed PFC capabilities with implementation and verification states.",
        "inputSchema": _object_schema(),
    },
    {
        "name": "common_get_capability",
        "description": "Get one PFC capability record.",
        "inputSchema": _object_schema(
            {"capability_id": {"type": "string"}},
            ["capability_id"],
        ),
    },
    {
        "name": "common_check_compatibility",
        "description": "Check host, Skill and dependency versions against the declared compatibility matrix.",
        "inputSchema": _object_schema(
            {
                "host_adapter": {"type": "string"},
                "host_adapter_version": {"type": ["string", "null"]},
                "skill_versions": {"type": "object"},
                "dependency_versions": {"type": "object"},
            },
            ["host_adapter"],
        ),
    },
    {
        "name": "common_installation_status",
        "description": "Report official Codex plugin installation state when available.",
        "inputSchema": _object_schema(),
    },
    {
        "name": "common_dependency_status",
        "description": "Run executable dependency and package-structure diagnostics.",
        "inputSchema": _object_schema(),
    },
    {
        "name": "research_route",
        "description": "Ask the IT expert profile to expose the current scientific stage, responsible capability, decision gate, and prohibited shortcuts. It returns routing policy and does not invent the user's decision.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "candidate_capability": {"type": ["string", "null"]},
                "host_adapter": {"type": ["string", "null"]},
                "host_adapter_version": {"type": ["string", "null"]},
                "dependency_versions": {"type": "object"},
            },
            ["state_dir", "project_id"],
        ),
    },
    {
        "name": "ask_user",
        "description": "Ask up to three related questions through the host's native MCP elicitation panel. If elicitation is unavailable, return a ready-to-call host Agent structured-question payload instead of inventing an answer. Supply project_id and topic to open the pending decision that workflow_decide answer completes.",
        "inputSchema": _object_schema(
            {
                "questions": {"type": "array", "items": {"type": "object"}},
                "cards": {"type": "array", "items": {"type": "object"}},
                "factory": {"type": "string"},
                "factory_args": {"type": "object"},
                "interaction_id": {"type": "string"},
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "topic": {"type": "string"},
                "decision_question": {"type": "string"},
                "decision_kind": {"type": "string"},
                "decision": {"type": "object"},
                "timeout_seconds": {"type": "integer"},
                "fallback": {
                    "type": "string",
                    "enum": ["auto", "agent", "fail"],
                    "default": "auto",
                },
            },
            [],
        ),
    },
    {
        "name": "workflow_resume",
        "description": "Discover the active signed workflow from the workspace (or an explicit state directory) and return its resume packet. Call this first in a new session when state_dir and project_id are unknown. It never invents a decision or grants a permit.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "workspace_dir": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
            },
        ),
    },
    {
        "name": "workflow_create",
        "description": "Create the validated research workflow for a project and write a workspace pointer so later sessions can discover it. If the workflow already exists with an unset experiment_id, supplying one adopts it once; an existing non-null value is immutable.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "workspace_dir": {"type": "string"},
            },
            ["state_dir", "project_id"],
        ),
    },
    {
        "name": "workflow_status",
        "description": "Read workflow state and bound objects. view=compact (default) omits full history and receipt decision lists; view=full returns the signed record projection.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "view": {
                    "type": "string",
                    "enum": ["compact", "full"],
                    "default": "compact",
                },
            },
            ["state_dir", "project_id"],
        ),
    },
    {
        "name": "workflow_bind",
        "description": "Bind an object reference to the workflow before a transition.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "object_type": {"type": "string"},
                "object_ref": {"type": "string"},
                "version": {"type": ["string", "integer", "null"]},
                "content_hash": {"type": ["string", "null"]},
                "status": {"type": ["string", "null"]},
                "project_path": {"type": ["string", "null"]},
            },
            ["state_dir", "project_id", "object_type", "object_ref"],
        ),
    },
    {
        "name": "workflow_assert",
        "description": "Record an assertion. Trusted claims require a verification report and object binding.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "name": {"type": "string"},
                "value": {"type": "string"},
            },
            ["state_dir", "project_id", "name", "value"],
        ),
    },
    {
        "name": "workflow_advance",
        "description": "Advance the validated workflow to a target stage.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "target_state": {"type": "string"},
                "view": {
                    "type": "string",
                    "enum": ["compact", "full"],
                    "default": "compact",
                },
            },
            ["state_dir", "project_id", "target_state"],
        ),
    },
    {
        "name": "workflow_decide",
        "description": "Create, answer, inspect or migrate the signed IT decision ledger. Real user answers must use action=answer with source USER_INPUT.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "action": {
                    "type": "string",
                    "enum": ["propose", "answer", "authorize", "status", "migrate"],
                },
                "interaction_id": {"type": "string"},
                "topic": {"type": "string"},
                "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "string"}},
                "recommendation": {"type": ["string", "null"]},
                "decision_kind": {
                    "type": "string",
                    "enum": [
                        "STAGE_CONTINUATION",
                        "SCIENTIFIC_APPROVAL",
                        "AUTHORIZATION_INTENT",
                        "OPERATION_PERMIT",
                        "RECOVERY_CONDITION",
                        "RECOVERY_PERMIT",
                        "LEGACY_UNCLASSIFIED",
                    ],
                },
                "supersedes": {"type": ["string", "null"]},
                "response": {"type": "string"},
                "decision_status": {
                    "type": "string",
                    "enum": ["CONFIRMED", "REJECTED", "DEFERRED"],
                },
                "channel": {"type": "string"},
                "operation": {"type": "string"},
                "target": {"type": "string"},
                "scope": {"type": "string"},
                "project_path": {"type": "string"},
                "experiment_id": {"type": "string"},
                "model_ref": {"type": "string"},
                "model_hash": {"type": "string"},
                "parameter_set_ref": {"type": "string"},
                "parameter_set_hash": {"type": "string"},
                "run_config_hash": {"type": "string"},
                "model_version": {"type": "string"},
                "parameter_version": {"type": "string"},
                "matrix_version": {"type": "string"},
                "assumption_version": {"type": "string"},
                "context_version": {"type": "string"},
                "expires_in_seconds": {
                    "type": "integer",
                    "minimum": 60,
                    "maximum": 3600,
                },
            },
            ["state_dir", "project_id", "action"],
        ),
    },
    {
        "name": "workflow_verify",
        "description": "Verify actual Run, standardized data, analysis, or RE artifacts and atomically advance the matching technical workflow state. Callers supply artifact paths, never PASS evidence.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "kind": {
                    "type": "string",
                    "enum": ["run_data", "analysis", "evidence", "report_scope"],
                },
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "package": {"type": "string"},
                "analysis": {"type": "string"},
                "cv_result": {"type": "string"},
                "re_ledger": {"type": "string"},
                "re_summary": {"type": "string"},
                "decision_id": {"type": "string"},
                "delivery_manifest": {
                    "type": ["string", "null"],
                    "description": (
                        "final_delivery/delivery_manifest.json produced by "
                        "hl_finalize_delivery; required at REPORT_READY."
                    ),
                },
                "trigger_receipts": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            ["state_dir", "project_id", "kind"],
        ),
    },
    {
        "name": "workflow_reconcile",
        "description": "Inspect interrupted formal-operation receipts and close one with an explicit ABANDON or MARK_FAILED disposition. Reconciliation never converts an unknown outcome into success.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "workspace_dir": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
                "action": {
                    "type": "string",
                    "enum": ["inspect", "record"],
                    "default": "inspect",
                },
                "receipt_id": {"type": "string"},
                "disposition": {
                    "type": "string",
                    "enum": ["ABANDON", "MARK_FAILED"],
                },
                "note": {"type": "string"},
                "evidence": {
                    "type": ["string", "array"],
                    "items": {"type": "string"},
                },
            },
        ),
    },
    {
        "name": "execution_credential_issue",
        "description": "Issue a short-lived signed execution credential from one confirmed IT operation permit.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "ledger": {"type": "string"},
                "authorization_id": {"type": "string"},
                "operation": {"type": "string"},
                "project": {"type": "string"},
                "run_config": {"type": "object"},
                "output": {"type": "string"},
            },
            [
                "state_dir", "ledger", "authorization_id", "operation",
                "project", "output",
            ],
        ),
    },
    {
        "name": "hl_compile_model",
        "description": (
            "Compile a specification ONCE into a content-addressed ExecutionPlan (returned as "
            "execution_plan with plan_hash, alongside legacy config_patch/manifest/bundle keys) "
            "without executing PFC. Pass execution_plan (or the original program_spec) as "
            "hl_prepare_run.build_spec so preparation binds plan_hash without recompiling."
        ),
        "inputSchema": _object_schema(
            {
                "spec": {"type": "object"},
                "output": {"type": "string"},
                "strict_manual": {"type": "boolean"},
                "strict_parameters": {"type": "boolean"},
            },
            ["spec"],
        ),
    },
    {
        "name": "hl_prepare_run",
        "description": (
            "Prepare an immutable PFC Run inside the confirmed project boundary. Accepts an "
            "ExecutionPlan or raw program_spec as build_spec; binds execution_plan_hash."
        ),
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "project": {"type": "string"},
                "case_id": {"type": "integer"},
                "run_id": {"type": "string"},
                "instance_id": {"type": "string"},
                "parameters": {"type": "object"},
                "build_spec": {"type": "object"},
                "build_spec_file": {"type": "string"},
                "require_plan": {"type": "boolean"},
                "authorization_credential": {"type": "string"},
            },
            [
                "state_dir", "project_id",
                "project", "case_id", "run_id", "instance_id",
                "authorization_credential",
            ],
        ),
    },
    {
        "name": "hl_execute_run",
        "description": "Submit a prepared Run through the internal itasca-mcp broker.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "authorization_credential": {"type": "string"},
            },
            [
                "state_dir", "project_id",
                "project", "run_id", "authorization_credential",
            ],
        ),
    },
    {
        "name": "hl_run_status",
        "description": (
            "Query and persist status for an owned itasca-mcp task. Optionally run a read-only "
            "live engine probe (live_probe=true) to classify L0-L3 operational severity via "
            "runtime_monitor. Never brakes automatically; braking uses hl_interrupt_run."
        ),
        "inputSchema": _object_schema(
            {
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "live_probe": {"type": "boolean"},
                "probe_thresholds": {"type": "object"},
            },
            ["project", "run_id"],
        ),
    },
    {
        "name": "hl_finalize_run",
        "description": "Verify capture and build the immutable standardized delivery.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "authorization_credential": {"type": "string"},
            },
            [
                "state_dir", "project_id", "project", "run_id",
                "authorization_credential",
            ],
        ),
    },
    {
        "name": "hl_interrupt_run",
        "description": "Request interruption of an owned PFC task.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "authorization_credential": {"type": "string"},
            },
            [
                "state_dir", "project_id",
                "project", "run_id", "authorization_credential",
            ],
        ),
    },
    {
        "name": "hl_verify_data",
        "description": "Verify a standardized PFC delivery and all manifest hashes.",
        "inputSchema": _object_schema(
            {
                "package": {"type": "string"},
                "json_out": {"type": "string"},
            },
            ["package", "json_out"],
        ),
    },
    {
        "name": "hl_finalize_delivery",
        "description": (
            "Build final_delivery/delivery_manifest.json (index of the HL "
            "delivery root, SV analysis root and P4 artifacts) before "
            "REPORT_READY. Missing items are recorded as NOT_CAPTURED. With "
            "cleanup=true, validated Runs lose raw capture and stopped "
            "instances lose runtime residue after the index is written."
        ),
        "inputSchema": _object_schema(
            {
                "workflow_dir": {"type": "string"},
                "project_dir": {"type": ["string", "null"]},
                "hl_delivery_root": {"type": "string"},
                "sv_analysis_root": {"type": "string"},
                "task_id": {"type": "string"},
                "cleanup": {"type": "boolean"},
                "drop_model_save": {"type": "boolean"},
                "retire_unfinalized": {"type": "boolean"},
                "resource_disposition": {
                    "type": ["string", "null"],
                    "description": (
                        "Path to the resource disposal record for this "
                        "experiment (STOPPED/RELEASED/RETAINED/...). It is "
                        "indexed into the final delivery manifest."
                    ),
                },
            },
            ["workflow_dir", "hl_delivery_root", "sv_analysis_root"],
        ),
    },
    {
        "name": "sv_analyze",
        "description": (
            "Run scientific visualization against a verified immutable delivery. "
            "plan_only=true returns the data-supported chart recommendations and the "
            "user-decision cards without rendering; chart_selection renders only the "
            "charts the user confirmed. analysis_scope reports every P4-approved "
            "analysis item as COMPUTED, NOT_CAPTURED or UNSUPPORTED."
        ),
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "input": {"type": "string"},
                "output": {"type": "string"},
                "max_frames": {"type": "integer"},
                "plan_only": {"type": "boolean"},
                "chart_selection": {
                    "type": "object",
                    "description": (
                        "{\"decision_id\": <CONFIRMED workflow decision>, "
                        "\"chart_ids\": [...]}. The gateway rejects chart IDs that the "
                        "recorded user answer does not contain."
                    ),
                },
                "analysis_scope": {
                    "type": ["object", "array", "string", "null"],
                    "description": (
                        "P4-approved analysis scope: metric ids such as "
                        "peak_axial_stress, peak_axial_strain, "
                        "initial_axial_stiffness, bond_break_statistics, plus "
                        "an optional plot_authorization. Each requested item is "
                        "reported COMPUTED, NOT_CAPTURED or UNSUPPORTED."
                    ),
                },
                "resume_existing": {
                    "type": "boolean",
                    "description": (
                        "Complete missing, blank or source-mismatched figures and "
                        "an incomplete report from the existing analysis without "
                        "re-running PFC, raw capture or analysis."
                    ),
                },
                "rerender_figures": {
                    "type": "boolean",
                    "description": (
                        "With resume_existing, re-render all selected charts and the "
                        "composite figure (for example after a layout-only change)."
                    ),
                },
            },
            ["state_dir", "project_id", "input", "output"],
        ),
    },
    {
        "name": "cv_inspect",
        "description": "Create a provenance-linked CV inspection record from one real delivery.",
        "inputSchema": _object_schema(
            {
                "delivery": {"type": "string"},
                "analysis": {"type": "string"},
                "mcp_task_id": {"type": "string"},
                "output": {"type": "string"},
                "project_id": {"type": ["string", "null"]},
            },
            ["delivery", "analysis", "mcp_task_id", "output"],
        ),
    },
    {
        "name": "cv_surrogate_ab",
        "description": "Run group-clean forward-surrogate A/B comparison on PFC300 for calibration efficiency.",
        "inputSchema": _object_schema({}, []),
    },
    {
        "name": "cv_calibrate",
        "description": "Run the real CV calibration/inversion engine and report parameter identifiability.",
        "inputSchema": _object_schema(
            {"mode": {"type": "string"}, "output": {"type": "string"}},
            ["output"],
        ),
    },
    {
        "name": "bridge_session",
        "description": "Idempotent Bridge connect, status query, foreground watch, or detached watch start/status/stop.",
        "inputSchema": _object_schema(
            {
                "action": {
                    "type": "string",
                    "enum": [
                        "connect",
                        "status",
                        "watch",
                        "watch_start",
                        "watch_status",
                        "watch_stop",
                    ],
                },
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "instance_id": {"type": "string"},
                "evidence": {"type": "string"},
                "output": {"type": "string"},
                "task_id": {"type": "string"},
                "ensure": {"type": "boolean"},
                "timeout_s": {"type": "number"},
                "interval_s": {"type": "number"},
                "max_interval_s": {"type": "number"},
            },
            ["action", "project"],
        ),
    },
    {
        "name": "re_register",
        "description": "Register the same-source chain in the authoritative RE ledger.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "delivery": {"type": "string"},
                "analysis": {"type": "string"},
                "cv_result": {"type": "string"},
                "mcp_task_id": {"type": "string"},
                "ledger": {"type": "string"},
                "summary": {"type": "string"},
                "project_id": {"type": ["string", "null"]},
            },
            [
                "delivery",
                "analysis",
                "cv_result",
                "mcp_task_id",
                "ledger",
                "summary",
                "state_dir",
                "project_id",
            ],
        ),
    },
]
