#!/usr/bin/env python3
"""Rebind and verify hooks in a plugin tree installed by a host manager."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "scripts"))
import hook_config  # noqa: E402
import hook_preflight  # noqa: E402
import mcp_config  # noqa: E402

PLUGIN_NAME = "pfc-scientific-research-agent"


def installed_python(layout_root: Path, requested: str | None = None) -> Path:
    candidates = [Path(requested)] if requested else [
        layout_root / ".venv" / "Scripts" / "python.exe",
        layout_root / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        candidate = candidate.expanduser().resolve()
        if not candidate.is_file():
            continue
        process = subprocess.run(
            [str(candidate), "-I", "-c", "import sys; print(sys.executable)"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        if process.returncode == 0 and process.stdout.strip():
            if process.stdout.strip():
                return candidate
    if requested:
        raise ValueError("requested hook Python runtime is not executable: %s" % requested)
    return Path(sys.executable).resolve()


def runtime_python(layout_root: Path, requested: str | None = None) -> Path:
    candidate = installed_python(layout_root, requested)
    process = subprocess.run(
        [str(candidate), "-I", "-X", "utf8", "-c", "import sys; print(sys.executable)"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        timeout=20,
    )
    if process.returncode != 0 or not process.stdout.strip():
        raise ValueError("hook Python runtime did not report sys.executable")
    runtime = Path(process.stdout.strip()).resolve()
    if not runtime.is_file():
        raise ValueError("hook Python runtime is missing")
    return runtime


def _manifest_identity(root: Path) -> str | None:
    for relative in ("plugin.json", ".claude-plugin/plugin.json",
                     ".workbuddy-plugin/plugin.json"):
        path = root / relative
        if not path.is_file():
            continue
        try:
            manifest = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(manifest, dict):
            continue
        name = manifest.get("name")
        if isinstance(name, str) and name:
            return name
    return None


def discover_installed_plugin(config_root: Path) -> Path:
    config_root = config_root.resolve()
    plugins_root = config_root / "plugins"
    if not plugins_root.is_dir():
        raise ValueError("host plugin directory does not exist: %s" % plugins_root)

    candidates: list[Path] = []
    for manifest in plugins_root.rglob("plugin.json"):
        root = manifest.parent
        if not (root / "hooks" / "hook_manifest.json").is_file():
            continue
        if _manifest_identity(root) != PLUGIN_NAME:
            continue
        try:
            root.resolve().relative_to(config_root)
        except ValueError:
            continue
        candidates.append(root.resolve())
    candidates = sorted(set(candidates))
    if not candidates:
        raise ValueError(
            "installed %s plugin tree was not found under %s" % (PLUGIN_NAME, config_root)
        )
    return max(candidates, key=lambda path: (path.stat().st_mtime_ns, str(path)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=hook_config.host_names())
    parser.add_argument(
        "--config-root",
        required=True,
        help="Host config root (for example ~/.codex or ~/.claude)",
    )
    parser.add_argument(
        "--python",
        help="Python runtime to pin; defaults to the installed plugin .venv",
    )
    args = parser.parse_args()
    try:
        layout_root = discover_installed_plugin(Path(args.config_root))
        candidate_python = installed_python(layout_root, args.python)
        python_executable = runtime_python(layout_root, str(candidate_python))
        mcp_path = mcp_config.materialize(layout_root, candidate_python)
        binding = hook_config.materialize(
            layout_root,
            args.host,
            python_executable=python_executable,
        )
        preflight = hook_preflight.preflight(
            layout_root,
            args.host,
            python_executable=str(python_executable),
        )
        if preflight.get("status") != "PASS":
            raise RuntimeError("hook preflight failed after host installation")
        from pfc_plugin.install_manifest import write_install_manifest

        install_manifest = write_install_manifest(layout_root, host=args.host)
    except (OSError, ValueError, RuntimeError, hook_config.HookConfigError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({
        "status": "PASS",
        "host": args.host,
        "layout_root": str(layout_root),
        "python_executable": str(python_executable),
        "mcp_config": str(mcp_path),
        "binding": binding,
        "preflight": preflight,
        "install_manifest": install_manifest,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
