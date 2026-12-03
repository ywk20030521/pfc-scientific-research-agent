"""Select the interpreter actually used by the installed plugin runtime."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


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


def select_runtime_python(
    root: str | Path,
    *,
    fallback: str | Path | None = None,
) -> Path:
    layout = Path(root).resolve()
    candidates: list[Path] = []
    configured = os.environ.get("PFC_PLUGIN_PYTHON", "").strip()
    if configured:
        candidates.append(Path(configured).expanduser())
    pointer = layout / "runtime" / "python-path.txt"
    if pointer.is_file():
        value = pointer.read_text(encoding="utf-8").strip()
        if value:
            candidates.append(Path(value).expanduser())
    candidates.extend([
        layout / ".venv" / "Scripts" / "python.exe",
        layout / ".venv" / "bin" / "python",
    ])
    if fallback:
        candidates.append(Path(fallback).expanduser())
    candidates.append(Path(sys.executable))
    for candidate in candidates:
        if candidate.is_file() and _can_run(candidate):
            return candidate.resolve()
    return Path(sys.executable).resolve()
