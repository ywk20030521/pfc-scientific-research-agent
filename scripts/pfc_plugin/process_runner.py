"""Run plugin CLIs and enforce the gateway JSON result contract."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .runtime import plugin_root

ROOT = plugin_root()


def _invalid_number(value: str) -> None:
    raise ValueError("invalid JSON number: " + value)


def _parse_output(stdout: str, *, watch: bool) -> dict[str, Any]:
    decoder = json.JSONDecoder(parse_constant=_invalid_number)
    result, end = decoder.raw_decode(stdout)
    # Only bridge watch emits a stream of progress objects before its result.
    while watch and isinstance(result, dict) and "task_status" in result and "status" not in result:
        stdout = stdout[end:].lstrip()
        result, end = decoder.raw_decode(stdout)
    if stdout[end:].strip() or not isinstance(result, dict):
        raise ValueError("expected one process result")
    if not isinstance(result.get("status"), str) or not result["status"].strip():
        raise ValueError("missing result status")
    return result


def unknown_outcome(exc: Exception) -> dict[str, Any]:
    return {
        "status": "FAIL", "error": "PROCESS_OUTCOME_UNKNOWN",
        "message": str(exc), "outcome_unknown": True,
    }


def run_script(
    script: Path,
    arguments: list[str],
    *,
    timeout: float = 3600,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    python = os.environ.get("PFC_GATEWAY_PYTHON") or sys.executable
    try:
        process = subprocess.run(
            [python, "-X", "utf8", str(script), *arguments],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except (subprocess.TimeoutExpired, TimeoutError, ConnectionError) as exc:
        return unknown_outcome(exc)
    except OSError as exc:
        return {"status": "FAIL", "error": "PROCESS_START_FAILED", "message": str(exc)}

    stdout = process.stdout.strip()
    try:
        result = _parse_output(
            stdout, watch=script.name == "bridge_session.py" and arguments[:1] == ["watch"],
        )
    except ValueError:
        result = {
            "status": "FAIL", "error": "INVALID_PROCESS_RESULT",
            "stdout": stdout, "outcome_unknown": True,
        }
    if process.returncode or result["status"] == "FAIL":
        if result.get("side_effects") == "NONE":
            # Authoritative script-level declaration: failure occurred before any
            # external engine submission side effect. Never mark outcome unknown.
            result["outcome_unknown"] = False
        elif result["status"] != "FAIL" or str(result.get("error_type")) in {
            "TimeoutExpired", "TimeoutError", "ConnectionError", "ConnectionResetError",
            "BrokenPipeError", "ConnectionAbortedError",
        }:
            result["outcome_unknown"] = True
        result.update(status="FAIL", returncode=process.returncode, stderr=process.stderr.strip())
        result.setdefault("error", "PROCESS_FAILED")
    return result
