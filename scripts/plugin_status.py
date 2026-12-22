#!/usr/bin/env python3
"""Capability discovery and diagnostics for the portable PFC expert plugin."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from pfc_plugin.layout import resource
from pfc_plugin.runtime import validate_capability_registry
from pfc_plugin.installation import discover_installation, project_roots_status
from pfc_plugin.install_manifest import verify_install_manifest
from pfc_plugin.compatibility import check_compatibility, load_matrix
import mcp_config
from runtime_python import select_runtime_python

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_CAPABILITY_FIELDS = {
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


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_capabilities() -> list[dict[str, Any]]:
    return list(_read(resource(ROOT, "capabilities.json")).get("capabilities", []))


def _capability_map() -> dict[str, dict[str, Any]]:
    return {str(item["capability_id"]): item for item in load_capabilities()}


def _acceptance_summary() -> dict[str, Any]:
    candidates = [
        ROOT / "verification" / "same_source_acceptance.json",
        resource(ROOT, "acceptance") / "same_source_acceptance.json",
        resource(ROOT, "acceptance") / "gateway_live_20261129" / "acceptance_summary.json",
        resource(ROOT, "acceptance") / "uniaxial_20261129" / "acceptance_summary_03_live.json",
        resource(ROOT, "acceptance") / "uniaxial_20261129" / "acceptance_summary.json",
    ]
    for path in candidates:
        if path.is_file():
            try:
                report = _read(path)
                if not isinstance(report, dict):
                    return {"status": "INVALID", "path": str(path)}
                for key in ("delivery", "analysis", "cv_result", "re_summary"):
                    value = report.get(key)
                    if value and not Path(str(value)).expanduser().exists():
                        return {
                            "status": "NOT_VERIFIED",
                            "source_status": report.get("status"),
                            "path": str(path),
                            "reason": f"acceptance path does not exist: {key}",
                            "missing_ref": str(value),
                        }
                return report
            except (OSError, ValueError):
                return {"status": "INVALID", "path": str(path)}
    return {"status": "NOT_RUN", "path": None}


def _behavior_eval_status() -> dict[str, Any]:
    try:
        import behavior_eval  # noqa: PLC0415

        scenarios = behavior_eval.load_scenarios()
        result = behavior_eval.validate_scenarios(scenarios)
    except Exception as exc:
        return {
            "status": "FAIL",
            "model_execution_status": "NOT_RUN",
            "error": "%s: %s" % (type(exc).__name__, exc),
        }
    return {
        **result,
        "model_execution_status": "NOT_RUN",
        "scope": "scenario contract and coverage only",
    }


def _deployment_boundary_status() -> dict[str, Any]:
    try:
        import deployment_audit  # noqa: PLC0415

        result = deployment_audit.audit(measure_archives=False)
    except Exception as exc:
        return {
            "status": "FAIL",
            "error": "%s: %s" % (type(exc).__name__, exc),
        }
    return {
        "status": result.get("status"),
        "profile_validation": result.get("profile_validation"),
        "local_plugin": result.get("local_plugin"),
        "portable_host_skill": result.get("portable_host_skill"),
        "hosted_api_skill": result.get("hosted_api_skill"),
        "scope": result.get("scope"),
    }


def _fact_source_status() -> dict[str, Any]:
    path = resource(ROOT, "context") / "fact_sources.json"
    required = {
        "pfc_language_and_api",
        "run_state",
        "data_integrity",
        "calibration_technical_result",
        "independent_validation",
        "scientific_conclusion",
        "user_decision",
        "workflow_transition",
    }
    try:
        data = _read(path)
    except (OSError, ValueError) as exc:
        return {"status": "FAIL", "path": str(path), "error": str(exc)}
    facts = data.get("facts")
    if not isinstance(facts, dict):
        return {"status": "FAIL", "path": str(path), "error": "facts must be an object"}
    missing = sorted(required - set(facts))
    invalid = sorted(
        name for name in required & set(facts)
        if not isinstance(facts[name], dict)
        or not facts[name].get("authority")
        or not facts[name].get("owner")
    )
    return {
        "status": "PASS" if not missing and not invalid else "FAIL",
        "path": str(path),
        "missing": missing,
        "invalid": invalid,
        "fact_count": len(facts),
    }


def _install_integrity_status() -> dict[str, Any]:
    manifest = ROOT / "install_manifest.json"
    if not manifest.is_file():
        return {
            "status": "NOT_APPLICABLE",
            "reason": "source tree has no post-install manifest",
        }
    return verify_install_manifest(ROOT)


def _version_matrix_status() -> dict[str, Any]:
    try:
        matrix = load_matrix(ROOT)
    except (OSError, ValueError) as exc:
        return {"status": "FAIL", "error": str(exc)}
    capabilities = _capability_map()
    errors: list[str] = []
    source_version = str(_read(ROOT / "plugin.json").get("version") or "")
    if str(matrix.get("release_version") or "") != source_version:
        errors.append(
            "RELEASE_VERSION_MISMATCH:%s!=%s"
            % (matrix.get("release_version"), source_version)
        )
    for skill, item in (matrix.get("skills") or {}).items():
        capability_id = str(item.get("capability_id") or "")
        capability = capabilities.get(capability_id)
        if capability is None:
            errors.append("UNKNOWN_CAPABILITY:%s" % capability_id)
            continue
        if str(capability.get("version")) != str(item.get("version")):
            errors.append(
                "SKILL_VERSION_MISMATCH:%s:%s!=%s"
                % (skill, item.get("version"), capability.get("version"))
            )
        skill_path = ROOT / "skills" / skill / "SKILL.md"
        if not skill_path.is_file():
            errors.append("SKILL_FILE_MISSING:%s" % skill)
            continue
        text = skill_path.read_text(encoding="utf-8")
        match = re.search(r"(?m)^\s+version:\s*\"?([^\r\n\"]+)", text)
        if not match:
            errors.append("SKILL_METADATA_VERSION_MISSING:%s" % skill)
        elif match.group(1).strip() != str(item.get("version")):
            errors.append(
                "SKILL_METADATA_VERSION_MISMATCH:%s:%s!=%s"
                % (skill, match.group(1).strip(), item.get("version"))
            )
    for adapter, item in (matrix.get("host_adapters") or {}).items():
        path = ROOT / "host_adapters" / adapter / "adapter.json"
        if not path.is_file():
            errors.append("HOST_ADAPTER_FILE_MISSING:%s" % adapter)
            continue
        actual = str(_read(path).get("version") or "")
        if actual != str(item.get("version")):
            errors.append(
                "HOST_ADAPTER_VERSION_MISMATCH:%s:%s!=%s"
                % (adapter, actual, item.get("version"))
            )
    return {
        "status": "PASS" if not errors else "FAIL",
        "release_version": matrix.get("release_version"),
        "skill_count": len(matrix.get("skills") or {}),
        "host_adapter_count": len(matrix.get("host_adapters") or {}),
        "errors": errors,
    }


def _second_host_status() -> dict[str, Any]:
    candidates = sorted(
        [
            ROOT / "verification" / "generic_host_smoke.json",
            resource(ROOT, "acceptance") / "generic_host_smoke.json",
        ],
        key=lambda path: path.stat().st_mtime_ns if path.is_file() else -1,
        reverse=True,
    )
    rejected: list[dict[str, Any]] = []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            report = _read(path)
        except (OSError, ValueError) as exc:
            return {"status": "FAIL", "path": str(path), "error": str(exc)}
        if not isinstance(report, dict):
            return {"status": "FAIL", "path": str(path), "error": "REPORT_NOT_OBJECT"}
        live_tool_count = None
        runtime_python = select_runtime_python(ROOT)
        live_tools = subprocess.run(
            [str(runtime_python), str(ROOT / "scripts" / "pfc_gateway.py"), "--list-tools"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if live_tools.returncode == 0:
            try:
                live_tool_count = len(json.loads(live_tools.stdout).get("tools", []))
            except (TypeError, ValueError):
                live_tool_count = None
        passed = (
            report.get("status") == "PASS"
            and report.get("host_adapter") == "generic-mcp"
            and int(report.get("skill_resource_count") or 0) == 5
            and live_tool_count is not None
            and int(report.get("tool_count") or -1) == live_tool_count
        )
        detail = {
            "path": str(path),
            "host_adapter": report.get("host_adapter"),
            "compatibility_level": report.get("compatibility_level"),
            "tool_count": report.get("tool_count"),
            "live_tool_count": live_tool_count,
            "skill_resource_count": report.get("skill_resource_count"),
        }
        if passed:
            return {"status": "PASS", **detail}
        rejected.append(detail)
    return {
        "status": "FAIL" if rejected else "NOT_RUN",
        "path": None,
        "reason": (
            "Generic host smoke evidence is stale or incompatible."
            if rejected
            else "Generic host smoke evidence is absent."
        ),
        "rejected": rejected,
    }


def _installation_status() -> dict[str, Any]:
    result = discover_installation(
        host=os.environ.get("PFC_INSTALL_HOST", "auto"),
        explicit_root=os.environ.get("PFC_PLUGIN_INSTALL_TARGET"),
    )
    expected_version = str(_read(ROOT / "plugin.json").get("version") or "")
    versions = {
        str(item.get("manifest_version") or item.get("version") or "")
        for item in result.get("matches", [])
    }
    version_match = result.get("status") == "PASS" and expected_version in versions
    result["expected_version"] = expected_version
    result["version_match"] = version_match
    if result.get("status") == "PASS" and not version_match:
        result["status"] = "NOT_VERIFIED"
        result["reason"] = "installed version does not match source package version"
    return result


def _dependency_status() -> dict[str, Any]:
    runtime_python = select_runtime_python(ROOT)
    checks: dict[str, Any] = {
        "python": {
            "status": "PASS" if sys.version_info >= (3, 11) else "FAIL",
            "executable": str(runtime_python),
            "selected_for_runtime": True,
            "version": runtime_python.version if hasattr(runtime_python, "version") else "UNKNOWN",
        }
    }
    version_probe = subprocess.run(
        [str(runtime_python), "-c", "import sys; print(sys.version.split()[0])"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    if version_probe.returncode == 0:
        checks["python"]["version"] = version_probe.stdout.strip()
        try:
            checks["python"]["version_tuple"] = [int(item) for item in checks["python"]["version"].split(".")[:3]]
            checks["python"]["status"] = "PASS" if tuple(checks["python"]["version_tuple"]) >= (3, 11) else "FAIL"
        except ValueError:
            checks["python"]["status"] = "FAIL"
    else:
        checks["python"]["status"] = "FAIL"
    module_probe = subprocess.run(
        [
            str(runtime_python),
            "-c",
            (
                "import json\n"
                "result={}\n"
                "for name in ('yaml','numpy','psutil'):\n"
                " try:\n"
                "  module=__import__(name)\n"
                "  result[name]={'status':'PASS','version':getattr(module,'__version__','UNKNOWN')}\n"
                " except Exception as exc:\n"
                "  result[name]={'status':'FAIL','error':type(exc).__name__+': '+str(exc)}\n"
                "print(json.dumps(result))\n"
            ),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    try:
        checks["python_modules"] = json.loads(module_probe.stdout)
    except json.JSONDecodeError:
        checks["python_modules"] = {
            "status": "FAIL",
            "stderr": module_probe.stderr.strip(),
        }
    checks["uvx"] = {
        "status": "PASS" if shutil.which("uvx") else "FAIL",
        "path": shutil.which("uvx"),
    }
    mcp_path = ROOT / "mcp.json"
    mcp_errors = mcp_config.validate(ROOT)
    mcp_status = "PASS" if not mcp_errors else "FAIL"
    server_names: list[str] = []
    if mcp_path.is_file():
        try:
            servers = (_read(mcp_path).get("mcpServers") or {})
            server_names = sorted(servers)
            mcp_status = (
                "PASS"
                if server_names == ["pfc-expert"] and not mcp_errors
                else "FAIL"
            )
        except (OSError, ValueError):
            mcp_status = "FAIL"
    checks["mcp_gateway"] = {
        "status": mcp_status,
        "servers": server_names,
        "raw_itasca_exposed": any("itasca" in name.lower() for name in server_names),
        "binding_errors": mcp_errors,
    }
    json_path = resource(ROOT, "policies") / "execution_boundary.json"
    yaml_path = resource(ROOT, "policies") / "execution_boundary.yaml"
    if not json_path.is_file() or not yaml_path.is_file():
        checks["execution_boundary"] = {"status": "FAIL", "detail": "FILE_MISSING"}
    else:
        try:
            import yaml as _yaml
        except ImportError:
            checks["execution_boundary"] = {
                "status": "WARNING", "detail": "PY_YAML_UNAVAILABLE"
            }
        else:
            try:
                json_data = json.loads(json_path.read_text(encoding="utf-8"))
                yaml_data = _yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
                if json_data != yaml_data:
                    differing = sorted(
                        key for key in set(json_data) | set(yaml_data)
                        if json_data.get(key) != yaml_data.get(key)
                    )
                    checks["execution_boundary"] = {
                        "status": "FAIL",
                        "detail": "POLICY_DIVERGENCE:" + ",".join(map(str, differing)),
                    }
                else:
                    checks["execution_boundary"] = {
                        "status": "PASS", "detail": "SEMANTIC_MATCH"
                    }
            except Exception as exc:
                checks["execution_boundary"] = {
                    "status": "FAIL", "detail": "PARSE_ERROR:" + str(exc)[:120]
                }
    checks["profile"] = {
        "status": "PASS"
        if (resource(ROOT, "profile") / "pfc_research_expert.yaml").is_file()
        else "FAIL"
    }
    checks["workflow"] = {
        "status": "PASS"
        if (resource(ROOT, "workflow") / "state_machine.json").is_file()
        else "FAIL",
    }
    try:
        declared_adapters = sorted((load_matrix(ROOT).get("host_adapters") or {}))
    except (OSError, ValueError):
        declared_adapters = sorted(
            path.name
            for path in (ROOT / "host_adapters").iterdir()
            if path.is_dir()
        )
    missing_adapters = [
        name
        for name in declared_adapters
        if not (ROOT / "host_adapters" / name / "adapter.json").is_file()
    ]
    checks["host_adapters"] = {
        "status": "PASS"
        if declared_adapters and not missing_adapters
        else "FAIL",
        "declared": declared_adapters,
        "missing": missing_adapters,
    }
    all_pass = all(
        item.get("status") == "PASS"
        for name, item in checks.items()
        if name != "python_modules" and isinstance(item, dict)
    ) and all(
        item.get("status") == "PASS"
        for item in checks.get("python_modules", {}).values()
        if isinstance(item, dict)
    )
    return {
        "status": "PASS" if all_pass else "FAIL",
        "checks": checks,
    }


def _hook_binding_status() -> dict[str, Any]:
    override = os.environ.get("PFC_HOOK_LAYOUT_ROOT")
    layout_root = Path(override).expanduser().resolve() if override else ROOT.resolve()
    record_path = layout_root / "hooks" / ".pfc_hook_install.json"
    if not record_path.is_file():
        return {
            "status": "NOT_VERIFIED",
            "layout_root": str(layout_root),
            "reason": "materialized hook install record is absent",
        }
    try:
        record = _read(record_path)
        host = os.environ.get("PFC_HOOK_HOST") or str(record.get("host", ""))
        hooks_path = str(ROOT / "hooks")
        if hooks_path not in sys.path:
            sys.path.insert(0, hooks_path)
        import hook_preflight  # noqa: PLC0415

        result = hook_preflight.preflight(layout_root, host)
    except Exception as exc:
        return {
            "status": "FAIL",
            "layout_root": str(layout_root),
            "reason": "%s: %s" % (type(exc).__name__, exc),
        }
    return {
        "status": result.get("status", "FAIL"),
        "host": host,
        "layout_root": str(layout_root),
        "config": result.get("config"),
        "events": [
            {"event": item.get("event"), "status": item.get("status")}
            for item in result.get("events", [])
        ],
        "errors": result.get("errors"),
        "reason": result.get("error"),
    }


def doctor() -> dict[str, Any]:
    capability_checks = {}
    for item in load_capabilities():
        capability_id = str(item.get("capability_id", "<missing>"))
        skill = ROOT / str(item.get("skill", "")) / "SKILL.md"
        missing = sorted(REQUIRED_CAPABILITY_FIELDS - set(item))
        capability_checks[capability_id] = {
            "skill_md": skill.is_file(),
            "skill_path": str(skill),
            "required_fields_complete": not missing,
            "missing_fields": missing,
        }
    registry_issues = validate_capability_registry(_read(resource(ROOT, "capabilities.json")))
    package_checks = {
        "official_manifest": (ROOT / "plugin.json").is_file(),
        "internal_manifest": (ROOT / "manifest.yaml").is_file(),
        "portable_mcp": not mcp_config.validate(ROOT),
        "deployment_profiles": (resource(ROOT, "deployment_profiles.json")).is_file(),
        "version_matrix": (resource(ROOT, "version_matrix.json")).is_file(),
        "evaluation_scenarios": (resource(ROOT, "evaluation") / "scenarios.json").is_file(),
        "fact_sources": (resource(ROOT, "context") / "fact_sources.json").is_file(),
        "legacy_compatibility_manifest": (ROOT / "plugin.yaml").is_file(),
        "skill": (ROOT / "SKILL.md").is_file(),
        "capabilities": (resource(ROOT, "capabilities.json")).is_file(),
        "profile": (resource(ROOT, "profile") / "pfc_research_expert.yaml").is_file(),
        "workflow": (resource(ROOT, "workflow") / "state_machine.json").is_file(),
        "knowledge": (resource(ROOT, "knowledge") / "index.yaml").is_file(),
        "tools_contract": (resource(ROOT, "tools") / "README.md").is_file(),
        "license": (ROOT / "LICENSE").is_file(),
        "codex_adapter": (ROOT / "host_adapters" / "codex" / "adapter.json").is_file(),
        "generic_adapter": (ROOT / "host_adapters" / "generic-mcp" / "adapter.json").is_file(),
    }
    behavior_eval = _behavior_eval_status()
    deployment_boundary = _deployment_boundary_status()
    fact_sources = _fact_source_status()
    install_integrity = _install_integrity_status()
    version_matrix = _version_matrix_status()
    project_roots = project_roots_status(ROOT)
    quality_checks = {
        "behavior_eval_contract": behavior_eval["status"],
        "deployment_boundary": deployment_boundary["status"],
        "fact_sources": fact_sources["status"],
        "installed_tree_integrity": install_integrity["status"],
        "version_matrix": version_matrix["status"],
        "project_roots": project_roots["status"],
    }
    structure_pass = (
        len(capability_checks) == 5
        and all(
            item["skill_md"] and item["required_fields_complete"]
            for item in capability_checks.values()
        )
        and all(package_checks.values())
        and all(
            value in {"PASS", "NOT_APPLICABLE"}
            for value in quality_checks.values()
        )
        and not registry_issues
    )
    acceptance = _acceptance_summary()
    second_host = _second_host_status()
    dependencies = _dependency_status()
    installation = _installation_status()
    hooks = _hook_binding_status()
    acceptance_checks = {
        "package_install": installation["status"],
        "hook_binding": hooks["status"],
        "same_source_chain": acceptance.get("status", "UNKNOWN"),
        "second_host": second_host["status"],
    }
    acceptance_pass = all(value == "PASS" for value in acceptance_checks.values())
    installation_ready = (
        structure_pass
        and dependencies["status"] == "PASS"
        and acceptance_checks["package_install"] == "PASS"
        and acceptance_checks["hook_binding"] == "PASS"
        and acceptance_checks["second_host"] == "PASS"
    )
    if structure_pass and dependencies["status"] == "PASS" and acceptance_pass:
        verification_status = "PASS"
    elif (
        structure_pass
        and dependencies["status"] == "PASS"
        and acceptance_checks["same_source_chain"] in {"NOT_VERIFIED", "NOT_RUN"}
    ):
        verification_status = "NOT_VERIFIED"
    else:
        verification_status = "FAIL"
    return {
        "status": "PASS" if installation_ready else "FAIL",
        "verification_status": verification_status,
        "installation_ready": installation_ready,
        "installation_readiness": {
            "status": "PASS" if installation_ready else "FAIL",
            "scope": "package, dependencies, host install, hook execution, second host",
            "scientific_validation_excluded": True,
        },
        "plugin_root": str(ROOT),
        "package_checks": package_checks,
        "quality_checks": quality_checks,
        "behavior_eval": behavior_eval,
        "deployment_boundary": deployment_boundary,
        "fact_sources": fact_sources,
        "install_integrity": install_integrity,
        "version_matrix": version_matrix,
        "project_roots": project_roots,
        "registry_issues": registry_issues,
        "capability_checks": capability_checks,
        "dependencies": dependencies,
        "acceptance_checks": acceptance_checks,
        "package_install": installation,
        "hook_binding": hooks,
        "same_source_chain": {
            "status": acceptance_checks["same_source_chain"],
            "scope": acceptance.get("scope"),
            "task_id": acceptance.get("task_id"),
            "delivery_manifest_sha256": acceptance.get("delivery_manifest_sha256"),
            "scientific_validation": acceptance.get("scientific_validation", "NOT_VERIFIED"),
            "reason": acceptance.get("reason"),
        },
        "second_host": second_host["status"],
        "second_host_detail": second_host,
        "scientific_validation": acceptance.get("scientific_validation", "NOT_VERIFIED"),
    }


def get_capability(capability_id: str) -> dict[str, Any]:
    capabilities = _capability_map()
    if capability_id not in capabilities:
        raise KeyError(f"Unknown capability: {capability_id}")
    return capabilities[capability_id]


def check_capability(
    capability_id: str,
    operation: str | None = None,
    *,
    host_adapter: str | None = None,
    host_adapter_version: str | None = None,
    dependency_versions: dict[str, str] | None = None,
    skill_versions: dict[str, str] | None = None,
) -> dict[str, Any]:
    capability = get_capability(capability_id)
    operation_supported = None
    if operation is not None:
        operation_supported = operation in capability.get("supported_operations", [])
    compatibility = check_compatibility(
        load_matrix(ROOT),
        host_adapter=host_adapter,
        host_adapter_version=host_adapter_version,
        dependency_versions=dependency_versions,
        skill_versions=skill_versions,
    )
    return {
        "status": (
            "PASS"
            if capability.get("implementation_status") != "NOT_IMPLEMENTED"
            and operation_supported is not False
            and not compatibility["blocked"]
            else "FAIL"
        ),
        "capability": capability,
        "operation": operation,
        "operation_supported": operation_supported,
        "compatibility": compatibility,
    }


def plugin_hash() -> dict[str, Any]:
    digest = hashlib.sha256()
    ignored = {
        ".git",
        "__pycache__",
        "dist",
        ".pytest_cache",
        ".venv",
        "runtime",
    }
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if any(part in ignored for part in relative.parts):
            continue
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return {"sha256": "sha256:" + digest.hexdigest(), "root": str(ROOT)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "status", "list", "hash", "install-status", "dependencies"):
        commands.add_parser(name)
    get = commands.add_parser("get")
    get.add_argument("capability_id")
    check = commands.add_parser("check")
    check.add_argument("capability_id")
    check.add_argument("--operation")
    check.add_argument("--host-adapter")
    check.add_argument("--host-adapter-version")
    check.add_argument("--dependency-version", action="append", default=[])
    check.add_argument("--skill-version", action="append", default=[])
    args = parser.parse_args()

    try:
        if args.command in {"doctor", "status"}:
            result = doctor()
        elif args.command == "list":
            result = {"capabilities": load_capabilities()}
        elif args.command == "hash":
            result = plugin_hash()
        elif args.command == "install-status":
            result = _installation_status()
        elif args.command == "dependencies":
            result = _dependency_status()
        elif args.command == "get":
            result = get_capability(args.capability_id)
        elif args.command == "check":
            dependency_versions = {}
            for item in args.dependency_version:
                name, separator, value = item.partition("=")
                if not separator or not name or not value:
                    raise ValueError("--dependency-version must be NAME=VERSION")
                dependency_versions[name] = value
            skill_versions = {}
            for item in args.skill_version:
                name, separator, value = item.partition("=")
                if not separator or not name or not value:
                    raise ValueError("--skill-version must be NAME=VERSION")
                skill_versions[name] = value
            result = check_capability(
                args.capability_id,
                args.operation,
                host_adapter=args.host_adapter,
                host_adapter_version=args.host_adapter_version,
                dependency_versions=dependency_versions,
                skill_versions=skill_versions,
            )
        else:  # pragma: no cover
            raise KeyError(args.command)
    except (KeyError, OSError, ValueError) as exc:
        result = {"status": "FAIL", "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "doctor":
        ready = bool(result.get("installation_ready", False))
        return 0 if ready else 1
    if args.command == "status":
        return 0 if result.get("verification_status") == "PASS" else 1
    return 0 if result.get("status", "PASS") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
