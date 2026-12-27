"""Host-neutral discovery of installed PFC plugin records."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .layout import resource

PLUGIN_NAME = "pfc-scientific-research-agent"
WORKBUDDY_KEY = "pfc-scientific-research-agent@workbuddy-plugins-local"


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("expected JSON object: %s" % path)
    return data


def _same_path(left: str | Path, right: str | Path) -> bool:
    try:
        return Path(left).expanduser().resolve() == Path(right).expanduser().resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(str(left))) == os.path.normcase(
            os.path.abspath(str(right))
        )


def _manifest_identity(root: Path) -> str | None:
    return _manifest_record(root)[0]


def _manifest_record(root: Path) -> tuple[str | None, str | None]:
    for relative in (
        "plugin.json",
        ".claude-plugin/plugin.json",
        ".workbuddy-plugin/plugin.json",
    ):
        path = root / relative
        if not path.is_file():
            continue
        try:
            data = _read_json(path)
        except (OSError, ValueError):
            continue
        name = data.get("name")
        version = data.get("version")
        if isinstance(name, str) and name:
            return name, str(version) if version else None
    return None, None


def _filesystem_root(explicit_root: str | Path | None) -> dict[str, Any] | None:
    configured = explicit_root or os.environ.get("PFC_PLUGIN_INSTALL_TARGET")
    if not configured:
        return None
    root = Path(configured).expanduser().resolve()
    identity, version = _manifest_record(root)
    installed = identity == PLUGIN_NAME
    return {
        "mode": "filesystem_override",
        "installed": installed,
        "enabled": installed,
        "identity": identity,
        "matches": [{"installPath": str(root), "version": version, "enabled": installed}]
        if installed
        else [],
        "status": "PASS" if installed else "NOT_VERIFIED",
    }


def _workbuddy(config_root: Path) -> dict[str, Any] | None:
    registry_path = config_root / "plugins" / "installed_plugins.json"
    if not registry_path.is_file():
        return None
    try:
        registry = _read_json(registry_path)
        entries = (registry.get("plugins") or {}).get(WORKBUDDY_KEY) or []
        settings_path = config_root / "settings.json"
        enabled_plugins = (
            _read_json(settings_path).get("enabledPlugins", {})
            if settings_path.is_file()
            else {}
        )
        matches: list[dict[str, Any]] = []
        for item in entries:
            install_path = Path(str(item.get("installPath") or ""))
            manifest_path = install_path / ".workbuddy-plugin" / "plugin.json"
            if not manifest_path.is_file():
                continue
            manifest = _read_json(manifest_path)
            if manifest.get("name") != PLUGIN_NAME:
                continue
            matches.append({
                **item,
                "enabled": enabled_plugins.get(WORKBUDDY_KEY) is True,
                "manifest_version": manifest.get("version"),
            })
    except (OSError, ValueError) as exc:
        return {
            "mode": "workbuddy_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "FAIL",
            "reason": "%s: %s" % (type(exc).__name__, exc),
        }
    enabled = any(item.get("enabled") for item in matches)
    return {
        "mode": "workbuddy_plugin",
        "installed": bool(matches),
        "enabled": enabled,
        "matches": matches,
        "status": "PASS" if matches and enabled else "NOT_VERIFIED",
    }


def _claude(config_root: Path) -> dict[str, Any] | None:
    registry_path = config_root / "plugins" / "installed_plugins.json"
    if not registry_path.is_file():
        return None
    try:
        registry = _read_json(registry_path)
        settings_path = config_root / "settings.json"
        enabled_plugins = (
            _read_json(settings_path).get("enabledPlugins", {})
            if settings_path.is_file()
            else {}
        )
        matches: list[dict[str, Any]] = []
        for key, entries in (registry.get("plugins") or {}).items():
            if str(key).split("@", 1)[0] != PLUGIN_NAME:
                continue
            for item in entries or []:
                install_path = Path(str(item.get("installPath") or ""))
                manifest_path = install_path / ".claude-plugin" / "plugin.json"
                if not manifest_path.is_file():
                    manifest_path = install_path / "plugin.json"
                if not manifest_path.is_file():
                    continue
                manifest = _read_json(manifest_path)
                if manifest.get("name") != PLUGIN_NAME:
                    continue
                matches.append({
                    **item,
                    "enabled": enabled_plugins.get(key) is True,
                    "manifest_version": manifest.get("version"),
                })
    except (OSError, ValueError) as exc:
        return {
            "mode": "claude_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "FAIL",
            "reason": "%s: %s" % (type(exc).__name__, exc),
        }
    enabled = any(item.get("enabled") for item in matches)
    return {
        "mode": "claude_plugin",
        "installed": bool(matches),
        "enabled": enabled,
        "matches": matches,
        "status": "PASS" if matches and enabled else "NOT_VERIFIED",
    }


def _codex() -> dict[str, Any]:
    executable = shutil.which("codex")
    if not executable:
        return {
            "mode": "codex_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "NOT_VERIFIED",
            "reason": "codex CLI not found",
        }
    try:
        process = subprocess.run(
            [executable, "plugin", "list", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "mode": "codex_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "FAIL",
            "reason": "%s: %s" % (type(exc).__name__, exc),
        }
    if process.returncode != 0:
        return {
            "mode": "codex_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "NOT_VERIFIED",
            "reason": process.stderr.strip() or process.stdout.strip(),
        }
    try:
        payload = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        return {
            "mode": "codex_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "FAIL",
            "reason": "invalid Codex JSON: %s" % exc,
        }
    matches = [
        item for item in payload.get("installed", [])
        if PLUGIN_NAME in json.dumps(item, ensure_ascii=False)
    ]
    enabled = any(item.get("enabled") is True for item in matches)
    return {
        "mode": "codex_plugin",
        "installed": bool(matches),
        "enabled": enabled,
        "matches": matches,
        "status": "PASS" if matches and enabled else "NOT_VERIFIED",
    }


def discover_installation(
    *,
    host: str = "auto",
    home: str | Path | None = None,
    explicit_root: str | Path | None = None,
) -> dict[str, Any]:
    """Discover host records without assuming that Codex is installed."""
    host = host.lower()
    home_path = Path(home).expanduser() if home else Path.home()
    if host == "filesystem":
        result = _filesystem_root(explicit_root)
        return result or {
            "mode": "filesystem_override",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "NOT_VERIFIED",
            "reason": "no filesystem installation target was provided",
        }
    if host == "workbuddy":
        config_root = home_path / ".workbuddy"
        if home is None and os.environ.get("WORKBUDDY_CONFIG_DIR"):
            config_root = Path(os.environ["WORKBUDDY_CONFIG_DIR"]).expanduser()
        result = _workbuddy(config_root)
        return result or {
            "mode": "workbuddy_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "NOT_VERIFIED",
            "reason": "WorkBuddy installation registry not found",
        }
    if host == "codex":
        return _codex()
    if host in {"claude", "claude-code"}:
        config_root = home_path / ".claude"
        if home is None and os.environ.get("CLAUDE_CONFIG_DIR"):
            config_root = Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser()
        result = _claude(config_root)
        return result or {
            "mode": "claude_plugin",
            "installed": False,
            "enabled": False,
            "matches": [],
            "status": "NOT_VERIFIED",
            "reason": "Claude installation registry not found",
        }
    if host != "auto":
        raise ValueError("unsupported installation host: %s" % host)

    filesystem = _filesystem_root(explicit_root)
    if filesystem is not None:
        return filesystem
    workbuddy = _workbuddy(home_path / ".workbuddy")
    if workbuddy is not None:
        return workbuddy
    claude = _claude(home_path / ".claude")
    if claude is not None and claude.get("matches"):
        return claude
    return _codex()


def matching_record(
    installation: dict[str, Any],
    expected_root: str | Path,
) -> dict[str, Any] | None:
    for item in installation.get("matches", []):
        install_path = item.get("installPath") or item.get("source", {}).get("path")
        if install_path and _same_path(install_path, expected_root):
            return item
    matches = installation.get("matches") or []
    if installation.get("mode") == "codex_plugin" and len(matches) == 1:
        return matches[0]
    return None


def project_roots_status(root: str | Path) -> dict[str, Any]:
    """Report whether the standing project boundary can authorize anything.

    ``project_roots: []`` is a valid deny-by-default policy, but it cannot
    authorize a formal HL operation. Installation/doctor output must not call
    that boundary PASS without saying that no root is configured (BUG-03).
    """
    root = Path(root)
    path = resource(root, "policies") / "execution_boundary.json"
    try:
        policy = _read_json(path)
    except (OSError, ValueError) as exc:
        return {
            "status": "FAIL",
            "detail": "POLICY_UNREADABLE",
            "path": str(path),
            "error": str(exc),
        }
    env_name = str(policy.get("project_root_env") or "PFC_PROJECT_ROOTS")
    configured = [
        str(item) for item in policy.get("project_roots") or [] if str(item).strip()
    ]
    env_roots = [
        item.strip()
        for item in os.environ.get(env_name, "").split(os.pathsep)
        if item.strip()
    ]
    roots = configured + env_roots
    if roots:
        return {
            "status": "PASS",
            "detail": "PROJECT_ROOTS_CONFIGURED",
            "env": env_name,
            "roots": roots,
            "source": (
                "policy+env"
                if configured and env_roots
                else ("policy" if configured else "env")
            ),
        }
    return {
        "status": "FAIL",
        "detail": "PROJECT_ROOTS_UNSET",
        "env": env_name,
        "roots": [],
        "remediation": (
            "register at least one experiment root in "
            "%s or set %s" % (path.with_suffix(".yaml"), env_name)
        ),
    }
