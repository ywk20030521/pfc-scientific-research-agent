#!/usr/bin/env python3
"""Validate and execute every materialized hook without trusting host variables."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_config  # noqa: E402
import scope_gate  # noqa: E402

PROMPT_EVENTS = {"UserPromptSubmit", "BeforeAgent"}


def _input_for(event: str) -> dict[str, Any]:
    if event in PROMPT_EVENTS:
        return {"user_prompt": "你好", "prompt": "你好"}
    return {}


def _semantic_error(event: str, output: dict[str, Any]) -> str | None:
    rendered = json.dumps(output, ensure_ascii=False)
    if event == "SessionStart":
        if "PFC_WORKFLOW_IGNITION" in rendered or "PFC_PROMPT_GATE" in rendered:
            return "SessionStart injected PFC workflow instructions without a prompt"
    elif event in PROMPT_EVENTS:
        if "PFC_PROMPT_GATE" in rendered:
            return "neutral prompt triggered the PFC prompt gate"
    elif event in {"Stop", "AfterAgent"}:
        if output.get("decision") in {"block", "deny"}:
            return "neutral stop was blocked without an active PFC scope"
    return None


def _commands(config: dict[str, Any], host: str) -> list[tuple[str, str]]:
    if host == "cursor":
        inverse = {value: key for key, value in hook_config.CURSOR_EVENT_MAP.items()}
        return [
            (inverse[event], str(item.get("command", "")))
            for event, items in config.get("hooks", {}).items()
            for item in items
        ]
    commands: list[tuple[str, str]] = []
    for event, groups in config.get("hooks", {}).items():
        for group in groups:
            for hook in group.get("hooks", []):
                commands.append((event, str(hook.get("command", ""))))
    return commands


def preflight(layout_root: Path, host: str, *, python_executable: str | None = None) -> dict[str, Any]:
    layout_root = Path(layout_root).resolve()
    config_path = hook_config.config_path_for(layout_root, host)
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "FAIL", "error": "cannot read config: %s" % exc}

    record_path = hook_config.record_path_for(layout_root)
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "FAIL", "error": "cannot read install record: %s" % exc}
    if record.get("host") != host:
        return {"status": "FAIL", "error": "install record host mismatch"}
    recorded_python = Path(str(record.get("python_executable", ""))).resolve()
    if record.get("python_mode") != "isolated":
        return {"status": "FAIL", "error": "install record does not require isolated Python mode"}
    if not recorded_python.is_absolute() or not recorded_python.is_file():
        return {"status": "FAIL", "error": "recorded hook Python interpreter is missing"}
    if python_executable is not None:
        requested_python = Path(python_executable).resolve()
        if requested_python != recorded_python:
            return {
                "status": "FAIL",
                "error": "preflight interpreter mismatch: configured=%s requested=%s"
                % (recorded_python, requested_python),
            }
    errors = hook_config.validate_config(
        config,
        host,
        layout_root,
        python_executable=recorded_python,
    )
    if errors:
        return {"status": "FAIL", "errors": errors, "config": str(config_path)}

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="pfc-hook-preflight-") as temp:
        temp_root = Path(temp)
        polluted = temp_root / "PortableGit"
        polluted.mkdir()
        isolated_home = temp_root / "home"
        isolated_home.mkdir()
        env = os.environ.copy()
        for name in (
            "PLUGIN_ROOT",
            "CODEBUDDY_PLUGIN_ROOT",
            "CLAUDE_PLUGIN_ROOT",
            "CODEX_PLUGIN_ROOT",
            "WORKBUDDY_PLUGIN_ROOT",
        ):
            env[name] = str(polluted)
        env["PYTHONPATH"] = str(polluted)
        env["PYTHONHOME"] = str(polluted)
        env["PFC_WORKFLOW_DIR"] = str(temp_root / "no-workflow")
        env["PFC_PROJECT_ROOTS"] = str(temp_root / "no-project")
        env["PFC_LEGACY_WORKFLOW_DIR"] = ""
        env["HOME"] = str(isolated_home)
        env["USERPROFILE"] = str(isolated_home)

        for event, command in _commands(config, host):
            argv = shlex.split(command, posix=True)
            if len(argv) < 5 or argv[1:4] != ["-I", "-X", "utf8"]:
                results.append({"event": event, "status": "FAIL",
                                "error": "command does not use the absolute isolated UTF-8 Python form"})
                continue
            command_python = Path(argv[0]).resolve()
            if command_python != recorded_python:
                results.append({"event": event, "status": "FAIL",
                                "error": "command interpreter does not match the install record"})
                continue
            try:
                process = subprocess.run(
                    argv,
                    input=json.dumps(_input_for(event), ensure_ascii=True),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="strict",
                    cwd=temp_root,
                    env=env,
                    timeout=20,
                )
            except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired) as exc:
                results.append({"event": event, "status": "FAIL", "error": str(exc)})
                continue
            detail: dict[str, Any] = {
                "event": event,
                "returncode": process.returncode,
                "stdout": process.stdout.strip()[:500],
                "stderr": process.stderr.strip()[:500],
            }
            if process.returncode != 0:
                detail["status"] = "FAIL"
                results.append(detail)
                continue
            try:
                output = json.loads(process.stdout or "{}")
            except json.JSONDecodeError:
                detail["status"] = "FAIL"
                detail["error"] = "stdout is not one JSON object"
                results.append(detail)
                continue
            detail["status"] = "PASS" if isinstance(output, dict) else "FAIL"
            if detail["status"] == "PASS":
                semantic_error = _semantic_error(event, output)
                if semantic_error:
                    detail["status"] = "FAIL"
                    detail["error"] = semantic_error
                elif event in PROMPT_EVENTS:
                    positive_session = "preflight-positive-%s" % host
                    try:
                        positive = subprocess.run(
                            argv,
                            input=json.dumps({
                                "user_prompt": "PFC 建模",
                                "prompt": "PFC 建模",
                                "session_id": positive_session,
                            }, ensure_ascii=True),
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="strict",
                            cwd=temp_root,
                            env=env,
                            timeout=20,
                        )
                        positive_payload = json.loads(positive.stdout or "{}")
                    except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired,
                            json.JSONDecodeError) as exc:
                        positive_payload = {}
                        detail["status"] = "FAIL"
                        detail["error"] = "positive PFC prompt failed: %s" % exc
                    else:
                        if (
                            positive.returncode != 0
                            or "PFC_PROMPT_GATE"
                            not in json.dumps(positive_payload, ensure_ascii=False)
                        ):
                            detail["status"] = "FAIL"
                            detail["error"] = "PFC prompt did not trigger the prompt gate"
                    finally:
                        scope_gate.deactivate_scope({"session_id": positive_session})
            results.append(detail)

    passed = bool(results) and all(item["status"] == "PASS" for item in results)
    return {
        "status": "PASS" if passed else "FAIL",
        "host": host,
        "layout_root": str(layout_root),
        "config": str(config_path),
        "record": str(record_path),
        "environment_pollution": "host root variables deliberately set to a wrong directory",
        "events": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=hook_config.host_names())
    parser.add_argument("--layout-root", required=True)
    parser.add_argument("--python", default=sys.executable)
    args = parser.parse_args()
    result = preflight(Path(args.layout_root), args.host, python_executable=args.python)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
