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
import time
import uuid
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable

from .layout import resource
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

TECHNICAL_STATES = (
    "SIMULATION_READY",
    "DATA_READY",
    "ANALYSIS_READY",
    "EVIDENCE_REVIEW",
    "REPORT_READY",
)

TERMINAL_OR_EXCEPTION_STATES = {
    "BLOCKED",
    "FAILED",
    "INTERRUPTED",
    "RECOVERY_REQUIRED",
    "SAFETY_STOPPED",
    "CANCELLED",
    "REPORT_READY",
}

WORKFLOW_SCHEMA_VERSION = "1.1.0"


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


def receipt_input_objects(
    objects: dict[str, Any],
    required: Iterable[str],
) -> list[dict[str, Any]]:
    """Capture the same ordered object references for both receipt types."""
    return [
        {
            "type": name,
            **{
                key: objects[name].get(key)
                for key in ("object_ref", "version", "content_hash")
            },
        }
        for name in required
        if name in objects
    ]


def _safe_record_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    if not cleaned:
        raise ValueError("project_id must contain at least one safe character")
    return cleaned[:160]


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# Backward-compatible private alias for callers that imported the old name.
_atomic_write_json = atomic_write_json


@contextmanager
def _record_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Windows: concurrent open() of a newly created lock file can transiently
    # raise PermissionError before msvcrt.locking; bounded retry (lock file is
    # never unlinked, so file identity cannot be swapped underneath the lock).
    open_deadline = time.monotonic() + 5.0
    while True:
        try:
            handle = path.open("a+b")
            break
        except PermissionError:
            if time.monotonic() >= open_deadline:
                raise
            time.sleep(0.01)
    with handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def locked_write(method: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    @wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        with _record_lock(self.lock_path):
            return method(self, *args, **kwargs)

    return wrapper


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
        self.definition = read_json(resource(self.root, "workflow") / "state_machine.json")
        self.project_id = str(project_id)
        self.experiment_id = experiment_id
        self.state_dir = Path(state_dir).resolve()
        self.object_resolver = object_resolver
        name = _safe_record_name(self.project_id)
        self.record_path = self.state_dir / "workflows" / f"{name}.json"
        self.audit_path = self.state_dir / "workflows" / f"{name}.jsonl"
        self.lock_path = self.state_dir / "workflows" / f"{name}.lock"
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

    @locked_write
    def create(self) -> dict[str, Any]:
        if self.exists():
            return self._adopt_experiment_id()
        now = utc_now()
        record = {
            "schema_version": WORKFLOW_SCHEMA_VERSION,
            "project_id": self.project_id,
            "experiment_id": self.experiment_id,
            "state": str(self.definition["initial_state"]),
            "record_version": 0,
            "objects": {},
            "assertions": {},
            "assertion_bindings": {},
            "transition_receipts": {},
            "history": [],
            "created_at": now,
            "updated_at": now,
        }
        self._write_record(record)
        self._append_audit("CREATE", record["state"], record["state"])
        return record

    def _adopt_experiment_id(self) -> dict[str, Any]:
        """Adopt a late experiment id only into an unset signed record.

        P1/P2 often start before the experiment has a name. P3 needs a stable
        experiment_id that the execution credential can match. Adoption is
        explicit (the caller passes experiment_id to workflow_create), recorded
        in history, and refused once a non-null value exists.
        """
        record = self.load()
        current = record.get("experiment_id")
        requested = self.experiment_id
        result = self.status()
        if requested in (None, ""):
            return result
        if current in (None, ""):
            record["experiment_id"] = str(requested)
            record["updated_at"] = utc_now()
            record.setdefault("history", []).append(
                {
                    "event": "ADOPT_EXPERIMENT_ID",
                    "experiment_id": str(requested),
                    "at": utc_now(),
                }
            )
            self._write_record(record)
            try:
                self._append_audit(
                    "ADOPT_EXPERIMENT_ID",
                    str(record.get("state") or ""),
                    str(record.get("state") or ""),
                    experiment_id=str(requested),
                )
            except OSError:
                pass
            result = self.status()
            result["experiment_id_adopted"] = True
            return result
        if str(current) != str(requested):
            raise ValueError(
                "WORKFLOW_EXPERIMENT_ID_IMMUTABLE: existing=%r requested=%r"
                % (current, requested)
            )
        return result

    def _write_record(self, record: dict[str, Any]) -> None:
        record["schema_version"] = WORKFLOW_SCHEMA_VERSION
        record["record_version"] = int(record.get("record_version") or 0) + 1
        record.setdefault("transition_receipts", {})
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
            "record_version": int(record.get("record_version") or 0),
            "transition_receipts": record.get("transition_receipts") or {},
            "stage_owner": stage_owner,
            "record_path": str(self.record_path),
            "audit_path": str(self.audit_path),
        }

    def record_sha256(self) -> str:
        return file_sha256(self.record_path)

    @locked_write
    def migrate_record(self) -> dict[str, Any]:
        record = self.load()
        needs_version = not isinstance(record.get("record_version"), int)
        needs_receipts = not isinstance(record.get("transition_receipts"), dict)
        needs_schema = record.get("schema_version") != WORKFLOW_SCHEMA_VERSION
        if not (needs_version or needs_receipts or needs_schema):
            return self.status()
        record["record_version"] = int(record.get("record_version") or 0)
        record.setdefault("transition_receipts", {})
        record["transition_history_status"] = (
            "TRANSITION_HISTORY_UNVERIFIED"
            if record.get("state") != self.definition.get("initial_state")
            and not record["transition_receipts"]
            else "CURRENT"
        )
        record["history"].append({
            "event": "MIGRATE_SCHEMA",
            "to_version": WORKFLOW_SCHEMA_VERSION,
            "at": utc_now(),
        })
        record["updated_at"] = utc_now()
        self._write_record(record)
        try:
            self._append_audit(
                "MIGRATE_SCHEMA",
                str(record.get("state") or ""),
                str(record.get("state") or ""),
                to_version=WORKFLOW_SCHEMA_VERSION,
            )
        except OSError:
            pass
        return self.status()

    def _boundary_root(
        self,
        record: dict[str, Any],
        *,
        object_type: str,
        resolved: Path | None,
        project_path: str | None,
    ) -> tuple[Path | None, str]:
        """Resolve the project boundary for a bound artifact, if known."""
        if project_path:
            return Path(str(project_path)).expanduser().resolve(), "argument"
        if object_type == "run_config" and resolved is not None and resolved.is_file():
            try:
                data = read_json(resolved)
            except (OSError, ValueError):
                return None, "run_config_unreadable"
            value = str(data.get("project_path") or "")
            if value:
                return Path(value).expanduser().resolve(), "run_config"
            return None, "run_config_missing_project_path"
        binding = (record.get("objects") or {}).get("run_config")
        if isinstance(binding, dict) and binding.get("resolved_path"):
            path = Path(str(binding["resolved_path"]))
            if path.is_file():
                try:
                    data = read_json(path)
                except (OSError, ValueError):
                    return None, "run_config_unreadable"
                value = str(data.get("project_path") or "")
                if value:
                    return Path(value).expanduser().resolve(), "bound_run_config"
        return None, "unresolved"

    @locked_write
    def bind_object(
        self,
        *,
        object_type: str,
        object_ref: str,
        version: str | int | None = None,
        content_hash: str | None = None,
        status: str | None = None,
        project_path: str | None = None,
    ) -> dict[str, Any]:
        record = self.load()
        if self._apply_object(
            record, object_type=object_type, object_ref=object_ref, version=version,
            content_hash=content_hash, status=status, project_path=project_path,
        ):
            self._write_record(record)
            self._append_audit(
                "BIND_OBJECT", record["state"], record["state"],
                object_type=object_type, object_ref=str(object_ref),
            )
        return self.status()

    def _apply_object(
        self,
        record: dict[str, Any],
        *,
        object_type: str,
        object_ref: str,
        version: str | int | None = None,
        content_hash: str | None = None,
        status: str | None = None,
        project_path: str | None = None,
    ) -> bool:
        if not object_type or not object_ref:
            raise ValueError("object_type and object_ref are required")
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

        boundary_root, boundary_source = self._boundary_root(
            record,
            object_type=object_type,
            resolved=resolved,
            project_path=project_path,
        )
        boundary_verified = None
        if object_type not in {"model", "parameter_set", "run_config"}:
            boundary_root, boundary_source = None, "not_applicable"
        elif boundary_root is not None:
            if resolved is None or not resolved.is_file():
                boundary_verified = False
            else:
                try:
                    resolved.relative_to(boundary_root)
                except ValueError as exc:
                    raise ValueError(
                        "OBJECT_OUTSIDE_PROJECT: %s is outside %s"
                        % (resolved, boundary_root)
                    ) from exc
                boundary_verified = True
        elif object_type in {"model", "parameter_set", "run_config"}:
            # No project root is known yet. Record the gap instead of
            # pretending the binding is inside the boundary; the execution
            # bundle validator refuses to enter P3 while this is unresolved.
            boundary_verified = False
        entry["project_path"] = (
            str(boundary_root) if boundary_root is not None else None
        )
        entry["boundary_source"] = boundary_source
        entry["boundary_verified"] = boundary_verified

        same_ref = False
        if previous is not None:
            previous_ref = previous.get("resolved_path") or previous.get("object_ref")
            same_ref = (
                self._same_object_ref(previous_ref, resolved)
                if resolved is not None
                else str(previous_ref) == str(entry.get("object_ref"))
            )
        unchanged = (
            previous is not None
            and same_ref
            and previous.get("version") == entry.get("version")
            and previous.get("content_hash") == entry.get("content_hash")
            and previous.get("status") == entry.get("status")
            and previous.get("boundary_verified") == boundary_verified
            and previous.get("project_path") == entry.get("project_path")
        )
        if unchanged:
            # Repeated binds (notably decision_ledger after every decision)
            # must not inflate the signed history.
            return False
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
            analysis_claims = {"source_integrity", "evidence_integrity", "claim_scope"}
            data_claims = {"data_verification", *analysis_claims}
            upstream_inputs = {"model", "parameter_set", "run_config"}
            if object_type in upstream_inputs:
                # A changed model input invalidates every downstream result;
                # old data can never be presented as the new input's result.
                downstream = set(data_claims)
                downstream_objects = {
                    "simulation_run", "dataset", "artifact_manifest",
                    "analysis_result", "calibration_record", "evidence",
                    "report_scope",
                }
                for name in downstream_objects:
                    obj = record["objects"].get(name)
                    if isinstance(obj, dict):
                        obj["stale"] = True
            else:
                downstream = {
                    "simulation_run": data_claims,
                    "artifact_manifest": data_claims,
                    "dataset": analysis_claims,
                    "analysis_result": analysis_claims,
                    "calibration_record": {"evidence_integrity", "claim_scope"},
                    "report_scope": {"claim_scope"},
                }.get(object_type, set())
            stale = [
                name for name, binding in bindings.items()
                if binding.get("object_type") == object_type or name in downstream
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
        return True

    @locked_write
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

    @locked_write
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
        record = self.load()
        binding = self._apply_verified_assertion(record, name, value, evidence, issued_by)
        self._write_record(record)
        self._append_audit(
            "SET_VERIFIED_ASSERTION", record["state"], record["state"],
            assertion=name, value=str(value), binding=binding,
        )
        return self.status()

    def _apply_verified_assertion(
        self, record: dict[str, Any], name: str, value: str,
        evidence: dict[str, Any], issued_by: str,
    ) -> dict[str, Any]:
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
        return binding

    def _transition_rule(
        self,
        record: dict[str, Any],
        target_state: str,
    ) -> tuple[str, dict[str, Any]]:
        current_state = str(record["state"])
        transitions = self.definition.get("transitions") or {}
        allowed = transitions.get(current_state)
        if not isinstance(allowed, dict) or target_state not in allowed:
            raise ValueError(
                f"Invalid workflow transition: {current_state} -> {target_state}"
            )
        return current_state, dict(allowed.get(target_state) or {})

    def _transition_validation(
        self,
        record: dict[str, Any],
        target_state: str,
    ) -> dict[str, Any]:
        current_state, rule = self._transition_rule(record, target_state)
        missing_objects = [
            object_type
            for object_type in rule.get("required_objects", [])
            if (
                object_type not in record.get("objects", {})
                or record["objects"][object_type].get("verified") is not True
                or record["objects"][object_type].get("stale") is True
            )
        ]
        expected_assertions = rule.get("required_assertions") or {}
        failed_assertions = {
            name: {"expected": expected, "actual": record.get("assertions", {}).get(name)}
            for name, expected in expected_assertions.items()
            if record.get("assertions", {}).get(name) != expected
        }
        # Trusted assertions must be evidence-backed, bound to the current
        # object, and still reference the original verification report.
        bindings = record.setdefault("assertion_bindings", {})
        binding_errors: list[str] = []
        for name in expected_assertions:
            if name not in TRUSTED_ASSERTIONS:
                continue
            binding = bindings.get(name)
            if not binding or not binding.get("trusted") or binding.get("status") == "STALE":
                binding_errors.append("TRUSTED_ASSERTION_MISSING: %s" % name)
                continue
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
                binding_errors.append("ASSERTION_BINDING_STALE: %s" % name)
                continue
            report_path = Path(str(binding.get("report_ref") or ""))
            if not report_path.is_file() or file_sha256(report_path) != binding.get("report_sha256"):
                binding_errors.append("EVIDENCE_REPORT_CHANGED: %s" % name)
        return {
            "current_state": current_state,
            "target_state": target_state,
            "required_objects": list(rule.get("required_objects", [])),
            "required_assertions": dict(expected_assertions),
            "missing_objects": missing_objects,
            "failed_assertions": failed_assertions,
            "binding_errors": binding_errors,
            "status": (
                "READY"
                if not missing_objects and not failed_assertions and not binding_errors
                else "BLOCKED"
            ),
        }

    def preflight_transition(
        self,
        target_state: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        record = self.load()
        validation = self._transition_validation(record, target_state)
        current_version = int(record.get("record_version") or 0)
        if expected_version is not None and expected_version != current_version:
            validation.update({
                "status": "BLOCKED",
                "error": "TRANSITION_VERSION_CONFLICT",
            })
        validation.update({
            "expected_version": current_version,
            "record_version": current_version,
        })
        return validation

    @locked_write
    def commit_transition(
        self,
        target_state: str,
        *,
        expected_version: int | None = None,
        trigger_receipts: list[str] | None = None,
        decision_refs: list[str] | None = None,
        authorization_refs: list[str] | None = None,
        idempotency_key: str | None = None,
        validators: list[dict[str, Any]] | None = None,
        validate: Callable[..., list[dict[str, Any]]] | None = None,
        verified_objects: dict[str, tuple[str, str]] | None = None,
        verified_assertions: dict[str, tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        record = self.load()
        trigger_receipts = [str(item) for item in (trigger_receipts or [])]
        decision_refs = [str(item) for item in (decision_refs or [])]
        authorization_refs = [str(item) for item in (authorization_refs or [])]
        idempotency_key = (
            str(idempotency_key).strip()
            if idempotency_key
            else "workflow:%s:%s" % (target_state, uuid.uuid4().hex)
        )
        if not idempotency_key:
            raise ValueError("TRANSITION_IDEMPOTENCY_KEY_REQUIRED")

        receipts = record.setdefault("transition_receipts", {})
        existing = next(
            (
                item for item in receipts.values()
                if item.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            if (
                existing.get("to_state") != target_state
                or existing.get("trigger_receipts") != trigger_receipts
            ):
                raise ValueError("TRANSITION_RECEIPT_CONFLICT")
            if verified_objects and expected_version != record.get("record_version"):
                raise ValueError("TRANSITION_VERSION_CONFLICT")
            result = self.status()
            result["transition_receipt"] = existing
            return result

        current_version = int(record.get("record_version") or 0)
        if expected_version is not None and expected_version != current_version:
            raise ValueError("TRANSITION_VERSION_CONFLICT")
        current_state, rule = self._transition_rule(record, target_state)
        if current_state == target_state:
            return self.status()
        # Stage all verification changes on the locked snapshot. Only the
        # final transition write publishes bindings, assertions and receipt.
        for name, (ref, digest) in (verified_objects or {}).items():
            self._apply_object(
                record, object_type=name, object_ref=ref,
                version=digest, content_hash=digest,
            )
        for name, (value, report) in (verified_assertions or {}).items():
            self._apply_verified_assertion(
                record, name, value, {"report_ref": report}, "verification_service",
            )
        validation = self._transition_validation(record, target_state)
        if validation["missing_objects"]:
            raise ValueError(
                "Workflow transition is missing or unverified objects: %s"
                % validation["missing_objects"]
            )
        if validation["failed_assertions"]:
            raise ValueError(
                "Workflow transition assertions failed: "
                + json.dumps(
                    validation["failed_assertions"],
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        if validation["binding_errors"]:
            raise ValueError(validation["binding_errors"][0])

        if validate is not None:
            # Validate the staged snapshot under the same lock as publication.
            validators = validate(rule.get("validators", []), record, self.state_dir)

        now = utc_now()
        receipt_id = "tr-" + uuid.uuid4().hex
        input_objects = receipt_input_objects(
            record.get("objects", {}), validation["required_objects"]
        )
        receipt = {
            "transition_id": receipt_id,
            "idempotency_key": idempotency_key,
            "from_state": current_state,
            "to_state": target_state,
            "expected_record_version": current_version,
            "trigger_receipts": trigger_receipts,
            "input_objects": input_objects,
            "validators": list(validators or []),
            "trusted_assertions": validation["required_assertions"],
            "decision_refs": decision_refs,
            "authorization_refs": authorization_refs,
            "scientific_status": "NOT_VERIFIED",
            "created_utc": now,
        }
        receipts[receipt_id] = receipt
        record["state"] = target_state
        record["updated_at"] = now
        record["history"].append(
            {
                "event": "TRANSITION",
                "transition_id": receipt_id,
                "from": current_state,
                "to": target_state,
                "at": now,
            }
        )
        self._write_record(record)
        try:
            self._append_audit(
                "TRANSITION",
                current_state,
                target_state,
                transition_id=receipt_id,
                idempotency_key=idempotency_key,
            )
        except OSError:
            pass
        result = self.status()
        result["transition_receipt"] = receipt
        return result

    @locked_write
    def revise_verification(
        self,
        *,
        reason: str,
        objects: dict[str, tuple[str, str]] | None = None,
        assertions: dict[str, tuple[str, str]] | None = None,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        """Re-bind verified post-processing artifacts without regressing state.

        Used when a corrected report/ledger revision must replace an earlier
        verified artifact. The prior refs/hashes stay in signed history and no
        transition receipt is removed.
        """
        record = self.load()
        state = str(record.get("state") or "")
        if state not in TECHNICAL_STATES:
            raise ValueError("VERIFICATION_REVISION_REQUIRES_TECHNICAL_STATE:%s" % state)
        reason_text = str(reason or "").strip()
        if not reason_text:
            raise ValueError("VERIFICATION_REVISION_REASON_REQUIRED")
        objects = dict(objects or {})
        assertions = dict(assertions or {})
        if not objects and not assertions:
            raise ValueError("VERIFICATION_REVISION_EMPTY")
        before: dict[str, Any] = {}
        for name in sorted(set(objects) | set(assertions)):
            object_type = TRUSTED_ASSERTIONS.get(name, name)
            entry = (record.get("objects") or {}).get(object_type) or {}
            before[name] = {
                "object_type": object_type,
                "object_ref": entry.get("object_ref"),
                "content_hash": entry.get("content_hash"),
                "binding": dict((record.get("assertion_bindings") or {}).get(name) or {}),
            }
        for name, (ref, digest) in objects.items():
            self._apply_object(
                record,
                object_type=name,
                object_ref=ref,
                version=digest,
                content_hash=digest,
            )
        for name, (value, report) in assertions.items():
            self._apply_verified_assertion(
                record,
                name,
                value,
                {"report_ref": report},
                "verification_service",
            )
        # Every trusted assertion still present must be backed by a live report.
        errors: list[str] = []
        bindings = record.get("assertion_bindings") or {}
        for name, value in list((record.get("assertions") or {}).items()):
            if name not in TRUSTED_ASSERTIONS:
                continue
            binding = bindings.get(name) or {}
            if not binding.get("trusted") or binding.get("status") == "STALE":
                errors.append("TRUSTED_ASSERTION_MISSING:%s" % name)
                continue
            obj = (record.get("objects") or {}).get(binding.get("object_type"))
            if (
                not obj
                or obj.get("version") != binding.get("version")
                or obj.get("content_hash") != binding.get("content_hash")
            ):
                errors.append("ASSERTION_BINDING_STALE:%s" % name)
                continue
            report_path = Path(str(binding.get("report_ref") or ""))
            if (
                not report_path.is_file()
                or file_sha256(report_path) != binding.get("report_sha256")
            ):
                errors.append("EVIDENCE_REPORT_CHANGED:%s" % name)
        if errors:
            raise ValueError(
                "VERIFICATION_REVISION_INVALID:" + json.dumps(errors, ensure_ascii=False)
            )
        now = utc_now()
        after = {
            name: {
                "object_type": TRUSTED_ASSERTIONS.get(name, name),
                "object_ref": ((record.get("objects") or {}).get(TRUSTED_ASSERTIONS.get(name, name)) or {}).get("object_ref"),
                "content_hash": ((record.get("objects") or {}).get(TRUSTED_ASSERTIONS.get(name, name)) or {}).get("content_hash"),
                "binding": dict(bindings.get(name) or {}),
            }
            for name in sorted(set(objects) | set(assertions))
        }
        revision = {
            "event": "REVISE_VERIFICATION",
            "state": state,
            "reason": reason_text,
            "trigger_receipts": [str(item) for item in (trigger_receipts or [])],
            "before": before,
            "after": after,
            "at": now,
            "scientific_status": "NOT_VERIFIED",
        }
        record.setdefault("verification_revisions", []).append(revision)
        record["history"].append({
            "event": "REVISE_VERIFICATION",
            "state": state,
            "reason": reason_text,
            "objects": sorted(objects),
            "assertions": sorted(assertions),
            "at": now,
        })
        record["updated_at"] = now
        self._write_record(record)
        try:
            self._append_audit(
                "REVISE_VERIFICATION", state, state,
                reason=reason_text, objects=sorted(objects),
                assertions=sorted(assertions),
            )
        except OSError:
            pass
        return self.status()

    def advance(self, target_state: str) -> dict[str, Any]:
        record = self.load()
        current_state = str(record["state"])
        if current_state == target_state:
            return self.status()
        record_version = int(record.get("record_version") or 0)
        result = self.commit_transition(
            target_state,
            expected_version=record_version,
            idempotency_key="workflow:%s->%s:%s"
            % (current_state, target_state, record_version),
        )
        return result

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


class PendingOperationError(ValueError):
    def __init__(self, pending: list[dict[str, Any]]) -> None:
        super().__init__("WORKFLOW_RECONCILIATION_REQUIRED")
        self.pending = pending


class OperationReceiptStore:
    """Persist signed formal-operation receipts outside the workflow snapshot."""

    _PENDING_STATUSES = frozenset({"STARTED", "PARTIAL", "EXECUTED_UNRECORDED"})

    def __init__(self, state_dir: str | Path, project_id: str) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.project_id = str(project_id)
        self.directory = (
            self.state_dir / "operations" / _safe_record_name(self.project_id)
        )
        self.closed_directory = self.directory / "closed"
        self.lock_path = self.directory / "operations.lock"

    def _archive(self, path: Path) -> Path:
        """Move a closed receipt out of the scan path, best-effort.

        Crash safety does not depend on this move: a receipt left in the open
        directory with a non-pending status is ignored by ``pending`` and is
        archived on the next scan.
        """
        try:
            self.closed_directory.mkdir(parents=True, exist_ok=True)
            target = self.closed_directory / path.name
            os.replace(path, target)
            return target
        except OSError:
            return path

    @property
    def path_pattern(self) -> str:
        return str(self.directory / "op-*.json")

    @locked_write
    def begin(
        self,
        *,
        operation: str,
        workflow_state: str,
        input_objects: list[dict[str, Any]] | None = None,
        workflow_record_sha256: str | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if operation != "run.interrupt":
            pending = self._pending()
            if pending:
                raise PendingOperationError(pending)
        receipt_id = "op-" + uuid.uuid4().hex
        now = utc_now()
        receipt = sign_record({
            "schema_version": "1.0.0",
            "receipt_id": receipt_id,
            "project_id": self.project_id,
            "operation": str(operation),
            "status": "STARTED",
            "workflow_state": str(workflow_state),
            "workflow_record_sha256": workflow_record_sha256,
            "input_objects": list(input_objects or []),
            "arguments": dict(arguments or {}),
            "output_refs": [],
            "verification_status": "PENDING",
            "error": None,
            "created_utc": now,
            "updated_utc": now,
            "chronology_ns": time.time_ns(),
        })
        path = self.directory / ("%s.json" % receipt_id)
        _atomic_write_json(path, receipt)
        return {**receipt, "record_path": str(path)}

    @locked_write
    def finish(
        self,
        receipt_id: str,
        *,
        status: str,
        output_refs: list[str] | None = None,
        verification_status: str = "NOT_REQUIRED",
        error: str | None = None,
    ) -> dict[str, Any]:
        if status not in {"PASS", "FAIL", "PARTIAL", "SUCCEEDED"}:
            raise ValueError("OPERATION_RECEIPT_STATUS_INVALID")
        path = self.directory / ("%s.json" % str(receipt_id))
        if not path.is_file():
            raise ValueError("OPERATION_RECEIPT_NOT_FOUND")
        receipt = read_json(path)
        verify_record(receipt)
        receipt["status"] = "SUCCEEDED" if status in {"PASS", "SUCCEEDED"} else status
        receipt["output_refs"] = [str(item) for item in (output_refs or [])]
        receipt["verification_status"] = str(verification_status)
        receipt["error"] = str(error) if error else None
        receipt["updated_utc"] = utc_now()
        _atomic_write_json(path, sign_record(receipt))
        final_path = path
        if receipt["status"] not in self._PENDING_STATUSES:
            final_path = self._archive(path)
        return {**receipt, "record_path": str(final_path)}

    def pending(self) -> list[dict[str, Any]]:
        if not self.directory.is_dir():
            return []
        with _record_lock(self.lock_path):
            return self._pending()

    def _pending(self) -> list[dict[str, Any]]:
        pending: list[dict[str, Any]] = []
        for path in sorted(self.directory.glob("op-*.json")):
            try:
                receipt = read_json(path)
                verify_record(receipt)
            except (OSError, ValueError, json.JSONDecodeError):
                pending.append({
                    "receipt_id": path.stem,
                    "status": "UNTRUSTED",
                    "record_path": str(path),
                })
                continue
            if receipt.get("status") in self._PENDING_STATUSES:
                pending.append(receipt)
            else:
                # Migrate legacy closed receipts out of the hot scan path.
                self._archive(path)
        return pending

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return verified closed receipts, oldest first, for resume context.

        Open receipts in the hot directory are included only when they are
        already closed (non-pending); pending receipts stay in ``pending``.
        Untrusted files are skipped so a tampered receipt cannot steer resume.
        """
        records: dict[str, dict[str, Any]] = {}
        if self.directory.is_dir():
            for path in sorted(self.directory.glob("op-*.json")):
                self._collect_history(path, records)
        if self.closed_directory.is_dir():
            for path in sorted(self.closed_directory.glob("op-*.json")):
                self._collect_history(path, records)
        ordered = sorted(
            records.values(),
            key=lambda item: (
                str(item.get("updated_utc") or item.get("created_utc") or ""),
                str(item.get("created_utc") or ""),
                int(item.get("chronology_ns") or 0),
                str(item.get("receipt_id") or ""),
            ),
        )
        return ordered[-max(int(limit), 0):] if ordered else []

    def _collect_history(
        self,
        path: Path,
        records: dict[str, dict[str, Any]],
    ) -> None:
        try:
            receipt = read_json(path)
            verify_record(receipt)
        except (OSError, ValueError, json.JSONDecodeError):
            return
        if str(receipt.get("project_id") or "") != self.project_id:
            return
        if receipt.get("status") in self._PENDING_STATUSES:
            return
        receipt["record_path"] = str(path)
        records[str(receipt.get("receipt_id") or path.stem)] = receipt

    @locked_write
    def reconcile(
        self,
        receipt_id: str,
        *,
        disposition: str,
        note: str,
        evidence_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Close one interrupted receipt with an explicit human disposition.

        Reconciliation never converts an unknown outcome into success. Both
        supported dispositions close the receipt as FAIL so the next formal
        operation must start from a verified state.
        """
        disposition = str(disposition).strip().upper()
        if disposition not in {"ABANDON", "MARK_FAILED"}:
            raise ValueError("OPERATION_RECONCILIATION_DISPOSITION_INVALID")
        note = str(note).strip()
        if not note:
            raise ValueError("OPERATION_RECONCILIATION_NOTE_REQUIRED")
        path = self.directory / ("%s.json" % str(receipt_id))
        if not path.is_file():
            archived = self.closed_directory / ("%s.json" % str(receipt_id))
            if archived.is_file():
                path = archived
        if not path.is_file():
            raise ValueError("OPERATION_RECEIPT_NOT_FOUND")
        receipt = read_json(path)
        verify_record(receipt)
        if str(receipt.get("project_id") or "") != self.project_id:
            raise ValueError("OPERATION_RECEIPT_PROJECT_MISMATCH")
        if receipt.get("status") not in self._PENDING_STATUSES:
            raise ValueError("OPERATION_RECEIPT_NOT_PENDING")

        now = utc_now()
        evidence = [str(item) for item in (evidence_refs or [])]
        receipt["status"] = "FAIL"
        receipt["verification_status"] = "RECONCILED_" + disposition
        receipt["error"] = (
            "OPERATION_ABANDONED_AFTER_INTERRUPTION"
            if disposition == "ABANDON"
            else "OPERATION_CONFIRMED_FAILED"
        )
        receipt["reconciliation"] = {
            "disposition": disposition,
            "note": note,
            "evidence_refs": evidence,
            "reconciled_at": now,
            "reconciled_by": "gateway",
        }
        receipt["updated_utc"] = now
        _atomic_write_json(path, sign_record(receipt))
        final_path = self._archive(path)

        audit = {
            "event": "RECONCILE",
            "receipt_id": str(receipt_id),
            "project_id": self.project_id,
            "operation": str(receipt.get("operation") or ""),
            "disposition": disposition,
            "note": note,
            "evidence_refs": evidence,
            "recorded_utc": now,
        }
        try:
            with (self.directory / "reconciliations.jsonl").open(
                "a",
                encoding="utf-8",
                newline="\n",
            ) as handle:
                handle.write(json.dumps(
                    sign_record(audit),
                    ensure_ascii=False,
                    sort_keys=True,
                ) + "\n")
        except OSError:
            pass
        return {**receipt, "record_path": str(final_path)}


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
    if status not in RESULT_STATUSES and (result.get("operation_receipt") or {}).get("status") == "SUCCEEDED":
        status = "PASS"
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
