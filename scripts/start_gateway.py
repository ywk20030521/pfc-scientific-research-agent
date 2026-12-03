#!/usr/bin/env python3
"""Cross-platform MCP gateway launcher with optional Python selection."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

from runtime_python import select_runtime_python


ROOT = Path(__file__).resolve().parents[1]
GATEWAY = Path(__file__).with_name("pfc_gateway.py")


def _runtime_python() -> Path | None:
    selected = select_runtime_python(ROOT)
    return selected if selected.resolve() != Path(sys.executable).resolve() else None


def main() -> None:
    selected = _runtime_python()
    os.environ["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT)
    os.environ["PFC_GATEWAY_PYTHON"] = str(selected or Path(sys.executable).absolute())
    if selected is not None and selected.resolve() != Path(sys.executable).resolve():
        os.execv(
            str(selected),
            [str(selected), "-X", "utf8", str(GATEWAY), *sys.argv[1:]],
        )
    runpy.run_path(str(GATEWAY), run_name="__main__")


if __name__ == "__main__":
    main()
