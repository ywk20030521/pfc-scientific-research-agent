# Architecture and verification

[Back to the project](../README.md) · [简体中文](guide.zh-CN.md)

## Architecture

```text
Researcher
    │
    ▼
AI Agent Host
    │
    ▼
pfc-interaction ── workflow coordination and decision handling
    │
    ▼
Controlled MCP Gateway (pfc-expert)
    │
    ├── pfc-headless
    ├── pfc-calibration-validation
    ├── pfc-scientific-visualization
    └── pfc-research-evidence
    │
    ▼
PFC runtime · experiment data · analysis · evidence
```

The gateway exposes the controlled `pfc-expert` tool surface. Raw upstream PFC execution tools are not exposed directly to the Agent. Formal operations are subject to project-boundary checks and explicit authorization.

## Built around research traceability

- **Explicit decisions:** researcher decisions are recorded through the decision workflow rather than inferred or silently fabricated.
- **Controlled execution:** formal operations require a valid, short-lived authorization credential bound to the operation context.
- **Verifiable transitions:** workflow progression depends on checking the relevant artifacts and operation receipts.
- **Recoverable sessions:** a later Agent session can discover and resume a signed workflow record.
- **Separated project data:** experiment projects and results belong in the experiment workspace, not inside the installed plugin directory.
- **Honest status reporting:** installation readiness, software tests, model behavior, and scientific acceptance are reported as distinct states.

These mechanisms improve process control and traceability. They do **not** automatically establish that a model, calibration, or scientific conclusion is correct.

## Source and installed paths

The repository groups workflows, policies, contracts and the version matrix under `config/`. Look in `verification/evaluation/` for scenarios and `verification/acceptance/` for acceptance records. The builder restores the original installation paths. For example, `config/policies/execution_boundary.json` in the repository becomes `policies/execution_boundary.json` in the package.

Host-specific files live under `host_adapters/`. The builder places manifests and icons where each installer expects them. For project-level installations, specify the destination with PowerShell's `-ProjectDir` or Bash's `--project`. Both default to the current directory.

## Compatibility and integration

- Designed for **PFC2D and PFC3D** research workflows.
- Integrates with multiple AI Agent hosts through host-specific adapters and deployment layouts.
- Uses the upstream `itasca-mcp` server through the controlled gateway.
- The tested upstream default and compatibility constraints are managed by the repository's version and contract configuration.

Consult the repository's current installer output and compatibility configuration before deploying to a specific host or Itasca version.

## Verification and status

Useful checks include:

```bash
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
python scripts/mcp_host_smoke.py
python scripts/behavior_eval.py validate-suite
python scripts/deployment_audit.py
python hooks/deploy_host.py --verify
```

Behavior scenario definitions can be validated without running a model. Model behavior remains `NOT_RUN` until real Agent traces are collected. Simulated traces are reported as `SIMULATED_TEST_ONLY`, not as real-world validation.

The project deliberately distinguishes:

| Status area | What it tells you |
|---|---|
| Installation | Whether the plugin's runtime dependencies and host setup are ready |
| Software verification | Whether defined software and contract checks pass |
| Agent behavior | Whether real Agent traces have been evaluated |
| Scientific acceptance | Whether the required runtime and scientific evidence has been reviewed |

## Release 1.5.0 technical reference (source checkout)

> Note: paths below are written for a repository checkout. `scripts/build_package.py` restores flat install paths (for example `config/policies/execution_boundary.json` becomes `policies/execution_boundary.json` in the built package).

`deploy_host.py` is the only supported hook deployment path. It reads the
canonical manifest, materializes an absolute binding to the selected layout,
and runs every registered hook before reporting success. Static hook configs
are intentionally excluded so copying a stale template cannot reintroduce a
PATH or root-variable attack.
For project-scoped hooks pass `--plugin-root <abs project path>`.
For rule-only hosts (TRAE / Kimi / DeepSeek Harness) it deploys an `AGENTS.md`
style rule file. Re-running with a differing existing target is BLOCKED unless
you pass `--force` (safety: never silently overwrite your config).

After an official host manager copies the plugin, run
`scripts/finalize_host_hooks.py --host <host> --config-root <root>` to rebind
both hooks and `mcp.json`. Materialized MCP startup uses an absolute UTF-8
interpreter, launcher and cwd; the gateway rejects mismatched plugin-root
overrides.

### Host adapters & MCP

