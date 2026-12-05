"""Integrity protection for workflow records consumed by host hooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from pathlib import Path
from typing import Any

KEY_FILE_ENV = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
DEFAULT_KEY_PATH = Path.home() / ".pfc" / "workflow-state.key"
ALGORITHM = "hmac-sha256-v1"
_KEY_CACHE_LIMIT = 8
_KEY_CACHE: dict[tuple[str, int, int, int], bytes] = {}
_KEY_LOCK = threading.Lock()


class WorkflowIntegrityError(ValueError):
    pass


def _key_path() -> Path:
    configured = os.environ.get(KEY_FILE_ENV, "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_KEY_PATH


def _key_identity(path: Path) -> tuple[str, int, int, int] | None:
    """Identify a key file version without reading its bytes.

    The cache must notice a replaced key (rotation or an operator restoring a
    backup), so identity includes metadata rather than only the path.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    return (
        str(path),
        int(getattr(stat, "st_ino", 0)),
        int(stat.st_mtime_ns),
        int(stat.st_size),
    )


def _cached_key(identity: tuple[str, int, int, int]) -> bytes | None:
    with _KEY_LOCK:
        return _KEY_CACHE.get(identity)


def _remember_key(identity: tuple[str, int, int, int], key: bytes) -> None:
    with _KEY_LOCK:
        if len(_KEY_CACHE) >= _KEY_CACHE_LIMIT:
            _KEY_CACHE.pop(next(iter(_KEY_CACHE)))
        _KEY_CACHE[identity] = key


def _load_key() -> bytes:
    path = _key_path()
    identity = _key_identity(path)
    if identity is not None:
        cached = _cached_key(identity)
        if cached is not None:
            return cached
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
    identity = _key_identity(path)
    if identity is not None:
        _remember_key(identity, key)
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
