# PFC Scientific Research Agent Plugin

<a name="at-a-glance"></a>
### At a glance

**How the workflow runs** — four stages, each gated by your confirmation:

<img src="docs/images/01-workflow-simple.png" alt="Workflow: Plan, Parameters, Run, Report" width="900">

**Getting started** — set up once, then answer / approve / authorize in your session:

<img src="docs/images/02-quickstart-simple.png" alt="Quick start: setup and session flow" width="900">

<details>
<summary>Editable SVG sources</summary>

- [01-workflow-simple.svg](docs/images/01-workflow-simple.svg)
- [02-quickstart-simple.svg](docs/images/02-quickstart-simple.svg)

</details>

Portable Agent Plugin 1.0 package for PFC scientific research. The Agent remains
the research reasoning and collaboration subject; this package supplies the saddle:
expert profile, executable workflow, five source Skills, controlled tools,
guardrails, shared contracts, knowledge, and host adapters.

## Included capabilities

- `pfc-interaction`: scientific dialogue, decisions, and orchestration rules
- `pfc-headless`: PFC Console/Bridge execution and standardized data
- `pfc-calibration-validation`: calibration and independent validation
- `pfc-scientific-visualization`: analysis, Viewer, and publication figures
- `pfc-research-evidence`: formal research evidence and findings

`pfc-interaction` (IT) is not one more execution service. It is the visible
orchestration layer: it selects the research stage, exposes decision topics,
guards transitions, and routes the four functional capabilities. Every gateway
result names IT as `orchestrator_capability` and names the concrete
`service_capability` that performed the operation. IT never invents a user
decision or turns execution authorization into scientific validation.

## Relation to the component skill repositories

This repository is the **complete plugin**: the five functional skills
(`pfc-interaction`, `pfc-headless`, `pfc-calibration-validation`,
`pfc-scientific-visualization`, `pfc-research-evidence`), the protocol-level
hooks, host adapters, policies, workflows, and examples in one installable
package. Standalone repositories such as `pfc-interaction`, `pfc-headless`,
`pfc-research-evidence`, and `pfc-scientific-visualization` are the
**individual component skills**. Install this repository for the full
human-in-the-loop research workflow; use a component repo only if you want to
reuse a single skill in another plugin. The copies here are the versions
validated together as one package — do not mix versions across repos.

## Quick start (choose your host)

Clone the repo anywhere you like — **no machine-specific paths are baked in**.
Path discovery is runtime-based: `PFC_WORKFLOW_DIR` env → pointer file →
bounded workspace search → optional `PFC_LEGACY_WORKFLOW_DIR` env fallback.

```bash
git clone <this-repo-url> pfc-scientific-research-agent
cd pfc-scientific-research-agent
```

Install runtime dependencies (Python 3.11+; `psutil`, `numpy`, `PyYAML`):

