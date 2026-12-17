#!/usr/bin/env python3
"""Host-agnostic discovery layer shared by every PFC workflow hook.

One job only: resolve *where the workflow state lives* without assuming a
specific host, a specific machine, or a specific session directory.

Resolution order (first hit wins):
    1. Explicit override:  PFC_WORKFLOW_DIR
       (canonical workflows/*.json, or legacy state/ + driver.py)
    2. Current/host workspace roots, each checked for a workspace-local
       .pfc_workflow_ref.json and a depth-limited pfc_workflow directory
    3. Legacy plugin-root pointer, but only when it points inside one of those
       workspace roots
    4. Legacy hard-coded path (kept solely for backwards compatibility)

Additionally exposes plugin_root() so runtime state discovery never depends on
a host-provided plugin-root variable.

This module must stay dependency-free (stdlib only): hooks run in a bare
interpreter before any plugin venv is guaranteed to exist.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Iterable

# Optional legacy fallback, supplied by the environment (PFC_LEGACY_WORKFLOW_DIR).
# Portable: no machine-specific path is baked in. When unset this is None, so
# discovery relies only on PFC_WORKFLOW_DIR / pointer / workspace search.
_LEGACY_ENV = os.environ.get("PFC_LEGACY_WORKFLOW_DIR", "").strip()
LEGACY_WORKFLOW_DIR = Path(_LEGACY_ENV).expanduser() if _LEGACY_ENV else None
REF_FILENAME = ".pfc_workflow_ref.json"

# Directory name we look for during bounded discovery.
_WORKFLOW_DIRNAME = "pfc_workflow"
_SEARCH_DEPTH = 4
_DECISION_LEDGER_NAMES = (
    "decision_ledger.json",
    "p1_decisions.json",
    "decisions.json",
)
_NON_GATE_STATES = {
    "BLOCKED",
    "FAILED",
    "INTERRUPTED",
    "SAFETY_STOPPED",
    "CANCELLED",
}


def plugin_root() -> Path:
    """Absolute path to the plugin root, derived from this file's location.

    _host.py lives at <plugin_root>/hooks/_host.py, so parent.parent is stable
    regardless of which host loaded the plugin or which cwd the hook runs in.
    """
    return Path(__file__).resolve().parent.parent


def _verified_workflow_file(path: Path) -> bool:
    """True when the record carries a trusted HMAC integrity block.

    A stale record signed with a rotated key used to make ``state_file`` pick
    an unverifiable file and the Stop hook hard-block every turn.  Resolution
    now ignores untrusted records instead of selecting them.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        sys.path.insert(0, str(plugin_root() / "scripts"))
        from pfc_plugin.workflow_integrity import verify_record  # noqa: PLC0415

        verify_record(payload)
        return True
    except (OSError, json.JSONDecodeError, ValueError, ImportError):
        return False


def _has_workflow_records(path: Path) -> bool:
    """Any canonical record, verified or not (explicit bindings fail closed)."""
    try:
        return any((path / "workflows").glob("*.json"))
    except OSError:
        return False


def _valid_workflow_dir(path: Path) -> bool:
    """A discoverable workflow dir must contain at least one verified record."""
    return bool(_canonical_workflow_files(path, verified_only=True))


def _valid_legacy_workflow_dir(path: Path) -> bool:
    try:
        return (
            (path / "state" / "workflow.json").is_file()
            and (path / "driver.py").is_file()
        )
    except OSError:
        return False


