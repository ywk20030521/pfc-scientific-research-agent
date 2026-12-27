"""Generate and validate host hook configs from one canonical manifest.

Installed hook commands never depend on a host-provided plugin-root variable.
They use an absolute launcher path materialized for the actual install layout.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOOKS_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = HOOKS_DIR / "hook_manifest.json"
LAUNCHER_NAME = "hook_launcher.py"
INSTALL_RECORD_NAME = ".pfc_hook_install.json"
CURSOR_EVENT_MAP = {
    "SessionStart": "sessionStart",
    "UserPromptSubmit": "beforeSubmitPrompt",
    "Stop": "stop",
}


class HookConfigError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_manifest() -> dict[str, Any]:
    try:
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HookConfigError("cannot read hook manifest: %s" % exc) from exc
    if data.get("plugin_id") != "pfc-scientific-research-agent":
        raise HookConfigError("unexpected hook manifest plugin_id")
    if data.get("launcher") != "hooks/%s" % LAUNCHER_NAME:
        raise HookConfigError("unexpected launcher path")
    return data


def host_names() -> list[str]:
    return sorted(load_manifest().get("hosts", {}))


def host_spec(host: str) -> dict[str, Any]:
    manifest = load_manifest()
    try:
        return dict(manifest["hosts"][host])
    except KeyError as exc:
        raise HookConfigError("unsupported hook host: %s" % host) from exc


def config_relative_path(host: str) -> Path:
    return Path(str(host_spec(host)["config"]))


def config_path_for(layout_root: Path, host: str) -> Path:
    return Path(layout_root).resolve() / config_relative_path(host)


def record_path_for(layout_root: Path) -> Path:
    return Path(layout_root).resolve() / "hooks" / INSTALL_RECORD_NAME


def normalize_path(path: Path) -> str:
    return str(Path(path).resolve()).replace("\\", "/")


def python_executable_path() -> Path:
    """Return the absolute interpreter that installed hooks are bound to."""
    try:
        executable = Path(sys.executable).resolve(strict=True)
    except OSError as exc:
        raise HookConfigError("cannot resolve the hook Python interpreter: %s" % exc) from exc
    if not executable.is_absolute() or not executable.is_file():
        raise HookConfigError("hook Python interpreter is not an absolute file: %s" % executable)
    return executable


def _quoted_path(path: Path) -> str:
    rendered = normalize_path(path)
    if any(character in rendered for character in ('"', "\r", "\n", "\0")):
        raise HookConfigError("hook path contains an unsupported character: %r" % rendered)
    return '"%s"' % rendered


def event_command(
    host: str,
    layout_root: Path,
    event: str,
    *,
    python_executable: str | Path | None = None,
) -> str:
    if event not in host_spec(host)["events"]:
        raise HookConfigError("event %s is not registered for %s" % (event, host))
    launcher = Path(layout_root).resolve() / "hooks" / LAUNCHER_NAME
    executable = Path(python_executable).resolve() if python_executable else python_executable_path()
    return "%s -I -X utf8 %s %s %s" % (
        _quoted_path(executable),
        _quoted_path(launcher),
        event,
        host,
    )


def _nested_hook(
    event: str,
    host: str,
    layout_root: Path,
    manifest: dict[str, Any],
    *,
    gemini: bool = False,
    python_executable: str | Path | None = None,
) -> dict[str, Any]:
    event_spec = manifest["events"][event]
    hook: dict[str, Any] = {
        "type": "command",
        "command": event_command(
            host,
            layout_root,
            event,
            python_executable=python_executable,
        ),
        "timeout": int(manifest.get("timeout_seconds", 15)),
    }
    if gemini:
        hook["name"] = "pfc-%s" % event.lower()
    else:
        hook["description"] = event_spec.get("description", event)
    group: dict[str, Any] = {"hooks": [hook]}
    if event_spec.get("matcher"):
        group["matcher"] = event_spec["matcher"]
    return group


def build_config(
    host: str,
    layout_root: Path,
    *,
    python_executable: str | Path | None = None,
) -> dict[str, Any]:
    manifest = load_manifest()
    spec = host_spec(host)
    events = list(spec["events"])
    schema = spec["schema"]

    if schema == "cursor":
        hooks: dict[str, list[dict[str, str]]] = {}
        for event in events:
            hooks[CURSOR_EVENT_MAP[event]] = [
                {
                    "command": event_command(
                        host,
                        layout_root,
                        event,
                        python_executable=python_executable,
                    )
                }
            ]
        return {"version": 1, "hooks": hooks}

    hooks = {
        event: [
            _nested_hook(
                event,
                host,
                layout_root,
                manifest,
                gemini=(host == "gemini"),
                python_executable=python_executable,
            )
        ]
        for event in events
    }
    config = {
        "description": "PFC mandatory workflow hooks for %s (absolute install binding)." % host,
        "hooks": hooks,
    }
    if host != "codex":
        config.update({"_host": host, "_binding": "absolute"})
    return config


def _commands(config: dict[str, Any], host: str) -> list[str]:
    if host == "cursor":
        return [
            str(item.get("command", ""))
            for items in config.get("hooks", {}).values()
            for item in items
        ]
    return [
        str(hook.get("command", ""))
        for groups in config.get("hooks", {}).values()
        for group in groups
        for hook in group.get("hooks", [])
    ]


def validate_config(
    config: dict[str, Any],
    host: str,
    layout_root: Path,
    *,
    python_executable: str | Path | None = None,
) -> list[str]:
    errors: list[str] = []
    if host == "codex":
        for field in sorted(config.keys() - {"description", "hooks"}):
            errors.append("unknown Codex hook config field: %s" % field)
    rendered = json.dumps(config, ensure_ascii=False)
    if "${" in rendered or "<ABS_PLUGIN_ROOT>" in rendered or "<PLUGIN_ROOT>" in rendered:
        errors.append("unexpanded root placeholder remains")
    spec = host_spec(host)
    events = list(spec["events"])
    if host == "cursor":
        expected_events = {CURSOR_EVENT_MAP[event] for event in events}
        actual_events = set(config.get("hooks", {}))
    else:
        expected_events = set(events)
        actual_events = set(config.get("hooks", {}))
    if actual_events != expected_events:
        errors.append("events mismatch: expected=%s actual=%s" %
                      (sorted(expected_events), sorted(actual_events)))
    expected = [
        event_command(host, layout_root, event, python_executable=python_executable)
        for event in events
    ]
    actual = _commands(config, host)
    if actual != expected:
        errors.append("commands do not exactly match the canonical launcher binding")
    return errors


def write_config(
    layout_root: Path,
    host: str,
    *,
    python_executable: str | Path | None = None,
) -> Path:
    config = build_config(host, layout_root, python_executable=python_executable)
    errors = validate_config(
        config,
        host,
        layout_root,
        python_executable=python_executable,
    )
    if errors:
        raise HookConfigError("; ".join(errors))
    target = config_path_for(layout_root, host)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temp, target)
    return target


def write_install_record(
    layout_root: Path,
    host: str,
    *,
    python_executable: str | Path | None = None,
) -> Path:
    layout_root = Path(layout_root).resolve()
    manifest = load_manifest()
    config = config_path_for(layout_root, host)
    launcher = layout_root / "hooks" / LAUNCHER_NAME
    scripts = {}
    for event in host_spec(host)["events"]:
        relative = str(manifest["events"][event]["script"])
        path = layout_root / relative
        if not path.is_file():
            raise HookConfigError("missing hook script: %s" % path)
        scripts[relative] = sha256_file(path)
    if not launcher.is_file() or not config.is_file():
        raise HookConfigError("launcher or generated config is missing")
    record = {
        "schema_version": "1.0.0",
        "plugin_id": manifest["plugin_id"],
        "host": host,
        "layout_root": normalize_path(layout_root),
        "python_executable": normalize_path(
            Path(python_executable) if python_executable else python_executable_path()
        ),
        "python_mode": "isolated",
        "config": config_relative_path(host).as_posix(),
        "config_sha256": sha256_file(config),
        "launcher": "hooks/%s" % LAUNCHER_NAME,
        "launcher_sha256": sha256_file(launcher),
        "manifest": "hooks/hook_manifest.json",
        "manifest_sha256": sha256_file(MANIFEST_PATH),
        "scripts": scripts,
        "verified_at": datetime.now(timezone.utc).isoformat(),
    }
    target = record_path_for(layout_root)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temp, target)
    return target


def materialize(
    layout_root: Path,
    host: str,
    *,
    python_executable: str | Path | None = None,
) -> dict[str, str]:
    config = write_config(
        layout_root,
        host,
        python_executable=python_executable,
    )
    record = write_install_record(
        layout_root,
        host,
        python_executable=python_executable,
    )
    return {
        "host": host,
        "layout_root": normalize_path(layout_root),
        "config": str(config),
        "record": str(record),
    }
