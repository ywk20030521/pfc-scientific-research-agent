#!/usr/bin/env python3
"""Build a lean installable copy of the PFC expert plugin."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
TOP_LEVEL_FILES = {
    "SKILL.md",
    "plugin.json",
    "manifest.yaml",
    "mcp.json",
    "plugin.yaml",
    "capabilities.json",
    "deployment_profiles.json",
    "CHANGELOG.md",
    "LICENSE",
    "README.md",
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


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _copy_tree(source: Path, target: Path) -> None:
    if not source.exists():
        return
    shutil.copytree(
        source,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            "*.bak",
            ".pytest_cache",
            "acceptance",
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
        source = ROOT / name
        if source.is_file():
            _copy_file(source, output / name)
    for name in TOP_LEVEL_DIRS:
        _copy_tree(ROOT / name, output / name)

    skills_source = ROOT / "skills"
    for skill in sorted(path for path in skills_source.iterdir() if path.is_dir()):
        for source in _skill_files(skill):
            if not source.is_file():
                continue
            relative = source.relative_to(skills_source)
            _copy_file(source, output / "skills" / relative)

    acceptance_candidates = [
        ROOT / "acceptance" / "same_source_acceptance.json",
        ROOT / "acceptance" / "gateway_live_20261129" / "acceptance_summary.json",
        ROOT / "acceptance" / "uniaxial_20261129" / "acceptance_summary_03_live.json",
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
        evidence = ROOT / "acceptance" / name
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

    files = []
    digest = hashlib.sha256()
    for path in sorted(
        output.rglob("*"),
        key=lambda item: item.relative_to(output).as_posix(),
    ):
        if not path.is_file() or path.name == "build_manifest.json":
            continue
        relative = path.relative_to(output).as_posix()
        file_hash = _sha256(path)
        files.append({"path": relative, "size_bytes": path.stat().st_size, "sha256": file_hash})
        digest.update(relative.encode("utf-8"))
        digest.update(bytes.fromhex(file_hash))
    manifest = {
        "schema_version": "1.0.0",
        "plugin_id": "pfc.scientific_research",
        "version": "1.0.0",
        "capability_count": len(
            json.loads((output / "capabilities.json").read_text(encoding="utf-8"))["capabilities"]
        ),
        "file_count": len(files),
        "sha256": "sha256:" + digest.hexdigest(),
        "files": files,
    }
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (output / "build_manifest.json").write_text(
        manifest_text,
        encoding="utf-8",
        newline="\n",
    )
    if output == (ROOT / "dist" / "pfc-expert-plugin").resolve():
        (ROOT / "build_manifest.json").write_text(
            manifest_text,
            encoding="utf-8",
            newline="\n",
        )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT / "dist" / "pfc-expert-plugin"))
    args = parser.parse_args()
    result = build(Path(args.output))
    print(json.dumps({
        "output": str(Path(args.output).resolve()),
        "capability_count": result["capability_count"],
        "file_count": result["file_count"],
        "sha256": result["sha256"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
