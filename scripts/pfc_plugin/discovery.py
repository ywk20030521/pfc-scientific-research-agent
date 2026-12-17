"""Fail-closed workflow discovery for MCP resume and reconciliation.

Hooks already discover the workflow directory for hosts that support hooks.
The MCP gateway has no such context, so a new session on a hookless host must
be able to ask where the signed workflow lives. This module answers that
question using the same order as ``hooks/_host.py`` and then verifies the
canonical record before returning any identity.

The gateway must never guess among multiple projects. If a state directory
holds more than one signed workflow and the caller did not name one, the
result is ``WORKFLOW_PROJECT_AMBIGUOUS`` with the candidate IDs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .runtime import WorkflowStore, plugin_root, read_json
from .workflow_integrity import verify_record


REF_FILENAME = ".pfc_workflow_ref.json"
WORKFLOW_DIRNAME = "pfc_workflow"
SEARCH_DEPTH = 4
_WORKSPACE_ENV = (
    "CODEBUDDY_PROJECT_DIR",
    "CLAUDE_PROJECT_DIR",
    "CODEX_PROJECT_DIR",
    "OPENCODE_PROJECT_DIR",
    "WORKSPACE",
    "CD",
)


class DiscoveryError(ValueError):
    """A stable discovery failure with machine-readable details."""

    def __init__(self, code: str, message: str = "", **details: Any) -> None:
        self.code = str(code)
        self.details = details
        super().__init__(message or self.code)


def _resolve(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _safe_resolve(path: str | Path) -> Path | None:
    try:
        return _resolve(path)
    except (OSError, ValueError):
        return None


def _workspace_identity(value: str | Path | None) -> str | None:
    if not value:
        return None
    resolved = _safe_resolve(value)
    return str(resolved) if resolved is not None else None


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _record_paths(state_dir: Path) -> list[Path]:
    try:
        return sorted(
            (state_dir / "workflows").glob("*.json"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        )
    except OSError:
        return []


def _is_usable_state_dir(path: Path) -> bool:
    return path.is_dir() and bool(_record_paths(path))


def _reject_plugin_root(path: Path) -> None:
    if _within(path, plugin_root()):
        raise DiscoveryError(
            "WORKFLOW_DIR_INSIDE_PLUGIN_ROOT",
            str(path),
            path=str(path),
        )


def _workspace_roots(
    workspace_dir: str | Path | None = None,
) -> list[Path]:
    roots: list[Path] = []
    if workspace_dir:
        resolved = _safe_resolve(workspace_dir)
        if resolved is not None:
            roots.append(resolved)
    for name in _WORKSPACE_ENV:
        value = os.environ.get(name, "").strip()
        if value:
            resolved = _safe_resolve(value)
            if resolved is not None:
                roots.append(resolved)
    for value in os.environ.get("PFC_PROJECT_ROOTS", "").split(os.pathsep):
        value = value.strip()
        if value:
            resolved = _safe_resolve(value)
            if resolved is not None:
                roots.append(resolved)
    cwd = _safe_resolve(Path.cwd())
    if cwd is not None:
        roots.append(cwd)

    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def _read_ref(ref_path: Path, *, workspace_root: Path) -> Path | None:
    if not ref_path.is_file():
        return None
    try:
        payload = json.loads(ref_path.read_text(encoding="utf-8"))
        pointed = _resolve(str(payload.get("workflow_dir") or ""))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if not _is_usable_state_dir(pointed):
        return None
    if not _within(pointed, workspace_root):
        return None
    if _within(pointed, plugin_root()):
        return None
    return pointed


def _bounded_find(base: Path) -> Path | None:
    if not base.is_dir() or _within(base, plugin_root()):
        return None
    base_depth = len(base.parts)
    try:
        for root, dirs, _files in os.walk(base):
            dirs[:] = [
                name
                for name in dirs
                if not name.startswith(".")
                and name
                not in {
                    "node_modules",
                    ".venv",
                    "venv",
                    "__pycache__",
                    "site-packages",
                }
            ]
            current = Path(root)
            if _within(current, plugin_root()):
                dirs[:] = []
                continue
            if len(current.parts) - base_depth >= SEARCH_DEPTH:
                dirs[:] = []
                continue
            if _is_usable_state_dir(current):
                return current
            for name in list(dirs):
                if name != WORKFLOW_DIRNAME:
                    continue
                candidate = current / name
                if _is_usable_state_dir(candidate):
                    return candidate
    except OSError:
        return None
    return None


def _signed_records(
    state_dir: Path,
) -> tuple[list[tuple[Path, dict[str, Any]]], list[str]]:
    records: list[tuple[Path, dict[str, Any]]] = []
    untrusted: list[str] = []
    for path in _record_paths(state_dir):
        try:
            payload = read_json(path)
            verify_record(payload)
        except (OSError, ValueError, json.JSONDecodeError):
            untrusted.append(str(path))
            continue
        if not str(payload.get("project_id") or ""):
            untrusted.append(str(path))
            continue
        records.append((path, payload))
    return records, untrusted


def _canonical_record(state_dir: Path, project_id: str) -> Path:
    """Return the exact record path WorkflowStore will load.

    A differently named file for the same project could be signed but is not
    the canonical record; treating it as authoritative would make discovery
    disagree with every subsequent gateway call.
    """
    try:
        path = WorkflowStore(state_dir, project_id=project_id).record_path
    except ValueError as exc:
        raise DiscoveryError(
            "WORKFLOW_PROJECT_ID_INVALID",
            state_dir=str(state_dir),
            project_id=project_id,
        ) from exc
    except OSError as exc:
        raise DiscoveryError(
            "WORKFLOW_DEFINITION_UNREADABLE",
            state_dir=str(state_dir),
            project_id=project_id,
        ) from exc
    if not path.is_file():
        raise DiscoveryError(
            "WORKFLOW_RECORD_NOT_CANONICAL",
            state_dir=str(state_dir),
            project_id=project_id,
        )
    try:
        verify_record(read_json(path))
    except (OSError, ValueError):
        raise DiscoveryError(
            "WORKFLOW_RECORD_UNTRUSTED",
            state_dir=str(state_dir),
            untrusted_records=[str(path)],
        )
    return path


def _select_project(
    state_dir: Path,
    requested_project_id: str | None,
) -> tuple[str, Path]:
    records, untrusted = _signed_records(state_dir)
    if not records:
        if untrusted:
            raise DiscoveryError(
                "WORKFLOW_RECORD_UNTRUSTED",
                "no signed workflow record in %s" % state_dir,
                state_dir=str(state_dir),
                untrusted_records=untrusted,
            )
        raise DiscoveryError(
            "WORKFLOW_RECORD_NOT_FOUND",
            state_dir=str(state_dir),
        )

    requested = str(requested_project_id or "").strip()
    if requested:
        matches = [
            (path, payload)
            for path, payload in records
            if str(payload.get("project_id") or "") == requested
        ]
        if not matches:
            raise DiscoveryError(
                "WORKFLOW_PROJECT_NOT_FOUND",
                project_id=requested,
                state_dir=str(state_dir),
            )
        return requested, _canonical_record(state_dir, requested)

    project_ids = sorted({
        str(payload.get("project_id") or "") for _path, payload in records
    })
    if len(project_ids) > 1:
        raise DiscoveryError(
            "WORKFLOW_PROJECT_AMBIGUOUS",
            "multiple signed workflows exist; pass project_id",
            state_dir=str(state_dir),
            project_ids=project_ids,
        )
    return project_ids[0], _canonical_record(state_dir, project_ids[0])


def resolve_workflow(
    *,
    state_dir: str | Path | None = None,
    project_id: str | None = None,
    workspace_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve the active signed workflow without guessing between projects."""
    explicit = str(state_dir or "").strip()
    if explicit:
        candidate = _safe_resolve(explicit)
        if candidate is None:
            raise DiscoveryError(
                "WORKFLOW_STATE_DIR_INVALID",
                explicit,
                state_dir=explicit,
            )
        _reject_plugin_root(candidate)
        if not _is_usable_state_dir(candidate):
            raise DiscoveryError(
                "WORKFLOW_STATE_DIR_INVALID",
                str(candidate),
                state_dir=str(candidate),
            )
        selected, record_path = _select_project(candidate, project_id)
        return {
            "state_dir": str(candidate),
            "project_id": selected,
            "record_path": str(record_path),
            "source": "explicit",
            "workspace_dir": _workspace_identity(workspace_dir),
        }

    override = os.environ.get("PFC_WORKFLOW_DIR", "").strip()
    if override:
        candidate = _safe_resolve(override)
        if candidate is None:
            raise DiscoveryError(
                "PFC_WORKFLOW_DIR_INVALID",
                override,
                state_dir=override,
            )
        _reject_plugin_root(candidate)
        if not _is_usable_state_dir(candidate):
            raise DiscoveryError(
                "PFC_WORKFLOW_DIR_INVALID",
                str(candidate),
                state_dir=str(candidate),
            )
        selected, record_path = _select_project(candidate, project_id)
        return {
            "state_dir": str(candidate),
            "project_id": selected,
            "record_path": str(record_path),
            "source": "env:PFC_WORKFLOW_DIR",
            "workspace_dir": _workspace_identity(workspace_dir),
        }

    for root in _workspace_roots(workspace_dir):
        pointed = _read_ref(root / REF_FILENAME, workspace_root=root)
        if pointed is not None:
            selected, record_path = _select_project(pointed, project_id)
            return {
                "state_dir": str(pointed),
                "project_id": selected,
                "record_path": str(record_path),
                "source": "workspace-pointer:%s" % root,
                "workspace_dir": str(root),
            }
        found = _bounded_find(root)
        if found is not None:
            selected, record_path = _select_project(found, project_id)
            return {
                "state_dir": str(found),
                "project_id": selected,
                "record_path": str(record_path),
                "source": "workspace-search:%s" % root,
                "workspace_dir": str(root),
            }

    raise DiscoveryError(
        "WORKFLOW_NOT_FOUND",
        "no signed workflow discovered",
        searched_roots=[str(root) for root in _workspace_roots(workspace_dir)],
    )


def write_workspace_ref(
    target_dir: str | Path,
    *,
    workspace_dir: str | Path | None = None,
) -> str | None:
    """Persist a workspace-scoped pointer for later sessions.

    The pointer is written to `workspace_dir` when given. Otherwise it sits in
    the parent of a conventional ``pfc_workflow`` directory, or inside the
    state directory itself. Best-effort and never signed: readers still verify
    the pointed record. Skipped when either path would land inside the
    installed plugin root.
    """
    target = _safe_resolve(target_dir)
    if target is None:
        return None
    if workspace_dir:
        workspace = _safe_resolve(workspace_dir)
        if workspace is None:
            return None
    elif target.name == WORKFLOW_DIRNAME:
        workspace = target.parent
    else:
        workspace = target
    if _within(target, plugin_root()) or _within(workspace, plugin_root()):
        return None
    ref_path = workspace / REF_FILENAME
    try:
        ref_path.write_text(
            json.dumps(
                {
                    "workflow_dir": str(target),
                    "workspace_dir": str(workspace),
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except OSError:
        return None
    return str(ref_path)
