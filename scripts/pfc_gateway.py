#!/usr/bin/env python3
"""Single controlled MCP gateway for the PFC expert plugin.

The gateway exposes stable capability and workflow operations plus controlled
HL adapters. It never exposes raw itasca-mcp execution tools to the host.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from pfc_plugin.layout import resource
from pfc_plugin.decision_ledger import DecisionLedgerError, DecisionLedgerStore
from pfc_plugin.ask_user import AskUserError, run_ask_user
from pfc_plugin.discovery import (
    DiscoveryError,
    resolve_workflow,
    write_workspace_ref,
)
from pfc_plugin.host_questions import resolve_host_question_transport
from pfc_plugin.installation import discover_installation
from pfc_plugin.compatibility import check_compatibility, load_matrix
from pfc_plugin.execution_guard import (
    OPERATION_ALIASES,
    credential_operation_reasons,
    decision_ledger_snapshot_reasons,
    workflow_snapshot_reasons,
)
from pfc_plugin import stage_policy
from pfc_plugin.transition_validators import (
    failed as failed_transition_validators,
    run_validators as run_transition_validators,
)
from pfc_plugin.verification_service import (
    TECHNICAL_STATES,
    VerificationError,
    VerificationService,
)
from pfc_plugin.runtime import (
    OperationReceiptStore,
    TRUSTED_ASSERTIONS,
    WorkflowStore,
    file_sha256,
    invocation_envelope,
    plugin_root,
    read_json,
    utc_now,
    validate_capability_registry,
)
from pfc_plugin.workflow_integrity import verify_record


ROOT = plugin_root()
SCRIPTS = ROOT / "scripts"
_OUTPUT_LOCK = threading.Lock()
_PENDING_SERVER_REQUESTS: dict[str, dict[str, Any]] = {}
_CLIENT_CAPABILITIES: dict[str, Any] = {}
_CLIENT_INFO: dict[str, Any] = {}
_REQUEST_STATE_LOCK = threading.Lock()
HISTORY_TAIL = 20


def _configure_stdout() -> None:
    """Emit UTF-8 JSON-RPC so Chinese content is not escaped byte by byte."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    except (AttributeError, OSError, ValueError):
        pass


