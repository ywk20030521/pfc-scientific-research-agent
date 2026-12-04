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
import traceback
from pathlib import Path
from typing import Any, Callable

from pfc_plugin.decision_ledger import DecisionLedgerError, DecisionLedgerStore
from pfc_plugin.installation import discover_installation
from pfc_plugin.compatibility import check_compatibility, load_matrix
from pfc_plugin import stage_policy
from pfc_plugin.verification_service import (
    TECHNICAL_STATES,
    VerificationError,
    VerificationService,
)
from pfc_plugin.runtime import (
    TRUSTED_ASSERTIONS,
    WorkflowStore,
    invocation_envelope,
    plugin_root,
    read_json,
    utc_now,
    validate_capability_registry,
)


ROOT = plugin_root()
SCRIPTS = ROOT / "scripts"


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
        "required": ["task_id", *(required or [])],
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
    if name == "workflow_decide":
        action = str(args.get("action") or "")
        conditional_required = {
            "propose": ("topic", "question"),
            "answer": ("interaction_id", "response"),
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
        "name": "workflow_create",
        "description": "Create the validated research workflow for a project.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
            },
            ["state_dir", "project_id"],
        ),
    },
    {
        "name": "workflow_status",
        "description": "Read workflow state and bound objects.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": ["string", "null"]},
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
                    "enum": ["propose", "answer", "status", "migrate"],
                },
                "interaction_id": {"type": "string"},
                "topic": {"type": "string"},
                "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "string"}},
                "recommendation": {"type": ["string", "null"]},
                "response": {"type": "string"},
                "decision_status": {
                    "type": "string",
                    "enum": ["CONFIRMED", "REJECTED", "DEFERRED"],
                },
                "channel": {"type": "string"},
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
            },
            ["state_dir", "project_id", "kind"],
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
        "name": "hl_prepare_run",
        "description": "Prepare an immutable PFC Run inside the confirmed project boundary.",
        "inputSchema": _object_schema(
            {
                "project": {"type": "string"},
                "case_id": {"type": "integer"},
                "run_id": {"type": "string"},
                "instance_id": {"type": "string"},
                "parameters": {"type": "object"},
                "authorization_credential": {"type": "string"},
            },
            [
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
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "authorization_credential": {"type": "string"},
            },
            ["project", "run_id", "authorization_credential"],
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
                "project": {"type": "string"},
                "run_id": {"type": "string"},
                "authorization_credential": {"type": "string"},
            },
            ["project", "run_id", "authorization_credential"],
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
        "name": "sv_analyze",
        "description": "Run scientific visualization against a verified immutable delivery.",
        "inputSchema": _object_schema(
            {
                "state_dir": {"type": "string"},
                "project_id": {"type": "string"},
                "input": {"type": "string"},
                "output": {"type": "string"},
                "max_frames": {"type": "integer"},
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
        "description": "Idempotent Bridge connect, single-session status query, or long-lived run watch.",
        "inputSchema": _object_schema(
            {
                "action": {"type": "string", "enum": ["connect", "status", "watch"]},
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


class Gateway:
    def __init__(self) -> None:
        self.registry = read_json(ROOT / "capabilities.json")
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
            "workflow_create": self.workflow_create,
            "workflow_status": self.workflow_status,
            "workflow_bind": self.workflow_bind,
            "workflow_assert": self.workflow_assert,
            "workflow_advance": self.workflow_advance,
            "workflow_decide": self.workflow_decide,
            "workflow_verify": self.workflow_verify,
            "execution_credential_issue": self.execution_credential_issue,
            "hl_prepare_run": self.hl_prepare_run,
            "hl_execute_run": self.hl_execute_run,
            "hl_run_status": self.hl_run_status,
            "hl_finalize_run": self.hl_finalize_run,
            "hl_interrupt_run": self.hl_interrupt_run,
            "hl_verify_data": self.hl_verify_data,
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
        return discover_installation(
            host=os.environ.get("PFC_INSTALL_HOST", "auto")
        )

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
            },
            "prohibited": [
                "bypass the workflow stage",
                "treat execution authorization as scientific approval",
                "treat technical PASS as a scientific conclusion",
                "let a functional capability orchestrate another capability",
            ],
            "workflow_record": workflow["record_path"],
        }

    def workflow_create(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"status": "PASS", "workflow": self._store(args).create()}

    def workflow_status(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"status": "PASS", "workflow": self._store(args).status()}

    def workflow_bind(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "PASS",
            "workflow": self._store(args).bind_object(
                object_type=str(args["object_type"]),
                object_ref=str(args["object_ref"]),
                version=args.get("version"),
                content_hash=args.get("content_hash"),
                status=args.get("status"),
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
        if target in TECHNICAL_STATES:
            return {
                "status": "FAIL",
                "error": "WORKFLOW_ADVANCE_REQUIRES_VERIFICATION_SERVICE",
            }
        requirements = stage_policy.transition_requirements(target)
        if requirements:
            try:
                ledger = DecisionLedgerStore(
                    args["state_dir"],
                    str(args["project_id"]),
                ).load()
                topics = [
                    str(item.get("topic") or "")
                    for item in ledger["research_task"]["decisions"]
                    if item.get("status") == "CONFIRMED"
                ]
            except (DecisionLedgerError, OSError, ValueError) as exc:
                return {"status": "FAIL", "error": str(exc)}
            missing = stage_policy.missing_readiness(
                str(requirements.get("readiness") or ""),
                topics,
            )
            missing.extend(
                topic for topic in requirements.get("confirmed_topics") or []
                if not any(topic in actual for actual in topics)
            )
            if missing:
                return {
                    "status": "FAIL",
                    "error": "WORKFLOW_DECISIONS_INCOMPLETE:"
                    + ",".join(sorted(set(missing))),
                    "missing_topics": sorted(set(missing)),
                }
        return {
            "status": "PASS",
            "workflow": self._store(args).advance(target),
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
            if action == "status":
                return {"status": "PASS", "result": store.status()}
            if action == "migrate":
                return {"status": "PASS", "result": store.migrate()}
            return {"status": "FAIL", "error": "UNKNOWN_DECISION_ACTION"}
        except (DecisionLedgerError, OSError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}

    def workflow_verify(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            service = VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            )
            return service.verify(str(args["kind"]), args)
        except (OSError, VerificationError, ValueError) as exc:
            return {"status": "FAIL", "error": str(exc)}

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

    def hl_prepare_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._hl("prepare", args, {
            "project": "--project",
            "case_id": "--case-id",
            "run_id": "--run-id",
            "instance_id": "--instance-id",
            "parameters": "--parameters",
            "authorization_credential": "--authorization-credential",
        })

    def hl_execute_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._hl("execute", args, {
            "project": "--project",
            "run_id": "--run-id",
            "authorization_credential": "--authorization-credential",
        })

    def hl_run_status(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._hl("status", args, {
            "project": "--project",
            "run_id": "--run-id",
        })

    def hl_finalize_run(self, args: dict[str, Any]) -> dict[str, Any]:
        precondition = self._require_stage(
            args,
            expected_state="SIMULATION_READY",
        )
        if precondition:
            return precondition
        result = self._hl("finalize", args, {
            "project": "--project",
            "run_id": "--run-id",
            "authorization_credential": "--authorization-credential",
        })
        if result.get("status") != "PASS":
            return result
        try:
            result["workflow_verification"] = VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            ).verify_run_data(
                project=str(args["project"]),
                run_id=str(args["run_id"]),
                delivery=str(result["delivery"]),
            )
        except (OSError, VerificationError, ValueError) as exc:
            result.update({
                "status": "FAIL",
                "error": "POST_FINALIZE_VERIFICATION_FAILED:%s" % exc,
            })
        return result

    def hl_interrupt_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._hl("interrupt", args, {
            "project": "--project",
            "run_id": "--run-id",
            "authorization_credential": "--authorization-credential",
        })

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

    def sv_analyze(self, args: dict[str, Any]) -> dict[str, Any]:
        precondition = self._require_stage(
            args,
            expected_state="DATA_READY",
            topics=stage_policy.state_topics("DATA_READY"),
        )
        if precondition:
            return precondition
        command = [
            "--input",
            str(args["input"]),
            "--output",
            str(args["output"]),
            "--max-frames",
            str(int(args.get("max_frames", 0))),
        ]
        result = _run_script(
            ROOT / "skills" / "pfc-scientific-visualization" / "scripts" / "run_pipeline.py",
            command,
        )
        if result.get("status") != "GENERATED":
            return result
        try:
            result["workflow_verification"] = VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            ).verify_analysis(
                delivery=str(args["input"]),
                analysis=str(args["output"]),
            )
            result["status"] = "PASS"
        except (OSError, VerificationError, ValueError) as exc:
            result.update({
                "status": "FAIL",
                "error": "POST_ANALYSIS_VERIFICATION_FAILED:%s" % exc,
            })
        return result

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
        cli: list[str] = [action, "--project", str(args["project"])]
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
                "--evidence", str(args.get("evidence", "")),
                "--output", str(args.get("output", "")),
                "--timeout-s", str(args.get("timeout_s", 1800)),
                "--interval-s", str(args.get("interval_s", 5)),
                "--max-interval-s", str(args.get("max_interval_s", 30)),
            ])
            if args.get("task_id"):
                cli.extend(["--task-id", str(args["task_id"])])
            if args.get("ensure"):
                cli.append("--ensure")
        else:
            return {"status": "FAIL", "error": "UNKNOWN_BRIDGE_SESSION_ACTION"}
        return _run_script(
            ROOT / "scripts" / "bridge_session.py",
            cli,
            timeout=float(args.get("timeout_s", 1800)) + 180,
        )

    def re_register(self, args: dict[str, Any]) -> dict[str, Any]:
        precondition = self._require_stage(
            args,
            expected_state="ANALYSIS_READY",
            topics=stage_policy.state_topics("ANALYSIS_READY"),
        )
        if precondition:
            return precondition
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
        result = _run_script(SCRIPTS / "re_register.py", command)
        if result.get("status") != "PASS":
            return result
        try:
            result["workflow_verification"] = VerificationService(
                args["state_dir"],
                str(args["project_id"]),
            ).verify_evidence(
                delivery=str(args["delivery"]),
                analysis=str(args["analysis"]),
                cv_result=str(args["cv_result"]),
                re_ledger=str(args["ledger"]),
                re_summary=str(args["summary"]),
            )
        except (OSError, VerificationError, ValueError) as exc:
            result.update({
                "status": "FAIL",
                "error": "POST_RE_VERIFICATION_FAILED:%s" % exc,
            })
        return result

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
        return envelope(self.handlers[name](args))

    @staticmethod
    def resources() -> list[dict[str, Any]]:
        resources = []
        for capability in read_json(ROOT / "capabilities.json").get("capabilities", []):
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
                    "project boundary. Raw itasca-mcp tools are not exposed."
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
                    "text": json.dumps(result, ensure_ascii=True, indent=2),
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-tools", action="store_true")
    args = parser.parse_args()
    if args.list_tools:
        print(json.dumps({"tools": TOOLS}, ensure_ascii=True, indent=2))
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
            else:
                response = _handle(gateway, message)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
