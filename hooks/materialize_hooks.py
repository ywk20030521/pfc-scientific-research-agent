#!/usr/bin/env python3
"""Materialize an absolute, verified hook binding for one installed layout."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_config  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=hook_config.host_names())
    parser.add_argument("--layout-root", required=True,
                        help="Installed plugin root, .cursor directory, or .gemini directory")
    parser.add_argument("--python",
                        help="Absolute Python runtime to pin into installed commands")
    args = parser.parse_args()
    try:
        result = hook_config.materialize(
            Path(args.layout_root),
            args.host,
            python_executable=args.python,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"status": "PASS", **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
