#!/usr/bin/env python3
"""Cross-platform MCP gateway launcher with optional Python selection."""

from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GATEWAY = Path(__file__).with_name("pfc_gateway.py")


def _runtime_python() -> Path | None:
    configured = os.environ.get("PFC_PLUGIN_PYTHON", "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file() and _can_run(candidate):
            return candidate.resolve()
    pointer = ROOT / "runtime" / "python-path.txt"
    if pointer.is_file():
        candidate = Path(pointer.read_text(encoding="utf-8").strip()).expanduser()
        if candidate.is_file() and _can_run(candidate):
            return candidate.resolve()
    return None


def _can_run(candidate: Path) -> bool:
    try:
        process = subprocess.run(
            [str(candidate), "-c", "import sys"],
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return process.returncode == 0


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