```bash
uv sync                      # recommended: creates .venv from pyproject.toml
# or, with a plain Python:
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

The upstream MCP server defaults to the pinned stable `uvx itasca-mcp@0.8.1`.
To run against another upstream version or an explicit executable, set
`PFC_ITASCA_MCP_COMMAND` (shell-like, quoted arguments allowed), for example:

```bash
export PFC_ITASCA_MCP_COMMAND="uvx itasca-mcp@0.11.8"
# Windows PowerShell: $env:PFC_ITASCA_MCP_COMMAND = 'uvx itasca-mcp@0.11.8'
```

An explicit `MCPStdioTransport(command=...)` still takes precedence.

`plugin_status.py doctor` checks these dependencies; run it with the Python
that has them (e.g. `.venv/Scripts/python.exe` on Windows or `.venv/bin/python`
on Unix). A `package_install.installed=false` result is expected when running
from source — it only turns true after the optional Codex plugin install.

The human-in-the-loop workflow is enforced by protocol-level hooks. Install the
hook config for your agent host (9 hosts supported), then start a session.

### One-command install (host-official layout)

The installer materializes each host's **official** layout — it does not just
drop the same file into the plugin folder:

| Host | Official target |
|---|---|
| `codex` | plugin manager (`codex plugin add`); `hooks/hooks.json` + `extensions.com.openai.hooks` |
| `claude` | `.claude-plugin/plugin.json` + `hooks/hooks.json` (`CLAUDE_PLUGIN_ROOT`) |
| `workbuddy` | `.workbuddy-plugin/plugin.json` + `hooks/hooks.json` (`CODEBUDDY_PLUGIN_ROOT`) |
| `zcode` | `hooks/hooks.json` with an absolute plugin root |
| `cursor` | project `.cursor/hooks.json` — native schema (`version:1`, camelCase, flat commands) + self-contained scripts in `.cursor/hooks/`, invoked with project-relative paths |
| `gemini` | project `.gemini/settings.json` — native lifecycle events + self-contained scripts in `.gemini/hooks/`, invoked with `$GEMINI_PROJECT_DIR` |

Project-scoped installs (cursor/gemini/rules) are **self-contained and portable**:
the hook scripts are copied into the host's native directory inside the project,
and commands use relative paths or host-provided project variables — never the
path where the source repo was cloned. Moving the project to another machine or
directory keeps the hooks working.
| `kimi` / `trae` / `deepseek-harness` | project `AGENTS.md` rules layer (soft gate) |

Unix/macOS:

```bash
./install.sh --host codex             # or claude / cursor / gemini / zcode ...
# project-scoped hosts: hooks land in <project>/.cursor or .gemini
./install.sh --host cursor --project /path/to/project
```

Windows PowerShell:

```powershell
.\install.ps1 -Host codex
.\install.ps1 -Host cursor -ProjectDir C:\path\to\project
```

Both scripts run build → host-official materialization → install → doctor.
Codex/Claude plugin hooks may need `/hooks` review+trust on first use.

Manual steps (any platform, same result):

```bash
# list supported hosts
python hooks/deploy_host.py --list

# deploy the hook config for your host (example: workbuddy / claude / cursor)
python hooks/deploy_host.py --host workbuddy
python hooks/deploy_host.py --host claude
python hooks/deploy_host.py --host cursor

