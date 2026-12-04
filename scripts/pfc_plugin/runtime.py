"""Package registry and executable workflow primitives.

The module intentionally uses only the Python standard library. Capability
implementations may have optional dependencies, but discovery, status checks,
workflow validation, and the controlled gateway must remain inspectable even
when an implementation dependency is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .workflow_integrity import sign_record, verify_record


CAPABILITY_STATUSES = {
    "DECLARED",
    "IMPLEMENTED",
    "TESTED",
    "REAL_ENV_VERIFIED",
    "NOT_VERIFIED",
    "NOT_IMPLEMENTED",
    "NOT_APPLICABLE",
    "DEPRECATED",
}

RESULT_STATUSES = {
    "PASS",
    "FAIL",
    "WARNING",
    "NOT_RUN",
    "NOT_APPLICABLE",
    "UNKNOWN",
}

# Assertions that can gate a workflow transition are trusted claims. An agent
# must never manufacture them by writing a bare string. They require a real
# verification report and are bound to the object version/hash they describe.
TRUSTED_ASSERTIONS = {
    "run_status": "simulation_run",
    "data_verification": "dataset",
    "source_integrity": "dataset",
    "evidence_integrity": "evidence",
    "claim_scope": "evidence",
}

TERMINAL_OR_EXCEPTION_STATES = {
    "BLOCKED",
    "FAILED",
    "INTERRUPTED",
    "RECOVERY_REQUIRED",
    "SAFETY_STOPPED",
    "CANCELLED",
    "REPORT_READY",
}


def plugin_root() -> Path:
    return Path(__file__).resolve().parents[2]


def read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return data


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _safe_record_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    if not cleaned:
        raise ValueError("project_id must contain at least one safe character")
    return cleaned[:160]


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def validate_capability_registry(registry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    capabilities = registry.get("capabilities")
    if not isinstance(capabilities, list) or len(capabilities) != 5:
        return ["capabilities must contain exactly five entries"]
    ids: list[str] = []
    required = {
        "capability_id",
        "version",
        "implementation_status",
        "verification_level",
        "supported_operations",
        "required_dependencies",
        "limitations",
        "real_environment_status",
        "source_skill",
        "last_verified_at",
    }
    expected = {
        "research.interaction",
        "hl.execution",
        "cv.calibration",
        "sv.visualization",
        "re.evidence",
    }
    root = plugin_root()
    for item in capabilities:
        if not isinstance(item, dict):
            issues.append("capability entry is not an object")
            continue
        capability_id = str(item.get("capability_id") or "")
        ids.append(capability_id)
        missing = sorted(required - set(item))
        if missing:
            issues.append(f"{capability_id}: missing fields {missing}")
        implementation_status = str(item.get("implementation_status") or "")
        verification_level = str(item.get("verification_level") or "")
        real_status = str(item.get("real_environment_status") or "")
        if implementation_status not in CAPABILITY_STATUSES:
            issues.append(
                f"{capability_id}: invalid implementation_status {implementation_status!r}"
            )
        if verification_level not in CAPABILITY_STATUSES:
            issues.append(
                f"{capability_id}: invalid verification_level {verification_level!r}"
            )
        if real_status not in RESULT_STATUSES and real_status not in {
            "NOT_VERIFIED",
            "NOT_IMPLEMENTED",
        }:
            issues.append(
                f"{capability_id}: invalid real_environment_status {real_status!r}"
            )
        components = item.get("components")
        if components is not None:
            if not isinstance(components, list) or not components:
                issues.append(f"{capability_id}: components must be a non-empty list")
            else:
                component_ids: list[str] = []
                for component in components:
                    if not isinstance(component, dict):
                        issues.append(
                            f"{capability_id}: component entry is not an object"
                        )
                        continue
                    component_id = str(component.get("id") or "")
                    component_ids.append(component_id)
                    if not component_id:
                        issues.append(
                            f"{capability_id}: component is missing id"
                        )
                    component_status = str(
                        component.get("implementation_status") or ""
                    )
                    component_verification = str(
                        component.get("verification_level") or ""
                    )
                    if component_status not in CAPABILITY_STATUSES:
                        issues.append(
                            f"{capability_id}/{component_id}: "
                            f"invalid implementation_status {component_status!r}"
                        )
                    if component_verification not in CAPABILITY_STATUSES:
                        issues.append(
                            f"{capability_id}/{component_id}: "
                            f"invalid verification_level "
                            f"{component_verification!r}"
                        )
                if len(component_ids) != len(set(component_ids)):
                    issues.append(
                        f"{capability_id}: duplicate component ids"
                    )
        elif capability_id == "re.evidence":
            issues.append(
                "re.evidence: components are required to separate the "
                "technical chain from NOT_IMPLEMENTED M1-M6 review"
            )
        skill_ref = item.get("skill")
        if skill_ref:
            skill_path = root / str(skill_ref) / "SKILL.md"
            if not skill_path.is_file():
                issues.append(f"{capability_id}: missing skill {skill_path}")
    if set(ids) != expected:
        issues.append(f"capability ids mismatch: {sorted(ids)}")
    return issues


class WorkflowStore:
    """Validated stage transitions backed by immutable append-only history."""

    def __init__(
        self,
        state_dir: str | Path,
        *,
        project_id: str,
        experiment_id: str | None = None,
        root: str | Path | None = None,
        object_resolver: Callable[[str], Path | None] | None = None,
    ) -> None:
        self.root = Path(root).resolve() if root else plugin_root()
        self.definition = read_json(self.root / "workflow" / "state_machine.json")
        self.project_id = str(project_id)
        self.experiment_id = experiment_id
        self.state_dir = Path(state_dir).resolve()
        self.object_resolver = object_resolver
        name = _safe_record_name(self.project_id)
        self.record_path = self.state_dir / "workflows" / f"{name}.json"
        self.audit_path = self.state_dir / "workflows" / f"{name}.jsonl"
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", self.project_id):
            raise ValueError("project_id contains unsupported characters")

    def _resolve_object(self, object_ref: str) -> Path | None:
        """Resolve an object reference without silently trusting bare IDs."""
        candidates = [Path(object_ref).expanduser()]
        if not Path(object_ref).is_absolute():
            candidates.append(self.state_dir / object_ref)
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved.exists():
                return resolved
        if self.object_resolver is not None:
            resolved = self.object_resolver(object_ref)
            if resolved is not None:
                candidate = Path(resolved).expanduser().resolve()
                if candidate.exists():
                    return candidate
        return None

    @staticmethod
    def _normalize_hash(value: str) -> str:
        text = str(value).strip().lower()
        return text[7:] if text.startswith("sha256:") else text

    @staticmethod
    def _same_object_ref(left: Any, right: Any) -> bool:
        if not left or not right:
            return False
        try:
            return Path(str(left)).resolve() == Path(str(right)).resolve()
        except OSError:
            return str(left) == str(right)

    def exists(self) -> bool:
        return self.record_path.is_file()

    def create(self) -> dict[str, Any]:
        if self.exists():
            return self.status()
        now = utc_now()
        record = {
            "schema_version": "1.0.0",
            "project_id": self.project_id,
            "experiment_id": self.experiment_id,
            "state": str(self.definition["initial_state"]),
            "objects": {},
            "assertions": {},
            "assertion_bindings": {},
            "history": [],
            "created_at": now,
            "updated_at": now,
        }
        self._write_record(record)
        self._append_audit("CREATE", record["state"], record["state"])
        return record

    def _write_record(self, record: dict[str, Any]) -> None:
        _atomic_write_json(self.record_path, sign_record(record))

    def load(self) -> dict[str, Any]:
        if not self.exists():
            raise KeyError(f"Workflow does not exist for project {self.project_id}")
        record = read_json(self.record_path)
        try:
            verify_record(record)
        except ValueError as exc:
            raise ValueError("WORKFLOW_INTEGRITY_INVALID: %s" % exc) from exc
        if record.get("project_id") != self.project_id:
            raise ValueError("Workflow record belongs to another project")
        return record

    def status(self) -> dict[str, Any]:
        record = self.load()
        stage_owner = (self.definition.get("owners") or {}).get(record["state"])
        return {
            **record,
            "stage_owner": stage_owner,
            "record_path": str(self.record_path),
            "audit_path": str(self.audit_path),
        }

    def bind_object(
        self,
        *,
        object_type: str,
        object_ref: str,
        version: str | int | None = None,
        content_hash: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        if not object_type or not object_ref:
            raise ValueError("object_type and object_ref are required")
        record = self.load()
        entry = {
            "object_type": object_type,
            "object_ref": str(object_ref),
            "version": version,
            "content_hash": content_hash,
            "status": status,
            "bound_at": utc_now(),
        }
        previous = record["objects"].get(object_type)
        resolved = self._resolve_object(str(object_ref))
        verified = False
        verification_reason = "OBJECT_NOT_RESOLVED"
        actual_hash = None
        if resolved is not None and resolved.is_file():
            actual_hash = file_sha256(resolved)
            provided_hash = self._normalize_hash(content_hash) if content_hash else ""
            if provided_hash and provided_hash != self._normalize_hash(actual_hash):
                raise ValueError("OBJECT_HASH_MISMATCH: %s" % object_ref)
            content_hash = actual_hash
            verified = True
            verification_reason = "FILE_HASH_VERIFIED"
        elif resolved is not None:
            verification_reason = "DIRECTORY_WITHOUT_FILE_HASH"
        if content_hash is not None and not re.fullmatch(
            r"(?:sha256:)?[0-9a-fA-F]{64}", str(content_hash)
        ):
            raise ValueError("OBJECT_HASH_INVALID: %s" % content_hash)
        entry["content_hash"] = content_hash
        same_ref = False
        if previous is not None:
            previous_ref = previous.get("resolved_path") or previous.get("object_ref")
            same_ref = (
                self._same_object_ref(previous_ref, resolved)
                if resolved is not None
                else str(previous_ref) == str(entry.get("object_ref"))
            )
        changed = previous is not None and (
            not same_ref
            or previous.get("version") != entry.get("version")
            or previous.get("content_hash") != entry.get("content_hash")
        )
        record["objects"][object_type] = entry
        entry["verified"] = verified
        entry["verification_reason"] = verification_reason
        entry["resolved_path"] = str(resolved) if resolved is not None else None
        entry["actual_hash"] = actual_hash
        bindings = record.setdefault("assertion_bindings", {})
        if changed:
            stale = [
                name for name, binding in bindings.items()
                if binding.get("object_type") == object_type
            ]
            for name in stale:
                record["assertions"].pop(name, None)
                bindings[name] = {
                    **bindings[name],
                    "status": "STALE",
                    "stale_at": utc_now(),
                }
            record["assertions"].pop(object_type + "_status", None)
            if stale:
                record["history"].append({
                    "event": "ASSERTIONS_INVALIDATED",
                    "state": record["state"],
                    "object_type": object_type,
                    "assertions": stale,
                    "at": utc_now(),
                })
        if status is not None:
            record["assertions"][object_type + "_status"] = status
            bindings[object_type + "_status"] = {
                "object_type": object_type,
                "object_ref": str(object_ref),
                "version": version,
                "content_hash": content_hash,
                "trusted": False,
                "at": utc_now(),
            }
        record["updated_at"] = utc_now()
        record["history"].append(
            {
                "event": "BIND_OBJECT",
                "state": record["state"],
                "object_type": object_type,
                "object_ref": str(object_ref),
                "at": record["updated_at"],
            }
        )
        self._write_record(record)
        self._append_audit(
            "BIND_OBJECT",
            record["state"],
            record["state"],
            object_type=object_type,
            object_ref=str(object_ref),
        )
        return self.status()

    def set_assertion(self, name: str, value: str) -> dict[str, Any]:
        """Write a non-trusted, informational assertion.

        Trusted claims that gate transitions must use set_verified_assertion()
        with a real verification report; an agent cannot manufacture them.
        """
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name):
            raise ValueError("invalid assertion name")
        if name in TRUSTED_ASSERTIONS:
            raise ValueError(
                "TRUSTED_ASSERTION_REQUIRED: %s needs set_verified_assertion()" % name
            )
        record = self.load()
        record["assertions"][name] = str(value)
        record.setdefault("assertion_bindings", {})[name] = {
            "trusted": False,
            "issued_by": "agent",
            "at": utc_now(),
        }
        record["updated_at"] = utc_now()
        self._write_record(record)
        self._append_audit("SET_ASSERTION", record["state"], record["state"], assertion=name, value=str(value))
        return self.status()

    def set_verified_assertion(
        self,
        name: str,
        value: str,
        *,
        evidence: dict[str, Any],
        issued_by: str = "verification_service",
    ) -> dict[str, Any]:
        """Write a trusted assertion backed by a real verification report.

        The report must exist and its SHA-256 must match the evidence. The
        assertion is bound to the current object ref/version/hash, so rebinding
        the object invalidates it.
        """
        if name not in TRUSTED_ASSERTIONS:
            raise ValueError("NOT_A_TRUSTED_ASSERTION: %s" % name)
        if not isinstance(evidence, dict):
            raise ValueError("EVIDENCE_MUST_BE_OBJECT")
        report_ref = evidence.get("report_ref") or evidence.get("report_path")
        if not report_ref:
            raise ValueError("EVIDENCE_REPORT_REQUIRED")
        report_path = Path(str(report_ref)).resolve()
        if not report_path.is_file():
            raise ValueError("EVIDENCE_REPORT_NOT_FOUND: %s" % report_path)
        expected = str(evidence.get("sha256") or "")
        actual = file_sha256(report_path)
        if expected and expected != actual:
            raise ValueError("EVIDENCE_SHA256_MISMATCH")
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("EVIDENCE_REPORT_INVALID: %s" % exc) from exc
        if not isinstance(report, dict):
            raise ValueError("EVIDENCE_REPORT_INVALID: report must be an object")
        if report.get("producer") != "pfc_verification_service":
            raise ValueError("EVIDENCE_REPORT_UNTRUSTED_PRODUCER")
        try:
            verify_record(report)
        except ValueError as exc:
            raise ValueError("EVIDENCE_REPORT_INTEGRITY_INVALID: %s" % exc) from exc
        report_status = report.get("status")
        if not isinstance(report_status, str) or not report_status.strip():
            raise ValueError("EVIDENCE_STATUS_REQUIRED")
        report_status = report_status.upper()
        if report_status not in {"PASS", "SUCCESS", "VERIFIED"}:
            raise ValueError("EVIDENCE_NOT_PASS: %s" % report_status)
        report_object_ref = report.get("object_ref")
        report_content_hash = report.get("content_hash")
        if not report_object_ref or not report_content_hash:
            raise ValueError(
                "EVIDENCE_OBJECT_BINDING_REQUIRED: report must include object_ref and content_hash"
            )

        record = self.load()
        object_type = TRUSTED_ASSERTIONS[name]
        if str(report.get("assertion") or "") != name:
            raise ValueError("EVIDENCE_ASSERTION_MISMATCH")
        if str(report.get("object_type") or "") != object_type:
            raise ValueError("EVIDENCE_OBJECT_TYPE_MISMATCH")
        obj = record.get("objects", {}).get(object_type)
        if not obj:
            raise ValueError("BOUND_OBJECT_REQUIRED: %s" % object_type)
        if obj.get("verified") is not True:
            raise ValueError(
                "BOUND_OBJECT_UNVERIFIED: %s (%s)"
                % (object_type, obj.get("verification_reason"))
            )
        if not self._same_object_ref(
            report_object_ref,
            obj.get("resolved_path") or obj.get("object_ref"),
        ):
            raise ValueError("EVIDENCE_OBJECT_REF_MISMATCH")
        if self._normalize_hash(str(report_content_hash)) != self._normalize_hash(
            str(obj.get("content_hash"))
        ):
            raise ValueError("EVIDENCE_OBJECT_HASH_MISMATCH")
        binding = {
            "object_type": object_type,
            "object_ref": obj.get("object_ref"),
            "version": obj.get("version"),
            "content_hash": obj.get("content_hash"),
            "report_ref": str(report_path),
            "report_sha256": actual,
            "trusted": True,
            "issued_by": str(issued_by),
            "at": utc_now(),
        }
        record["assertions"][name] = str(value)
        record.setdefault("assertion_bindings", {})[name] = binding
        record["updated_at"] = utc_now()
        self._write_record(record)
        self._append_audit(
            "SET_VERIFIED_ASSERTION", record["state"], record["state"],
            assertion=name, value=str(value), binding=binding,
        )
        return self.status()

    def advance(self, target_state: str) -> dict[str, Any]:
        record = self.load()
        current_state = str(record["state"])
        transitions = self.definition.get("transitions") or {}
        allowed = transitions.get(current_state)
        if not isinstance(allowed, dict) or target_state not in allowed:
            raise ValueError(
                f"Invalid workflow transition: {current_state} -> {target_state}"
            )
        rule = allowed.get(target_state) or {}
        missing_objects = [
            object_type
            for object_type in rule.get("required_objects", [])
            if (
                object_type not in record.get("objects", {})
                or record["objects"][object_type].get("verified") is not True
            )
        ]
        if missing_objects:
            raise ValueError(
                "Workflow transition is missing or unverified objects: %s"
                % missing_objects
            )
        expected_assertions = rule.get("required_assertions") or {}
        failed_assertions = {
            name: {"expected": expected, "actual": record.get("assertions", {}).get(name)}
            for name, expected in expected_assertions.items()
            if record.get("assertions", {}).get(name) != expected
        }
        if failed_assertions:
            raise ValueError(
                "Workflow transition assertions failed: "
                + json.dumps(failed_assertions, ensure_ascii=False, sort_keys=True)
            )
        # Trusted assertions must be evidence-backed, bound to the current
        # object, and still reference the original verification report.
        bindings = record.setdefault("assertion_bindings", {})
        for name in expected_assertions:
            if name not in TRUSTED_ASSERTIONS:
                continue
            binding = bindings.get(name)
            if not binding or not binding.get("trusted") or binding.get("status") == "STALE":
                raise ValueError("TRUSTED_ASSERTION_MISSING: %s" % name)
            obj = record.get("objects", {}).get(binding.get("object_type"))
            if (
                not obj
                or not self._same_object_ref(
                    obj.get("object_ref"),
                    binding.get("object_ref"),
                )
                or obj.get("version") != binding.get("version")
                or obj.get("content_hash") != binding.get("content_hash")
            ):
                raise ValueError("ASSERTION_BINDING_STALE: %s" % name)
            report_path = Path(str(binding.get("report_ref") or ""))
            if not report_path.is_file() or file_sha256(report_path) != binding.get("report_sha256"):
                raise ValueError("EVIDENCE_REPORT_CHANGED: %s" % name)
        record["state"] = target_state
        record["updated_at"] = utc_now()
        record["history"].append(
            {
                "event": "TRANSITION",
                "from": current_state,
                "to": target_state,
                "at": record["updated_at"],
            }
        )
        self._write_record(record)
        self._append_audit("TRANSITION", current_state, target_state)
        return self.status()

    def _append_audit(
        self,
        event: str,
        from_state: str,
        to_state: str,
        **detail: Any,
    ) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "at": utc_now(),
            "event": event,
            "project_id": self.project_id,
            "from_state": from_state,
            "to_state": to_state,
            **detail,
        }
        with self.audit_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


def invocation_envelope(
    *,
    task_id: str,
    project_id: str,
    operation: str,
    result: dict[str, Any],
    requested_by: str = "agent",
    input_refs: list[str] | None = None,
    expected_output: str | None = None,
) -> dict[str, Any]:
    status = str(result.get("status", "UNKNOWN"))
    if status not in RESULT_STATUSES:
        status = "UNKNOWN"
    object_refs: list[str] = []
    artifact_refs: list[str] = []
    result_refs: list[str] = []
    for key in ("object_refs", "artifact_refs", "result_refs"):
        values = result.get(key)
        if isinstance(values, list):
            target = {
                "object_refs": object_refs,
                "artifact_refs": artifact_refs,
                "result_refs": result_refs,
            }[key]
            target.extend(str(value) for value in values)
    prefix = str(operation).split(".", 1)[0]
    service_capability = {
        "research": "research.interaction",
        "workflow": "research.interaction",
        "common": "research.interaction",
        "hl": "hl.execution",
        "cv": "cv.calibration",
        "sv": "sv.visualization",
        "re": "re.evidence",
    }.get(prefix, "research.interaction")
    return {
        "task_id": str(task_id),
        "project_id": str(project_id),
        "operation": str(operation),
        "requested_by": str(requested_by),
        "orchestrator_capability": "research.interaction",
        "service_capability": service_capability,
        "input_refs": list(input_refs or []),
        "expected_output": expected_output,
        "status": status,
        "object_refs": object_refs,
        "artifact_refs": artifact_refs,
        "result_refs": result_refs,
        "warnings": list(result.get("warnings") or []),
        "not_verified": list(result.get("not_verified") or []),
        "provenance": {
            "generated_at": utc_now(),
            "result_hash": canonical_hash(result),
            **dict(result.get("provenance") or {}),
        },
        "result": result,
    }
