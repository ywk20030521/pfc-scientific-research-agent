#!/usr/bin/env python3
"""Build a lean installable copy of the PFC expert plugin."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from pfc_plugin.layout import resource

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_NAME = "build_manifest.json"
MANIFEST_FIELDS = (
    "schema_version",
    "plugin_id",
    "version",
    "capability_count",
    "file_count",
    "sha256",
)
TOP_LEVEL_FILES = {
    "SKILL.md",
    "plugin.json",
    "manifest.yaml",
    "mcp.json",
    ".mcp.json",
    "plugin.yaml",
    "capabilities.json",
    "deployment_profiles.json",
    "version_matrix.json",
    "CHANGELOG.md",
    "LICENSE",
    "README.md",
    "README.zh-CN.md",
    ".github/CONTRIBUTING.md",
    ".github/CODE_OF_CONDUCT.md",
    ".github/SECURITY.md",
    "docs/guide.md",
    "docs/guide.zh-CN.md",
    "docs/ASK_USER_PANEL.md",
    "docs/tools/README.md",
    "ASK_USER_PANEL.md",
    "pyproject.toml",
    "install.ps1",
    "install.sh",
    "uninstall.ps1",
    "uv.lock",
}
TOP_LEVEL_DIRS = {
    ".workbuddy-plugin",
    "ai.workbuddy",
    "agents",
    "assets",
    "context",
    "evaluation",
    "hooks",
    "host_adapters",
    "knowledge",
    "policies",
    "profile",
    "scripts",
    "tools",
    "verification",
    "workflow",
}
SKILL_FILES = {"SKILL.md", "README.md", "LICENSE", "CHANGELOG.md", "CAPABILITY_MATRIX.md"}
SKILL_DIRS = {"scripts", "references", "assets", "agents", "examples", "schema", "training"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _manifest_from_tree(output: Path) -> dict[str, Any]:
    files = []
    digest = hashlib.sha256()
    for path in sorted(
        output.rglob("*"),
        key=lambda item: item.relative_to(output).as_posix(),
    ):
        if not path.is_file() or path.name == MANIFEST_NAME:
            continue
        relative = path.relative_to(output).as_posix()
        file_hash = _sha256(path)
        files.append(
            {
                "path": relative,
                "size_bytes": path.stat().st_size,
                "sha256": file_hash,
            }
        )
        digest.update(relative.encode("utf-8"))
        digest.update(bytes.fromhex(file_hash))
    capabilities = json.loads(
        (output / "capabilities.json").read_text(encoding="utf-8")
    )["capabilities"]
    version = "1.0.0"
    plugin_manifest = output / "plugin.json"
    if plugin_manifest.is_file():
        try:
            version = str(
                json.loads(plugin_manifest.read_text(encoding="utf-8"))["version"]
            )
        except (OSError, KeyError, json.JSONDecodeError):
            pass
    return {
        "schema_version": "1.0.0",
        "plugin_id": "pfc.scientific_research",
        "version": version,
        "capability_count": len(capabilities),
        "file_count": len(files),
        "sha256": "sha256:" + digest.hexdigest(),
        "files": files,
    }


def _manifest_text(manifest: Mapping[str, Any]) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"


def _write_manifest(path: Path, manifest: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_manifest_text(manifest), encoding="utf-8", newline="\n")


def _entry_paths(
    manifest: Mapping[str, Any],
) -> tuple[dict[str, Mapping[str, Any]], list[str]]:
    entries: dict[str, Mapping[str, Any]] = {}
    duplicates: list[str] = []
    files = manifest.get("files")
    if not isinstance(files, list):
        return entries, ["<files>"]
    for entry in files:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("path"), str):
            continue
        path = entry["path"]
        if path in entries:
            duplicates.append(path)
            continue
        entries[path] = entry
    return entries, duplicates


def compare_manifests(
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
) -> dict[str, Any]:
    """Return a deterministic, file-level comparison of two manifests."""
    top_level = {
        key: {"expected": expected.get(key), "actual": actual.get(key)}
        for key in sorted(set(MANIFEST_FIELDS) | set(expected) | set(actual))
        if key != "files" and expected.get(key) != actual.get(key)
    }
    expected_entries, expected_duplicates = _entry_paths(expected)
    actual_entries, actual_duplicates = _entry_paths(actual)
    expected_paths = list(expected_entries)
    actual_paths = list(actual_entries)
    missing_from_actual = sorted(set(expected_entries) - set(actual_entries))
    extra_in_actual = sorted(set(actual_entries) - set(expected_entries))
    size_changes = []
    sha256_changes = []
    for path in sorted(set(expected_entries) & set(actual_entries)):
        expected_entry = expected_entries[path]
        actual_entry = actual_entries[path]
        if expected_entry.get("size_bytes") != actual_entry.get("size_bytes"):
            size_changes.append(
                {
                    "path": path,
                    "expected": expected_entry.get("size_bytes"),
                    "actual": actual_entry.get("size_bytes"),
                }
            )
        if expected_entry.get("sha256") != actual_entry.get("sha256"):
            sha256_changes.append(
                {
                    "path": path,
                    "expected": expected_entry.get("sha256"),
                    "actual": actual_entry.get("sha256"),
                }
            )
    order_matches = expected_paths == actual_paths
    issues = {
        "top_level": top_level,
        "missing_from_actual": missing_from_actual,
        "extra_in_actual": extra_in_actual,
        "size_changes": size_changes,
        "sha256_changes": sha256_changes,
        "duplicate_expected_paths": expected_duplicates,
        "duplicate_actual_paths": actual_duplicates,
        "order_matches": order_matches,
    }
    failed = any(
        (
            top_level,
            missing_from_actual,
            extra_in_actual,
            size_changes,
            sha256_changes,
            expected_duplicates,
            actual_duplicates,
            not order_matches,
        )
    )
    return {
        "status": "PASS" if not failed else "FAIL",
        "expected_file_count": len(expected_entries),
        "actual_file_count": len(actual_entries),
        "differences": issues,
    }


def verify_distribution(
    output: Path,
    expected_manifest: Path = ROOT / MANIFEST_NAME,
) -> dict[str, Any]:
    """Verify a built package against its own and the committed manifests."""
    output = output.resolve()
    packaged_manifest_path = output / MANIFEST_NAME
    if not packaged_manifest_path.is_file():
        return {
            "status": "FAIL",
            "error": f"packaged manifest not found: {packaged_manifest_path}",
        }
    if not expected_manifest.is_file():
        return {
            "status": "FAIL",
            "error": f"expected manifest not found: {expected_manifest}",
        }
    committed = json.loads(expected_manifest.read_text(encoding="utf-8"))
    packaged = json.loads(packaged_manifest_path.read_text(encoding="utf-8"))
    rebuilt_from_tree = _manifest_from_tree(output)
    committed_check = compare_manifests(committed, rebuilt_from_tree)
    packaged_check = compare_manifests(packaged, rebuilt_from_tree)
    manifest_pair_check = compare_manifests(committed, packaged)
    passed = all(
        check["status"] == "PASS"
        for check in (committed_check, packaged_check, manifest_pair_check)
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "output": str(output),
        "expected_manifest": str(expected_manifest.resolve()),
        "committed_vs_tree": committed_check,
        "packaged_vs_tree": packaged_check,
        "committed_vs_packaged": manifest_pair_check,
    }


BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".npz", ".sav",
    ".p3sav", ".pyc", ".pdf", ".sqlite",
}


def _copy_file(source: Path, target: Path) -> None:
    """Copy a package file, normalizing text to canonical LF content."""
    source = Path(source)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in BINARY_SUFFIXES:
        shutil.copy2(source, target)
        return
    try:
        text = source.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        shutil.copy2(source, target)
        return
    target.write_text(text, encoding="utf-8", newline="\n")
    shutil.copystat(source, target)


def _copy_tree(source: Path, target: Path) -> None:
    if not source.exists():
        return
    shutil.copytree(
        source,
        target,
        dirs_exist_ok=True,
        copy_function=_copy_file,
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            "*.bak",
            ".pytest_cache",
            "acceptance",
            "evaluation",
            ".workbuddy-plugin",
            "ai.workbuddy",
            "reports",
            "archive",
            "final_audit.json",
            "tests",
            "dist",
            ".venv",
            "runtime",
        ),
    )


def _skill_files(skill: Path) -> Iterable[Path]:
    for name in SKILL_FILES:
        path = skill / name
        if path.is_file():
            yield path
    for directory in SKILL_DIRS:
        root = skill / directory
        if root.is_dir():
            for path in root.rglob("*"):
                if not path.is_file():
                    continue
                if any(part in {"__pycache__", ".pytest_cache", ".venv"} for part in path.parts):
                    continue
                if path.suffix == ".pyc":
                    continue
                yield path


def build(output: Path) -> dict:
    output = output.resolve()
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)

    for name in TOP_LEVEL_FILES:
        source = resource(ROOT, name)
        if source.is_file():
            target = output / name
            _copy_file(source, target)
            # These entrypoints refer to the config files flattened below.
            if name in {"plugin.yaml", "manifest.yaml", "SKILL.md", "deployment_profiles.json"}:
                text = target.read_text(encoding="utf-8")
                text = re.sub(r'(?<=[ "`])config/', "", text)
                target.write_text(text, encoding="utf-8", newline="\n")
    for name in TOP_LEVEL_DIRS:
        _copy_tree(resource(ROOT, name), output / name)

    skills_source = ROOT / "skills"
    for skill in sorted(path for path in skills_source.iterdir() if path.is_dir()):
        for source in _skill_files(skill):
            if not source.is_file():
                continue
            relative = source.relative_to(skills_source)
            _copy_file(source, output / "skills" / relative)

    acceptance_candidates = [
        resource(ROOT, "acceptance") / "same_source_acceptance.json",
        resource(ROOT, "acceptance") / "gateway_live_20261129" / "acceptance_summary.json",
        resource(ROOT, "acceptance") / "uniaxial_20261129" / "acceptance_summary_03_live.json",
    ]
    acceptance = next(
        (path for path in acceptance_candidates if path.is_file()),
        acceptance_candidates[-1],
    )
    if acceptance.is_file():
        _copy_file(acceptance, output / "verification" / "same_source_acceptance.json")
    for name in (
        "generic_host_smoke.json",
        "official_install_report.json",
        "it_layer_verification.json",
    ):
        evidence = resource(ROOT, "acceptance") / name
        if evidence.is_file():
            _copy_file(evidence, output / "verification" / name)
    verification_note = output / "verification" / "README.md"
    verification_note.parent.mkdir(parents=True, exist_ok=True)
    verification_note.write_text(
        "# Verification summary\n\n"
        "The packaged JSON records a technical same-source chain only. "
        "Raw acceptance runs and development reports are intentionally excluded. "
        "Scientific validation remains `NOT_VERIFIED`.\n",
        encoding="utf-8",
        newline="\n",
    )

    manifest = _manifest_from_tree(output)
    _write_manifest(output / MANIFEST_NAME, manifest)
    return manifest


def _print_verification(report: Mapping[str, Any]) -> None:
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("status") == "PASS":
        return
    for comparison_name in ("committed_vs_tree", "packaged_vs_tree"):
        comparison = report.get(comparison_name)
        if not isinstance(comparison, Mapping):
            continue
        differences = comparison.get("differences")
        if not isinstance(differences, Mapping):
            continue
        for key in ("missing_from_actual", "extra_in_actual"):
            for path in differences.get(key, []):
                print(f"{comparison_name}: {key}: {path}")
        for key in ("size_changes", "sha256_changes"):
            for change in differences.get(key, []):
                print(
                    f"{comparison_name}: {key}: {change['path']} "
                    f"(expected={change['expected']}, actual={change['actual']})"
                )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT / "dist" / "pfc-expert-plugin"))
    parser.add_argument("--manifest", default=str(ROOT / MANIFEST_NAME))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-manifest",
        action="store_true",
        help="Build in a temporary directory and verify without changing repository files.",
    )
    mode.add_argument(
        "--verify-output",
        metavar="PATH",
        help="Verify an existing package and do not modify it.",
    )
    mode.add_argument(
        "--update-manifest",
        action="store_true",
        help="Explicitly update the committed manifest after building.",
    )
    args = parser.parse_args()
    manifest_path = Path(args.manifest).resolve()
    if args.check_manifest:
        with tempfile.TemporaryDirectory(prefix="pfc-manifest-check-") as temporary:
            output = Path(temporary) / "pfc-expert-plugin"
            build(output)
            report = verify_distribution(output, manifest_path)
        _print_verification(report)
        return 0 if report["status"] == "PASS" else 1
    if args.verify_output:
        report = verify_distribution(Path(args.verify_output), manifest_path)
        _print_verification(report)
        return 0 if report["status"] == "PASS" else 1

    result = build(Path(args.output))
    if args.update_manifest:
        _write_manifest(manifest_path, result)
    print(json.dumps({
        "output": str(Path(args.output).resolve()),
        "manifest": str(manifest_path) if args.update_manifest else None,
        "capability_count": result["capability_count"],
        "file_count": result["file_count"],
        "sha256": result["sha256"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
