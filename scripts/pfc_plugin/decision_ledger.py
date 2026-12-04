"""Signed, append-only IT decision ledger primitives."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from .runtime import WorkflowStore, utc_now
from .workflow_integrity import sign_record, verify_record

SCHEMA_VERSION = "1.1.0"
FINAL_STATUSES = {"CONFIRMED", "REJECTED", "DEFERRED"}


class DecisionLedgerError(ValueError):
    """Stable decision-ledger contract violation."""


def _clean_text(value: Any, field: str, *, limit: int = 4000) -> str:
    text = str(value or "").strip()
    if not text:
        raise DecisionLedgerError(f"{field.upper()}_REQUIRED")
    if len(text) > limit:
        raise DecisionLedgerError(f"{field.upper()}_TOO_LONG")
    return text


class DecisionLedgerStore:
    """Persist real-user decisions in the standard signed ledger location."""

    def __init__(self, state_dir: str | Path, project_id: str) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.project_id = _clean_text(project_id, "project_id", limit=160)
        self.path = self.state_dir / "state" / "decision_ledger.json"
        self.workflow = WorkflowStore(self.state_dir, project_id=self.project_id)

    def _empty(self) -> dict[str, Any]:
        now = utc_now()
        return {
            "schema_version": SCHEMA_VERSION,
            "project_id": self.project_id,
            "research_task": {
                "research_task_id": self.project_id,
                "decisions": [],
                "updated_at": now,
            },
            "created_at": now,
            "updated_at": now,
        }

    @staticmethod
    def _validate_shape(
        payload: dict[str, Any],
        *,
        normalize_legacy: bool = False,
    ) -> None:
        task = payload.get("research_task")
        decisions = task.get("decisions") if isinstance(task, dict) else None
        if not isinstance(decisions, list):
            raise DecisionLedgerError("DECISION_LEDGER_SHAPE_INVALID")
        ids: set[str] = set()
        for decision in decisions:
            if not isinstance(decision, dict):
                raise DecisionLedgerError("DECISION_ENTRY_INVALID")
            if (
                normalize_legacy
                and not decision.get("interaction_id")
                and decision.get("decision_id")
            ):
                # Legacy signed ledgers used decision_id as the stable handle.
                decision["interaction_id"] = str(decision["decision_id"])
            interaction_id = str(decision.get("interaction_id") or "")
            if not interaction_id:
                raise DecisionLedgerError("DECISION_INTERACTION_ID_REQUIRED")
            if interaction_id in ids:
                raise DecisionLedgerError("DUPLICATE_DECISION_INTERACTION_ID")
            ids.add(interaction_id)
            if not decision.get("topic"):
                raise DecisionLedgerError("DECISION_TOPIC_REQUIRED")

    def load(self, *, allow_unsigned: bool = False) -> dict[str, Any]:
        if not self.path.is_file():
            return self._empty()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DecisionLedgerError("DECISION_LEDGER_INVALID:%s" % exc) from exc
        if not isinstance(payload, dict):
            raise DecisionLedgerError("DECISION_LEDGER_SHAPE_INVALID")
        if payload.get("integrity"):
            try:
                verify_record(payload)
            except ValueError as exc:
                raise DecisionLedgerError(
                    "DECISION_LEDGER_INTEGRITY_INVALID:%s" % exc
                ) from exc
        elif not allow_unsigned:
            raise DecisionLedgerError(
                "DECISION_LEDGER_UNSIGNED: run decision_cli.py migrate"
            )
        self._validate_shape(payload, normalize_legacy=True)
        if str(payload.get("project_id") or "") != self.project_id:
            raise DecisionLedgerError("DECISION_LEDGER_PROJECT_MISMATCH")
        return payload

    def _write(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        payload["schema_version"] = SCHEMA_VERSION
        payload["project_id"] = self.project_id
        payload["updated_at"] = now
        payload["research_task"]["research_task_id"] = self.project_id
        payload["research_task"]["updated_at"] = now
        self._validate_shape(payload)
        signed = sign_record(payload)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        previous = self.path.read_bytes() if self.path.is_file() else None
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(signed, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, self.path)
        if self.workflow.exists():
            try:
                self.workflow.bind_object(
                    object_type="decision_ledger",
                    object_ref=str(self.path),
                )
            except Exception:
                if previous is None:
                    self.path.unlink(missing_ok=True)
                else:
                    self.path.write_bytes(previous)
                raise
        return signed

    def propose(
        self,
        *,
        topic: str,
        question: str,
        options: list[str] | None = None,
        recommendation: str | None = None,
        interaction_id: str | None = None,
    ) -> dict[str, Any]:
        payload = self.load()
        interaction_id = (
            _clean_text(interaction_id, "interaction_id", limit=80)
            if interaction_id
            else "interaction-" + uuid.uuid4().hex[:16]
        )
        decisions = payload["research_task"]["decisions"]
        existing = next(
            (item for item in decisions if item.get("interaction_id") == interaction_id),
            None,
        )
        if existing is not None:
            if existing.get("topic") != topic or existing.get("question") != question:
                raise DecisionLedgerError("DECISION_INTERACTION_ID_CONFLICT")
            return {"status": "PASS", "decision": existing, "idempotent": True}
        clean_options = [
            _clean_text(item, "option", limit=500)
            for item in (options or [])
        ]
        now = utc_now()
        decision = {
            "decision_id": interaction_id,
            "interaction_id": interaction_id,
            "topic": _clean_text(topic, "topic", limit=160),
            "question": _clean_text(question, "question"),
            "options": clean_options,
            "recommended_option": (
                _clean_text(recommendation, "recommendation", limit=500)
                if recommendation
                else None
            ),
            "status": "OPEN",
            "source": "AGENT",
            "created_at": now,
            "updated_at": now,
            "user_response": None,
        }
        decisions.append(decision)
        self._write(payload)
        return {"status": "PASS", "decision": decision, "idempotent": False}

    def answer(
        self,
        *,
        interaction_id: str,
        response: str,
        decision_status: str = "CONFIRMED",
        channel: str = "native_chat",
        source: str = "USER_INPUT",
    ) -> dict[str, Any]:
        if source != "USER_INPUT":
            raise DecisionLedgerError("DECISION_SOURCE_MUST_BE_USER_INPUT")
        decision_status = decision_status.upper()
        if decision_status not in FINAL_STATUSES:
            raise DecisionLedgerError("DECISION_STATUS_INVALID")
        payload = self.load()
        interaction_id = _clean_text(interaction_id, "interaction_id", limit=80)
        content = _clean_text(response, "response", limit=12000)
        decision = next(
            (
                item for item in payload["research_task"]["decisions"]
                if item.get("interaction_id") == interaction_id
            ),
            None,
        )
        if decision is None:
            raise DecisionLedgerError("DECISION_INTERACTION_NOT_FOUND")
        existing_response = decision.get("user_response")
        if decision.get("status") in FINAL_STATUSES:
            if (
                decision.get("status") == decision_status
                and isinstance(existing_response, dict)
                and existing_response.get("content") == content
            ):
                return {"status": "PASS", "decision": decision, "idempotent": True}
            raise DecisionLedgerError("DECISION_ALREADY_FINAL")
        now = utc_now()
        decision["status"] = decision_status
        decision["source"] = "USER_INPUT"
        decision["updated_at"] = now
        decision["user_response"] = {
            "content": content,
            "confirmed": decision_status == "CONFIRMED",
            "source": "USER_INPUT",
            "channel": _clean_text(channel, "channel", limit=80),
            "answered_at": now,
        }
        self._write(payload)
        return {"status": "PASS", "decision": decision, "idempotent": False}

    def status(self) -> dict[str, Any]:
        payload = self.load()
        decisions = payload["research_task"]["decisions"]
        return {
            "status": "PASS",
            "ledger": str(self.path),
            "project_id": self.project_id,
            "decision_count": len(decisions),
            "confirmed_count": sum(
                item.get("status") == "CONFIRMED" for item in decisions
            ),
            "decisions": decisions,
            "integrity": payload.get("integrity"),
        }

    def migrate(self) -> dict[str, Any]:
        if not self.path.is_file():
            raise DecisionLedgerError("DECISION_LEDGER_NOT_FOUND")
        payload = self.load(allow_unsigned=True)
        self._write(payload)
        return {
            "status": "PASS",
            "ledger": str(self.path),
            "migrated": True,
            "integrity": self.load().get("integrity"),
        }
