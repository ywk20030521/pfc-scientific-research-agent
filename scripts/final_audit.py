#!/usr/bin/env python3
"""Reproducible final audit for the installed PFC Agent Plugin."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil

from pfc_plugin.layout import resource

from pfc_plugin.installation import discover_installation, matching_record
from pfc_plugin.install_manifest import verify_install_manifest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ID = "pfc-scientific-research-agent@pfc-local"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _verify_build_manifest(root: Path) -> dict[str, Any]:
    manifest = _read(root / "build_manifest.json")
    errors: list[str] = []
    digest = hashlib.sha256()
    for item in manifest.get("files", []):
        path = root / str(item["path"])
        if not path.is_file():
            errors.append(f"missing:{item['path']}")
            continue
        if path.stat().st_size != int(item["size_bytes"]):
            errors.append(f"size:{item['path']}")
        actual = _sha256(path)
        if actual != item["sha256"]:
            errors.append(f"sha256:{item['path']}")
        digest.update(str(item["path"]).encode("utf-8"))
        digest.update(bytes.fromhex(actual))
    calculated = "sha256:" + digest.hexdigest()
    if calculated != manifest.get("sha256"):
        errors.append("aggregate_sha256")
    return {
        "status": "PASS" if not errors else "FAIL",
        "file_count": len(manifest.get("files", [])),
        "declared_sha256": manifest.get("sha256"),
        "calculated_sha256": calculated,
        "errors": errors,
    }


def _compare_trees(source: Path, target: Path) -> dict[str, Any]:
    ignored_parts = {"__pycache__", ".pytest_cache", ".venv"}
    generated_bindings = {
        ".workbuddy-plugin/plugin.json",
        "hooks/hooks.json",
        "hooks/.pfc_hook_install.json",
        "install_manifest.json",
        "mcp.json",
        "verification/README.md",
        "verification/workbuddy_hook_install.json",
    }

    def included(path: Path, root: Path) -> bool:
        relative = path.relative_to(root)
        return (
            relative.as_posix() not in generated_bindings
            and not any(part in ignored_parts for part in relative.parts)
            and path.suffix != ".pyc"
        )

    source_files = {
        path.relative_to(source).as_posix(): path
        for path in source.rglob("*")
        if path.is_file() and included(path, source)
    }
    target_files = {
        path.relative_to(target).as_posix(): path
        for path in target.rglob("*")
        if path.is_file() and included(path, target)
    }
    missing = sorted(set(source_files) - set(target_files))
    extra = sorted(set(target_files) - set(source_files))
    changed = sorted(
        name
        for name in set(source_files) & set(target_files)
        if _sha256(source_files[name]) != _sha256(target_files[name])
    )
    return {
        "status": "PASS" if not (missing or extra or changed) else "FAIL",
        "missing": missing[:20],
        "extra": extra[:20],
        "changed": changed[:20],
        "file_count": len(source_files),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed", required=True)
    parser.add_argument(
        "--host",
        default="auto",
        choices=["auto", "codex", "workbuddy", "filesystem"],
    )
    parser.add_argument(
        "--output",
        default=str(resource(ROOT, "acceptance") / "final_audit.json"),
    )
    args = parser.parse_args()
    dist = ROOT / "dist" / "pfc-expert-plugin"
    installed = Path(args.installed).resolve()

    installation = discover_installation(
        host=args.host,
        explicit_root=installed if args.host == "filesystem" else None,
    )
    installation_record = matching_record(installation, installed)
    installed_records = [installation_record] if installation_record else []
    source_version = str(_read(ROOT / "plugin.json").get("version") or "")
    installed_version = ""
    if installation_record:
        installed_version = str(
            installation_record.get("manifest_version")
            or installation_record.get("version")
            or ""
        )
    version_match = bool(installed_version and installed_version == source_version)

    env = os.environ.copy()
    env["PFC_PLUGIN_PYTHON"] = sys.executable
    doctor = subprocess.run(
        [sys.executable, str(installed / "scripts" / "plugin_status.py"), "doctor"],
        cwd=str(installed),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    doctor_result = json.loads(doctor.stdout) if doctor.stdout.strip() else {}

    verification_root = ROOT / "verification"
    acceptance = _read(verification_root / "same_source_acceptance.json")
    it_evidence = _read(verification_root / "it_layer_verification.json")
    generic_host = _read(verification_root / "generic_host_smoke.json")
    install_report = _read(verification_root / "official_install_report.json")

    stale_tokens = [
        "calrun_ucs_20261129_02",
        "calresult_ucs_20261129_02",
        "pfc_ucs_20261129_re",
    ]
    stale_hits: list[str] = []
    for path in (
        ROOT / "scripts" / "cv_inspect.py",
        ROOT / "scripts" / "re_register.py",
        resource(ROOT, "acceptance") / "gateway_live_20261129" / "cv_result.json",
        resource(ROOT, "acceptance") / "gateway_live_20261129" / "research_summary.json",
    ):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        stale_hits.extend(f"{path.name}:{token}" for token in stale_tokens if token in text)

    gateway_processes = []
    for process in psutil.process_iter(["pid", "cmdline"]):
        try:
            command = " ".join(process.info.get("cmdline") or [])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if "pfc_gateway.py" in command:
            gateway_processes.append({"pid": process.info["pid"], "command": command})

    results = {
        "official_install": {
            "status": (
                "PASS"
                if installation.get("status") == "PASS" and len(installed_records) == 1
                and version_match
                else "FAIL"
            ),
            "discovery_mode": installation.get("mode"),
            "records": installed_records,
            "source_version": source_version,
            "installed_version": installed_version,
            "version_match": version_match,
            "reason": installation.get("reason"),
        },
        "doctor": {
            "status": "PASS" if doctor.returncode == 0 and doctor_result.get("installation_ready") is True else "FAIL",
            "returncode": doctor.returncode,
            "stderr": doctor.stderr.strip(),
            "result": doctor_result,
        },
        "build_manifest": _verify_build_manifest(dist),
        "installed_tree": _compare_trees(dist, installed),
        "install_manifest": verify_install_manifest(installed),
        "technical_chain": {
            "status": acceptance.get("status"),
            "task_id": acceptance.get("task_id"),
            "manifest_sha256": acceptance.get("delivery_manifest_sha256"),
            "workflow_final_state": acceptance.get("workflow_final_state"),
            "scientific_validation": acceptance.get("scientific_validation"),
        },
        "it_layer": {
            "status": it_evidence.get("status"),
            "orchestrator_capability": it_evidence.get("orchestrator_capability"),
            "stage_owner": it_evidence.get("workflow_stage_owner"),
        },
        "second_host": {
            "status": generic_host.get("status"),
            "host_adapter": generic_host.get("host_adapter"),
            "skill_resource_count": generic_host.get("skill_resource_count"),
            "capability_get_id": generic_host.get("capability_get_id"),
            "it_stage_owner": generic_host.get("it_stage_owner"),
        },
        "install_report": install_report,
        "stale_identifier_hits": stale_hits,
        "running_plugin_gateway_processes": gateway_processes,
    }
    installation_checks = [
        results["official_install"]["status"],
        results["doctor"]["status"],
        results["build_manifest"]["status"],
        results["installed_tree"]["status"],
        (
            results["install_manifest"]["status"]
            if results["install_manifest"]["status"] != "NOT_RUN"
            else "PASS"
        ),
        results["second_host"]["status"],
    ]
    technical_verified = (
        results["technical_chain"]["status"] == "PASS"
        and results["it_layer"]["status"] == "PASS"
    )
    installation_status = "PASS" if all(
        value == "PASS" for value in installation_checks
    ) else "FAIL"
    report = {
        "schema_version": "1.0.0",
        "status": installation_status,
        "scope": "INSTALLATION_READINESS_AND_PACKAGE_INTEGRITY",
        "verification_status": (
            "TECHNICAL_VERIFIED_SCIENTIFIC_NOT_VERIFIED"
            if technical_verified and acceptance.get("scientific_validation") == "NOT_VERIFIED"
            else "TECHNICAL_VERIFIED"
            if technical_verified
            else "NOT_VERIFIED"
        ),
        "plugin_id": PLUGIN_ID,
        "installed_path": str(installed),
        "checks": results,
        "scientific_validation": "NOT_VERIFIED",
        "formal_findings": "NOT_IMPLEMENTED",
        "viewer_browser_acceptance": "NOT_VERIFIED",
        "stale_identifier_hits": stale_hits,
        "running_plugin_gateway_processes": gateway_processes,
    }
    output = Path(args.output)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if installation_status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
