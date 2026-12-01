#!/usr/bin/env bash
# One-command installer for the PFC Scientific Research Agent plugin (Unix/macOS).
# Builds the package, materializes the target host's OFFICIAL layout, installs it
# to the host's official location, and runs the doctor check.
#
# Host-official targets:
#   codex      : codex plugin marketplace add + codex plugin add (root plugin.json)
#   claude     : ~/.claude/plugins/<name> via claude plugin marketplace add
#   workbuddy  : ~/.workbuddy/plugins/marketplaces/... (copied install tree)
#   zcode      : plugin tree with absolute root paths (host plugin manager)
#   cursor     : <project>/.cursor/hooks.json + skills/
#   gemini     : <project>/.gemini/settings.json + skills/
#   kimi/trae/deepseek-harness : <project>/AGENTS.md + skills/
set -euo pipefail

PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PFC_PLUGIN_PYTHON:-python}"
HOST=""
FORCE=0
SKIP_BUILD=0
PROJECT_DIR="$PWD"

usage() {
  cat <<'EOF'
Usage: ./install.sh --host <name> [options]

Options:
  --host <name>       Required. One of: codex claude cursor gemini zcode
                      workbuddy kimi trae deepseek-harness
  --python <path>     Python interpreter (default: $PFC_PLUGIN_PYTHON or python)
  --project <dir>     Project dir for project-scoped hooks (default: cwd)
  --force             Overwrite a differing existing hook config
  --skip-build        Skip building dist/ (reuse existing build)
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
    --project) PROJECT_DIR="${2:-}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "$HOST" ]]; then
  echo "ERROR: --host is required." >&2
  usage >&2
  exit 2
fi

command -v "$PYTHON" >/dev/null 2>&1 || { echo "ERROR: python not found: $PYTHON" >&2; exit 1; }

BUILD="$PLUGIN_ROOT/dist/pfc-expert-plugin"
if [[ "$SKIP_BUILD" -eq 0 ]]; then
  echo "[1/4] Building plugin package ..."
  "$PYTHON" "$PLUGIN_ROOT/scripts/build_package.py" --output "$BUILD"
fi

echo "[2/4] Materializing host-official layout for: $HOST ..."
STAGE="$PLUGIN_ROOT/dist/host-$HOST"
DEPLOY_ARGS=(--host "$HOST" --source "$BUILD" --output "$STAGE" --plugin-root "$PLUGIN_ROOT")
"$PYTHON" "$PLUGIN_ROOT/scripts/host_official_install.py" "${DEPLOY_ARGS[@]}"

echo "[3/4] Installing to host-official location ..."
case "$HOST" in
  codex)
    CODEX="${CODEX_BIN:-codex}"
    command -v "$CODEX" >/dev/null 2>&1 || { echo "ERROR: codex CLI not found; set CODEX_BIN" >&2; exit 1; }
    if ! "$CODEX" plugin marketplace list --json 2>/dev/null | grep -q '"name": "pfc-local"'; then
      "$CODEX" plugin marketplace add "$PLUGIN_ROOT" --json
    fi
    "$CODEX" plugin add "pfc-scientific-research-agent@pfc-local" --json
    ;;
  claude)
    CLAUDE="${CLAUDE_BIN:-claude}"
    command -v "$CLAUDE" >/dev/null 2>&1 || { echo "ERROR: claude CLI not found; set CLAUDE_BIN" >&2; exit 1; }
    "$CLAUDE" plugin marketplace add "$PLUGIN_ROOT"
    "$CLAUDE" plugin install pfc-scientific-research-agent
    ;;
  cursor|gemini|kimi|trae|deepseek-harness)
    if [[ "$HOST" == "cursor" ]]; then
      TARGET_DIR="$PROJECT_DIR/.cursor"; cp -r "$STAGE/.cursor/." "$TARGET_DIR/" 2>/dev/null || { mkdir -p "$TARGET_DIR"; cp -r "$STAGE/.cursor/." "$TARGET_DIR/"; }
      echo "  hooks -> $PROJECT_DIR/.cursor/hooks.json"
    elif [[ "$HOST" == "gemini" ]]; then
      TARGET_DIR="$PROJECT_DIR/.gemini"; mkdir -p "$TARGET_DIR"; cp "$STAGE/.gemini/settings.json" "$TARGET_DIR/settings.json"
      echo "  hooks -> $PROJECT_DIR/.gemini/settings.json"
    else
      cp "$STAGE/AGENTS.md" "$PROJECT_DIR/AGENTS.md"
      echo "  rules -> $PROJECT_DIR/AGENTS.md"
    fi
    # Project-scoped hosts also need the skills and hook scripts available.
    ASSET_ROOT="$PROJECT_DIR/.pfc-scientific-research-agent"
    mkdir -p "$ASSET_ROOT"
    for d in skills hooks workflow policies knowledge context agents assets profile tools scripts; do
      if [[ -d "$STAGE/$d" ]]; then
        cp -r "$STAGE/$d" "$ASSET_ROOT/$d"
      fi
    done
    echo "  plugin assets -> $ASSET_ROOT/"
    ;;
  workbuddy|zcode)
    echo "  Host-managed install tree ready at: $STAGE"
    echo "  Point your host at this directory or copy it into its plugin root."
    ;;
  *)
    echo "ERROR: unsupported host $HOST" >&2; exit 2 ;;
esac

echo "[4/4] Doctor check ..."
"$PYTHON" "$PLUGIN_ROOT/scripts/plugin_status.py" doctor | head -c 400 || true
echo
echo "Installed ($HOST). Start a new agent session so the host loads the hooks."
echo "Note: Codex/Claude plugin hooks may require /hooks review+trust on first use."
