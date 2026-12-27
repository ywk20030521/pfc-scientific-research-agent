"""Finish an admitted operation, preserving uncertain outcomes for reconciliation."""

from __future__ import annotations

import subprocess
from typing import Any, Callable

from .process_runner import unknown_outcome
from .runtime import OperationReceiptStore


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


def complete_operation(
    store: OperationReceiptStore,
    receipt_id: str,
    action: Callable[[], dict[str, Any]],
    success_statuses: set[str],
    verifier: Callable[[dict[str, Any], list[str]], dict[str, Any]] | None,
) -> dict[str, Any]:
    try:
        result = action()
    except (subprocess.TimeoutExpired, TimeoutError, ConnectionError) as exc:
        result = unknown_outcome(exc)
    except Exception as exc:  # Record failures even when an adapter raises.
        result = {"status": "FAIL", "error": "FORMAL_OPERATION_FAILED:%s" % exc}

    if not isinstance(result, dict) or not isinstance(result.get("status"), str):
        result = {
            "status": "FAIL", "error": "FORMAL_OPERATION_RESULT_INVALID",
            "outcome_unknown": True,
        }
    refs = _operation_refs(result)
    unknown = bool(result.get("outcome_unknown")) or result["status"] in {"UNKNOWN", "UNKNOWN_OUTCOME"}
    if unknown or result["status"] not in success_statuses:
        error = str(result.get("error") or result["status"] or "FAIL")
        receipt = store.finish(
            receipt_id, status="PARTIAL" if unknown else "FAIL", output_refs=refs,
            verification_status="UNKNOWN_OUTCOME" if unknown else "FAILED", error=error,
        )
        if unknown:
            result["next_tool_calls"] = ["workflow_reconcile"]
        return {**result, "status": "FAIL", "error": error, "operation_receipt": receipt}

    verification_status = "NOT_REQUIRED"
    if verifier is not None:
        try:
            verification = verifier(result, [receipt_id])
            verification_status = str(verification.get("status") or "UNKNOWN")
            result["workflow_verification"] = verification
            error = str(verification.get("error") or "POST_ACTION_VERIFICATION_FAILED")
        except Exception as exc:  # The action completed even when verification raised.
            verification_status = "FAILED"
            error = "POST_ACTION_VERIFICATION_FAILED:%s" % exc
        if verification_status != "PASS":
            receipt = store.finish(
                receipt_id, status="PARTIAL", output_refs=refs,
                verification_status=verification_status, error=error,
            )
            return {
                **result, "status": "FAIL", "error": error,
                "operation_receipt": receipt, "executed_unrecorded": True,
            }
        result["status"] = "PASS"

    result["operation_receipt"] = store.finish(
        receipt_id, status="PASS", output_refs=refs,
        verification_status=verification_status,
    )
    return result
