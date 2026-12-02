#!/usr/bin/env python3
"""Single fail-closed launcher for every PFC host hook.

The launcher never reads a host plugin-root variable. It derives its root from
its own resolved path and verifies the install record before dispatching.
"""

from __future__ import annotations

import hashlib
import json
import runpy
import sys
from pathlib import Path
from typing import Any

HOOKS_DIR = Path(__file__).resolve().parent
LAYOUT_ROOT = HOOKS_DIR.parent
RECORD_PATH = HOOKS_DIR / ".pfc_hook_install.json"
MANIFEST_PATH = HOOKS_DIR / "hook_manifest.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _fail(message: str) -> int:
    print("PFC_HOOK_CONFIG_ERROR: %s" % message, file=sys.stderr)
    return 2


def _resolve_target(event: str, host: str) -> tuple[Path, Path]:
    try:
        record: dict[str, Any] = json.loads(RECORD_PATH.read_text(encoding="utf-8"))
        manifest: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("cannot read hook install record or manifest: %s" % exc) from exc

    if record.get("plugin_id") != "pfc-scientific-research-agent":
        raise ValueError("install record plugin identity mismatch")
    if record.get("host") != host:
        raise ValueError("config host %s does not match installed host %s" %
                         (host, record.get("host")))
    recorded_root = Path(str(record.get("layout_root", ""))).resolve()
    if recorded_root != LAYOUT_ROOT.resolve():
        raise ValueError("install root mismatch: record=%s actual=%s" %
                         (recorded_root, LAYOUT_ROOT.resolve()))
    recorded_python = Path(str(record.get("python_executable", ""))).resolve()
    actual_python = Path(sys.executable).resolve()
    if record.get("python_mode") != "isolated":
        raise ValueError("installed hook does not require isolated Python mode")
    if recorded_python != actual_python:
        raise ValueError("interpreter mismatch: record=%s actual=%s" %
                         (recorded_python, actual_python))
    if _sha256(Path(__file__).resolve()) != record.get("launcher_sha256"):
        raise ValueError("launcher hash mismatch")
    if _sha256(MANIFEST_PATH) != record.get("manifest_sha256"):
        raise ValueError("manifest hash mismatch")
    config = LAYOUT_ROOT / str(record.get("config", ""))
    if not config.is_file() or _sha256(config) != record.get("config_sha256"):
        raise ValueError("materialized hook config is missing or changed")
    event_spec = manifest.get("events", {}).get(event)
    if not isinstance(event_spec, dict):
        raise ValueError("unknown hook event: %s" % event)
    relative = str(event_spec.get("script", ""))
    script = LAYOUT_ROOT / relative
    expected_hash = record.get("scripts", {}).get(relative)
    if not script.is_file() or not expected_hash or _sha256(script) != expected_hash:
        raise ValueError("hook script is missing or changed: %s" % relative)
    return script, config


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        return _fail("usage: hook_launcher.py <event> <host>")
    event, host = args
    try:
        script, _config = _resolve_target(event, host)
        sys.argv = [str(script), event, host]
        runpy.run_path(str(script), run_name="__main__")
        return 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        return code
    except Exception as exc:  # fail closed for every dispatch/config failure
        return _fail("%s: %s" % (type(exc).__name__, exc))


if __name__ == "__main__":
    raise SystemExit(main())