The generated `mcp.json` registers only `pfc-expert`. The gateway starts upstream
`itasca-mcp` internally after project-boundary verification; raw
`itasca_execute_task` / `itasca_execute_code` are never exposed to the Agent.
Formal HL operations additionally require a signed
`authorization_credential`. Issue one from a confirmed IT operation permit with
`execution_credential_issue`; the credential is short-lived and bound to the
project, operation, model/parameter hashes, run configuration, context version
and a one-time nonce. A missing, stale, revoked or replayed credential is denied
before any raw PFC call. A confirmed operation permit is single-use: prepare,
execute and finalize each need their own permit and credential, and an
authorization expires within one hour. Credentials also bind the current ledger
and workflow snapshots, so issue one immediately before the operation it
authorizes; any intervening decision or stage write invalidates an unused
credential.
`adapt_host.py --show/--host/--path` regenerates an absolute binding for a moved
installation. Root-variable rewriting is rejected.

### Configuration (portable, no hardcoded paths)

| Env var | Purpose | Default |
|---|---|---|
| `PFC_WORKFLOW_DIR` | dir with signed canonical `workflows/*.json` | pointer file / bounded discovery |
| `PFC_LEGACY_WORKFLOW_DIR` | optional legacy fallback | unset |
| `PFC_WORKFLOW_INTEGRITY_KEY_FILE` | workflow-state HMAC key file | `~/.pfc/workflow-state.key` |
| `PFC_PROJECT_ROOTS` | explicit project roots allowed by the execution boundary; use the host path separator | unset |
| `PFC_INSTALL_ROOT` | Itasca install root (Console discovery) | common install locations auto-detected |
| `PFC_PLUGIN_PYTHON` | Python used by install scripts and pinned into hook commands | `python` on PATH at install time |

For a user-managed GUI, run the bridge snippet in the PFC GUI, capture a real
broker probe, and register it without launching a Console:

```powershell
& "<python>" "<skill>\scripts\headless.py" instance attach `
  --project "<project>" --dimension 2 --port 9002 `
  --probe-file "<probe>.json" --instance-id pfc2d_gui_9002
```

`instance stop` detaches HL references for a GUI instance; it never closes the
user-owned GUI.

`config/policies/execution_boundary.json` is the standing authorization boundary.
Project roots are denied by default; add each external workspace root to
`PFC_PROJECT_ROOTS` before formal execution. Packaged acceptance fixtures are
not implicitly authorized. Authorized runtime ids default to parallel `pfc3d_` / `pfc2d_` instances on ports
`9001`–`9999` (`pfc3d_9001`, `pfc3d_9002`, `pfc3d_9003`, … plus the explicit `pfc_runtime` list);
add custom instance ids to `pfc_runtime` (or adjust `pfc_runtime_port_ranges` port bounds) there if
needed, keeping `execution_boundary.yaml` and `.json` identical. When a range-matched
`<prefix><port>` id is started, `--port` must equal that port (one dedicated port per instance).
This only relaxes the standing runtime pool: project roots still require `PFC_PROJECT_ROOTS`, and
every formal operation still requires its own single-use `OPERATION_PERMIT` and signed execution credential.

### Codex / Agent Plugins 1.0 install (optional)

The root `plugin.json`, `mcp.json`, five skills under `skills/`, and internal
`manifest.yaml` form an Agent Plugins 1.0 package. On Codex:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer builds `dist/pfc-expert-plugin`, adds the repository-local
marketplace, uses `codex plugin add`, then runs the installed package doctor.
`-LegacySkillInstall` copies to `.codex/skills` with identity check when you
prefer standalone skills; it writes `$TargetSkillsRoot\pfc-expert-plugin` and
exits after identity verification.

### Version namespaces

The package release version and the portable tooling / build-schema version are
synchronized at `1.5.0`: `plugin.json`, `host_adapters/workbuddy/.workbuddy-plugin/plugin.json`,
`pyproject.toml`, `plugin.yaml`, `manifest.yaml`, `uv.lock`,
`config/version_matrix.json` (`release_version`) and `build_manifest.json` all carry
the same version. This is the version shown by the host plugin manager.
`CHANGELOG.md` records the plugin release history; its newest release entry
matches the version in `plugin.json`.

Do not hand-edit a single version field: `build_manifest.json` pins file
hashes, so version changes must be regenerated as a set. Skill, host-adapter,
and contract versions remain declared separately in `config/version_matrix.json`.

`config/version_matrix.json` is the machine-readable bridge between those namespaces.
It declares the exact Skill versions, host-adapter versions, contract versions,
and the supported `itasca-mcp` range. Compatibility checks block an operation
when a supplied version is outside the declared matrix; omitting actual
versions remains `NOT_VERIFIED`, not an implicit PASS.

Verify the committed manifest without modifying the repository:

```powershell
python scripts/build_package.py --check-manifest
```

Regenerate it only as an explicit release-maintenance action:

