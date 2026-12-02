"""科研对象账本：稳定 ID、版本、幂等写入、不可变审计日志与文件持久化。

参考实现仅使用标准库；并发/数据库迁移留给后续 PR。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from .contracts import (
    SCHEMA_VERSION,
    BaseObject,
    Provenance,
    object_from_dict,
    new_id,
    utc_now,
)
from .enums import VerificationStatus
from .errors import ContractError, ErrorCode
from .validation import (
    Issue,
    assert_no_fake_pass,
    check_status_transition,
    validate_object,
    validate_reference_integrity,
)


class ResearchLedger:
    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path else None
        self._objects: Dict[str, BaseObject] = {}
        self._history: Dict[str, Dict[int, Dict[str, Any]]] = {}
        self._audit: List[Dict[str, Any]] = []
        self._dedupe: Dict[str, str] = {}
        self._migrations: Dict[Tuple[str, str], Callable[[Dict[str, Any]], Dict[str, Any]]] = {}
        if self.path and self.path.exists():
            self.load(self.path)

    # ---------- Schema 迁移 ----------

    def register_migration(
        self,
        from_version: str,
        to_version: str,
        fn: Callable[[Dict[str, Any]], Dict[str, Any]],
    ) -> None:
        self._migrations[(from_version, to_version)] = fn

    def migrate_payload(self, payload: Dict[str, Any], target: str = SCHEMA_VERSION) -> Dict[str, Any]:
        current = dict(payload)
        seen: set[str] = set()
        while current.get("schema_version") != target:
            version = current.get("schema_version")
            if version in seen:
                raise ContractError(
                    ErrorCode.MIGRATION_FAILED,
                    f"schema migration loop at {version}",
                )
            seen.add(version)
            candidates = [fn for (src, _), fn in self._migrations.items() if src == version]
            if not candidates:
                raise ContractError(
                    ErrorCode.MIGRATION_REQUIRED,
                    f"no migration from {version} to {target}",
                    {"current": version, "target": target},
                )
            # 单步迁移：选取目标版本最“接近”的一个；本参考实现要求唯一注册。
            if len(candidates) != 1:
                raise ContractError(
                    ErrorCode.MIGRATION_FAILED,
                    f"ambiguous migrations from {version}",
                )
            current = candidates[0](current)
            if "schema_version" not in current:
                raise ContractError(ErrorCode.MIGRATION_FAILED, "migration lost schema_version")
        return current

    # ---------- 写入 ----------

    def _raise_issues(self, issues: Iterable[Issue]) -> None:
        collected = list(issues)
        if collected:
            raise ContractError(
                ErrorCode.SCHEMA_VALIDATION_ERROR,
                "schema validation failed",
                {"issues": [i.to_dict() for i in collected]},
            )

    def add(
        self,
        obj: BaseObject,
        *,
        dedupe_key: Optional[str] = None,
        actor: str = "agent",
        validate_refs: bool = False,
    ) -> BaseObject:
        self._raise_issues(validate_object(obj))
        if validate_refs:
            self._raise_issues(validate_reference_integrity(obj, self._objects))
        if dedupe_key and dedupe_key in self._dedupe:
            existing_id = self._dedupe[dedupe_key]
            existing = self._objects.get(existing_id)
            if existing is None or existing.object_type != obj.object_type:
                raise ContractError(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    f"dedupe_key '{dedupe_key}' belongs to a different object",
                )
            candidate_hash = obj.compute_hash()
            if existing.content_hash != candidate_hash:
                raise ContractError(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    f"dedupe_key '{dedupe_key}' was reused with different content",
                    {
                        "existing_object_id": existing.id,
                        "existing_content_hash": existing.content_hash,
                        "candidate_content_hash": candidate_hash,
                    },
                )
            self._audit.append(
                {
                    "at": utc_now(),
                    "actor": actor,
                    "action": "ADD_IDEMPOTENT_HIT",
                    "object_id": existing_id,
                    "version": existing.version,
                    "dedupe_key": dedupe_key,
                }
            )
            return existing

        if obj.id in self._objects:
            raise ContractError(ErrorCode.DUPLICATE_ID, f"object already exists: {obj.id}")

        obj.seal()
        self._objects[obj.id] = obj
        self._history[obj.id] = {obj.version: obj.to_dict()}
        if dedupe_key:
            self._dedupe[dedupe_key] = obj.id
        self._audit.append(
            {
                "at": utc_now(),
                "actor": actor,
                "action": "ADD",
                "object_id": obj.id,
                "object_type": obj.object_type,
                "version": obj.version,
                "dedupe_key": dedupe_key,
            }
        )
        return obj

    def update(
        self,
        object_id: str,
        changes: Mapping[str, Any],
        *,
        expected_version: Optional[int] = None,
        actor: str = "agent",
    ) -> BaseObject:
        old = self.get(object_id)
        if expected_version is not None and old.version != expected_version:
            raise ContractError(
                ErrorCode.VERSION_CONFLICT,
                f"expected version {expected_version}, found {old.version}",
                {"object_id": object_id},
            )

        payload = old.to_dict()
        payload.update(dict(changes))
        payload["id"] = object_id
        payload["version"] = old.version + 1
        payload["created_at"] = old.created_at
        payload["created_by"] = old.created_by
        payload["updated_at"] = utc_now()
        payload["content_hash"] = None

        new = object_from_dict(payload)

        if new.status != old.status:
            check_status_transition(old.object_type, old.status, new.status)
        for field_name in ("verification_status", "result", "decision_status"):
            if field_name in changes:
                assert_no_fake_pass(str(getattr(old, field_name)), str(changes[field_name]))

        self._raise_issues(validate_object(new))
        new.seal()
        self._objects[object_id] = new
        self._history[object_id][new.version] = new.to_dict()
        self._audit.append(
            {
                "at": utc_now(),
                "actor": actor,
                "action": "UPDATE",
                "object_id": object_id,
                "object_type": new.object_type,
                "from_version": old.version,
                "version": new.version,
                "changes": {k: str(v)[:200] for k, v in changes.items() if k != "metadata"},
            }
        )
        return new

    def add_provenance(
        self,
        source_ref: str,
        target_ref: str,
        relation: str,
        *,
        note: str = "",
        project_id: str = "",
        actor: str = "agent",
    ) -> Provenance:
        prov = Provenance(
            id=new_id("prov"),
            project_id=project_id,
            source_ref=source_ref,
            target_ref=target_ref,
            relation=relation,
            note=note,
            status="ACTIVE",
        )
        return self.add(prov, actor=actor)

    # ---------- 读取与校验 ----------

    def get(self, object_id: str) -> BaseObject:
        try:
            return self._objects[object_id]
        except KeyError:
            raise ContractError(ErrorCode.NOT_FOUND, f"object not found: {object_id}")

    def get_version(self, object_id: str, version: int) -> Dict[str, Any]:
        try:
            return self._history[object_id][version]
        except KeyError:
            raise ContractError(
                ErrorCode.NOT_FOUND,
                f"version {version} not found for {object_id}",
            )

    def list(self, object_type: Optional[str] = None, project_id: Optional[str] = None) -> List[BaseObject]:
        result = list(self._objects.values())
        if object_type is not None:
            result = [o for o in result if o.object_type == object_type]
        if project_id is not None:
            result = [o for o in result if o.project_id == project_id]
        return result

    @property
    def audit_log(self) -> List[Dict[str, Any]]:
        return list(self._audit)

    def validate_all(self) -> List[Issue]:
        issues: List[Issue] = []
        for obj in self._objects.values():
            issues.extend(validate_object(obj))
            issues.extend(validate_reference_integrity(obj, self._objects))
        return issues

    # ---------- 持久化 ----------

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "objects": {oid: obj.to_dict() for oid, obj in self._objects.items()},
            "history": self._history,
            "audit": self._audit,
            "dedupe": self._dedupe,
        }

    def save(self, path: Optional[str | Path] = None) -> Path:
        target = Path(path) if path else self.path
        if target is None:
            raise ValueError("save path is not configured")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(target)
        self.path = target
        return target

    def load(self, path: Optional[str | Path] = None) -> None:
        source = Path(path) if path else self.path
        if source is None or not source.exists():
            raise FileNotFoundError(str(source))
        payload = json.loads(source.read_text(encoding="utf-8"))
        self._objects = {
            oid: object_from_dict(self.migrate_payload(data))
            for oid, data in payload.get("objects", {}).items()
        }
        self._history = payload.get("history", {})
        self._audit = payload.get("audit", [])
        self._dedupe = payload.get("dedupe", {})
        self.path = source