def _write_message(message: dict[str, Any]) -> None:
    with _OUTPUT_LOCK:
        sys.stdout.write(
            json.dumps(
                message,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        )
        sys.stdout.flush()


def _host_request(
    method: str,
    params: dict[str, Any],
    *,
    timeout: int = 0,
) -> dict[str, Any]:
    request_id = "srv-" + uuid.uuid4().hex
    event = threading.Event()
    holder: dict[str, Any] = {}
    with _REQUEST_STATE_LOCK:
        _PENDING_SERVER_REQUESTS[request_id] = {
            "event": event,
            "holder": holder,
        }
    _write_message({
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": params,
    })
    if not event.wait(timeout if timeout > 0 else None):
        with _REQUEST_STATE_LOCK:
            _PENDING_SERVER_REQUESTS.pop(request_id, None)
        raise AskUserError(
            "ASK_USER_TIMEOUT",
            f"Native host panel did not answer within {timeout} seconds",
        )
    with _REQUEST_STATE_LOCK:
        _PENDING_SERVER_REQUESTS.pop(request_id, None)
    if "error" in holder:
        raise AskUserError(
            "ASK_USER_HOST_ERROR",
            str(holder["error"]),
        )
    result = holder.get("result")
    if not isinstance(result, dict):
        raise AskUserError(
            "ASK_USER_HOST_RESPONSE_INVALID",
            "Host elicitation returned no result object",
        )
    return result


def _elicit_user(
    message: str,
    requested_schema: dict[str, Any],
    timeout: int,
) -> dict[str, Any]:
    resolution = resolve_host_question_transport(_client_context())
    if resolution["transport"] != "mcp-elicitation":
        raise AskUserError(
            "ASK_USER_HOST_UNSUPPORTED",
            "The connected MCP client did not declare a supported "
            "elicitation capability (%s)" % resolution["reason"],
        )
    return _host_request(
        "elicitation/create",
        {
            "mode": "form",
            "message": message,
            "requestedSchema": requested_schema,
        },
        timeout=timeout,
    )


def _client_context() -> dict[str, Any]:
    """Return the initialize identity and capability keys for ask_user routing."""
    with _REQUEST_STATE_LOCK:
        return {
            "client_info": dict(_CLIENT_INFO),
            "capability_keys": sorted(_CLIENT_CAPABILITIES),
        }


def _gate_denial(
    code: str,
    message: str,
    *,
    reason: str,
    next_action: str,
    next_tool_calls: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """A blocked operation the user must be told about, not only the Agent.

    A silent gate leaves the operator with no result and no explanation.  Every
    denial therefore carries an explicit notice the Agent has to relay.
    """
    payload: dict[str, Any] = {
        "status": "FAIL",
        "error": code,
        "user_notice": {
            "severity": "BLOCKED",
            "code": code,
            "message": message,
            "reason": reason,
            "next_action": next_action,
            "must_relay_to_user": True,
        },
    }
    if next_tool_calls:
        payload["next_tool_calls"] = list(next_tool_calls)
    payload.update(extra)
    return payload


_CREDENTIAL_REASONS = {
    "EXECUTION_CREDENTIAL_REQUIRED": "未提供执行凭据文件。",
    "EXECUTION_CREDENTIAL_UNTRUSTED": "凭据签名或结构不可信。",
    "EXECUTION_CREDENTIAL_EXPIRED": "凭据已超过单次许可的有效期。",
    "EXECUTION_CREDENTIAL_EXPIRY_INVALID": "凭据有效期字段无效。",
    "EXECUTION_CREDENTIAL_REPLAYED": "该一次性凭据已被使用过。",
    "EXECUTION_WORKFLOW_EXPERIMENT_MISMATCH": "凭据绑定的实验与工作流记录不一致。",
}


def _credential_notice(operation: str, denied: dict[str, Any]) -> dict[str, Any]:
    code = str(denied.get("error") or "EXECUTION_CREDENTIAL_DENIED")
    return {
        "severity": "BLOCKED",
        "code": code,
        "message": "%s 被拒绝：执行凭据校验未通过，本次没有执行。" % operation,
        "reason": _CREDENTIAL_REASONS.get(
            code, "凭据与当前操作、对象哈希或工作流状态不一致（%s）。" % code
        ),
        "next_action": "重新申请并单独确认该操作的一次性许可，再签发新凭据重试。",
        "must_relay_to_user": True,
    }


def _parse_chart_ids(content: str) -> list[str] | None:
    """Read chart IDs from a recorded user answer (JSON array or {chart_ids})."""
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return None
    if isinstance(payload, dict):
        payload = payload.get("chart_ids")
    if not isinstance(payload, list):
        return None
    return [str(item) for item in payload]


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
        "description": "Compile a ModelBuildSpec into deterministic PFC commands without executing PFC.",
        "inputSchema": _object_schema(
            {
                "spec": {"type": "object"},
                "output": {"type": "string"},
            },
            ["spec"],
        ),
    },
    {
        "name": "hl_prepare_run",
        "description": "Prepare an immutable PFC Run inside the confirmed project boundary.",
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
        "description": "Query and persist status for an owned itasca-mcp task.",
        "inputSchema": _object_schema(
            {"project": {"type": "string"}, "run_id": {"type": "string"}},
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


def _run_script(
    script: Path,
    arguments: list[str],
    *,
    timeout: float = 3600,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    python = os.environ.get("PFC_GATEWAY_PYTHON") or sys.executable
    process = subprocess.run(
        [python, "-X", "utf8", str(script), *arguments],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    stdout = process.stdout.strip()
    parsed: dict[str, Any] | None = None
    if stdout:
        try:
            candidate = json.loads(stdout)
            if isinstance(candidate, dict):
                parsed = candidate
        except json.JSONDecodeError:
            parsed = None
    if parsed is None:
        parsed = {
            "status": "PASS" if process.returncode == 0 else "FAIL",
            "stdout": stdout,
        }
    else:
        parsed.setdefault("status", "UNKNOWN")
    if process.returncode != 0:
        parsed.setdefault("status", "FAIL")
        parsed.setdefault("returncode", process.returncode)
        parsed.setdefault("stderr", process.stderr.strip())
    return parsed


def _trim_workflow_history(value: Any, *, depth: int = 0) -> Any:
    """Cap response-embedded workflow history without touching stored records.

    The signed record keeps the full append-only history; responses carry only
    the tail because every transition adds to it and the host pays for it in
    context tokens on each call.
    """
    if depth > 8:
        return value
    if isinstance(value, dict):
        trimmed: dict[str, Any] = {}
        for key, item in value.items():
            if (
                key == "workflow"
                and isinstance(item, dict)
                and isinstance(item.get("history"), list)
                and len(item["history"]) > HISTORY_TAIL
            ):
                item = dict(item)
                item["history_total"] = len(item["history"])
                item["history_truncated"] = True
                item["history"] = item["history"][-HISTORY_TAIL:]
            trimmed[key] = _trim_workflow_history(item, depth=depth + 1)
        return trimmed
    if isinstance(value, list):
        return [_trim_workflow_history(item, depth=depth + 1) for item in value]
    return value


def _compact_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    validators = []
    for item in receipt.get("validators") or []:
        if isinstance(item, dict):
            validators.append(
                {
                    "id": item.get("id"),
                    "version": item.get("version"),
                    "status": item.get("status") or "NOT_RUN",
                }
            )
    return {
        "transition_id": receipt.get("transition_id"),
        "from_state": receipt.get("from_state"),
        "to_state": receipt.get("to_state"),
        "created_utc": receipt.get("created_utc"),
        "scientific_status": receipt.get("scientific_status"),
        "validators": validators,
        "input_object_count": len(receipt.get("input_objects") or []),
        "decision_count": len(receipt.get("decision_refs") or []),
    }


def _compact_workflow(value: Any) -> Any:
    """Return the actionable workflow view without duplicate audit prose.

    The signed record is unchanged; this only removes full history, receipt
    decision lists and object binding detail from the response. Callers that
    need the full record pass ``view="full"``.
    """
    if not isinstance(value, dict):
        return value
    result: dict[str, Any] = {
        key: value.get(key)
        for key in (
            "schema_version",
            "project_id",
            "experiment_id",
            "state",
            "record_version",
            "created_at",
            "updated_at",
        )
        if key in value
    }
    objects = value.get("objects")
    if isinstance(objects, dict):
        result["objects"] = {
            name: {
                key: binding.get(key)
                for key in (
                    "object_type",
                    "object_ref",
                    "version",
                    "content_hash",
                    "verified",
                    "status",
                    "boundary_verified",
                )
                if key in binding
            }
            for name, binding in objects.items()
            if isinstance(binding, dict)
        }
    receipts = value.get("transition_receipts")
    if isinstance(receipts, dict):
        result["transition_receipts"] = {
            key: _compact_receipt(item)
            for key, item in receipts.items()
            if isinstance(item, dict)
        }
    if isinstance(value.get("transition_receipt"), dict):
        result["transition_receipt"] = _compact_receipt(
            value["transition_receipt"]
        )
    if isinstance(value.get("assertions"), dict):
        result["assertions"] = dict(value["assertions"])
    bindings = value.get("assertion_bindings")
    if isinstance(bindings, dict):
        result["assertion_bindings"] = {
            name: {
                key: item.get(key)
                for key in ("object_type", "status", "trusted")
                if key in item
            }
            for name, item in bindings.items()
            if isinstance(item, dict)
        }
    history = value.get("history")
    if isinstance(history, list):
        result["history_total"] = len(history)
        result["history"] = history[-3:]
    return result


def _state_semantics(state: str) -> dict[str, Any]:
    """Make stage names explicit; SIMULATION_READY is not runnable yet."""
    return {
        "state": state,
        "display_stage": stage_policy.display_stage(state),
        "operation_permit_required": state == "SIMULATION_READY",
        "executable": False,
        "note": (
            "P3 is ready for a separate OPERATION_PERMIT; no PFC run is "
            "authorized by this state"
            if state == "SIMULATION_READY"
            else "stage state only; execution requires its own permits"
        ),
    }


class Gateway:
    def __init__(self) -> None:
        self.elicitor = _elicit_user
        self.registry = read_json(resource(ROOT, "capabilities.json"))
        self.version_matrix = load_matrix(ROOT)
        self._capabilities = {
            str(item["capability_id"]): item
            for item in self.registry.get("capabilities", [])
        }
        self.handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "common_list_capabilities": self.common_list_capabilities,
            "common_get_capability": self.common_get_capability,
            "common_check_compatibility": self.common_check_compatibility,
            "common_installation_status": self.common_installation_status,
            "common_dependency_status": self.common_dependency_status,
            "research_route": self.research_route,
            "ask_user": self.ask_user,
            "workflow_resume": self.workflow_resume,
            "workflow_create": self.workflow_create,
            "workflow_status": self.workflow_status,
            "workflow_bind": self.workflow_bind,
            "workflow_assert": self.workflow_assert,
            "workflow_advance": self.workflow_advance,
            "workflow_decide": self.workflow_decide,
            "workflow_verify": self.workflow_verify,
            "workflow_reconcile": self.workflow_reconcile,
            "execution_credential_issue": self.execution_credential_issue,
            "hl_prepare_run": self.hl_prepare_run,
            "hl_compile_model": self.hl_compile_model,
            "hl_execute_run": self.hl_execute_run,
            "hl_run_status": self.hl_run_status,
            "hl_finalize_run": self.hl_finalize_run,
            "hl_interrupt_run": self.hl_interrupt_run,
            "hl_verify_data": self.hl_verify_data,
            "hl_finalize_delivery": self.hl_finalize_delivery,
            "sv_analyze": self.sv_analyze,
            "cv_inspect": self.cv_inspect,
            "cv_calibrate": self.cv_calibrate,
            "cv_surrogate_ab": self.cv_surrogate_ab,
            "bridge_session": self.bridge_session,
            "re_register": self.re_register,
        }

    def _store(self, args: dict[str, Any]) -> WorkflowStore:
        return WorkflowStore(
            args["state_dir"],
            project_id=str(args["project_id"]),
            experiment_id=args.get("experiment_id"),
        )

    def _require_stage(
        self,
        args: dict[str, Any],
        *,
        expected_state: str,
        topics: list[str] | None = None,
    ) -> dict[str, Any] | None:
        try:
            workflow = self._store(args).status()
            if workflow.get("state") != expected_state:
                return {
                    "status": "FAIL",
                    "error": "WORKFLOW_STAGE_INVALID:%s!=%s"
                    % (workflow.get("state"), expected_state),
                }
            if topics:
                ledger = DecisionLedgerStore(
                    args["state_dir"],
                    str(args["project_id"]),
                ).load()
                confirmed = [
                    str(item.get("topic") or "")
                    for item in ledger["research_task"]["decisions"]
                    if item.get("status") == "CONFIRMED"
                ]
                missing = [
                    topic for topic in topics
                    if not any(topic in actual for actual in confirmed)
                ]
                if missing:
                    return {
                        "status": "FAIL",
                        "error": "WORKFLOW_DECISIONS_INCOMPLETE:"
                        + ",".join(missing),
                        "missing_topics": missing,
                    }
        except (DecisionLedgerError, OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        return None

    @staticmethod
    def _operation_refs(result: dict[str, Any]) -> list[str]:
        refs: list[str] = []
        for key in (
            "delivery",
            "package",
            "analysis",
            "output",
            "ledger",
            "summary",
            "report_scope",
        ):
            value = result.get(key)
            if value:
                refs.append(str(value))
        for key in ("artifact_refs", "result_refs"):
            values = result.get(key)
            if isinstance(values, list):
                refs.extend(str(item) for item in values)
        return list(dict.fromkeys(refs))

    def _credential_precheck(
        self,
        args: dict[str, Any],
        *,
        operation: str,
    ) -> dict[str, Any] | None:
        credential_path = Path(
            str(args.get("authorization_credential") or "")
        ).expanduser()
        if not credential_path.is_file():
            return {
                "status": "FAIL",
                "error": "EXECUTION_CREDENTIAL_REQUIRED",
            }
        try:
            credential = read_json(credential_path)
            verify_record(credential)
        except (OSError, ValueError, json.JSONDecodeError):
            return {
                "status": "FAIL",
                "error": "EXECUTION_CREDENTIAL_UNTRUSTED",
            }
        snapshot_reasons, _ = workflow_snapshot_reasons(
            credential, operation=operation,
            expected_project_id=str(args.get("project_id") or ""),
        )
        operation_reasons = credential_operation_reasons(
            credential,
            operation=operation,
            allowed_aliases=OPERATION_ALIASES,
        )
        ledger_reasons = decision_ledger_snapshot_reasons(credential)
        auth = credential.get("authorization")
        auth = auth if isinstance(auth, dict) else {}
        credential_state_reasons: list[str] = []
        expires_raw = credential.get("expires_utc") or auth.get("expires_utc")
        try:
            expires = datetime.fromisoformat(
                str(expires_raw or "").replace("Z", "+00:00")
            )
            if expires <= datetime.now(timezone.utc):
                credential_state_reasons.append("EXECUTION_CREDENTIAL_EXPIRED")
        except (TypeError, ValueError):
            credential_state_reasons.append("EXECUTION_CREDENTIAL_EXPIRY_INVALID")
        binding = credential.get("binding")
        binding = binding if isinstance(binding, dict) else {}
        nonce = str(credential.get("nonce") or "")
        project_path = str(binding.get("project_path") or "").strip()
        if nonce and project_path:
            audit = (
                Path(project_path).expanduser()
                / "audit"
                / "execution_authorization.jsonl"
            )
            if audit.is_file():
                try:
                    for line in audit.read_text(encoding="utf-8").splitlines():
                        try:
                            event = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if event.get("nonce") == nonce:
                            credential_state_reasons.append(
                                "EXECUTION_NONCE_ALREADY_CONSUMED"
                            )
                            break
                except OSError:
                    credential_state_reasons.append("EXECUTION_NONCE_AUDIT_UNREADABLE")
        reasons = list(dict.fromkeys(
            snapshot_reasons
            + operation_reasons
            + ledger_reasons
            + credential_state_reasons
        ))
        if reasons:
            return {
                "status": "FAIL",
                "error": "EXECUTION_CREDENTIAL_STALE:"
                + (reasons[0] if reasons else "UNKNOWN"),
                "reason_codes": reasons,
            }
        return None

    def _guarded_formal_operation(
        self,
        args: dict[str, Any],
        *,
        operation: str,
        expected_states: set[str],
        required_objects: tuple[str, ...] = (),
        required_topics: tuple[str, ...] = (),
        credential_required: bool = True,
    ) -> dict[str, Any]:
        try:
            workflow = self._store(args).status()
        except (OSError, ValueError, KeyError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        if workflow.get("state") not in expected_states:
            state = str(workflow.get("state"))
            return _gate_denial(
                "WORKFLOW_STAGE_INVALID:%s" % state,
                "%s 被工作流闸门拒绝，本次没有执行，也没有产生任何数据。" % operation,
                reason="当前工作流状态是 %s，该操作只允许在 %s 执行。"
                % (state, " / ".join(sorted(expected_states))),
                next_action="先完成到达 %s 所需的前置步骤，再重试 %s。"
                % (" / ".join(sorted(expected_states)), operation),
                expected_states=sorted(expected_states),
                workflow=workflow,
            )
        pending = self._pending_receipts(
            args["state_dir"],
            str(args["project_id"]),
        )
        if pending and operation != "run.interrupt":
            return _gate_denial(
                "WORKFLOW_RECONCILIATION_REQUIRED",
                "%s 被拒绝：存在未关闭的操作回执，本次没有执行。" % operation,
                reason="上一次正式操作没有确认结束，未对账前禁止发起新的正式操作。",
                next_action="先用 workflow_reconcile 查清并关闭该回执，再重试。",
                next_tool_calls=["workflow_reconcile"],
                pending_receipts=[
                    {
                        "receipt_id": str(
                            item.get("receipt_id")
                            or item.get("record_path")
                            or ""
                        ),
                        "operation": str(item.get("operation") or ""),
                        "status": str(item.get("status") or ""),
                    }
                    for item in pending
                ],
                workflow=workflow,
            )
        objects = workflow.get("objects") or {}
        missing_objects = [
            object_type
            for object_type in required_objects
            if (objects.get(object_type) or {}).get("verified") is not True
        ]
        if missing_objects:
            return _gate_denial(
                "WORKFLOW_OBJECT_MISSING:" + ",".join(missing_objects),
                "%s 被拒绝：工作流缺少已校验的前置对象 %s，本次没有执行。"
                % (operation, "、".join(missing_objects)),
                reason="正式操作要求这些对象已绑定且哈希校验通过。",
                next_action="先用 workflow_bind 绑定并校验缺失对象，再重试。",
                next_tool_calls=["workflow_bind"],
                missing_objects=missing_objects,
                workflow=workflow,
            )
        if required_topics:
            try:
                ledger = DecisionLedgerStore(
                    args["state_dir"],
                    str(args["project_id"]),
                ).load()
            except (DecisionLedgerError, OSError, ValueError) as exc:
                return {"status": "FAIL", "error": str(exc)}
            confirmed = [
                str(item.get("topic") or "")
                for item in ledger["research_task"]["decisions"]
                if item.get("status") == "CONFIRMED"
                and (item.get("user_response") or {}).get("confirmed") is True
                and (item.get("user_response") or {}).get("source")
                == "USER_INPUT"
            ]
            missing_topics = [
                topic for topic in required_topics
                if not any(topic in actual for actual in confirmed)
            ]
            if missing_topics:
                return _gate_denial(
                    "WORKFLOW_DECISIONS_INCOMPLETE:" + ",".join(missing_topics),
                    "%s 被拒绝：还有未确认的决策 %s，本次没有执行。"
                    % (operation, "、".join(missing_topics)),
                    reason="正式操作要求这些决策由用户真实回答并已入账。",
                    next_action="先向用户提出这些决策并记录真实回答，再重试。",
                    next_tool_calls=["workflow_decide"],
                    missing_topics=list(missing_topics),
                    workflow=workflow,
                )
        if credential_required:
            denied = self._credential_precheck(args, operation=operation)
            if denied:
                return {
                    **denied,
                    "user_notice": _credential_notice(operation, denied),
                    "workflow": workflow,
                }
        input_objects = [
            {
                "type": object_type,
                **{
                    key: (objects.get(object_type) or {}).get(key)
                    for key in ("object_ref", "version", "content_hash")
                },
            }
            for object_type in required_objects
            if object_type in objects
        ]
        receipt = OperationReceiptStore(
            args["state_dir"],
            str(args["project_id"]),
        ).begin(
            operation=operation,
            workflow_state=str(workflow["state"]),
            input_objects=input_objects,
            workflow_record_sha256=self._store(args).record_sha256(),
            arguments=self._safe_operation_arguments(args),
        )
        return {
            "status": "PASS",
            "workflow": workflow,
            "operation_receipt": receipt,
        }

    def _run_formal_operation(
        self,
        args: dict[str, Any],
        *,
        operation: str,
        expected_states: set[str],
        action: Callable[[], dict[str, Any]],
        required_objects: tuple[str, ...] = (),
        required_topics: tuple[str, ...] = (),
        credential_required: bool = True,
        success_statuses: set[str] | None = None,
        verifier: Callable[
            [dict[str, Any], list[str]], dict[str, Any]
        ] | None = None,
    ) -> dict[str, Any]:
        guard = self._guarded_formal_operation(
            args,
            operation=operation,
            expected_states=expected_states,
            required_objects=required_objects,
            required_topics=required_topics,
            credential_required=credential_required,
        )
        if guard.get("status") != "PASS":
            return guard
        receipt = guard["operation_receipt"]
        receipt_id = str(receipt["receipt_id"])
        receipt_store = OperationReceiptStore(
            args["state_dir"],
            str(args["project_id"]),
        )
        success_statuses = success_statuses or {"PASS"}
        try:
            result = action()
        except Exception as exc:  # noqa: BLE001 - every formal failure is recorded
            failed = receipt_store.finish(
                receipt_id,
                status="FAIL",
                verification_status="FAILED",
                error="%s: %s" % (type(exc).__name__, exc),
            )
            return {
                "status": "FAIL",
                "error": "FORMAL_OPERATION_FAILED:%s" % exc,
                "operation_receipt": failed,
            }
        if not isinstance(result, dict):
            result = {
                "status": "FAIL",
                "error": "FORMAL_OPERATION_RESULT_INVALID",
            }
        if result.get("status") not in success_statuses:
            failed = receipt_store.finish(
                receipt_id,
                status="FAIL",
                output_refs=self._operation_refs(result),
                verification_status="FAILED",
                error=str(result.get("error") or result.get("status") or "FAIL"),
            )
            return {**result, "operation_receipt": failed}

        verification_status = "NOT_REQUIRED"
        if verifier is not None:
            try:
                verification = verifier(result, [receipt_id])
            except (OSError, VerificationError, ValueError) as exc:
                partial = receipt_store.finish(
                    receipt_id,
                    status="PARTIAL",
                    output_refs=self._operation_refs(result),
                    verification_status="FAILED",
                    error="POST_ACTION_VERIFICATION_FAILED:%s" % exc,
                )
                result.update({
                    "status": "FAIL",
                    "error": "POST_ACTION_VERIFICATION_FAILED:%s" % exc,
                    "operation_receipt": partial,
                    "executed_unrecorded": True,
                })
                return result
            result["workflow_verification"] = verification
            verification_status = str(verification.get("status") or "UNKNOWN")
            if verification_status != "PASS":
                partial = receipt_store.finish(
                    receipt_id,
                    status="PARTIAL",
                    output_refs=self._operation_refs(result),
                    verification_status=verification_status,
                    error=str(verification.get("error") or "VERIFICATION_NOT_PASS"),
                )
                result.update({
                    "status": "FAIL",
                    "error": str(
                        verification.get("error")
                        or "POST_ACTION_VERIFICATION_FAILED"
                    ),
                    "operation_receipt": partial,
                    "executed_unrecorded": True,
                })
                return result
            result["status"] = "PASS"

        completed = receipt_store.finish(
            receipt_id,
            status=(
                "PASS"
                if str(result.get("status") or "") in {"PASS", "SUCCEEDED"}
                else "PARTIAL"
            ),
            output_refs=self._operation_refs(result),
            verification_status=verification_status,
        )
        result["operation_receipt"] = completed
        handoff = self._stage_handoff(args)
        if handoff is not None:
            result["stage_handoff"] = handoff
        return result

    def _stage_entry_plan(
        self,
        args: dict[str, Any],
        workflow: dict[str, Any],
        *,
        target_state: str | None = None,
    ) -> dict[str, Any] | None:
        target = target_state or stage_policy.next_state(str(workflow.get("state")))
        if not target:
            return None
        ledger = DecisionLedgerStore(
            args["state_dir"],
            str(args["project_id"]),
        ).load()
        return stage_policy.build_stage_entry_plan(
            str(workflow.get("state") or ""),
            target,
            workflow,
            list(ledger["research_task"].get("decisions") or []),
            root=ROOT,
        )

    def _resume_packet(
        self,
        args: dict[str, Any],
        workflow: dict[str, Any],
    ) -> dict[str, Any]:
        ledger = DecisionLedgerStore(
            args["state_dir"],
            str(args["project_id"]),
        ).load()
        pending = OperationReceiptStore(
            args["state_dir"],
            str(args["project_id"]),
        ).pending()
        return stage_policy.build_resume_packet(
            str(workflow.get("state") or ""),
            workflow,
            list(ledger["research_task"].get("decisions") or []),
            pending_operations=pending,
            root=ROOT,
        )

    @staticmethod
    def _handoff_from_packet(
        workflow: dict[str, Any],
        packet: dict[str, Any],
    ) -> dict[str, Any]:
        state = str(workflow.get("state") or "")
        target = packet.get("target_state")
        return {
            "state": state,
            "display_stage": stage_policy.display_stage(state),
            "target_state": target,
            "target_stage": (
                stage_policy.display_stage(str(target)) if target else "HOLD"
            ),
            "status": packet.get("status"),
            "next_action": packet.get("next_action"),
            "next_tool_calls": list(packet.get("next_tool_calls") or []),
            "next_question_topics": list(
                packet.get("next_question_topics") or []
            ),
            "next_question_group": list(
                packet.get("next_question_group") or []
            ),
            "operation_permit_required": packet.get(
                "operation_permit_required"
            ),
            "resume_key": packet.get("resume_key"),
        }

    def _stage_handoff(self, args: dict[str, Any]) -> dict[str, Any] | None:
        """Return the next-stage handoff without turning a handoff failure
        into an operation failure."""
        try:
            workflow = self._store(args).status()
        except (KeyError, OSError, ValueError):
            return None
        try:
            packet = self._resume_packet(args, workflow)
        except (DecisionLedgerError, OSError, ValueError, KeyError):
            return None
        return self._handoff_from_packet(workflow, packet)

    @staticmethod
    def _safe_operation_arguments(args: dict[str, Any]) -> dict[str, Any]:
        """Persist only the identifiers needed to reconcile an interruption."""
        keys = (
            "project",
            "run_id",
            "case_id",
            "instance_id",
            "package",
            "input",
            "output",
            "delivery",
            "ledger",
            "summary",
        )
        return {
            key: args[key]
            for key in keys
            if args.get(key) not in (None, "")
        }

    @staticmethod
    def _pending_receipts(
        state_dir: str | Path,
        project_id: str,
    ) -> list[dict[str, Any]]:
        return OperationReceiptStore(state_dir, project_id).pending()

    @staticmethod
    def _reconcile_item(receipt: dict[str, Any]) -> dict[str, Any]:
        receipt_id = str(
            receipt.get("receipt_id") or receipt.get("record_path") or ""
        )
        operation = str(receipt.get("operation") or "")
        status = str(receipt.get("status") or "")
        arguments = receipt.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        output_refs = [
            str(item) for item in (receipt.get("output_refs") or [])
        ]
        present_refs: list[str] = []
        for item in output_refs:
            try:
                if Path(item).expanduser().exists():
                    present_refs.append(item)
            except OSError:
                continue
        if status == "UNTRUSTED":
            classification = "UNTRUSTED_RECEIPT"
            dispositions = []
            next_calls = ["workflow_reconcile"]
        elif operation in {"run.execute", "run.finalize"}:
            if arguments.get("run_id") and arguments.get("project"):
                classification = "RUN_STATUS_QUERY_REQUIRED"
                next_calls = ["hl_run_status", "workflow_reconcile"]
            else:
                classification = "RUN_REFERENCE_MISSING"
                next_calls = ["workflow_reconcile"]
            dispositions = ["ABANDON", "MARK_FAILED"]
        elif operation == "analysis.run":
            if output_refs and len(present_refs) == len(output_refs):
                classification = "OUTPUT_PRESENT_NEEDS_VERIFICATION"
                next_calls = ["workflow_verify", "workflow_reconcile"]
            elif present_refs:
                classification = "OUTPUT_INCOMPLETE"
                next_calls = ["workflow_reconcile"]
            else:
                classification = "OUTPUT_MISSING"
                next_calls = ["workflow_reconcile"]
            dispositions = ["ABANDON", "MARK_FAILED"]
        elif operation == "evidence.register":
            classification = (
                "OUTPUT_PRESENT_NEEDS_VERIFICATION"
                if output_refs and len(present_refs) == len(output_refs)
                else "OUTPUT_INCOMPLETE"
            )
            next_calls = ["workflow_verify", "workflow_reconcile"]
            dispositions = ["ABANDON", "MARK_FAILED"]
        else:
            classification = "MANUAL_REVIEW"
            next_calls = ["workflow_reconcile"]
            dispositions = ["ABANDON", "MARK_FAILED"]
        return {
            "receipt_id": receipt_id,
            "operation": operation,
            "status": status,
            "workflow_state": str(receipt.get("workflow_state") or ""),
            "created_utc": receipt.get("created_utc"),
            "updated_utc": receipt.get("updated_utc"),
            "arguments": arguments,
            "output_refs": output_refs,
            "present_output_refs": present_refs,
            "classification": classification,
            "available_dispositions": dispositions,
            "recommended_tool_calls": next_calls,
        }

    @staticmethod
    def _discovered_args(
        discovery: dict[str, Any],
        args: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "state_dir": discovery["state_dir"],
            "project_id": discovery["project_id"],
            "experiment_id": args.get("experiment_id"),
        }

    def common_list_capabilities(self, _: dict[str, Any]) -> dict[str, Any]:
        issues = validate_capability_registry(self.registry)
        return {
            "status": "PASS" if not issues else "FAIL",
            "capabilities": list(self.registry.get("capabilities", [])),
            "issues": issues,
        }

    def common_get_capability(self, args: dict[str, Any]) -> dict[str, Any]:
        capability_id = str(args["capability_id"])
        if capability_id not in self._capabilities:
            raise KeyError(f"Unknown capability: {capability_id}")
        return {"status": "PASS", "capability": self._capabilities[capability_id]}

    def common_check_compatibility(self, args: dict[str, Any]) -> dict[str, Any]:
        host = str(args["host_adapter"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", host):
            return {
                "status": "FAIL",
                "host_adapter": host,
                "reason": "INVALID_HOST_ADAPTER",
            }
        adapters_root = (ROOT / "host_adapters").resolve()
        adapter_path = (adapters_root / host / "adapter.json").resolve()
        try:
            adapter_path.relative_to(adapters_root)
        except ValueError:
            return {
                "status": "FAIL",
                "host_adapter": host,
                "reason": "ADAPTER_PATH_OUTSIDE_ROOT",
            }
        if not adapter_path.is_file():
            return {
                "status": "FAIL",
                "host_adapter": host,
                "reason": "ADAPTER_NOT_FOUND",
            }
        adapter = read_json(adapter_path)
        tools = {tool["name"] for tool in TOOLS}
        declared = set(adapter.get("supports_tools") or [])
        missing = sorted(tools - declared)
        compatibility = check_compatibility(
            self.version_matrix,
            host_adapter=host,
            host_adapter_version=args.get("host_adapter_version"),
            skill_versions=args.get("skill_versions"),
            dependency_versions=args.get("dependency_versions"),
        )
        return {
            "status": "PASS" if not missing and not compatibility["blocked"] else "FAIL",
            "host_adapter": host,
            "adapter": adapter,
            "missing_tools": missing,
            "capability_count": len(self._capabilities),
            "compatibility": compatibility,
        }

    def common_installation_status(self, _: dict[str, Any]) -> dict[str, Any]:
        result = discover_installation(
            host=os.environ.get("PFC_INSTALL_HOST", "auto")
        )
        try:
            from pfc_plugin.installation import project_roots_status

            result["execution_boundary"] = project_roots_status(ROOT)
        except (ImportError, OSError, ValueError) as exc:
            result["execution_boundary"] = {
                "status": "FAIL",
                "detail": "PROJECT_ROOTS_STATUS_UNAVAILABLE",
                "error": str(exc),
            }
        boundary_ready = result["execution_boundary"].get("status") == "PASS"
        result["formal_execution_ready"] = bool(
            result.get("installed") and boundary_ready
        )
        if result.get("status") == "PASS" and not boundary_ready:
            result["status"] = "FAIL"
            result["reason"] = result["execution_boundary"].get("detail")
        return result

    def common_dependency_status(self, _: dict[str, Any]) -> dict[str, Any]:
        return _run_script(
            SCRIPTS / "plugin_status.py",
            ["dependencies"],
            timeout=60,
        )

    def research_route(self, args: dict[str, Any]) -> dict[str, Any]:
        store = self._store(args)
        workflow = store.status()
        stage = str(workflow["state"])
        transitions = (store.definition.get("transitions") or {}).get(
            stage,
            {},
        )
        decision_gates = {
            "PROJECT_READY": "Confirm the research question, falsifiable hypotheses, and evidence requirements.",
            "RESEARCH_PLANNING": "Decide the calibration or exploratory parameter strategy before formal execution.",
            "CALIBRATION_READY": "Keep the scientific parameter decision separate from execution authorization.",
            "SIMULATION_READY": "No repeat approval is needed inside the standing project boundary.",
            "DATA_READY": "Declare the analysis question before treating figures as decision evidence.",
            "ANALYSIS_READY": "Review calibration limitations and whether independent conditions are required.",
            "EVIDENCE_REVIEW": "Decide the scientific conclusion, uncertainty, and next-study direction.",
            "REPORT_READY": "Report only the approved scope and explicit limitations.",
        }
        stage_services = {
            "PROJECT_READY": [],
            "RESEARCH_PLANNING": ["research.interaction", "re.evidence"],
            "CALIBRATION_READY": ["cv.calibration"],
            "SIMULATION_READY": ["hl.execution"],
            "DATA_READY": ["sv.visualization"],
            "ANALYSIS_READY": ["cv.calibration", "re.evidence"],
            "EVIDENCE_REVIEW": ["re.evidence"],
            "REPORT_READY": ["research.interaction"],
            "BLOCKED": ["research.interaction", "re.evidence"],
            "FAILED": ["research.interaction", "re.evidence"],
            "INTERRUPTED": ["hl.execution", "research.interaction"],
            "RECOVERY_REQUIRED": ["hl.execution", "research.interaction"],
            "SAFETY_STOPPED": ["hl.execution", "re.evidence"],
            "CANCELLED": ["research.interaction"],
        }
        candidate = args.get("candidate_capability")
        services = stage_services.get(stage, [])
        candidate_allowed = candidate is None or str(candidate) in services
        host_adapter = args.get("host_adapter")
        compatibility = check_compatibility(
            self.version_matrix,
            host_adapter=str(host_adapter) if host_adapter else None,
            host_adapter_version=args.get("host_adapter_version"),
            dependency_versions=args.get("dependency_versions"),
        )
        try:
            entry_plan = self._stage_entry_plan(args, workflow)
        except (DecisionLedgerError, OSError, ValueError) as exc:
            entry_plan = {
                "status": "BLOCKED",
                "error": str(exc),
            }
        return {
            "status": (
                "PASS"
                if candidate_allowed and not compatibility["blocked"]
                else "FAIL"
            ),
            "orchestrator_capability": "research.interaction",
            "stage": stage,
            "stage_owner": workflow.get("stage_owner"),
            "service_capabilities": services,
            "candidate_capability": candidate,
            "candidate_allowed": candidate_allowed,
            "compatibility": compatibility,
            "allowed_transitions": sorted(transitions),
            "stage_entry_plan": entry_plan,
            "decision_gate": {
                "topic": decision_gates.get(stage),
                "required_before_delivery_change": stage in {
                    "PROJECT_READY",
                    "RESEARCH_PLANNING",
                    "CALIBRATION_READY",
                    "EVIDENCE_REVIEW",
                },
                "note": (
                    "This is a policy prompt for the Agent. It is not a decision, "
                    "authorization, or scientific validation."
                ),
            },
            "question_policy": {
                "discuss_before_asking": True,
                "ask_only_for": [
                    "scientific preference or tradeoff",
                    "irreversible scope expansion",
                    "missing information that changes the experiment",
                ],
                "recommended_option_first": True,
                "max_related_questions_per_panel": 3,
                "batching": "mandatory first, same group, 1-3 related questions",
                "mandatory_items_cannot_defer": True,
                "conditional_items_allow_not_applicable_with_reason": True,
            },
            "prohibited": [
                "bypass the workflow stage",
                "treat execution authorization as scientific approval",
                "treat technical PASS as a scientific conclusion",
                "let a functional capability orchestrate another capability",
            ],
            "workflow_record": workflow["record_path"],
        }

    def ask_user(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            return run_ask_user(
                args,
                elicitor=self.elicitor,
                host_context=_client_context(),
            )
        except AskUserError as exc:
            return {
                "status": "FAIL",
                "error": exc.code,
                "message": str(exc),
            }
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return {
                "status": "FAIL",
                "error": "ASK_USER_FAILED",
                "message": str(exc),
            }

    def workflow_resume(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            discovery = resolve_workflow(
                state_dir=args.get("state_dir"),
                project_id=args.get("project_id"),
                workspace_dir=args.get("workspace_dir"),
            )
        except DiscoveryError as exc:
            return {"status": "FAIL", "error": exc.code, **exc.details}
        resolved = self._discovered_args(discovery, args)
        try:
            workflow = self._store(resolved).status()
            resume_packet = self._resume_packet(resolved, workflow)
        except (DecisionLedgerError, OSError, ValueError, KeyError) as exc:
            return {
                "status": "FAIL",
                "error": "WORKFLOW_RESUME_FAILED",
                "message": str(exc),
                "discovery": discovery,
            }
        return {
            "status": "PASS",
            "discovery": discovery,
            "workflow": workflow,
            "resume_packet": resume_packet,
            "stage_handoff": self._handoff_from_packet(
                workflow,
                resume_packet,
            ),
            "next_tool_calls": list(
                resume_packet.get("next_tool_calls") or []
            ),
        }

    def workflow_create(self, args: dict[str, Any]) -> dict[str, Any]:
        workflow = self._store(args).create()
        pointer = write_workspace_ref(
            args["state_dir"],
            workspace_dir=args.get("workspace_dir"),
        )
        return {
            "status": "PASS",
            "workflow": workflow,
            "workspace_pointer": pointer,
        }

    def workflow_reconcile(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "inspect")
        try:
            discovery = resolve_workflow(
                state_dir=args.get("state_dir"),
                project_id=args.get("project_id"),
                workspace_dir=args.get("workspace_dir"),
            )
        except DiscoveryError as exc:
            return {"status": "FAIL", "error": exc.code, **exc.details}
        resolved = self._discovered_args(discovery, args)
        if action == "inspect":
            try:
                workflow = self._store(resolved).status()
                pending = self._pending_receipts(
                    resolved["state_dir"],
                    str(resolved["project_id"]),
                )
            except (OSError, ValueError, KeyError) as exc:
                return {
                    "status": "FAIL",
                    "error": "WORKFLOW_RECONCILE_FAILED",
                    "message": str(exc),
                    "discovery": discovery,
                }
            items = [self._reconcile_item(item) for item in pending]
            next_calls: list[str] = []
            for item in items:
                for name in item["recommended_tool_calls"]:
                    if name not in next_calls:
                        next_calls.append(name)
            if not next_calls:
                next_calls = ["workflow_status"]
            return {
                "status": "PASS",
                "discovery": discovery,
                "workflow_state": workflow.get("state"),
                "pending_count": len(items),
                "receipts": items,
                "next_tool_calls": next_calls,
            }
        if action != "record":
            return {
                "status": "FAIL",
                "error": "UNKNOWN_RECONCILE_ACTION:%s" % action,
            }
        receipt_id = str(args.get("receipt_id") or "").strip()
        disposition = str(args.get("disposition") or "").strip()
        note = str(args.get("note") or "").strip()
        if not receipt_id:
            return {"status": "FAIL", "error": "RECEIPT_ID_REQUIRED"}
        if disposition not in {"ABANDON", "MARK_FAILED"}:
            return {
                "status": "FAIL",
                "error": "RECONCILIATION_DISPOSITION_INVALID",
            }
        if not note:
            return {"status": "FAIL", "error": "RECONCILIATION_NOTE_REQUIRED"}
        evidence = args.get("evidence")
        if evidence is None:
            evidence_refs: list[str] = []
        elif isinstance(evidence, list):
            evidence_refs = [str(item) for item in evidence]
        else:
            evidence_refs = [str(evidence)]
        try:
            receipt = OperationReceiptStore(
                resolved["state_dir"],
                str(resolved["project_id"]),
            ).reconcile(
                receipt_id,
                disposition=disposition,
                note=note,
                evidence_refs=evidence_refs,
            )
            workflow = self._store(resolved).status()
            resume_packet = self._resume_packet(resolved, workflow)
        except (DecisionLedgerError, OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        return {
            "status": "PASS",
            "discovery": discovery,
            "receipt": receipt,
            "workflow": workflow,
            "resume_packet": resume_packet,
            "stage_handoff": self._handoff_from_packet(
                workflow,
                resume_packet,
            ),
        }

    def workflow_status(self, args: dict[str, Any]) -> dict[str, Any]:
        workflow = self._store(args).status()
        try:
            resume_packet = self._resume_packet(args, workflow)
            entry_plan = resume_packet.get("stage_entry_plan") or {
                "status": resume_packet.get("status"),
                "next_action": resume_packet.get("next_action"),
                "next_tool_calls": list(
                    resume_packet.get("next_tool_calls") or []
                ),
            }
            if isinstance(entry_plan, dict):
                entry_plan["next_tool_calls"] = [
                    str(item)
                    for item in entry_plan.get("next_tool_calls") or []
                    if item
                ]
        except (DecisionLedgerError, OSError, ValueError) as exc:
            resume_packet = {
                "status": "BLOCKED",
                "error": str(exc),
            }
            entry_plan = {
                "status": "BLOCKED",
                "error": str(exc),
            }
        return {
            "status": "PASS",
            "workflow": (
                workflow
                if str(args.get("view") or "compact") == "full"
                else _compact_workflow(workflow)
            ),
            "stage_entry_plan": entry_plan,
            "resume_packet": resume_packet,
            "state_semantics": _state_semantics(str(workflow.get("state") or "")),
            "stage_handoff": self._handoff_from_packet(
                workflow,
                resume_packet,
            ),
        }

    def workflow_bind(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "PASS",
            "workflow": self._store(args).bind_object(
                object_type=str(args["object_type"]),
                object_ref=str(args["object_ref"]),
                version=args.get("version"),
                content_hash=args.get("content_hash"),
                status=args.get("status"),
                project_path=args.get("project_path"),
            ),
        }

    def workflow_assert(self, args: dict[str, Any]) -> dict[str, Any]:
        store = self._store(args)
        name = str(args["name"])
        if name in TRUSTED_ASSERTIONS:
            return {
                "status": "FAIL",
                "error": "TRUSTED_ASSERTION_REQUIRES_VERIFICATION_SERVICE",
            }
        workflow = store.set_assertion(name, str(args["value"]))
        return {"status": "PASS", "workflow": workflow}

    def workflow_advance(self, args: dict[str, Any]) -> dict[str, Any]:
        target = str(args["target_state"])
        if target in TECHNICAL_STATES and target != "SIMULATION_READY":
            return {
                "status": "FAIL",
                "error": "WORKFLOW_ADVANCE_REQUIRES_VERIFICATION_SERVICE",
            }
        store = self._store(args)
        workflow = store.status()
        try:
            ledger = DecisionLedgerStore(
                args["state_dir"],
                str(args["project_id"]),
            ).load()
            decisions = list(ledger["research_task"].get("decisions") or [])
            pending = self._pending_receipts(
                args["state_dir"],
                str(args["project_id"]),
            )
            if pending and target not in {
                "CANCELLED",
                "SAFETY_STOPPED",
                "RECOVERY_REQUIRED",
            }:
                return {
                    "status": "FAIL",
                    "error": "WORKFLOW_RECONCILIATION_REQUIRED",
                    "pending_receipts": [
                        str(
                            item.get("receipt_id")
                            or item.get("record_path")
                            or ""
                        )
                        for item in pending
                    ],
                    "next_tool_calls": ["workflow_reconcile"],
                }
            if (
                str(workflow["state"]) == "RECOVERY_REQUIRED"
                and target == "SIMULATION_READY"
            ):
                recovery_confirmed = any(
                    item.get("status") == "CONFIRMED"
                    and (item.get("user_response") or {}).get("confirmed")
                    is True
                    and (item.get("user_response") or {}).get("source")
                    == "USER_INPUT"
                    and str(item.get("decision_kind") or "")
                    in {"RECOVERY_PERMIT", "RECOVERY_CONDITION"}
                    for item in decisions
                )
                if not recovery_confirmed:
                    return {
                        "status": "FAIL",
                        "error": "WORKFLOW_RECOVERY_PERMIT_REQUIRED",
                        "required_decision_kinds": [
                            "RECOVERY_PERMIT",
                            "RECOVERY_CONDITION",
                        ],
                        "next_tool_calls": ["workflow_decide"],
                    }
            plan = stage_policy.build_stage_entry_plan(
                str(workflow["state"]),
                target,
                workflow,
                decisions,
                root=ROOT,
            )
        except (DecisionLedgerError, OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        if plan["status"] == "BLOCKED":
            return {
                "status": "FAIL",
                "error": "WORKFLOW_ENTRY_PRECHECK_REQUIRED",
                "stage_entry_plan": plan,
                "missing_objects": plan["missing_objects"],
            }
        if plan["status"] == "NEEDS_USER":
            return {
                "status": "FAIL",
                "error": "WORKFLOW_DECISIONS_INCOMPLETE:"
                + ",".join(plan["required_user_decisions"]),
                "stage_entry_plan": plan,
                "missing_topics": plan["required_user_decisions"],
            }
        decision_refs = [
            str(item.get("decision_id") or item.get("interaction_id") or "")
            for item in decisions
            if item.get("status") == "CONFIRMED"
        ]
        validator_specs = list(
            (
                (store.definition.get("transitions") or {})
                .get(str(workflow["state"]), {})
                .get(target, {})
                .get("validators")
                or []
            )
        )
        validator_results = run_transition_validators(
            validator_specs,
            record=store.load(),
            state_dir=args["state_dir"],
        )
        failed = failed_transition_validators(validator_results)
        if failed:
            return {
                "status": "FAIL",
                "error": "WORKFLOW_VALIDATOR_FAILED:%s" % failed[0]["id"],
                "validator_results": validator_results,
                "stage_entry_plan": plan,
            }
        result = store.commit_transition(
            target,
            expected_version=int(workflow.get("record_version") or 0),
            decision_refs=decision_refs,
            idempotency_key=plan["idempotency_key"],
            validators=validator_results,
        )
        return {
            "status": "PASS",
            "workflow": (
                result
                if str(args.get("view") or "compact") == "full"
                else _compact_workflow(result)
            ),
            "validator_results": validator_results,
            "stage_entry_plan": plan,
            "state_semantics": _state_semantics(target),
            "stage_handoff": self._stage_handoff(args),
        }

    def workflow_decide(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "")
        try:
            store = DecisionLedgerStore(args["state_dir"], str(args["project_id"]))
            if action == "propose":
                return {
                    "status": "PASS",
                    "result": store.propose(
                        topic=str(args["topic"]),
                        question=str(args["question"]),
                        options=list(args.get("options") or []),
                        recommendation=args.get("recommendation"),
                        interaction_id=args.get("interaction_id"),
                        decision_kind=str(
                            args.get("decision_kind") or "SCIENTIFIC_APPROVAL"
                        ),
                        supersedes=args.get("supersedes"),
                    ),
                }
            if action == "answer":
                return {
                    "status": "PASS",
                    "result": store.answer(
                        interaction_id=str(args["interaction_id"]),
                        response=str(args["response"]),
                        decision_status=str(
                            args.get("decision_status") or "CONFIRMED"
                        ),
                        channel=str(args.get("channel") or "native_chat"),
                        source="USER_INPUT",
                    ),
                }
            if action == "authorize":
                return {
                    "status": "PASS",
                    "result": store.authorize(
                        interaction_id=str(args["interaction_id"]),
                        operation=str(args["operation"]),
                        target=str(args["target"]),
                        scope=str(args["scope"]),
                        project_id=str(args["project_id"]),
                        project_path=str(args["project_path"]),
                        experiment_id=str(args["experiment_id"]),
                        model_ref=str(args["model_ref"]),
                        model_hash=str(args["model_hash"]),
                        parameter_set_ref=str(args["parameter_set_ref"]),
                        parameter_set_hash=str(args["parameter_set_hash"]),
                        run_config_hash=str(args["run_config_hash"]),
                        model_version=str(args.get("model_version") or "v1"),
                        parameter_version=str(args.get("parameter_version") or "v1"),
                        matrix_version=str(args.get("matrix_version") or "v1"),
                        assumption_version=str(args.get("assumption_version") or "v1"),
                        context_version=str(args.get("context_version") or ""),
                        expires_in_seconds=int(args.get("expires_in_seconds") or 900),
                    ),
                }
            if action == "status":
                return {"status": "PASS", "result": store.status()}
            if action == "migrate":
                return {"status": "PASS", "result": store.migrate()}
            return {"status": "FAIL", "error": "UNKNOWN_DECISION_ACTION"}
        except (DecisionLedgerError, OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}

    def workflow_verify(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            pending = self._pending_receipts(
                args["state_dir"],
                str(args["project_id"]),
            )
        except (OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        if pending:
            return {
                "status": "FAIL",
                "error": "WORKFLOW_RECONCILIATION_REQUIRED",
                "pending_receipts": [
                    str(
                        item.get("receipt_id")
                        or item.get("record_path")
                        or ""
                    )
                    for item in pending
                ],
                "next_tool_calls": ["workflow_reconcile"],
            }
        try:
            service = VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            )
            result = service.verify(str(args["kind"]), args)
        except (OSError, VerificationError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        if result.get("status") == "PASS":
            handoff = self._stage_handoff(args)
            if handoff is not None:
                result["stage_handoff"] = handoff
        return result

    def execution_credential_issue(self, args: dict[str, Any]) -> dict[str, Any]:
        run_config = args.get("run_config") or {}
        return _run_script(
            SCRIPTS / "issue_execution_credential.py",
            [
                "--state-dir", str(args["state_dir"]),
                "--ledger", str(args["ledger"]),
                "--authorization-id", str(args["authorization_id"]),
                "--operation", str(args["operation"]),
                "--project", str(args["project"]),
                "--run-config", json.dumps(
                    run_config,
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "--output", str(args["output"]),
            ],
        )

    def _hl(self, command: str, args: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
        cli: list[str] = [command]
        for key, flag in mapping.items():
            value = args.get(key)
            if value is None:
                continue
            if isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False, sort_keys=True)
            cli.extend([flag, str(value)])
        return _run_script(SCRIPTS / "hl_gateway_adapter.py", cli)

    def hl_compile_model(self, args: dict[str, Any]) -> dict[str, Any]:
        cli = [
            "compile",
            "--spec",
            json.dumps(args["spec"], ensure_ascii=False, sort_keys=True),
        ]
        if args.get("output"):
            cli.extend(["--output", str(args["output"])])
        return _run_script(
            SCRIPTS / "hl_gateway_adapter.py",
            cli,
            timeout=60,
        )

    def hl_prepare_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._run_formal_operation(
            args,
            operation="run.prepare",
            expected_states={"SIMULATION_READY"},
            required_objects=("model", "parameter_set", "run_config"),
            credential_required=True,
            # A prepared Run legitimately stops at AGENT_ACTION_REQUIRED (the
            # agent must submit the MCP task).  Treating that as FAIL recorded
            # a successful prepare as a failed receipt.
            success_statuses={"PASS", "AGENT_ACTION_REQUIRED"},
            action=lambda: self._hl("prepare", args, {
                "project": "--project",
                "case_id": "--case-id",
                "run_id": "--run-id",
                "instance_id": "--instance-id",
                "parameters": "--parameters",
                "build_spec": "--build-spec",
                "authorization_credential": "--authorization-credential",
            }),
        )

    def hl_execute_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._run_formal_operation(
            args,
            operation="run.execute",
            expected_states={"SIMULATION_READY"},
            required_objects=("model", "parameter_set", "run_config"),
            credential_required=True,
            action=lambda: self._hl("execute", args, {
                "project": "--project",
                "run_id": "--run-id",
                "authorization_credential": "--authorization-credential",
            }),
        )

    def hl_run_status(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._hl("status", args, {
            "project": "--project",
            "run_id": "--run-id",
        })

    def hl_finalize_run(self, args: dict[str, Any]) -> dict[str, Any]:
        def verify(result: dict[str, Any], triggers: list[str]) -> dict[str, Any]:
            return VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            ).verify_run_data(
                project=str(args["project"]),
                run_id=str(args["run_id"]),
                delivery=str(result["delivery"]),
                trigger_receipts=triggers,
            )
        return self._run_formal_operation(
            args,
            operation="run.finalize",
            expected_states={"SIMULATION_READY"},
            required_objects=("model", "parameter_set", "run_config"),
            credential_required=True,
            action=lambda: self._hl("finalize", args, {
                "project": "--project",
                "run_id": "--run-id",
                "authorization_credential": "--authorization-credential",
            }),
            verifier=verify,
        )

    def hl_interrupt_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._run_formal_operation(
            args,
            operation="run.interrupt",
            expected_states={"SIMULATION_READY", "RECOVERY_REQUIRED"},
            required_objects=("model", "parameter_set", "run_config"),
            credential_required=True,
            action=lambda: self._hl("interrupt", args, {
                "project": "--project",
                "run_id": "--run-id",
                "authorization_credential": "--authorization-credential",
            }),
        )

    def hl_verify_data(self, args: dict[str, Any]) -> dict[str, Any]:
        return _run_script(
            ROOT / "skills" / "pfc-headless" / "scripts" / "headless.py",
            [
                "data",
                "verify",
                "--package",
                str(args["package"]),
                "--json-out",
                str(args["json_out"]),
            ],
        )

    def _verified_chart_selection(
        self,
        args: dict[str, Any],
        selection: Any,
    ) -> dict[str, Any]:
        """Accept a chart list only when a CONFIRMED user answer contains it."""
        if not isinstance(selection, dict):
            return _gate_denial(
                "CHART_SELECTION_INVALID",
                "可视化被拒绝：图表选择必须引用用户已确认的决策。",
                reason="chart_selection 必须是 {decision_id, chart_ids} 对象。",
                next_action="先让用户在多选题中选定图表，并用 workflow_decide 记录回答。",
                next_tool_calls=["workflow_decide"],
            )
        decision_id = str(selection.get("decision_id") or "")
        chart_ids = selection.get("chart_ids")
        if not decision_id or not isinstance(chart_ids, list) or not chart_ids:
            return _gate_denial(
                "CHART_SELECTION_INVALID",
                "可视化被拒绝：缺少决策编号或图表清单。",
                reason="decision_id 与 chart_ids 都必须提供，且 chart_ids 非空。",
                next_action="先让用户在多选题中选定图表，并用 workflow_decide 记录回答。",
                next_tool_calls=["workflow_decide"],
            )
        try:
            ledger = DecisionLedgerStore(
                args["state_dir"],
                str(args["project_id"]),
            ).load()
        except (DecisionLedgerError, OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}
        decision = next(
            (
                item
                for item in ledger["research_task"]["decisions"]
                if item.get("interaction_id") == decision_id
            ),
            None,
        )
        if decision is None:
            return _gate_denial(
                "CHART_SELECTION_DECISION_NOT_FOUND",
                "可视化被拒绝：图表选择引用的决策不存在。",
                reason="决策账本中没有 interaction_id=%s。" % decision_id,
                next_action="先提出多选题并记录真实回答，再重试。",
                next_tool_calls=["workflow_decide"],
            )
        response = decision.get("user_response")
        response = response if isinstance(response, dict) else {}
        if (
            decision.get("status") != "CONFIRMED"
            or response.get("confirmed") is not True
            or response.get("source") != "USER_INPUT"
        ):
            return _gate_denial(
                "CHART_SELECTION_NOT_CONFIRMED",
                "可视化被拒绝：该图表选择还没有得到用户的真实确认。",
                reason="决策 %s 的状态是 %s。" % (decision_id, decision.get("status")),
                next_action="得到用户明确回答并记录为 CONFIRMED 后再重试。",
                next_tool_calls=["workflow_decide"],
            )
        recorded = _parse_chart_ids(str(response.get("content") or ""))
        if recorded is None:
            return _gate_denial(
                "CHART_SELECTION_RESPONSE_UNPARSEABLE",
                "可视化被拒绝：用户回答中没有可解析的图表清单。",
                reason="回答内容必须是 chart_id 的 JSON 数组。",
                next_action="重新记录用户选定的 chart_id 列表。",
                next_tool_calls=["workflow_decide"],
            )
        requested = [str(item) for item in chart_ids]
        if set(recorded) != set(requested):
            return _gate_denial(
                "CHART_SELECTION_MISMATCH",
                "可视化被拒绝：请求的图表与用户确认的图表不一致。",
                reason="用户确认 %s，请求 %s。"
                % (sorted(set(recorded)), sorted(set(requested))),
                next_action="按用户确认的清单重试，不要自行增减图表。",
            )
        return {"status": "PASS", "chart_ids": requested, "decision_id": decision_id}

    def hl_finalize_delivery(self, args: dict[str, Any]) -> dict[str, Any]:
        command = [
            "--workflow-dir",
            str(args["workflow_dir"]),
            "--hl-delivery-root",
            str(args["hl_delivery_root"]),
            "--sv-analysis-root",
            str(args["sv_analysis_root"]),
            "--task-id",
            str(args.get("task_id") or ""),
        ]
        if args.get("project_dir"):
            command.extend(["--project-dir", str(args["project_dir"])])
        if args.get("cleanup"):
            command.append("--cleanup")
        if args.get("drop_model_save"):
            command.append("--drop-model-save")
        if args.get("retire_unfinalized"):
            command.append("--retire-unfinalized")
        return _run_script(SCRIPTS / "finalize_delivery.py", command)

    def sv_analyze(self, args: dict[str, Any]) -> dict[str, Any]:
        plan_only = bool(args.get("plan_only"))
        command = [
            "--input",
            str(args["input"]),
            "--output",
            str(args["output"]),
            "--max-frames",
            str(int(args.get("max_frames", 0))),
        ]
        if plan_only:
            command.append("--plan-only")
        selection = args.get("chart_selection")
        if selection is not None:
            verified = self._verified_chart_selection(args, selection)
            if verified.get("status") != "PASS":
                return verified
            selection_path = (
                Path(args["state_dir"]) / "state" / "chart_selection.json"
            )
            selection_path.parent.mkdir(parents=True, exist_ok=True)
            selection_path.write_text(
                json.dumps(verified["chart_ids"], ensure_ascii=False),
                encoding="utf-8",
            )
            command.extend(["--chart-selection", str(selection_path)])

        scope = args.get("analysis_scope")
        if scope is not None:
            command.extend([
                "--analysis-scope",
                json.dumps(scope, ensure_ascii=False, sort_keys=True),
            ])
        def verify(result: dict[str, Any], triggers: list[str]) -> dict[str, Any]:
            return VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            ).verify_analysis(
                delivery=str(args["input"]),
                analysis=str(args["output"]),
                trigger_receipts=triggers,
            )

        return self._run_formal_operation(
            args,
            operation="analysis.run",
            expected_states={"DATA_READY"},
            required_objects=("dataset",),
            required_topics=tuple(stage_policy.state_topics("DATA_READY")),
            credential_required=False,
            success_statuses={
                "GENERATED",
                "READY_FOR_USER_SELECTION",
                "NO_SUPPORTED_CHART",
            },
            action=lambda: _run_script(
                ROOT
                / "skills"
                / "pfc-scientific-visualization"
                / "scripts"
                / "run_pipeline.py",
                command,
            ),
            verifier=None if plan_only else verify,
        )

    def cv_inspect(self, args: dict[str, Any]) -> dict[str, Any]:
        command = [
            "--delivery",
            str(args["delivery"]),
            "--analysis",
            str(args["analysis"]),
            "--task-id",
            str(args["mcp_task_id"]),
            "--output",
            str(args["output"]),
        ]
        if args.get("project_id"):
            command.extend(["--project-id", str(args["project_id"])])
        return _run_script(SCRIPTS / "cv_inspect.py", command)

    def cv_calibrate(self, args: dict[str, Any]) -> dict[str, Any]:
        return _run_script(
            SCRIPTS / "cv_calibrate.py",
            ["--mode", str(args.get("mode", "diagnose")), "--output", str(args["output"])],
        )

    def cv_surrogate_ab(self, _: dict[str, Any]) -> dict[str, Any]:
        return _run_script(
            ROOT / "skills" / "pfc-calibration-validation" / "scripts" / "cv_surrogate_ab.py",
            [],
            timeout=180,
        )

    def bridge_session(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", ""))
        cli_action = {
            "watch_start": "watch-start",
            "watch_status": "watch-status",
            "watch_stop": "watch-stop",
        }.get(action, action)
        cli: list[str] = [cli_action, "--project", str(args["project"])]
        if action == "connect":
            cli.extend([
                "--instance-id", str(args.get("instance_id", "pfc3d_9001")),
                "--evidence", str(args["evidence"]),
                "--output", str(args["output"]),
            ])
            if args.get("task_id"):
                cli.extend(["--task-id", str(args["task_id"])])
        elif action == "status":
            cli.extend(["--run-id", str(args["run_id"])])
        elif action == "watch":
            cli.extend([
                "--run-id", str(args["run_id"]),
                "--instance-id", str(args.get("instance_id", "pfc3d_9001")),
                "--timeout-s", str(args.get("timeout_s", 1800)),
                "--interval-s", str(args.get("interval_s", 5)),
                "--max-interval-s", str(args.get("max_interval_s", 30)),
            ])
            if args.get("evidence"):
                cli.extend(["--evidence", str(args["evidence"])])
            if args.get("output"):
                cli.extend(["--output", str(args["output"])])
            if args.get("task_id"):
                cli.extend(["--task-id", str(args["task_id"])])
            if args.get("ensure"):
                cli.append("--ensure")
        elif action == "watch_start":
            cli.extend([
                "--run-id", str(args["run_id"]),
                "--instance-id", str(args.get("instance_id", "pfc3d_9001")),
                "--timeout-s", str(args.get("timeout_s", 1800)),
                "--interval-s", str(args.get("interval_s", 5)),
                "--max-interval-s", str(args.get("max_interval_s", 30)),
            ])
            if args.get("evidence"):
                cli.extend(["--evidence", str(args["evidence"])])
            if args.get("output"):
                cli.extend(["--output", str(args["output"])])
            if args.get("task_id"):
                cli.extend(["--task-id", str(args["task_id"])])
            if args.get("ensure"):
                cli.append("--ensure")
        elif action in {"watch_status", "watch_stop"}:
            cli.extend(["--run-id", str(args["run_id"])])
        else:
            return {"status": "FAIL", "error": "UNKNOWN_BRIDGE_SESSION_ACTION"}
        timeout = 60.0 if action in {"watch_start", "watch_status", "watch_stop"} else (
            float(args.get("timeout_s", 1800)) + 180
        )
        return _run_script(
            ROOT / "scripts" / "bridge_session.py",
            cli,
            timeout=timeout,
        )

    def re_register(self, args: dict[str, Any]) -> dict[str, Any]:
        command = [
            "--delivery",
            str(args["delivery"]),
            "--analysis",
            str(args["analysis"]),
            "--cv-result",
            str(args["cv_result"]),
            "--task-id",
            str(args["mcp_task_id"]),
            "--ledger",
            str(args["ledger"]),
            "--summary",
            str(args["summary"]),
        ]
        if args.get("project_id"):
            command.extend(["--project-id", str(args["project_id"])])
        def verify(result: dict[str, Any], triggers: list[str]) -> dict[str, Any]:
            return VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            ).verify_evidence(
                delivery=str(args["delivery"]),
                analysis=str(args["analysis"]),
                cv_result=str(args["cv_result"]),
                re_ledger=str(args["ledger"]),
                re_summary=str(args["summary"]),
                trigger_receipts=triggers,
            )
        return self._run_formal_operation(
            args,
            operation="evidence.register",
            expected_states={"ANALYSIS_READY"},
            required_objects=("analysis_result",),
            required_topics=tuple(stage_policy.state_topics("ANALYSIS_READY")),
            credential_required=False,
            action=lambda: _run_script(SCRIPTS / "re_register.py", command),
            verifier=verify,
        )

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        task_id = str(args.get("task_id") or f"gateway-{utc_now()}")
        project_id = str(
            args.get("project_id")
            or args.get("project")
            or self.registry.get("plugin_id")
            or "pfc.scientific_research"
        )
        envelope = lambda result: invocation_envelope(
            task_id=task_id,
            project_id=project_id,
            operation=name.replace("_", ".", 1),
            result=result,
        )
        schema_error = validate_tool_arguments(name, args)
        if schema_error:
            return envelope({"status": "FAIL", "error": schema_error})
        if name not in self.handlers:
            return envelope({"status": "FAIL", "error": "UNKNOWN_TOOL:%s" % name})
        result = self.handlers[name](args)
        return envelope(_trim_workflow_history(result))

    @staticmethod
    def resources() -> list[dict[str, Any]]:
        resources = []
        for capability in read_json(resource(ROOT, "capabilities.json")).get("capabilities", []):
            skill = ROOT / str(capability["skill"]) / "SKILL.md"
            resources.append({
                "uri": f"pfc-skill://{capability['source_skill']}/SKILL.md",
                "name": capability["name"],
                "description": capability["description"],
                "mimeType": "text/markdown",
                "path": str(skill),
            })
        return resources


def _resource_read(uri: str) -> dict[str, Any]:
    for resource in Gateway.resources():
        if resource["uri"] == uri:
            path = Path(resource["path"])
            return {
                "uri": uri,
                "mimeType": "text/markdown",
                "text": path.read_text(encoding="utf-8"),
            }
    raise KeyError(f"Unknown resource: {uri}")


def _reply(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _handle(gateway: Gateway, message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    request_id = message.get("id")
    if request_id is None and str(method).startswith("notifications/"):
        return None
    try:
        if method == "initialize":
            global _CLIENT_CAPABILITIES, _CLIENT_INFO
            params = message.get("params") or {}
            capabilities = params.get("capabilities")
            client_info = params.get("clientInfo")
            with _REQUEST_STATE_LOCK:
                _CLIENT_CAPABILITIES = (
                    dict(capabilities) if isinstance(capabilities, dict) else {}
                )
                _CLIENT_INFO = (
                    dict(client_info) if isinstance(client_info, dict) else {}
                )
            return _reply(request_id, {
                "protocolVersion": "2025-06-18",
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {
                    "name": "pfc-expert-gateway",
                    "version": "1.0.0",
                },
                "instructions": (
                    "Use common_* to inspect the five capabilities, workflow_* for "
                    "validated stage transitions, and hl_* only inside the confirmed "
                    "project boundary. Every bundled skill must use ask_user for "
                    "question-card decisions; it opens the host's native MCP "
                    "elicitation panel. "
                    "Raw itasca-mcp tools are not exposed."
                ),
            })
        if method == "ping":
            return _reply(request_id, {})
        if method == "tools/list":
            return _reply(request_id, {"tools": TOOLS})
        if method == "resources/list":
            resources = Gateway.resources()
            for resource in resources:
                resource.pop("path", None)
            return _reply(request_id, {"resources": resources})
        if method == "resources/read":
            params = message.get("params") or {}
            resource = _resource_read(str(params.get("uri") or ""))
            return _reply(request_id, {"contents": [resource]})
        if method == "tools/call":
            params = message.get("params") or {}
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                raise ValueError("tool arguments must be an object")
            result = gateway.call_tool(name, args)
            is_error = result.get("status") == "FAIL"
            return _reply(request_id, {
                "content": [{
                    "type": "text",
                    "text": json.dumps(
                        result,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                }],
                "structuredContent": result,
                "isError": is_error,
            })
        return _error(request_id, -32601, f"Method not found: {method}")
    except Exception as exc:  # noqa: BLE001 - JSON-RPC must stay machine-readable
        return _error(
            request_id,
            -32603,
            str(exc),
            {"type": type(exc).__name__, "trace": traceback.format_exc(limit=3)},
        )


def _resolve_server_response(message: dict[str, Any]) -> bool:
    """Route a client response to the native host request waiting on it."""
    if "method" in message:
        return False
    request_id = message.get("id")
    with _REQUEST_STATE_LOCK:
        pending = _PENDING_SERVER_REQUESTS.get(str(request_id))
    if pending is None:
        return False
    holder = pending["holder"]
    if "error" in message:
        holder["error"] = message["error"]
    else:
        holder["result"] = message.get("result")
    pending["event"].set()
    return True


def _is_ask_user_call(message: dict[str, Any]) -> bool:
    if message.get("method") != "tools/call":
        return False
    params = message.get("params") or {}
    return isinstance(params, dict) and params.get("name") == "ask_user"


def _respond_in_background(
    gateway: Gateway,
    message: dict[str, Any],
) -> None:
    response = _handle(gateway, message)
    if response is not None:
        _write_message(response)


def main() -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-tools", action="store_true")
    args = parser.parse_args()
    if args.list_tools:
        print(json.dumps(
            {"tools": TOOLS},
            ensure_ascii=False,
            separators=(",", ":"),
        ))
        return 0

    gateway = Gateway()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            response = _error(None, -32700, f"Parse error: {exc}")
        else:
            if not isinstance(message, dict):
                response = _error(None, -32600, "Invalid Request")
            elif _resolve_server_response(message):
                continue
            elif _is_ask_user_call(message):
                threading.Thread(
                    target=_respond_in_background,
                    args=(gateway, message),
                    name="pfc-ask-user",
                    daemon=True,
                ).start()
                continue
            else:
                response = _handle(gateway, message)
        if response is not None:
            _write_message(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
