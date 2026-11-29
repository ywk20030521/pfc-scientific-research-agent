#!/usr/bin/env python3
"""Host-agnostic discovery layer shared by every PFC workflow hook.

One job only: resolve *where the workflow state lives* without assuming a
specific host, a specific machine, or a specific session directory.

Resolution order (first hit wins):
    1. Explicit override:  PFC_WORKFLOW_DIR  (a dir containing state/ + driver.py)
    2. Pointer file:       <plugin_root>/.pfc_workflow_ref.json  (written by driver.py)
    3. Bounded search under a set of host/workspace roots
    4. Legacy hard-coded path (kept solely for backwards compatibility)

Additionally exposes plugin_root() so hook commands never need a host-specific
variable such as ${CODEBUDDY_PLUGIN_ROOT} to locate this plugin's scripts.

This module must stay dependency-free (stdlib only): hooks run in a bare
interpreter before any plugin venv is guaranteed to exist.
"""

from __future__ import annotations

import json
import os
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


def plugin_root() -> Path:
    """Absolute path to the plugin root, derived from this file's location.

    _host.py lives at <plugin_root>/hooks/_host.py, so parent.parent is stable
    regardless of which host loaded the plugin or which cwd the hook runs in.
    """
    return Path(__file__).resolve().parent.parent


def _valid_workflow_dir(path: Path) -> bool:
    """A workflow dir is valid only if it carries both state and driver."""
    try:
        return (path / "state" / "workflow.json").is_file() and (path / "driver.py").is_file()
    except OSError:
        return False


def _env_roots() -> list[Path]:
    """Workspace/host roots supplied by the environment, if any."""
    names = (
        "PFC_WORKFLOW_DIR",
        "CODEBUDDY_PROJECT_DIR",
        "CLAUDE_PROJECT_DIR",
        "CODEX_PROJECT_DIR",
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
    roots.append(Path.cwd())
    roots.append(plugin_root())
    roots.append(Path.home())
    return roots


def _bounded_find(base: Path) -> Path | None:
    """Depth-limited search for a directory named _WORKFLOW_DIRNAME under base."""
    if not base.is_dir():
        return None
    base_depth = len(base.parts)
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
            for d in list(dirs):
                if d == _WORKFLOW_DIRNAME:
                    candidate = Path(root) / d
                    if _valid_workflow_dir(candidate):
                        return candidate
    except OSError:
        return None
    return None


def workflow_dir() -> Path:
    """Resolve the active workflow directory using the documented order."""
    # 1. Explicit override.
    override = os.environ.get("PFC_WORKFLOW_DIR")
    if override:
        candidate = Path(override).expanduser()
        if _valid_workflow_dir(candidate):
            return candidate.resolve()

    # 2. Pointer file written by driver.py on every save.
    ref_path = plugin_root() / REF_FILENAME
    if ref_path.is_file():
        try:
            payload = json.loads(ref_path.read_text(encoding="utf-8"))
            pointed = Path(str(payload.get("workflow_dir", ""))).expanduser()
            if pointed and _valid_workflow_dir(pointed):
                return pointed.resolve()
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    # 3. Bounded discovery across all known roots (de-duplicated).
    seen: set[str] = set()
    for root in _env_roots():
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        found = _bounded_find(root)
        if found:
            return found.resolve()

    # 4. Optional legacy fallback (backwards compatibility only).
    if LEGACY_WORKFLOW_DIR and _valid_workflow_dir(LEGACY_WORKFLOW_DIR):
        return LEGACY_WORKFLOW_DIR.resolve()

    # Nothing found: return a clearly non-existent sentinel so callers take
    # their "no workflow state" branch. Portable across machines and hosts.
    return plugin_root() / ".pfc_no_workflow_state"


def state_file() -> Path:
    return workflow_dir() / "state" / "workflow.json"


def driver_file() -> Path:
    return workflow_dir() / "driver.py"


def marker(name: str) -> Path:
    """Path to a hook execution marker inside the workflow state dir."""
    path = workflow_dir() / "state" / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def write_ref(target_dir: Path) -> None:
    """Persist the resolved workflow dir so future hooks skip discovery.

    Called by driver.py after each save. Best-effort: a failed write only means
    hooks fall back to bounded discovery, never a workflow failure.
    """
    ref_path = plugin_root() / REF_FILENAME
    try:
        ref_path.write_text(
            json.dumps({"workflow_dir": str(Path(target_dir).resolve())}, ensure_ascii=False),
            encoding="utf-8",
            newline="\n",
        )
    except OSError:
        pass


def iter_resolved() -> Iterable[tuple[str, Path]]:
    """Diagnostic helper: list every resolution source and its path."""
    yield ("env:PFC_WORKFLOW_DIR", Path(os.environ.get("PFC_WORKFLOW_DIR", "")));
    yield ("pointer", plugin_root() / REF_FILENAME)
    yield ("legacy", LEGACY_WORKFLOW_DIR)
