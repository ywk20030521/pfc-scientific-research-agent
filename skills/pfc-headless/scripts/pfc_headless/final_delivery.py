"""Experiment-cycle final delivery: standard result framework + temp cleanup.

At the end of a simulation experiment cycle (wired to bridge cleanup), the plugin
must leave a *standard* result set and remove transient files, not "keep
everything". This module:

1. build_final_delivery() -- creates a read-only INDEX (not data copies) that
   references the two authoritative sources:
     - HL standardized experiment root   pfc.standardized-experiment@1.0.0
     - SV P4 analysis root                (figures/reports/conclusion)
   and the workflow's P4 seven artifacts, with hashes/sizes and explicit gaps.
   Ownership stays put: HL manages its delivery tree, SV its analysis tree.
2. plan_workspace_cleanup() -- a whitelist-driven cleanup plan for transient
   files (mcp_evidence_*, live_status, task dumps, intermediate jsonl, logs,
   proposal scratch files...). It NEVER deletes anything in the keep set.
   Deletion is opt-in via apply=True and is idempotent + audited.

Design: whitelist KEEP, delete everything else (not a blacklist cherry-pick),
so new/unknown temp files are also removed. Safety: explicit roots, no symlink
traversal, no deletion outside the configured workspace.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .common import append_audit, read_json, utc_now


def discover_workflow_dir(plugin_root: Path | None = None) -> Path | None:
    """Resolve the active workflow dir from env override or plugin pointer.

    Mirrors hooks/_host.py resolution without importing hooks (kept dependency
    free and independent of host). Returns None if no valid dir is found.
    """
    import os
    env = os.environ.get("PFC_WORKFLOW_DIR")
    candidates: list[Path] = []
    if env:
        candidates.append(Path(env).expanduser())
    if plugin_root is None:
        # scripts/pfc_headless/final_delivery.py -> plugin root is 5 levels up:
        # pfc_headless(0) -> scripts(1) -> pfc-headless(2) -> skills(3) -> plugin(4)
        plugin_root = Path(__file__).resolve().parents[4]
    ref = Path(plugin_root) / ".pfc_workflow_ref.json"
    if ref.is_file():
        try:
            candidates.append(Path(str(read_json(ref).get("workflow_dir", ""))).expanduser())
        except (OSError, ValueError, TypeError):
            pass
    for c in candidates:
        if (c / "state" / "workflow.json").is_file() and (c / "driver.py").is_file():
            return c.resolve()
    return None


P4_ARTIFACTS = (
    "processed_data", "analysis_config", "analysis_results",
    "comparison_report", "figure_manifest", "analysis_report", "research_conclusion",
)

# SV output names that satisfy a P4 contract artifact.
P4_ARTIFACT_ALIASES = {
    "processed_data": ("03_analysis",),
    "analysis_config": ("03_analysis/chart_decisions.json",),
    "analysis_results": ("03_analysis/analysis.json",),
    "figure_manifest": (
        "06_publication_figures/figure_plan.json",
        "06_publication_figures/rendered",
    ),
    "analysis_report": ("report/experiment_report.md",),
}

FINAL_DIR = "final_delivery"
MANIFEST_NAME = "delivery_manifest.json"

# Files/dirs that are NEVER removed by workspace cleanup.
KEEP_NAMES = (
    "state",                      # workflow.json + ledgers + archived states
    "final_delivery",
    "artifacts",                  # stage artifacts (evidence); pruned selectively
    "projects",                   # PFC project roots (models, audits)
    "driver.py",
    "workflow_summary.json",
)
# Inside artifacts/, keep these basename patterns (scientific evidence).
KEEP_ARTIFACT_STEMS = (
    "research_brief", "experiment_design", "experiment_matrix", "variable_schema",
    "measurement_plan", "parameter_register", "calibration_plan", "calibration_matrix",
    "calibration_results", "calibrated_parameters", "simulation_config",
    "simulation_status", "simulation_log", "checkpoint_manifest", "anomaly_records",
    "execution_report", "raw_data_manifest", "processed_data", "analysis_config",
    "analysis_results", "comparison_report", "figure_manifest", "analysis_report",
    "research_conclusion",
)
# Transient basename prefixes/patterns safe to delete outside the keep set.
TRANSIENT_HINTS = (
    "mcp_evidence", "mcp_exec", "mcp_list", "live_status", "task_", "verify_",
    "30mpa_failure", "gw_calibration", "cv_result", "calibration_diagnosis",
    "p1_ids", "p2_ids", "p2_approval", "p3_auth", "p3_resume_auth", "p3_stop_auth",
    "p4_plot_auth", "p4_plot_decision", "slope_p2", "slope_p3", "slope_stop",
    "slope_resume", "_prop", "hook_fired", "prompt_gate", "stop_guard",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _index_path(path: Path, base: Path) -> dict[str, Any]:
    try:
        rel = str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        rel = str(path)
    rec: dict[str, Any] = {"path": rel}
    if path.is_file():
        rec.update({"size": path.stat().st_size, "sha256": _sha256(path)})
    elif path.is_dir():
        rec.update({"type": "directory", "files": sum(1 for p in path.rglob("*") if p.is_file())})
    return rec


def build_final_delivery(
    *,
    workflow_dir: Path,
    project_dir: Path | None = None,
    hl_delivery_root: Path | None = None,
    sv_analysis_root: Path | None = None,
    task_id: str = "",
    stage_status: dict[str, str] | None = None,
    resource_disposition: dict[str, Any] | None = None,
    resource_record: str | None = None,
) -> dict[str, Any]:
    """Create a final_delivery index under workflow_dir (never copies data)."""
    root = Path(workflow_dir) / FINAL_DIR
    root.mkdir(parents=True, exist_ok=True)
    captured: list[dict[str, Any]] = []
    gaps: list[str] = []

    # HL standardized experiment root (data evidence, owned by HL).
    if hl_delivery_root and Path(hl_delivery_root).is_dir():
        captured.append({
            "source": "HL", "contract": "pfc.standardized-experiment@1.0.0",
            **_index_path(Path(hl_delivery_root), Path(workflow_dir)),
        })
    else:
        gaps.append("HL standardized delivery root NOT_CAPTURED")

    # SV analysis root (figures/reports/conclusion, owned by SV).
    if sv_analysis_root and Path(sv_analysis_root).is_dir():
        captured.append({
            "source": "SV", "contract": "sv-analysis@1.0.0",
            **_index_path(Path(sv_analysis_root), Path(workflow_dir)),
        })
    else:
        gaps.append("SV analysis root NOT_CAPTURED")

    # P4 seven artifacts from the workflow artifacts tree.  SV names its outputs
    # differently from the P4 contract, so resolve the documented equivalents
    # before declaring a gap.
    art_root = Path(workflow_dir) / "artifacts"
    for name in P4_ARTIFACTS:
        matches = sorted(art_root.rglob(name)) if art_root.is_dir() else []
        if matches:
            captured.append({
                "source": "WORKFLOW", "artifact": name,
                "refs": [_index_path(m, Path(workflow_dir)) for m in matches[:20]],
            })
            continue
        refs: list[dict[str, Any]] = []
        if sv_analysis_root:
            for relative in P4_ARTIFACT_ALIASES.get(name, ()):
                candidate = Path(sv_analysis_root) / relative
                if candidate.exists():
                    refs.append(_index_path(candidate, Path(workflow_dir)))
        if refs:
            captured.append({
                "source": "SV", "artifact": name,
                "refs": refs,
                "note": "Resolved from the SV analysis root equivalent.",
            })
        else:
            gaps.append("P4 artifact %s NOT_CAPTURED" % name)

    manifest = {
        "schema_version": "1.0.0",
        "contract": "pfc.final-delivery@1.0.0",
        "task_id": task_id,
        "generated_utc": utc_now(),
        "stage_status": stage_status or {},
        "ownership": "index only; HL/SV/source trees unchanged (reference, not copy)",
        "captured": captured,
        "gaps": gaps,
        "completeness": "COMPLETE" if not gaps else "PARTIAL",
        "verification": "NOT_VERIFIED",  # packaging is not scientific validation
        "note": "Final result framework. Gaps are explicit, never zero-filled.",
    }
    if isinstance(resource_disposition, dict):
        disposed = dict(resource_disposition)
        if resource_record and not disposed.get("record"):
            disposed["record"] = str(resource_record)
        manifest["resource_disposition"] = disposed
    (root / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


def plan_workspace_cleanup(
    workflow_dir: Path,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Whitelist-driven cleanup plan for a workflow workspace.

    Keeps state/, final_delivery/, artifacts/, projects/, driver.py, workflow
    summary, and the scientific artifact stems. Removes other transient files.
    """
    base = Path(workflow_dir).resolve()
    keep_dirs = {base / n for n in KEEP_NAMES}
    plan: dict[str, Any] = {
        "base": str(base), "at": utc_now(), "applied": apply,
        "removed": [], "kept_dirs": sorted(str(p.relative_to(base)) for p in keep_dirs if p.exists()),
        "blocks": [],
    }
    if not base.is_dir():
        plan["blocks"].append("workflow dir missing")
        return plan

    for entry in sorted(base.iterdir()):
        # Symlinks and paths outside base are never touched.
        if entry.is_symlink():
            plan["blocks"].append("symlink skipped: " + entry.name)
            continue
        if entry in keep_dirs:
            continue
        if entry.is_dir():
            # Prune only obviously transient dirs at workspace root.
            if any(h in entry.name.lower() for h in ("tmp", "cache", "__pycache__", "scratch")):
                import shutil
                if apply:
                    shutil.rmtree(entry)
                plan["removed"].append(entry.name + "/")
            continue
        if entry.is_file():
            if apply:
                entry.unlink()
            plan["removed"].append(entry.name)

    # Inside artifacts/, delete only transient-named files, keep evidence.
    art = base / "artifacts"
    if art.is_dir():
        for f in sorted(art.rglob("*")):
            if f.is_file() and not any(f.name.startswith(k) for k in KEEP_ARTIFACT_STEMS):
                if any(h in f.name.lower() for h in TRANSIENT_HINTS) or f.suffix in {".log", ".tmp"}:
                    if apply:
                        f.unlink()
                    plan["removed"].append(str(f.relative_to(base)))

    if apply:
        append_audit(
            base / "state" / "ledger_cleanup.jsonl",
            "WORKSPACE_CLEANUP_APPLIED",
            removed_count=len(plan["removed"]),
        )
    return plan
