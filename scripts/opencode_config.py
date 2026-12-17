"""Materialize and validate an OpenCode project config binding.

OpenCode 2.x reads project configuration from ``<project>/opencode.json`` or
``<project>/.opencode/opencode.json``.  This module writes the binding next to
the installed ``.opencode`` directory and keeps any pre-existing, unrelated
keys intact.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

SCHEMA = "https://opencode.ai/config.json"
SERVER_NAME = "pfc-expert"
CONFIG_NAME = "opencode.json"


class OpenCodeConfigError(ValueError):
    """Raised when the OpenCode binding cannot be materialized safely."""


def _absolute_existing_file(path: str | Path, label: str) -> Path:
    value = Path(os.path.abspath(Path(path).expanduser()))
    if not value.is_absolute() or not value.is_file():
        raise OpenCodeConfigError("%s is not an absolute file: %s" % (label, value))
    return value


def _absolute_existing_dir(path: str | Path, label: str) -> Path:
    value = Path(os.path.abspath(Path(path).expanduser()))
    if not value.is_absolute() or not value.is_dir():
        raise OpenCodeConfigError("%s is not an absolute directory: %s" % (label, value))
    return value


def _slash(path: Path) -> str:
    return str(Path(path).resolve()).replace("\\", "/")


def pfc_root_for(layout_root: str | Path, plugin_root: str | Path | None = None) -> Path:
    root = Path(layout_root).resolve()
    return Path(plugin_root).resolve() if plugin_root else root / "pfc"


def build(
    layout_root: str | Path,
    plugin_root: str | Path | None = None,
    python_executable: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(layout_root).resolve()
    pfc = pfc_root_for(root, plugin_root)
    if not pfc.is_dir():
        raise OpenCodeConfigError("OpenCode PFC root is not a directory: %s" % pfc)
    python = _absolute_existing_file(python_executable or sys.executable, "OpenCode Python")
    gateway = _absolute_existing_file(pfc / "scripts" / "start_gateway.py", "OpenCode MCP launcher")
    _absolute_existing_file(pfc / "mcp.json", "OpenCode MCP config")
    agents = _absolute_existing_file(pfc / "AGENTS.md", "OpenCode rules")
    skills = _absolute_existing_dir(pfc / "skills", "OpenCode skills root")
    return {
        "$schema": SCHEMA,
        "instructions": [_slash(agents)],
        "skills": [_slash(skills)],
        "mcp": {
            "servers": {
                SERVER_NAME: {
                    "type": "local",
                    "command": [_slash(python), "-X", "utf8", _slash(gateway)],
                    "cwd": _slash(pfc),
                }
            }
        },
    }


def _list_value(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, str) and value:
        return [value]
    return []


def merge(existing: Any, desired: dict[str, Any]) -> dict[str, Any]:
    if existing is None:
        existing = {}
    if not isinstance(existing, dict):
        raise OpenCodeConfigError("existing OpenCode config is not a JSON object")
    merged = dict(existing)
    merged["$schema"] = SCHEMA
    for key in ("instructions", "skills"):
        entries = _list_value(merged.get(key))
        for entry in desired[key]:
            if entry not in entries:
                entries.append(entry)
        merged[key] = entries
    mcp = merged.get("mcp")
    if not isinstance(mcp, dict):
        mcp = {}
    servers = mcp.get("servers")
    if not isinstance(servers, dict):
        servers = {}
    servers[SERVER_NAME] = dict(desired["mcp"]["servers"][SERVER_NAME])
    mcp["servers"] = servers
    merged["mcp"] = mcp
    return merged


def validate(
    layout_root: str | Path,
    plugin_root: str | Path | None = None,
    python_executable: str | Path | None = None,
) -> list[str]:
    root = Path(layout_root).resolve()
    target = root / CONFIG_NAME
    try:
        desired = build(root, plugin_root=plugin_root, python_executable=python_executable)
    except OpenCodeConfigError as exc:
        return [str(exc)]
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ["cannot read OpenCode config: %s" % exc]
    if not isinstance(data, dict):
        return ["OpenCode config is not a JSON object"]
    errors: list[str] = []
    if data.get("$schema") != SCHEMA:
        errors.append("unexpected OpenCode config schema")
    for key in ("instructions", "skills"):
        entries = _list_value(data.get(key))
        for entry in desired[key]:
            if entry not in entries:
                errors.append("%s does not include %s" % (key, entry))
    mcp = data.get("mcp")
    servers = mcp.get("servers") if isinstance(mcp, dict) else None
    if not isinstance(servers, dict):
        errors.append("mcp.servers must be an object")
    else:
        server = servers.get(SERVER_NAME)
        expected = desired["mcp"]["servers"][SERVER_NAME]
        if server != expected:
            errors.append("%s does not match the installed gateway binding" % SERVER_NAME)
    return errors


def materialize(
    layout_root: str | Path,
    plugin_root: str | Path | None = None,
    python_executable: str | Path | None = None,
) -> Path:
    root = Path(layout_root).resolve()
    target = root / CONFIG_NAME
    desired = build(root, plugin_root=plugin_root, python_executable=python_executable)
    existing: Any = None
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OpenCodeConfigError(
                "existing OpenCode config is not valid JSON; refusing to overwrite: %s" % exc
            ) from exc
    merged = merge(existing, desired)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(
        json.dumps(merged, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, target)
    errors = validate(root, plugin_root=plugin_root, python_executable=python_executable)
    if errors:
        raise OpenCodeConfigError("; ".join(errors))
    return target
