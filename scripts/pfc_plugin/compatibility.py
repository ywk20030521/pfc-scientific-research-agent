"""Declared Skill, host-adapter and dependency compatibility checks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .layout import resource


def _parts(value: str) -> tuple[int, int, int]:
    match = re.match(r"^\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(value))
    if not match:
        raise ValueError("INVALID_VERSION:%s" % value)
    return tuple(int(item or 0) for item in match.groups())  # type: ignore[return-value]


def compare_versions(left: str, right: str) -> int:
    a = _parts(left)
    b = _parts(right)
    return (a > b) - (a < b)


def _validate_dict(value: Any, field: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{field} must be an object")


def validate_matrix(matrix: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if matrix.get("schema_version") != "1.0.0":
        errors.append("schema_version must be 1.0.0")
    for field in ("skills", "host_adapters", "contracts", "dependencies"):
        _validate_dict(matrix.get(field), field, errors)
    skills = matrix.get("skills") if isinstance(matrix.get("skills"), dict) else {}
    if len(skills) != 5:
        errors.append("skills must contain exactly five entries")
    for name, item in skills.items():
        if not isinstance(item, dict) or not item.get("version"):
            errors.append(f"skills.{name} must declare a version")
    dependencies = (
        matrix.get("dependencies")
        if isinstance(matrix.get("dependencies"), dict)
        else {}
    )
    for name, item in dependencies.items():
        if not isinstance(item, dict):
            errors.append(f"dependencies.{name} must be an object")
            continue
        for key in ("minimum", "maximum_exclusive"):
            if item.get(key):
                try:
                    _parts(str(item[key]))
                except ValueError as exc:
                    errors.append(f"dependencies.{name}.{key}: {exc}")
    return errors


def load_matrix(root: Path) -> dict[str, Any]:
    data = json.loads((resource(root, "version_matrix.json")).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("version_matrix.json must contain an object")
    errors = validate_matrix(data)
    if errors:
        raise ValueError("INVALID_VERSION_MATRIX:" + "; ".join(errors))
    return data


def check_compatibility(
    matrix: dict[str, Any],
    *,
    host_adapter: str | None = None,
    host_adapter_version: str | None = None,
    skill_versions: dict[str, str] | None = None,
    dependency_versions: dict[str, str] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    if host_adapter:
        adapter = (matrix.get("host_adapters") or {}).get(host_adapter)
        if not isinstance(adapter, dict):
            errors.append("HOST_ADAPTER_NOT_DECLARED:%s" % host_adapter)
        elif host_adapter_version and compare_versions(
            host_adapter_version,
            str(adapter.get("version")),
        ) != 0:
            errors.append(
                "HOST_ADAPTER_VERSION_MISMATCH:%s:%s!=%s"
                % (host_adapter, host_adapter_version, adapter.get("version"))
            )
        else:
            checks["host_adapter"] = {
                "status": "PASS",
                "declared_version": adapter.get("version"),
                "actual_version": host_adapter_version,
            }

    skills = matrix.get("skills") or {}
    for name, actual in (skill_versions or {}).items():
        expected = str((skills.get(name) or {}).get("version") or "")
        if not expected:
            errors.append("SKILL_NOT_DECLARED:%s" % name)
        elif compare_versions(str(actual), expected) != 0:
            errors.append("SKILL_VERSION_MISMATCH:%s:%s!=%s" % (name, actual, expected))
        else:
            checks[f"skill:{name}"] = {"status": "PASS", "version": actual}

    dependencies = matrix.get("dependencies") or {}
    for name, actual in (dependency_versions or {}).items():
        policy = dependencies.get(name)
        if not isinstance(policy, dict):
            errors.append("DEPENDENCY_NOT_DECLARED:%s" % name)
            continue
        if policy.get("version_policy"):
            warnings.append(
                "DEPENDENCY_VERSION_PROBED_AT_RUNTIME:%s" % name
            )
            checks[f"dependency:{name}"] = {
                "status": "NOT_VERIFIED",
                "version": actual,
                "policy": policy.get("version_policy"),
            }
            continue
        minimum = policy.get("minimum")
        maximum = policy.get("maximum_exclusive")
        if minimum and compare_versions(str(actual), str(minimum)) < 0:
            errors.append("DEPENDENCY_TOO_OLD:%s:%s<%s" % (name, actual, minimum))
            continue
        if maximum and compare_versions(str(actual), str(maximum)) >= 0:
            errors.append(
                "DEPENDENCY_TOO_NEW:%s:%s>=%s" % (name, actual, maximum)
            )
            continue
        tested = {str(item) for item in policy.get("tested_versions") or []}
        verification = "TESTED" if str(actual) in tested else "UNTESTED_IN_DECLARED_RANGE"
        if verification != "TESTED":
            warnings.append("DEPENDENCY_VERSION_NOT_ACCEPTED_BY_PROBE:%s:%s" % (name, actual))
        checks[f"dependency:{name}"] = {
            "status": "PASS",
            "version": actual,
            "verification": verification,
        }

    if not host_adapter and not skill_versions and not dependency_versions:
        warnings.append("NO_ACTUAL_VERSIONS_SUPPLIED")
    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": list(dict.fromkeys(errors)),
        "warnings": list(dict.fromkeys(warnings)),
        "checks": checks,
        "blocked": bool(errors),
    }
