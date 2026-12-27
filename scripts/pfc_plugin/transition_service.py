"""Shared stage admission and configured validation for public workflow entries."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import stage_policy, transition_validators
from .decision_ledger import DecisionLedgerStore
from .runtime import TECHNICAL_STATES, OperationReceiptStore, WorkflowStore


class ValidationFailed(ValueError):
    def __init__(self, results: list[dict[str, Any]], validator_id: str):
        super().__init__("WORKFLOW_VALIDATOR_FAILED:" + validator_id)
        self.results = results


def validate_transition(
    specs: list[dict[str, Any]], record: dict[str, Any], state_dir: Path,
) -> list[dict[str, Any]]:
    results = transition_validators.run_validators(specs, record=record, state_dir=state_dir)
    failures = transition_validators.failed(results)
    if failures:
        raise ValidationFailed(results, failures[0]["id"])
    return results


def reconciliation_required(store: WorkflowStore) -> dict[str, Any] | None:
    pending = OperationReceiptStore(store.state_dir, store.project_id).pending()
    if not pending:
        return None
    return {
        "status": "FAIL",
        "error": "WORKFLOW_RECONCILIATION_REQUIRED",
        "pending_receipts": [
            str(item.get("receipt_id") or item.get("record_path") or "")
            for item in pending
        ],
        "next_tool_calls": ["workflow_reconcile"],
    }


def advance(store: WorkflowStore, target: str) -> dict[str, Any]:
    if target in TECHNICAL_STATES and target != "SIMULATION_READY":
        return {
            "status": "FAIL",
            "error": "WORKFLOW_ADVANCE_REQUIRES_VERIFICATION_SERVICE",
        }
    try:
        workflow = store.status()
        ledger = DecisionLedgerStore(
            store.state_dir,
            store.project_id,
        ).load()
        decisions = list(ledger["research_task"].get("decisions") or [])
        if target not in {"CANCELLED", "SAFETY_STOPPED", "RECOVERY_REQUIRED"}:
            blocked = reconciliation_required(store)
            if blocked:
                return blocked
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
            root=store.root,
        )
    except (KeyError, OSError, ValueError) as exc:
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
    try:
        result = store.commit_transition(
            target,
            expected_version=int(workflow.get("record_version") or 0),
            decision_refs=decision_refs,
            idempotency_key=plan["idempotency_key"],
            validate=validate_transition,
        )
    except ValidationFailed as exc:
        return {
            "status": "FAIL", "error": str(exc),
            "validator_results": exc.results, "stage_entry_plan": plan,
        }
    except (KeyError, OSError, ValueError) as exc:
        return {"status": "FAIL", "error": str(exc), "stage_entry_plan": plan}
    return {
        "status": "PASS",
        "workflow": result,
        "validator_results": result["transition_receipt"]["validators"],
        "stage_entry_plan": plan,
    }
