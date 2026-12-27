"""Materialize and validate an absolute MCP gateway binding."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
SERVER_NAME = "pfc-expert"


def _absolute_existing_file(path: str | Path, label: str) -> Path:
    value = Path(os.path.abspath(Path(path).expanduser()))
    if not value.is_absolute() or not value.is_file():
        raise ValueError("%s is not an absolute file: %s" % (label, value))
    return value


def build(layout_root: str | Path, python_executable: str | Path) -> dict[str, Any]:
    root = Path(layout_root).resolve()
    python = _absolute_existing_file(python_executable, "MCP Python")
    gateway = _absolute_existing_file(root / "scripts" / "start_gateway.py", "MCP launcher")
    return {
        "$schema": SCHEMA,
        "mcpServers": {
            SERVER_NAME: {
                "type": "stdio",
                "command": str(python).replace("\\", "/"),
                "args": ["-X", "utf8", str(gateway).replace("\\", "/")],
                "cwd": str(root).replace("\\", "/"),
            }
        },
    }


def validate(layout_root: str | Path) -> list[str]:
    root = Path(layout_root).resolve()
    path = root / "mcp.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ["cannot read MCP config: %s" % exc]
    if not isinstance(data, dict) or data.get("$schema") != SCHEMA:
        return ["unexpected MCP config schema"]
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or sorted(servers) != [SERVER_NAME]:
        return ["MCP server set must be exactly pfc-expert"]
    server = servers[SERVER_NAME]
    if not isinstance(server, dict) or server.get("type") != "stdio":
        return ["pfc-expert must use stdio transport"]
    errors: list[str] = []
    for field in ("command", "cwd"):
        value = str(server.get(field) or "")
        if not Path(value).is_absolute():
            errors.append("%s must be absolute" % field)
    command = Path(str(server.get("command") or ""))
    if not command.is_file():
        errors.append("MCP command does not exist")
    cwd = Path(str(server.get("cwd") or "")).resolve()
    if cwd != root:
        errors.append("MCP cwd does not match the installed layout")
    args = server.get("args")
    if not isinstance(args, list) or args[:2] != ["-X", "utf8"]:
        errors.append("MCP args must enable UTF-8 mode")
    elif len(args) != 3 or Path(str(args[2])).resolve() != (root / "scripts" / "start_gateway.py").resolve():
        errors.append("MCP args do not bind the installed launcher")
    claude_root = root / ".claude-plugin"
    if claude_root.is_dir():
        claude_path = root / ".mcp.json"
        try:
            claude_data = json.loads(claude_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            errors.append("Claude plugin .mcp.json is missing or unreadable")
        else:
            if claude_data != data:
                errors.append("Claude plugin .mcp.json does not match mcp.json")
    return errors


def _write(target: Path, data: dict[str, Any]) -> None:
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, target)


def materialize(layout_root: str | Path, python_executable: str | Path) -> Path:
    root = Path(layout_root).resolve()
    data = build(root, python_executable)
    target = root / "mcp.json"
    _write(target, data)
    if (root / ".claude-plugin").is_dir():
        _write(root / ".mcp.json", data)
    errors = validate(root)
    if errors:
        raise ValueError("; ".join(errors))
    return target
