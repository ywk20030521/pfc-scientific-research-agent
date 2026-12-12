"""Post-experiment retention: keep validated deliverables, remove residue.

The close step only removes data that is reproducible from a validated
standardized delivery, plus runtime residue. It never removes deliveries,
final analysis reports/figures, audit ledgers or the input/metadata evidence of
a validated run, and it plans before it deletes.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .common import append_audit, atomic_write_json, read_json, sha256_file, utc_now
from .connection_cleanup import cleanup_project_connections
from .instance import list_instances
from .project import (
    AUDIT_DIR,
    INSTANCES_DIR,
    LEGACY_INSTANCES_DIR,
    RESULTS_DIR,
    RUNS_DIR,
    Project,
)


def _entries(path: Path, base: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    items = [path] if path.is_file() else sorted(path.rglob("*"))
    for item in items:
        if not item.is_file():
            continue
        entries.append(
            {
                "path": item.relative_to(base).as_posix(),
                "size_bytes": item.stat().st_size,
                "sha256": "sha256:" + sha256_file(item),
            }
        )
    return entries


def _removal(path: Path, base: Path, kind: str, reason: str) -> dict[str, Any]:
    entries = _entries(path, base)
    return {
        "path": path.relative_to(base).as_posix(),
        "kind": kind,
        "reason": reason,
        "files": len(entries),
        "bytes": sum(item["size_bytes"] for item in entries),
        "entries": entries,
    }


def _validated(record: dict[str, Any], project: Project) -> bool:
    finalization = record.get("finalization") or {}
    if finalization.get("status") != "VALIDATED":
        return False
    relative = str(record.get("output_path") or "")
    if not relative:
        return False
    return (project.root / relative / "delivery_manifest.json").is_file()


def _remove(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def plan_experiment_cleanup(
    project: Project,
    *,
    apply: bool = False,
    run_ids: list[str] | None = None,
    retire_unfinalized: bool = False,
    drop_analysis_intermediates: bool = False,
    drop_model_save: bool = False,
) -> dict[str, Any]:
    """Plan (or apply) the final cleanup of one experiment project."""
    selected = {str(item) for item in run_ids or []}
    root = project.root
    removals: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    for metadata in sorted((root / RUNS_DIR).glob("*/metadata/run.json")):
        record = read_json(metadata)
        run_id = str(record.get("run_id") or metadata.parents[1].name)
        if selected and run_id not in selected:
            continue
        run_root = metadata.parents[1]
        if _validated(record, project):
            raw = run_root / "data" / "raw"
            if raw.is_dir():
                removals.append(
                    _removal(raw, root, "run_raw", "validated delivery supersedes raw capture")
                )
            if drop_analysis_intermediates:
                for analysis_root in (root / RESULTS_DIR / run_id, root / "analysis" / run_id):
                    if not analysis_root.is_dir():
                        continue
                    for name in ("analysis_arrays.npz",):
                        for match in analysis_root.rglob(name):
                            removals.append(
                                _removal(match, root, "analysis_array", "derived intermediate")
                            )
                    viewer = analysis_root / "04_viewer" / "data"
                    if viewer.is_dir():
                        removals.append(
                            _removal(viewer, root, "viewer_data", "regenerable viewer payload")
                        )
            kept.append(
                {
                    "run_id": run_id,
                    "delivery": str(record.get("output_path") or ""),
                    "run_evidence": str(run_root.relative_to(root)),
                }
            )
            continue
        if not retire_unfinalized:
            kept.append({"run_id": run_id, "reason": "NOT_VALIDATED"})
            continue
        if str(record.get("output_path") or "") and (
            root / str(record["output_path"]) / "delivery_manifest.json"
        ).is_file():
            kept.append({"run_id": run_id, "reason": "VALID_DELIVERY_WITHOUT_FINALIZATION"})
            continue
        removals.append(
            _removal(run_root, root, "unfinalized_run", "no validated delivery")
        )

    failed_root = root / "failed_deliveries"
    if retire_unfinalized and failed_root.is_dir():
        for child in sorted(failed_root.iterdir()):
            removals.append(
                _removal(child, root, "failed_delivery", "failed finalization")
            )

    if drop_model_save:
        for record in list_instances(project):
            instance_id = str(record.get("instance_id"))
            if record.get("state") not in {"STOPPED", "ABSENT", "FAILED"}:
                blocked.append(
                    {
                        "instance_id": instance_id,
                        "reason": "NOT_STOPPED",
                        "state": record.get("state"),
                    }
                )
                continue
            for folder_name in (INSTANCES_DIR, LEGACY_INSTANCES_DIR):
                folder = root / folder_name / instance_id / ".pfc-console"
                if not folder.is_dir():
                    continue
                for model in sorted(folder.glob("*.sav")):
                    removals.append(
                        _removal(model, root, "model_save", "final model save not needed")
                    )

    totals = {
        "files": sum(item["files"] for item in removals),
        "bytes": sum(item["bytes"] for item in removals),
    }
    plan: dict[str, Any] = {
        "status": "PLANNED" if not apply else "APPLIED",
        "project": str(root),
        "at": utc_now(),
        "applied": apply,
        "removals": removals,
        "kept": kept,
        "blocked": blocked,
        "totals": totals,
        "instances": None,
    }

    if not apply:
        return plan

    for item in removals:
        target = root / item["path"]
        if target.exists():
            _remove(target)
    plan["instances"] = cleanup_project_connections(project)

    audit_root = root / AUDIT_DIR
    audit_root.mkdir(parents=True, exist_ok=True)
    stamp = utc_now().replace(":", "").replace("+", "_")
    manifest = audit_root / f"retention_{stamp}.json"
    atomic_write_json(manifest, plan)
    append_audit(
        audit_root / "project_audit.jsonl",
        "EXPERIMENT_CLEANED",
        removals=len(removals),
        files=totals["files"],
        bytes=totals["bytes"],
        manifest=str(manifest),
    )
    plan["manifest"] = str(manifest)
    return plan