# verify every host variant is well-formed
python hooks/deploy_host.py --verify
```

`deploy_host.py` deploys the hook config to the host's documented location.
For Gemini (which needs a literal plugin path) pass `--plugin-root <abs path>`.
For rule-only hosts (TRAE / Kimi / DeepSeek Harness) it deploys an `AGENTS.md`
style rule file. Re-running with a differing existing target is BLOCKED unless
you pass `--force` (safety: never silently overwrite your config).

### Host adapters & MCP

The root `mcp.json` registers only `pfc-expert`. The gateway starts upstream
`itasca-mcp` internally after project-boundary verification; raw
`itasca_execute_task` / `itasca_execute_code` are never exposed to the Agent.
`adapt_host.py --show/--host/--var/--path` retargets hook command variables if
your host uses a different plugin-root token.

### Configuration (portable, no hardcoded paths)

| Env var | Purpose | Default |
|---|---|---|
| `PFC_WORKFLOW_DIR` | dir with `state/workflow.json` + `driver.py` | pointer file / workspace search |
| `PFC_LEGACY_WORKFLOW_DIR` | optional legacy fallback | unset |
| `PFC_INSTALL_ROOT` | Itasca install root (Console discovery) | common install locations auto-detected |
| `PFC_PLUGIN_PYTHON` | Python used by install scripts | `python` on PATH |

`policies/execution_boundary.json` is the standing authorization boundary.
Its `project_roots` default to `${PLUGIN_ROOT}` (and `${PLUGIN_ROOT}/acceptance`);
edit only if you keep projects elsewhere. Authorized runtime ids default to
`pfc3d_9001` / `pfc2d_9001`; add your own instance ids there if needed.

### Codex / Agent Plugins 1.0 install (optional)

The root `plugin.json`, `mcp.json`, five skills under `skills/`, and internal
`manifest.yaml` form an Agent Plugins 1.0 package. On Codex:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer builds `dist/pfc-expert-plugin`, adds the repository-local
marketplace, uses `codex plugin add`, then runs the installed package doctor.
`-LegacySkillInstall` copies to `.codex/skills` with identity check when you
prefer standalone skills.

## Version namespaces

This repository intentionally carries two version namespaces:

- **Agent Plugin package version** — `plugin.json` and
  `.workbuddy-plugin/plugin.json` (`1.1.2`). This is the version shown by the
  host plugin manager.
- **Portable tooling / build-schema version** — `pyproject.toml`,
  `manifest.yaml`, `build_manifest.json` and `CHANGELOG.md` (`1.0.0`). These
  fields describe the V1.0 portable package layer, not a competing plugin
  release.

Do not hand-edit a single version field: `build_manifest.json` pins file
hashes, so version changes must be regenerated as a set. When reporting a
plugin version, state which namespace you mean.

## Test project placement

Live test projects, instances, runs and their logs stay in the **workspace**,
not in the plugin repository. `pfc-headless` enforces this in code:
`ensure_experiment_root()` rejects any project path inside the installed
plugin with `PROJECT_INSIDE_PLUGIN_ROOT`, and both `Project.open()` and
`init_project()` call it. `acceptance/` contains only curated fixtures;
`acceptance/*_test_*/` and `acceptance/test_*/` are ignored.

Each experiment project owns its data and results in a fixed layout:

```text
<experiment_root>/
├── cases/               # study definitions
├── runs/                # immutable run records
├── data/raw/            # captured raw data
├── data/processed/      # derived/tidy data
├── data/standardized/   # pfc.standardized-experiment packages
├── results/analysis/    # analysis outputs
├── results/figures/     # publication figures
├── results/reports/     # reports and conclusions
├── deliveries/          # immutable delivery packages
├── analysis/feedback/   # feedback reruns
├── instances/           # bridge instance state
├── logs/                # run logs
└── audit/               # audit ledger
```

No data or result file is written into the plugin tree.

## Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

Official uninstall uses `codex plugin remove` and leaves no plugin-owned
background service. `-LegacySkillInstall` remains available for an explicit,
identity-checked standalone-skill compatibility path.

## Verify

```bash
# plugin package health
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
python scripts/plugin_workflow.py --help
python scripts/mcp_host_smoke.py

# hook protocol: all 9 host variants well-formed
python hooks/deploy_host.py --verify

# headless CLI: engine discovery, delivery, connection lifecycle
python skills/pfc-headless/scripts/headless.py environment check --dimension 2
python skills/pfc-headless/scripts/headless.py delivery cleanup-plan --project <your-project>
```

The same-source technical acceptance record is included in the lean package.
Runtime installation state is reported by `scripts/plugin_status.py`; the static
Manifest does not claim to be installed. The generic stdio MCP host is a second
adapter/consistency harness at C1.

## Workflow at a glance

P1 planning (RE review) → P2 parameter design/calibration approval (CV) →
P3 simulation & anomaly intervention (HL + RE) → P4 analysis & report (SV + RE).
User decisions are required at each gate; **approving parameters is not
approving a run**, and execution authorization is a separate bound permit.

Two end-of-session behaviors are protocol-enforced:
- **Ask slow, model fast**: P1/P2 have a modelling-readiness checklist
  (`hooks/readiness.py`) covering dimension, control/falsifier, geometry scale,
  generation method, contact/bond timing, particle scale, stability criterion.
  RE confirms each item; conflicts go back to the user before modelling.
- **Bridge & delivery cleanup**: when a modelling session ends, the Stop gate
  asks whether to end the bridge connection. On "end": `delivery finalize`
  writes a standard result index (`final_delivery/`, HL + P4 artifacts, gaps
  explicit), transient files are whitelist-cleaned, connection state is
  removed, and a session-scoped marker prevents repeated prompts.

## Honest capability statement

This is a research *workflow harness*, not a validated physics engine.
Scientific validation remains `NOT_VERIFIED`; RE M1-M6 formal review and Finding
modules remain `NOT_IMPLEMENTED`; G1-G6 contract gaps are known and open. A
generated package is not runtime success, and a fitted model is not a validated
mechanism. All such statuses are preserved explicitly, never upgraded.