```powershell
python scripts/build_package.py --output dist/pfc-expert-plugin --update-manifest
```

### Test project placement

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

### Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

Official uninstall uses `codex plugin remove` and leaves no plugin-owned
background service. `-LegacySkillInstall` remains available for an explicit,
identity-checked standalone-skill compatibility path.

### Verify

```bash
# plugin package health
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
python scripts/plugin_workflow.py --help
python scripts/mcp_host_smoke.py
python scripts/behavior_eval.py validate-suite
python scripts/deployment_audit.py
python scripts/plugin_status.py check hl.execution \
  --dependency-version itasca-mcp=0.12.0
python scripts/final_audit.py --installed <installed-plugin-root>

# hook protocol: all host bindings execute through the trusted launcher
python hooks/deploy_host.py --verify

# headless CLI: engine discovery, delivery, connection lifecycle
python skills/pfc-headless/scripts/headless.py environment check --dimension 2
python skills/pfc-headless/scripts/headless.py delivery cleanup-plan --project <your-project>
```

A historical same-source technical acceptance record may be included in the
lean package. It is treated as `NOT_VERIFIED` when its referenced artifacts are
absent or stale. Runtime installation state is reported by
`scripts/plugin_status.py`; the static Manifest does not claim to be installed.
The generic stdio MCP host is a second adapter/consistency harness at C1.

The lean package intentionally excludes development-only `tests/` trees. A
`TESTED` label in a skill README is historical source-tree evidence unless the
corresponding test command is runnable in the installed package.

### Behavior evaluation

`evaluation/scenarios.json` defines three positive and three negative behavior
scenarios for each of the five skills. The suite checks skill selection,
reference loading, required and forbidden logical actions, final-state
vocabulary, and state laundering.

```bash
python scripts/behavior_eval.py validate-suite
python scripts/behavior_eval.py coverage
python scripts/behavior_eval.py evaluate \
  --trace path/to/trace.json --output path/to/report.json
```

The scenario contract can be `TESTED` without running a model. Model behavior
remains `NOT_RUN` until real traces are collected. A simulated trace is useful
for evaluator regression tests but is reported as `SIMULATED_TEST_ONLY`.

`config/context/fact_sources.json` is the single machine-readable authority map for
run state, data integrity, calibration, validation, scientific conclusions, user
decisions, and workflow transitions.

### Decision ledger

The formal `ask_user` MCP tool renders official `question_cards.py` cards in the
host's native MCP elicitation panel when the client advertises that capability.
Hosts without MCP elicitation receive `outcome=host_handoff`; the host Agent must
render the same questions with its own native structured-question tool, or
explicitly identify a chat fallback when no such tool exists. It requires no
browser, Node, Bun, npm sidecar or external ask-user-questions checkout. All
five bundled Skills use the same `pfc-expert` tool surface. See
[ASK_USER_PANEL.md](ASK_USER_PANEL.md) for transport, factory, card, raw
question and result details.

Real user decisions are written through the signed decision ledger. Do not
invent a confirmed decision or edit the JSON manually:

```bash
python skills/pfc-interaction/scripts/decision_cli.py \
  --state-dir <workflow-state> --project-id <project> propose \
  --interaction-id p1-material \
  --topic P1.研究对象 \
  --question "选择研究载体" \
  --decision-kind SCIENTIFIC_APPROVAL \
  --option "PFC3D 单轴" --option "PFC2D 单轴"

python skills/pfc-interaction/scripts/decision_cli.py \
  --state-dir <workflow-state> --project-id <project> answer \
  --interaction-id p1-material --response "PFC3D 单轴"
```

The gateway equivalent is `workflow_decide` with
`action=propose|answer|authorize|status|migrate`. Decision kinds separate
scientific approval, stage continuation, authorization intent, operation
permits, recovery conditions, and recovery permits. Only a separately
confirmed `OPERATION_PERMIT` can issue an execution credential. A permit is
single-use and expires within one hour, so prepare, execute and finalize each
need their own confirmed permit. Legacy
unsigned ledgers must be explicitly migrated and are marked
`LEGACY_UNCLASSIFIED`; they cannot silently become operation permits:

```bash
python skills/pfc-interaction/scripts/decision_cli.py \
  --state-dir <workflow-state> --project-id <project> migrate
```

Technical states are not advanced by `workflow_decide` or manual JSON edits.
`workflow_status` returns a deterministic `stage_entry_plan` containing the
next state, missing objects, the narrowest unresolved user decisions, the next
tool call, and an idempotency key. `workflow_advance` recomputes that plan and
rejects bare or stale advancement. It does not ask a generic "continue to
next stage?" question when the only missing work is mechanical.
Artifact verification uses `workflow_verify`:

