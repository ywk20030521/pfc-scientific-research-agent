"""Run plugin CLIs and enforce the gateway JSON result contract."""

from __future__ import annotations

import json
import os
import queue
import threading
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


def _environment():
    env = os.environ.copy()
    env["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    python = os.environ.get("PFC_GATEWAY_PYTHON") or sys.executable
    return env, python


class LiveStatusWorker:
    """One isolated status-only adapter per gateway. Never replay a lost request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process = None

    @staticmethod
    def _read(stream, replies):
        try:
            with stream:
                for line in stream:
                    replies.put(line)
        finally:
            replies.put(None)

    def close(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
            self._reader.join(timeout=1)

    def _start(self, env, python):
        self._replies = queue.Queue()
        self._process = subprocess.Popen(
            [python, "-X", "utf8", str(ROOT / "scripts/hl_gateway_adapter.py"), "live-status"],
            cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, encoding="utf-8",
        )
        self._environment = env
        self._reader = threading.Thread(
            target=self._read, args=(self._process.stdout, self._replies), daemon=True,
        )
        self._reader.start()

    def query(self, project, run_id, thresholds, *, timeout=45.0):
        with self._lock:
            env, python = _environment()
            if self._process is None or self._environment != env or self._process.poll() is not None:
                self.close()
                try:
                    self._start(env, python)
                except OSError as exc:
                    return {"status": "FAIL", "error": "PROCESS_START_FAILED", "message": str(exc)}
            try:
                request = json.dumps([project, run_id, thresholds], allow_nan=False)
                self._process.stdin.write(request + "\n")
                self._process.stdin.flush()
                line = self._replies.get(timeout=timeout)
                if line is None:
                    raise ConnectionError("Live status adapter exited")
                return _parse_output(line, watch=False)
            except (OSError, ValueError, queue.Empty) as exc:
                self.close()
                return unknown_outcome(TimeoutError("Live status timed out") if isinstance(exc, queue.Empty) else exc)


def run_script(
    script: Path,
    arguments: list[str],
    *,
    timeout: float = 3600,
) -> dict[str, Any]:
    env, python = _environment()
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
