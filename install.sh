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
#   opencode   : <project>/.opencode/ (self-contained pfc runtime + V2 plugin)
#   kimi/trae/deepseek-harness : <project>/AGENTS.md + skills/
set -euo pipefail

PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PFC_PLUGIN_PYTHON:-python}"
HOST=""
FORCE=0
SKIP_BUILD=0
PROJECT_DIR="$PWD"
HOOK_LAYOUT_ROOT=""
HOOK_HOST=""

same_file() {
  [[ -f "$1" && -f "$2" ]] && cmp -s "$1" "$2"
}

same_tree() {
  [[ -d "$1" && -d "$2" ]] || return 1
  diff -qr "$1" "$2" >/dev/null 2>&1
}

safe_copy_file() {
  local src="$1" dst="$2"
  if [[ -e "$dst" ]]; then
    same_file "$src" "$dst" && return 0
    if [[ "$FORCE" -ne 1 ]]; then
      echo "BLOCKED: target differs; use --force: $dst" >&2
      exit 3
    fi
  fi
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
}

safe_copy_tree() {
  local src="$1" dst="$2"
  if [[ -e "$dst" ]]; then
    same_tree "$src" "$dst" && return 0
    if [[ "$FORCE" -ne 1 ]]; then
      echo "BLOCKED: target differs; use --force: $dst" >&2
      exit 3
    fi
    rm -rf "$dst"
  fi
  mkdir -p "$(dirname "$dst")"
  cp -R "$src" "$dst"
}

usage() {
  cat <<'EOF'
Usage: ./install.sh --host <name> [options]

Options:
  --host <name>       Required. One of: codex claude cursor gemini zcode
                      workbuddy opencode kimi trae deepseek-harness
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
    MARKETPLACES_JSON="$("$CODEX" plugin marketplace list --json)"
    MARKETPLACE_OK="$("$PYTHON" -c \
      'import json,sys; data=json.loads(sys.argv[1]); expected=sys.argv[2].rstrip("/\\").lower(); print("1" if any(str(item.get("name"))=="pfc-local" and str(item.get("root","")).rstrip("/\\").lower()==expected for item in data.get("marketplaces", [])) else "0")' \
      "$MARKETPLACES_JSON" "$PLUGIN_ROOT")"
    if [[ "$MARKETPLACE_OK" != "1" ]]; then
      if printf '%s' "$MARKETPLACES_JSON" | grep -q '"name": "pfc-local"'; then
        "$CODEX" plugin marketplace remove pfc-local --json
      fi
      "$CODEX" plugin marketplace add "$PLUGIN_ROOT" --json
    fi
    "$CODEX" plugin add "pfc-scientific-research-agent@pfc-local" --json
    CODEX_HOME_DIR="${CODEX_HOME:-$HOME/.codex}"
    FINALIZE="$("$PYTHON" "$PLUGIN_ROOT/scripts/finalize_host_hooks.py" \
      --host codex --config-root "$CODEX_HOME_DIR")"
    printf '%s\n' "$FINALIZE"
    HOOK_LAYOUT_ROOT="$("$PYTHON" -c \
      'import json,sys; print(json.loads(sys.argv[1])["layout_root"])' "$FINALIZE")"
    HOOK_HOST="codex"
    ;;
  claude)
    CLAUDE="${CLAUDE_BIN:-claude}"
    command -v "$CLAUDE" >/dev/null 2>&1 || { echo "ERROR: claude CLI not found; set CLAUDE_BIN" >&2; exit 1; }
    "$CLAUDE" plugin marketplace add "$PLUGIN_ROOT"
    "$CLAUDE" plugin install pfc-scientific-research-agent
    CLAUDE_HOME_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
    FINALIZE="$("$PYTHON" "$PLUGIN_ROOT/scripts/finalize_host_hooks.py" \
      --host claude --config-root "$CLAUDE_HOME_DIR")"
    printf '%s\n' "$FINALIZE"
    HOOK_LAYOUT_ROOT="$("$PYTHON" -c \
      'import json,sys; print(json.loads(sys.argv[1])["layout_root"])' "$FINALIZE")"
    HOOK_HOST="claude"
    ;;
  opencode)
    OPENCODE_ROOT="$PROJECT_DIR/.opencode"
    mkdir -p "$OPENCODE_ROOT"
    safe_copy_tree "$STAGE/.opencode/pfc" "$OPENCODE_ROOT/pfc"
    safe_copy_tree "$STAGE/.opencode/plugins/pfc-opencode" \
      "$OPENCODE_ROOT/plugins/pfc-opencode"
    echo "  runtime -> $OPENCODE_ROOT/pfc; plugin -> $OPENCODE_ROOT/plugins/pfc-opencode"
    "$PYTHON" "$PLUGIN_ROOT/scripts/materialize_opencode.py" \
      --layout-root "$OPENCODE_ROOT" --python "$PYTHON"
    HOOK_LAYOUT_ROOT="$OPENCODE_ROOT/pfc"
    HOOK_HOST="opencode"
    ;;
  cursor|gemini|kimi|trae|deepseek-harness)
    if [[ "$HOST" == "cursor" ]]; then
      TARGET_DIR="$PROJECT_DIR/.cursor"; mkdir -p "$TARGET_DIR"
      safe_copy_file "$STAGE/.cursor/hooks.json" "$TARGET_DIR/hooks.json"
      safe_copy_tree "$STAGE/.cursor/hooks" "$TARGET_DIR/hooks"
      echo "  hooks -> $PROJECT_DIR/.cursor/hooks.json (+ self-contained .cursor/hooks/)"
      "$PYTHON" "$PLUGIN_ROOT/hooks/materialize_hooks.py" --host cursor --layout-root "$TARGET_DIR"
      "$PYTHON" "$PLUGIN_ROOT/hooks/hook_preflight.py" --host cursor --layout-root "$TARGET_DIR"
      HOOK_LAYOUT_ROOT="$TARGET_DIR"
      HOOK_HOST="cursor"
    elif [[ "$HOST" == "gemini" ]]; then
      TARGET_DIR="$PROJECT_DIR/.gemini"; mkdir -p "$TARGET_DIR"
      safe_copy_file "$STAGE/.gemini/settings.json" "$TARGET_DIR/settings.json"
      safe_copy_tree "$STAGE/.gemini/hooks" "$TARGET_DIR/hooks"
      echo "  hooks -> $PROJECT_DIR/.gemini/settings.json (+ self-contained .gemini/hooks/)"
      "$PYTHON" "$PLUGIN_ROOT/hooks/materialize_hooks.py" --host gemini --layout-root "$TARGET_DIR"
      "$PYTHON" "$PLUGIN_ROOT/hooks/hook_preflight.py" --host gemini --layout-root "$TARGET_DIR"
      HOOK_LAYOUT_ROOT="$TARGET_DIR"
      HOOK_HOST="gemini"
    else
      safe_copy_file "$STAGE/AGENTS.md" "$PROJECT_DIR/AGENTS.md"
      echo "  rules -> $PROJECT_DIR/AGENTS.md"
    fi
    # Skills and workflow assets (hooks live in the host-native dir above).
    ASSET_ROOT="$PROJECT_DIR/.pfc-scientific-research-agent"
    mkdir -p "$ASSET_ROOT"
    for d in skills workflow policies knowledge context agents assets profile tools scripts; do
      if [[ -d "$STAGE/$d" ]]; then
        safe_copy_tree "$STAGE/$d" "$ASSET_ROOT/$d"
      fi
    done
    echo "  plugin assets -> $ASSET_ROOT/"
    ;;
  workbuddy)
    WB_ARGS=(--source "$STAGE" --config-dir "${WORKBUDDY_CONFIG_DIR:-$HOME/.workbuddy}")
    if [[ "$FORCE" -eq 1 ]]; then
      WB_ARGS+=(--force)
    fi
    "$PYTHON" "$PLUGIN_ROOT/scripts/install_workbuddy.py" "${WB_ARGS[@]}"
    FINALIZE="$("$PYTHON" "$PLUGIN_ROOT/scripts/finalize_host_hooks.py" \
      --host workbuddy \
      --config-root "${WORKBUDDY_CONFIG_DIR:-$HOME/.workbuddy}")"
    if ! printf '%s\n' "$FINALIZE" | grep -q "\"status\": \"PASS\""; then
      echo "$FINALIZE" >&2
      echo "ERROR: WorkBuddy hook finalization failed." >&2
      exit 1
    fi
    HOOK_LAYOUT_ROOT="$(printf '%s\n' "$FINALIZE" | "$PYTHON" -c \
      'import json,sys; print(json.load(sys.stdin)["layout_root"])')"
    HOOK_HOST="workbuddy"
    ;;
  zcode)
    echo "  Host-managed install tree ready at: $STAGE"
    echo "  Point your host at this directory or copy it into its plugin root."
    HOOK_LAYOUT_ROOT="$STAGE"
    HOOK_HOST="zcode"
    ;;
  *)
    echo "ERROR: unsupported host $HOST" >&2; exit 2 ;;