```text
run_data     -> re-read finalized Run + standardized delivery -> DATA_READY
analysis     -> re-read delivery + SV output hashes            -> ANALYSIS_READY
evidence     -> re-read SV + CV + RE ledger                    -> EVIDENCE_REVIEW
report_scope -> require the user's signed conclusion decision  -> REPORT_READY
```

`hl_finalize_run`, `sv_analyze`, and `re_register` invoke the same verification
service after a successful formal operation. Workflow transitions are signed,
versioned, idempotent, and include a transition receipt. A tool success without
a verification and transition receipt remains incomplete.

### Cross-session recovery without hook memory

`workflow_create` writes a workspace-scoped `.pfc_workflow_ref.json` pointing at
the signed state directory. A new session can then call `workflow_resume` with
no arguments (or only `workspace_dir`) to discover the active workflow:

```text
PFC_WORKFLOW_DIR -> workspace pointer -> bounded workspace search
```

Discovery never searches the installed plugin root, verifies the canonical
record signature, and returns `WORKFLOW_PROJECT_AMBIGUOUS` instead of choosing
between projects. The result contains the signed workflow plus the same
`resume_packet` as `workflow_status`.

Every resume packet now reports pending operation receipts in every workflow
state, not only at P3. If an operation was interrupted, the next action is
`workflow_reconcile`, and new formal operations plus `workflow_verify` and
`workflow_advance` are blocked until it is closed. `hl_interrupt_run` remains
available because stopping an active engine is always safety-relevant.

`workflow_reconcile` inspects pending receipts and records an explicit
`ABANDON` or `MARK_FAILED` disposition with a note. Reconciliation re-signs the
receipt as `FAIL`; it never turns an unknown outcome into success. The gateway
also stores only the non-secret identifiers needed for reconciliation
(`project`, `run_id`, `package`, ...) in the signed receipt.

Successful stages return `stage_handoff`, which contains the new state, the
next target stage, `next_tool_calls`, and `next_question_topics`, so the Agent
does not need a separate `workflow_status` call to continue the conversation.
Hosts without hooks declare `resume_continuity.bootstrap_required=true` in
their adapter; their first action must be `workflow_resume`. `RECOVERY_REQUIRED
-> SIMULATION_READY` additionally requires a confirmed `RECOVERY_PERMIT` or
`RECOVERY_CONDITION` decision for a topic containing "恢复".

Formal HL prepare, execute, finalize, and interrupt calls must include both
`state_dir` and `project_id`. The Gateway checks the stage and every bound
model/parameter/run-config object before the action, records a signed operation
receipt, then records success or failure. The execution credential additionally
binds the current Workflow record hash and the
`CALIBRATION_READY -> SIMULATION_READY` transition receipt. HL re-reads both the
Workflow and decision ledger at execution time; any changes invalidate the
credential. Stop hooks only detect leftover operation receipts, downstream
artifacts, and inconsistent state views; they do not create state.

### Deployment profiles

`deployment_profiles.json` separates three targets:

| Profile | PFC execution | Purpose |
|---|---|---|
| `local-plugin` | Yes, through the gateway and confirmed project boundary | Full installed plugin |
| `portable-host-skill` | No | One host-discovered skill with knowledge and pure computation |
| `hosted-api-skill` | No | Optional single-skill API package under host size limits |

```bash
python scripts/deployment_audit.py
python scripts/deployment_audit.py --measure-packages
```

The structural audit does not measure ZIP sizes by default. Use
`--measure-packages` before claiming API-hosted package readiness. Neither
portable profile implies PFC execution, execution authorization, or scientific
validation.

### Installed-tree integrity

`build_manifest.json` describes the immutable distribution. During
installation, host-specific bindings are transformed and a separate signed
`install_manifest.json` is written. `doctor` verifies the installed inventory
instead of pretending the distribution manifest is unchanged.

Running `evaluate_training.py` does not write into the installed plugin tree by
default. Use an explicitly external report path when a file is required:

```bash
python skills/pfc-interaction/scripts/evaluate_training.py --strict \
  --report <workspace>/evaluation_report.json
```

### Workflow at a glance

P1 planning (RE review) → P2 parameter design/calibration approval (CV) →
P3 simulation & anomaly intervention (HL + RE) → P4 analysis & report (SV + RE).
User decisions are required at each gate; **approving parameters is not
approving a run**, and execution authorization is a separate bound permit.
The generic `workflow_assert` tool and `plugin_workflow.py assert` command can
write informational assertions only. Trusted run/data/evidence assertions must
be produced inside a verification service and are not accepted from caller-
supplied report paths.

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
