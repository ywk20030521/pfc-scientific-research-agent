#!/usr/bin/env bash
# Portable installer for the PFC Scientific Research Agent plugin (Unix/macOS).
# Mirrors install.ps1's intent: build the package, deploy the host hook config,
# and run the doctor check. Windows users use install.ps1 instead.
set -euo pipefail

PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PFC_PLUGIN_PYTHON:-python}"
HOST=""
FORCE=0
SKIP_BUILD=0

usage() {
  cat <<'EOF'
Usage: ./install.sh --host <name> [options]

Options:
  --host <name>       Required. One of: claude codex cursor gemini zcode
                      workbuddy kimi trae deepseek-harness
  --python <path>     Python interpreter (default: $PFC_PLUGIN_PYTHON or python)
  --force             Overwrite a differing existing hook config
  --skip-build        Skip building dist/ (hook deploy only)
  -h, --help          Show this help

Env:
  PFC_PLUGIN_PYTHON   Default Python interpreter
  PFC_INSTALL_ROOT    Itasca install root (for Console discovery at runtime)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="${2:-}"; shift 2 ;;
    --python) PYTHON="${2:-}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "$HOST" ]]; then
  echo "ERROR: --host is required. Run --list to see hosts." >&2
  "$PYTHON" "$PLUGIN_ROOT/hooks/deploy_host.py" --list 2>/dev/null || true
  exit 2
fi

command -v "$PYTHON" >/dev/null 2>&1 || { echo "ERROR: python not found: $PYTHON" >&2; exit 1; }

if [[ "$SKIP_BUILD" -eq 0 ]]; then
  echo "[1/3] Building plugin package ..."
  "$PYTHON" "$PLUGIN_ROOT/scripts/build_package.py" --output "$PLUGIN_ROOT/dist/pfc-expert-plugin"
fi

echo "[2/3] Deploying hook config for host: $HOST ..."
DEPLOY_ARGS=(--host "$HOST" --plugin-root "$PLUGIN_ROOT")
[[ "$FORCE" -eq 1 ]] && DEPLOY_ARGS+=(--force)
"$PYTHON" "$PLUGIN_ROOT/hooks/deploy_host.py" "${DEPLOY_ARGS[@]}"

echo "[3/3] Doctor check ..."
"$PYTHON" "$PLUGIN_ROOT/scripts/plugin_status.py" doctor

echo "Installed. Start a new agent session so the host loads the hooks."
echo "Verify anytime: python hooks/deploy_host.py --verify"