esac

echo "[4/4] Doctor check ..."
if [[ -n "$HOOK_LAYOUT_ROOT" ]]; then
  export PFC_HOOK_LAYOUT_ROOT="$HOOK_LAYOUT_ROOT"
  export PFC_HOOK_HOST="$HOOK_HOST"
fi
DOCTOR_SCRIPT="$PLUGIN_ROOT/scripts/plugin_status.py"
if [[ -n "$HOOK_LAYOUT_ROOT" && -f "$HOOK_LAYOUT_ROOT/scripts/plugin_status.py" ]]; then
  DOCTOR_SCRIPT="$HOOK_LAYOUT_ROOT/scripts/plugin_status.py"
  if [[ -x "$HOOK_LAYOUT_ROOT/.venv/bin/python" ]]; then
    PYTHON="$HOOK_LAYOUT_ROOT/.venv/bin/python"
  fi
fi
export PFC_PLUGIN_PYTHON="$PYTHON"
DOCTOR_EXIT=1
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  "$PYTHON" "$DOCTOR_SCRIPT" doctor
  DOCTOR_EXIT=$?
  if [[ "$DOCTOR_EXIT" -eq 0 ]]; then break; fi
  if [[ "$attempt" -lt 10 ]]; then sleep 1; fi
done
if [[ "$DOCTOR_EXIT" -ne 0 ]]; then
  echo "ERROR: doctor failed; installation is not verified." >&2
  exit 1
fi
echo
echo "Installed ($HOST). Start a new agent session so the host loads the hooks."
echo "Note: Codex/Claude plugin hooks may require /hooks review+trust on first use."
