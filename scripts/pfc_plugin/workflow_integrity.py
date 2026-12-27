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


def _archived_keys() -> list[bytes]:
    """Every key archived by an explicit rotation, for legacy records.

    Records signed before ``key_id`` existed carry no key identifier, so after
    an explicit rotation their predecessor key can only be found by trying the
    keyring entries.
    """
    if not _rotation_marker().is_file():
        return []
    try:
        paths = sorted(
            path for path in _keyring_dir().iterdir()
            if path.is_file() and path.name != _rotation_marker().name
        )
    except OSError:
        return []
    keys: list[bytes] = []
    for path in paths:
        try:
            key = path.read_bytes()
        except OSError:
            continue
        if len(key) >= 32:
            keys.append(key)
    return keys


def _peek_current_key() -> bytes | None:
    """Read the active key without creating or archiving one.

    Verification must never generate a replacement key: doing so during a hook
    run turns a missing key into a silently rotated key and makes every older
    record look tampered with.
    """
    path = _key_path()
    if not path.is_file():
        return None
    try:
        key = path.read_bytes()
    except OSError:
        return None
    if len(key) < 32:
        raise WorkflowIntegrityError("workflow integrity key is too short")
    return key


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
    current = _peek_current_key()
    if current is not None and hmac.compare_digest(actual, _digest(record, current)):
        return
    # A rotated key keeps its predecessor in the keyring.  Records that carry
    # a key_id are checked against that key only; legacy records signed before
    # key_id existed try every archived key from an explicit rotation.
    key_id = str(integrity.get("key_id") or "")
    if key_id:
        rotated = _read_key(key_id)
        candidates = [rotated] if rotated is not None else []
    else:
        candidates = _archived_keys()
    for candidate in candidates:
        if hmac.compare_digest(actual, _digest(record, candidate)):
            return
    if current is None and not candidates:
        raise WorkflowIntegrityError(
            "workflow integrity key is missing: %s" % _key_path()
        )
    raise WorkflowIntegrityError("workflow state integrity check failed")
