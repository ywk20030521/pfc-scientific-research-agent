#!/usr/bin/env python3
"""Materialize an installed OpenCode project layout.

Binds the PFC hooks, MCP gateway and native ``opencode.json`` for a project
whose runtime lives at ``<layout-root>/pfc`` (typically
``<project>/.opencode/pfc``).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "scripts"))
import hook_config  # noqa: E402
import hook_preflight  # noqa: E402
import mcp_config  # noqa: E402
import opencode_config  # noqa: E402


def _ensure_rules(pfc_root: Path) -> Path:
    target = pfc_root / "AGENTS.md"
    if target.is_file():
        return target
    source = pfc_root / "hooks" / "variants" / "opencode.rules.md"
    if not source.is_file():
        raise ValueError("missing OpenCode rules: %s" % source)
    shutil.copyfile(source, target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--layout-root",
        required=True,
        help="Installed OpenCode directory, e.g. <project>/.opencode",
    )
    parser.add_argument(
        "--plugin-root",
        help="PFC runtime root; defaults to <layout-root>/pfc",
    )
    parser.add_argument(
        "--python",
        help="Absolute Python runtime to pin into hooks and MCP startup",
    )
    args = parser.parse_args()

    layout = Path(args.layout_root).expanduser().resolve()
    pfc = (
        Path(args.plugin_root).expanduser().resolve()
        if args.plugin_root
        else layout / "pfc"
    )
    python = (
        Path(args.python).expanduser().resolve()
        if args.python
        else Path(sys.executable).resolve()
    )
    try:
        if not layout.is_dir():
            raise ValueError("OpenCode layout root is not a directory: %s" % layout)
        if not pfc.is_dir():
            raise ValueError("PFC runtime root is not a directory: %s" % pfc)
        if not python.is_file():
            raise ValueError("Python runtime is not a file: %s" % python)
        _ensure_rules(pfc)
        record = hook_config.materialize(pfc, "opencode", python_executable=python)
        mcp = mcp_config.materialize(pfc, python)
        config = opencode_config.materialize(
            layout,
            plugin_root=pfc,
            python_executable=python,
        )
        preflight = hook_preflight.preflight(
            pfc,
            "opencode",
            python_executable=str(python),
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    if preflight.get("status") != "PASS":
        print(json.dumps({"status": "FAIL", "preflight": preflight}, ensure_ascii=False, indent=2))
        return 1
    print(
        json.dumps(
            {
                "status": "PASS",
                "layout_root": str(layout),
                "pfc_root": str(pfc),
                "config": str(config),
                "mcp": str(mcp),
                "record": str(record),
                "preflight": preflight,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
