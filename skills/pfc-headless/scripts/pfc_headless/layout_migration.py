"""Migrate a layout-1 experiment root to the compact layout 2.

Layout 2 keeps five visible roots (cases, runs, deliveries, results, audit) and
one disposable runtime root (.runtime). The migration only moves data; it never
overwrites an existing target and never deletes non-empty legacy directories.
Dry-run is the default.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .common import append_audit, atomic_write_json, read_json, utc_now
from .project import (
    AUDIT_DIR,
    FEEDBACK_DIR,
    INSTANCES_DIR,
    PROJECT_FILE,
    PROJECT_LAYOUT_VERSION,
    RESULTS_DIR,
    RUNTIME_DIR,
)

LEGACY_LAYOUT_VERSION = "1"


def _tree_stats(path: Path) -> dict[str, Any]:
    files = 0
    size = 0
    for item in path.rglob("*"):
        if item.is_file():
            files += 1
            size += item.stat().st_size
    return {"files": files, "bytes": size}


def _empty_dir(path: Path) -> bool:
    try:
        return path.is_dir() and not any(path.iterdir())
    except OSError:
        return False


def plan_layout_migration(project_root: str | Path, *, apply: bool = False) -> dict[str, Any]:
    base = Path(project_root).expanduser().resolve()
    plan: dict[str, Any] = {
        "status": "PLANNED",
        "base": str(base),
        "at": utc_now(),
        "applied": apply,
        "layout_version": PROJECT_LAYOUT_VERSION,
        "moves": [],
        "conflicts": [],
        "removed_empty_dirs": [],
        "legacy_kept": [],
        "blocks": [],
    }
    if not base.is_dir():
        plan["blocks"].append("project root missing")
        plan["status"] = "BLOCKED"
        return plan
    document_path = base / PROJECT_FILE
    document: dict[str, Any] | None = None
    if document_path.is_file():
        try:
            document = read_json(document_path)
        except (OSError, ValueError) as exc:
            plan["blocks"].append(f"project.json unreadable: {exc}")
    if not plan["blocks"]:
        if document is not None and str(document.get("layout_version")) == PROJECT_LAYOUT_VERSION:
            if not (base / "instances").is_dir() and not (base / "analysis").is_dir():
                plan["status"] = "NOOP"
                return plan

    pairs: list[tuple[Path, Path]] = []
    legacy_instances = base / "instances"
    if legacy_instances.is_dir():
        for child in sorted(legacy_instances.iterdir()):
            pairs.append((child, base / INSTANCES_DIR / child.name))
    legacy_feedback = base / "analysis" / "feedback"
    if legacy_feedback.is_dir():
        for child in sorted(legacy_feedback.iterdir()):
            pairs.append((child, base / FEEDBACK_DIR / child.name))
    analysis = base / "analysis"
    if analysis.is_dir():
        for child in sorted(analysis.iterdir()):
            if child.name == "feedback":
                continue
            pairs.append((child, base / RESULTS_DIR / child.name))
    logs = base / "logs"
    if logs.is_dir():
        for child in sorted(logs.iterdir()):
            pairs.append((child, base / RUNTIME_DIR / "logs" / child.name))

    for source, target in pairs:
        if target.exists():
            plan["conflicts"].append(
                {"source": source.relative_to(base).as_posix(), "target": target.relative_to(base).as_posix(),
                 "reason": "TARGET_EXISTS"}
            )
            continue
        stats = _tree_stats(source) if source.is_dir() else {
            "files": 1, "bytes": source.stat().st_size
        }
        plan["moves"].append(
            {
                "source": source.relative_to(base).as_posix(),
                "target": target.relative_to(base).as_posix(),
                "kind": "dir" if source.is_dir() else "file",
                **stats,
            }
        )
        if apply:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))

    # Never guess a run for legacy data roots; keep them and report.
    for name in (
        "data",
        "data/raw",
        "data/processed",
        "data/standardized",
        "results/analysis",
        "results/figures",
        "results/reports",
    ):
        path = base / name
        if path.is_dir() and not _empty_dir(path):
            plan["legacy_kept"].append(name)

    empty_candidates = [
        base / "instances",
        base / "analysis" / "feedback",
        base / "analysis",
        base / "logs",
        base / RUNTIME_DIR / "logs",
    ]
    for name in ("data/raw", "data/processed", "data/standardized", "data"):
        empty_candidates.append(base / name)
    for path in empty_candidates:
        if _empty_dir(path):
            plan["removed_empty_dirs"].append(path.relative_to(base).as_posix())
            if apply:
                try:
                    path.rmdir()
                except OSError:
                    pass

    if apply:
        if document is not None:
            document["layout_version"] = PROJECT_LAYOUT_VERSION
            atomic_write_json(document_path, document)
        audit_root = base / AUDIT_DIR
        audit_root.mkdir(parents=True, exist_ok=True)
        stamp = utc_now().replace(":", "").replace("+", "_")
        manifest_path = audit_root / f"layout_migration_{stamp}.json"
        atomic_write_json(manifest_path, plan)
        append_audit(
            audit_root / "project_audit.jsonl",
            "LAYOUT_MIGRATED",
            moves=len(plan["moves"]),
            conflicts=len(plan["conflicts"]),
            manifest=str(manifest_path),
        )
        plan["manifest"] = str(manifest_path)
        plan["status"] = "APPLIED"
    return plan
