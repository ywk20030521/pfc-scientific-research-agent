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


def _keyring_dir() -> Path:
    return _key_path().parent / "keys"


def _rotation_marker() -> Path:
    return _keyring_dir() / "rotated"


def mark_key_rotation() -> None:
    """Record that an operator rotated the key through the repair command.

    Archived keys are only consulted for records signed before an explicit
    rotation.  An arbitrary replacement of the key file stays untrusted, so a
    swapped key cannot retroactively validate old records.
    """
    try:
        _rotation_marker().write_text("rotated\n", encoding="utf-8")
    except OSError:
        pass


def _key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


def _store_key(key: bytes) -> None:
    """Keep every key used to sign a record so rotation does not orphan it.

    Without this, rotating ``workflow-state.key`` makes every older record
    permanently unverifiable and the Stop hook blocks the session.
    """
    directory = _keyring_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / _key_id(key)
        if not path.is_file():
            path.write_bytes(key)
            try:
                path.chmod(0o600)
            except OSError:
                pass
    except OSError:
        pass


def _read_key(key_id: str) -> bytes | None:
    if not _rotation_marker().is_file():
        return None
    try:
        path = _keyring_dir() / key_id
        if path.is_file():
            key = path.read_bytes()
            if len(key) >= 32:
                return key
    except OSError:
        pass
    return None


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
    _store_key(key)
    return key


def _digest(record: dict[str, Any], key: bytes | None = None) -> str:
    payload = {key: value for key, value in record.items() if key != "integrity"}
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hmac.new(key or _load_key(), raw, hashlib.sha256).hexdigest()


def sign_record(record: dict[str, Any]) -> dict[str, Any]:
    payload = {key: value for key, value in record.items() if key != "integrity"}
    key = _load_key()
    payload["integrity"] = {
        "algorithm": ALGORITHM,
        "key_id": _key_id(key),
        "digest": _digest(payload, key),
    }
    return payload


def verify_record(record: dict[str, Any]) -> None:
    integrity = record.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("algorithm") != ALGORITHM:
        raise WorkflowIntegrityError("workflow state has no trusted integrity record")
    actual = str(integrity.get("digest") or "")
    if not actual:
        raise WorkflowIntegrityError("workflow state integrity check failed")
    current = _digest(record)
    if hmac.compare_digest(actual, current):
        return
    # A rotated key keeps its predecessor in the keyring under ``key_id``.
    rotated = _read_key(str(integrity.get("key_id") or ""))
    if rotated is not None and hmac.compare_digest(actual, _digest(record, rotated)):
        return
    raise WorkflowIntegrityError("workflow state integrity check failed")
