#!/usr/bin/env python3
"""Compatibility wrapper for absolute hook materialization.

Root-variable rewriting is intentionally unsupported: an unexpanded or
mis-expanded host root token can silently execute from an unrelated working
directory. Move the installation and regenerate the absolute binding instead.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOOKS))
import hook_config  # noqa: E402
import hook_preflight  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=hook_config.host_names())
    parser.add_argument("--path", help="Installed plugin root or project root")
    parser.add_argument("--var", help="Deprecated; root variables are rejected")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    if args.var:
        print(json.dumps({
            "status": "FAIL",
            "error": "Root-variable rewriting is unsupported; use --path for absolute binding.",
        }, ensure_ascii=False, indent=2))
        return 2
    if args.show or not args.host:
        print(json.dumps({
            host: hook_config.build_config(host, HOOKS.parent)
            for host in hook_config.host_names()
        }, ensure_ascii=False, indent=2))
        return 0
    root = Path(args.path).resolve() if args.path else HOOKS.parent
    if args.host in {"cursor", "gemini"} and root.name not in {".cursor", ".gemini"}:
        root = root / (".cursor" if args.host == "cursor" else ".gemini")
    try:
        binding = hook_config.materialize(root, args.host)
        result = hook_preflight.preflight(root, args.host)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({
        "status": result["status"],
        "binding": binding,
        "preflight": result,
    }, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
