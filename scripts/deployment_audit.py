#!/usr/bin/env python3
"""Audit local-plugin and portable-skill deployment boundaries."""

from __future__ import annotations

import argparse
import io
import json
import zipfile
from pathlib import Path
from typing import Any, Iterable

from pfc_plugin.layout import resource

ROOT = Path(__file__).resolve().parents[1]
PROFILES = resource(ROOT, "deployment_profiles.json")
SKILLS = (
    "pfc-interaction",
    "pfc-headless",
    "pfc-calibration-validation",
    "pfc-scientific-visualization",
    "pfc-research-evidence",
)
IGNORED_PARTS = {"__pycache__", ".pytest_cache", ".venv", "dist"}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_profiles(path: Path = PROFILES) -> dict[str, Any]:
    data = _read_json(path)
    if not isinstance(data, dict):
        raise ValueError("deployment_profiles.json must contain an object")
    return data


def validate_profiles(data: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        return {"status": "FAIL", "errors": ["profiles must be an object"]}
    required = {"local-plugin", "portable-host-skill", "hosted-api-skill"}
    missing = sorted(required - set(profiles))
    if missing:
        errors.append("missing profiles: " + ", ".join(missing))
    local = profiles.get("local-plugin", {})
    if local.get("execution", {}).get("pfc") is not True:
        errors.append("local-plugin must own PFC execution")
    for name in ("portable-host-skill", "hosted-api-skill"):
        profile = profiles.get(name, {})
        if profile.get("execution", {}).get("pfc") is not False:
            errors.append(f"{name} must not claim PFC execution")
        if profile.get("package_unit") != "single-skill":
            errors.append(f"{name} package_unit must be single-skill")
        forbidden = set(profile.get("forbidden_claims", []))
        if "pfc_execution" not in forbidden:
            errors.append(f"{name} must forbid pfc_execution claims")
    default = data.get("default_profile")
    if default not in profiles:
        errors.append("default_profile must reference a declared profile")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors}


def _skill_files(skill_root: Path) -> Iterable[Path]:
    for path in sorted(skill_root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(skill_root)
        if any(part in IGNORED_PARTS for part in relative.parts):
            continue
        if "tests" in relative.parts or path.suffix == ".pyc":
            continue
        yield path


def _zip_measure(skill_root: Path, files: list[Path]) -> int:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            archive.write(path, arcname=(Path(skill_root.name) / path.relative_to(skill_root)).as_posix())
    return buffer.tell()


def audit_skill_packages(
    profiles: dict[str, Any],
    *,
    measure_archives: bool,
) -> dict[str, Any]:
    portable = profiles["profiles"]["portable-host-skill"]
    hosted = profiles["profiles"]["hosted-api-skill"]
    portable_errors: list[str] = []
    hosted_errors: list[str] = []
    hosted_warnings: list[str] = []
    packages: dict[str, Any] = {}
    for skill in SKILLS:
        skill_root = ROOT / "skills" / skill
        files = list(_skill_files(skill_root))
        hosted_excluded = set(
            hosted.get("package_rules", {}).get("exclude_paths", [])
        )
        hosted_files = [
            path for path in files
            if not any(
                part in hosted_excluded
                for part in path.relative_to(skill_root).parts
            )
        ]
        skill_files = [path for path in files if path.name.lower() == "skill.md"]
        if len(skill_files) != 1:
            portable_errors.append(f"{skill}: expected exactly one SKILL.md")
        raw_bytes = sum(path.stat().st_size for path in files)
        hosted_raw_bytes = sum(path.stat().st_size for path in hosted_files)
        largest = max((path.stat().st_size for path in hosted_files), default=0)
        zip_bytes = _zip_measure(skill_root, hosted_files) if measure_archives else None
        package = {
            "file_count": len(files),
            "hosted_file_count": len(hosted_files),
            "raw_bytes": raw_bytes,
            "hosted_raw_bytes": hosted_raw_bytes,
            "largest_file_bytes": largest,
            "zip_bytes": zip_bytes,
        }
        packages[skill] = package
        if len(hosted_files) > int(hosted["package_rules"]["max_files"]):
            hosted_errors.append(f"{skill}: file count exceeds hosted limit")
        if largest > int(hosted["package_rules"]["max_file_bytes"]):
            hosted_errors.append(f"{skill}: largest file exceeds hosted limit")
        if zip_bytes is not None and zip_bytes > int(hosted["package_rules"]["max_zip_bytes"]):
            hosted_errors.append(f"{skill}: ZIP exceeds hosted limit")
        elif (
            zip_bytes is not None
            and zip_bytes >= int(hosted["package_rules"]["max_zip_bytes"]) * 0.9
        ):
            hosted_warnings.append(f"{skill}: ZIP is within 10% of hosted limit")
    if portable.get("package_rules", {}).get("exactly_one_skill_md") is not True:
        portable_errors.append("portable profile must require exactly one SKILL.md")
    return {
        "portable_host_skill": {
            "status": "PASS" if not portable_errors else "FAIL",
            "errors": portable_errors,
        },
        "hosted_api_skill": {
            "status": (
                "PASS"
                if not hosted_errors and not hosted_warnings and measure_archives
                else "PASS_WITH_WARNINGS"
                if not hosted_errors and measure_archives
                else "PARTIAL"
                if measure_archives
                else "NOT_MEASURED"
            ),
            "errors": hosted_errors,
            "warnings": hosted_warnings,
            "measured": measure_archives,
        },
        "packages": packages,
    }


def audit(*, measure_archives: bool = False) -> dict[str, Any]:
    profiles = load_profiles()
    validation = validate_profiles(profiles)
    local = profiles.get("profiles", {}).get("local-plugin", {})
    missing = [
        path for path in local.get("required_entrypoints", [])
        if not (ROOT / path).is_file()
    ]
    local_status = "PASS" if not missing and local.get("status") == "SUPPORTED" else "FAIL"
    skill_audit = audit_skill_packages(
        profiles,
        measure_archives=measure_archives,
    )
    overall = (
        "PASS"
        if validation["status"] == "PASS"
        and local_status == "PASS"
        and skill_audit["portable_host_skill"]["status"] == "PASS"
        else "FAIL"
    )
    return {
        "status": overall,
        "profile_validation": validation,
        "local_plugin": {
            "status": local_status,
            "missing_entrypoints": missing,
            "pfc_execution": local.get("execution", {}).get("pfc"),
        },
        **skill_audit,
        "scope": (
            "Local plugin and portable host-skill structural boundaries. "
            "Hosted API package readiness is reported separately."
        ),
        "scientific_validation": "NOT_VERIFIED",
    }


def _print(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", default=str(PROFILES))
    parser.add_argument("--measure-packages", action="store_true")
    args = parser.parse_args()
    try:
        if Path(args.profiles).resolve() != PROFILES.resolve():
            profiles = load_profiles(Path(args.profiles))
            result = {
                "status": validate_profiles(profiles)["status"],
                "profile_validation": validate_profiles(profiles),
            }
        else:
            result = audit(measure_archives=args.measure_packages)
    except (OSError, ValueError, KeyError) as exc:
        _print({"status": "INVALID", "error": str(exc)})
        return 1
    _print(result)
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
