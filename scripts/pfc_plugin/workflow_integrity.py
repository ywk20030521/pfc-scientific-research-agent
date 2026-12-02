"""Integrity protection for workflow records consumed by host hooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any

KEY_FILE_ENV = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
DEFAULT_KEY_PATH = Path.home() / ".pfc" / "workflow-state.key"
ALGORITHM = "hmac-sha256-v1"


class WorkflowIntegrityError(ValueError):
    pass


def _key_path() -> Path:
    configured = os.environ.get(KEY_FILE_ENV, "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_KEY_PATH


def _load_key() -> bytes:
    path = _key_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_file():
        try:
            descriptor = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(os.urandom(32))
    key = path.read_bytes()
    if len(key) < 32:
        raise WorkflowIntegrityError("workflow integrity key is too short")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return key


def _digest(record: dict[str, Any]) -> str:
    payload = {key: value for key, value in record.items() if key != "integrity"}
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hmac.new(_load_key(), raw, hashlib.sha256).hexdigest()


def sign_record(record: dict[str, Any]) -> dict[str, Any]:
    payload = {key: value for key, value in record.items() if key != "integrity"}
    payload["integrity"] = {
        "algorithm": ALGORITHM,
        "digest": _digest(payload),
    }
    return payload


def verify_record(record: dict[str, Any]) -> None:
    integrity = record.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("algorithm") != ALGORITHM:
        raise WorkflowIntegrityError("workflow state has no trusted integrity record")
    expected = _digest(record)
    actual = str(integrity.get("digest") or "")
    if not actual or not hmac.compare_digest(actual, expected):
        raise WorkflowIntegrityError("workflow state integrity check failed")
