"""Signed post-install inventory separate from the distribution manifest."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .runtime import file_sha256, utc_now
from .workflow_integrity import sign_record, verify_record

MANIFEST_NAME = "install_manifest.json"
IGNORED_PARTS = {
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "plugin-backups",
}


def _tree_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if path.name == MANIFEST_NAME:
            continue
        if any(part in IGNORED_PARTS for part in relative.parts):
            continue
        if path.suffix == ".pyc":
            continue
        files.append(path)
    return files


def _file_entries(root: Path) -> list[dict[str, Any]]:
    return [
        {
            "path": path.relative_to(root).as_posix(),
            "size_bytes": path.stat().st_size,
            "sha256": file_sha256(path),
        }
        for path in _tree_files(root)
    ]


def _aggregate(files: list[dict[str, Any]]) -> str:
    import hashlib

    digest = hashlib.sha256()
    for item in files:
        digest.update(str(item["path"]).encode("utf-8"))
        digest.update(bytes.fromhex(str(item["sha256"]).removeprefix("sha256:")))
    return "sha256:" + digest.hexdigest()


def write_install_manifest(
    root: str | Path,
    *,
    host: str,
    package_manifest: str | Path | None = None,
) -> dict[str, Any]:
    """Write an install-time inventory after every host transformation."""
    root = Path(root).resolve()
    package_path = (
        Path(package_manifest).resolve()
        if package_manifest
        else root / "build_manifest.json"
    )
    package_data: dict[str, Any] = {}
    if package_path.is_file():
        try:
            candidate = json.loads(package_path.read_text(encoding="utf-8"))
            if isinstance(candidate, dict):
                package_data = candidate
        except (OSError, json.JSONDecodeError):
            package_data = {}
    files = _file_entries(root)
    payload = sign_record({
        "schema_version": "1.0.0",
        "host": host,
        "root": str(root),
        "installed_at": utc_now(),
        "package_manifest": str(package_path) if package_path.is_file() else None,
        "package_manifest_sha256": (
            file_sha256(package_path) if package_path.is_file() else None
        ),
        "package_aggregate_sha256": package_data.get("sha256"),
        "package_file_count": package_data.get("file_count"),
        "file_count": len(files),
        "sha256": _aggregate(files),
        "files": files,
    })
    path = root / MANIFEST_NAME
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)
    return {
        "status": "PASS",
        "path": str(path),
        "file_count": len(files),
        "sha256": payload["sha256"],
        "package_manifest_sha256": payload["package_manifest_sha256"],
    }


def verify_install_manifest(root: str | Path) -> dict[str, Any]:
    root = Path(root).resolve()
    path = root / MANIFEST_NAME
    if not path.is_file():
        return {
            "status": "NOT_RUN",
            "path": str(path),
            "reason": "install manifest is absent",
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "FAIL", "path": str(path), "error": str(exc)}
    if not isinstance(payload, dict):
        return {"status": "FAIL", "path": str(path), "error": "manifest is not an object"}
    try:
        verify_record(payload)
    except ValueError as exc:
        return {"status": "FAIL", "path": str(path), "error": str(exc)}
    expected_files = payload.get("files")
    if not isinstance(expected_files, list):
        return {"status": "FAIL", "path": str(path), "error": "files must be a list"}
    actual_files = _file_entries(root)
    expected = {
        str(item.get("path")): item
        for item in expected_files
        if isinstance(item, dict) and item.get("path")
    }
    actual = {str(item["path"]): item for item in actual_files}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(
        name for name in set(expected) & set(actual)
        if expected[name].get("size_bytes") != actual[name].get("size_bytes")
        or expected[name].get("sha256") != actual[name].get("sha256")
    )
    aggregate = _aggregate(actual_files)
    package_path = root / "build_manifest.json"
    package_manifest_sha256 = file_sha256(package_path) if package_path.is_file() else None
    package_matches = (
        package_manifest_sha256 == payload.get("package_manifest_sha256")
    )
    errors = []
    if missing:
        errors.append("missing:%s" % ",".join(missing[:10]))
    if extra:
        errors.append("extra:%s" % ",".join(extra[:10]))
    if changed:
        errors.append("changed:%s" % ",".join(changed[:10]))
    if aggregate != payload.get("sha256"):
        errors.append("aggregate_sha256")
    if not package_matches:
        errors.append("package_manifest_sha256")
    return {
        "status": "PASS" if not errors else "FAIL",
        "path": str(path),
        "host": payload.get("host"),
        "file_count": len(actual_files),
        "declared_sha256": payload.get("sha256"),
        "calculated_sha256": aggregate,
        "package_manifest_sha256": payload.get("package_manifest_sha256"),
        "current_package_manifest_sha256": package_manifest_sha256,
        "errors": errors,
    }