def _canonical_workflow_files(
    path: Path,
    *,
    verified_only: bool = False,
) -> list[Path]:
    try:
        files = sorted(
            (path / "workflows").glob("*.json"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        )
    except OSError:
        return []
    if verified_only:
        files = [item for item in files if _verified_workflow_file(item)]
    return files


def _env_roots() -> list[Path]:
    """Workspace/host roots supplied by the environment, if any."""
    names = (
        "CODEBUDDY_PROJECT_DIR",
        "CLAUDE_PROJECT_DIR",
        "CODEX_PROJECT_DIR",
        "OPENCODE_PROJECT_DIR",
        "WORKSPACE",
        "CD",  # some command runners export the launch directory
    )
    roots: list[Path] = []
    for name in names:
        value = os.environ.get(name)
        if value:
            try:
                roots.append(Path(value).expanduser())
            except (OSError, ValueError):
                continue
    for value in os.environ.get("PFC_PROJECT_ROOTS", "").split(os.pathsep):
        value = value.strip()
        if value:
            try:
                roots.append(Path(value).expanduser())
            except (OSError, ValueError):
                continue
    roots.append(Path.cwd())
    return roots


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _read_ref(ref_path: Path, *, workspace_root: Path | None = None) -> Path | None:
    if not ref_path.is_file():
        return None
    try:
        payload = json.loads(ref_path.read_text(encoding="utf-8"))
        pointed = Path(str(payload.get("workflow_dir", ""))).expanduser()
        if not pointed or not _has_workflow_records(pointed):
            return None
        if workspace_root is not None and not _is_within(pointed, workspace_root):
            return None
        return pointed.resolve()
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _record_project_id(directory: Path) -> str | None:
    files = _canonical_workflow_files(directory, verified_only=True)
    if not files:
        return None
    try:
        payload = json.loads(files[0].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return str(payload.get("project_id") or "") or None


def _bounded_find(base: Path, *, project_id: str | None = None) -> Path | None:
    """Depth-limited search for a workflow directory under base.

    When ``project_id`` is set, prefer the directory whose signed record
    belongs to that project instead of whichever directory the walk meets
    first; ``first`` keeps the old behaviour when no match is found.
    """
    if not base.is_dir():
        return None
    base_depth = len(base.parts)
    first: Path | None = None

    def _accept(candidate: Path) -> bool:
        nonlocal first
        if project_id and _record_project_id(candidate) == project_id:
            return True
        if first is None:
            first = candidate.resolve()
        return False

    try:
        for root, dirs, _files in os.walk(base):
            # Prune hidden / dependency trees early to keep hooks fast.
            dirs[:] = [
                d for d in dirs
                if not d.startswith(".")
                and d not in {"node_modules", ".venv", "venv", "__pycache__", "site-packages"}
            ]
            if len(Path(root).parts) - base_depth >= _SEARCH_DEPTH:
                dirs[:] = []
                continue
            if _canonical_workflow_files(Path(root), verified_only=True):
                if _accept(Path(root)):
                    return Path(root).resolve()
            for d in list(dirs):
                if d == _WORKFLOW_DIRNAME:
                    candidate = Path(root) / d
                    if _valid_workflow_dir(candidate):
                        if _accept(candidate):
                            return candidate.resolve()
    except OSError:
        return first
    return first


def workflow_dir() -> Path:
    """Resolve the active workflow directory using the documented order."""
    # 1. Explicit override.  Keep it even when the record does not verify:
    #    an explicit binding must fail closed, not fall back to "no workflow".
    override = os.environ.get("PFC_WORKFLOW_DIR")
    if override:
        candidate = Path(override).expanduser()
        if _has_workflow_records(candidate):
            return candidate.resolve()

    # 2. Resolve only inside current/host workspace roots. A plugin-root global
    # pointer must never decide which conversation owns the workflow.
    seen: set[str] = set()
    roots = _env_roots()
    for root in roots:
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        pointed = _read_ref(
            root / REF_FILENAME,
            workspace_root=root,
        )
        if pointed is not None:
            return pointed
        found = _bounded_find(
            root,
            project_id=os.environ.get("PFC_PROJECT_ID", "").strip() or None,
        )
        if found:
            return found.resolve()

    # 3. Legacy plugin-root pointer. Retain it only when its target is inside
    # one of the explicitly configured/current workspace roots.
    legacy_pointer = _read_ref(plugin_root() / REF_FILENAME)
    if legacy_pointer is not None and any(
        _is_within(legacy_pointer, root)
        for root in roots
    ):
        return legacy_pointer

    # 4. Optional legacy fallback (backwards compatibility only).
    if LEGACY_WORKFLOW_DIR and _valid_legacy_workflow_dir(LEGACY_WORKFLOW_DIR):
        return LEGACY_WORKFLOW_DIR.resolve()

    # Nothing found: return a clearly non-existent sentinel so callers take
    # their "no workflow state" branch. Portable across machines and hosts.
    return plugin_root() / ".pfc_no_workflow_state"


def state_file(directory: Path | None = None) -> Path:
    directory = directory or workflow_dir()
    canonical = _canonical_workflow_files(directory)
    if canonical:
        return canonical[0]
    return directory / "state" / "workflow.json"


def _decision_ledger_task(
    directory: Path,
    canonical: dict[str, object],
) -> tuple[list[dict[str, object]], str | None, str | None]:
    """Load the mutable IT decision ledger referenced by a signed workflow.

    The canonical workflow record is the authority for the lifecycle state, but
    it does not duplicate the interaction-layer decision ledger. Prefer an
    explicit bound reference, then the conventional ledger location, and only
    then inspect bound object filenames for backwards compatibility.
    """
    candidates: list[Path] = []
    objects = canonical.get("objects")
    if isinstance(objects, dict):
        explicit = objects.get("decision_ledger")
        if isinstance(explicit, dict):
            value = explicit.get("resolved_path") or explicit.get("object_ref")
            if value:
                candidates.append(Path(str(value)).expanduser())
        for value in objects.values():
            if not isinstance(value, dict):
                continue
            ref = value.get("resolved_path") or value.get("object_ref")
            if ref and Path(str(ref)).name in _DECISION_LEDGER_NAMES:
                candidates.append(Path(str(ref)).expanduser())
    candidates.append(directory / "state" / "decision_ledger.json")
    candidates.extend(directory / name for name in _DECISION_LEDGER_NAMES)

    seen: set[str] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        key = str(resolved)
        if key in seen or not resolved.is_file():
            continue
        seen.add(key)
        try:
            payload = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or not payload.get("integrity"):
            continue
        sys.path.insert(0, str(plugin_root() / "scripts"))
        from pfc_plugin.workflow_integrity import verify_record  # noqa: PLC0415

        try:
            verify_record(payload)
        except ValueError:
            continue
        task = payload.get("research_task") if isinstance(payload, dict) else None
        decisions = task.get("decisions") if isinstance(task, dict) else None
        if isinstance(decisions, list):
            return (
                [item for item in decisions if isinstance(item, dict)],
                key,
                "PASS",
            )
    return [], None, None


def driver_file(directory: Path | None = None) -> Path:
    return (directory or workflow_dir()) / "driver.py"


def marker(name: str, *, directory: Path | None = None) -> Path:
    """Path to a hook execution marker inside the workflow state dir."""
    directory = directory or workflow_dir()
    if directory.name == ".pfc_no_workflow_state":
        path = Path(tempfile.gettempdir()) / "pfc-expert-hooks" / name
    elif _canonical_workflow_files(directory):
        path = directory / ".hook_markers" / name
    else:
        path = directory / "state" / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def project_roots() -> list[Path]:
    """Return explicitly configured project roots, never the plugin cache."""
    value = os.environ.get("PFC_PROJECT_ROOTS", "")
    roots: list[Path] = []
    for item in value.split(os.pathsep):
        item = item.strip()
        if not item:
            continue
        roots.append(Path(item).expanduser().resolve())
    if not roots:
        workflow = os.environ.get("PFC_WORKFLOW_DIR", "").strip()
        if workflow:
            roots.append(Path(workflow).expanduser().resolve().parent)
    return roots


def load_workflow_payload(directory: Path | None = None) -> dict[str, object] | None:
    """Return a legacy-compatible task view for current or legacy state."""
    path = state_file(directory)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if path.parent.name == "workflows":
        sys.path.insert(0, str(plugin_root() / "scripts"))
        from pfc_plugin.workflow_integrity import verify_record  # noqa: PLC0415

        verify_record(payload)
    if isinstance(payload.get("task"), dict):
        return payload
    state = str(payload.get("state") or "PROJECT_READY")
    stage = {
        "PROJECT_READY": "P1",
        "RESEARCH_PLANNING": "P1",
        "CALIBRATION_READY": "P2",
        "SIMULATION_READY": "P3",
        "DATA_READY": "P4",
        "ANALYSIS_READY": "P4",
        "EVIDENCE_REVIEW": "P4",
        "REPORT_READY": "P4",
        "BLOCKED": "HOLD",
        "FAILED": "HOLD",
        "INTERRUPTED": "HOLD",
        "RECOVERY_REQUIRED": "P3",
        "SAFETY_STOPPED": "HOLD",
        "CANCELLED": "HOLD",
    }.get(state, "P1")
    decisions, ledger_path, decision_ledger_integrity = _decision_ledger_task(
        path.parent.parent if path.parent.name == "workflows" else path.parent,
        payload,
    )
    return {
        "task": {
            "research_task_id": str(payload.get("project_id") or "?"),
            "current_stage": stage,
            "stage_status": {
                stage: (
                    "COMPLETED"
                    if state in {"REPORT_READY", "CANCELLED"}
                    else state
                )
            },
            "decisions": decisions,
            "canonical_state": state,
            "gate_eligible": state not in _NON_GATE_STATES,
            "decision_ledger": ledger_path,
            "decision_ledger_integrity": decision_ledger_integrity,
        },
        "canonical": payload,
    }


def write_ref(target_dir: Path, *, workspace_dir: Path | None = None) -> None:
    """Persist a workspace-scoped workflow pointer.

    The pointer lives beside the project workspace, never in the shared plugin
    root. Best-effort: a failed write only means hooks fall back to bounded
    discovery, never a workflow failure.
    """
    target = Path(target_dir).resolve()
    workspace = (
        Path(workspace_dir).resolve()
        if workspace_dir is not None
        else target.parent
    )
    ref_path = workspace / REF_FILENAME
    try:
        ref_path.write_text(
            json.dumps(
                {
                    "workflow_dir": str(target),
                    "workspace_dir": str(workspace),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
            newline="\n",
        )
    except OSError:
        pass


def iter_resolved() -> Iterable[tuple[str, Path]]:
    """Diagnostic helper: list every resolution source and its path."""
    yield ("env:PFC_WORKFLOW_DIR", Path(os.environ.get("PFC_WORKFLOW_DIR", "")));
    yield ("workspace-pointer", Path.cwd() / REF_FILENAME)
    yield ("legacy-plugin-pointer", plugin_root() / REF_FILENAME)
    yield ("legacy", LEGACY_WORKFLOW_DIR)
