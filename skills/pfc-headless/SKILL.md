---
name: pfc-headless
description: Manage PFC2D/PFC3D Console environments, instances, projects, simulation Runs, live runtime monitoring and emergency braking, embedded data capture, immutable standardized delivery and analysis-feedback reruns through itasca-mcp. Use for PFC 无头运行、Console 环境发现、Bridge/MCP 连接验证、运行时实时监测与异常刹车、任务中断恢复、原始数据质检、标准数据包交付或反馈再仿真. Do not use for unrelated questions outside PFC research.
metadata:
  short-description: Traceable PFC Console simulation and data production
  version: 1.0.0
---

# PFC Headless

Own the workflow from verified PFC Console discovery to an immutable,
scientifically consumable experiment package. This Skill is the management
layer; `itasca-mcp` and `itasca-mcp-bridge` remain the execution layer, while
`pfc-scientific-visualization` owns analysis, charts, Viewer and publication.
The upstream MCP command defaults to unpinned `uvx itasca-mcp` (latest release);
operators may pin or override it with `PFC_ITASCA_MCP_COMMAND` (shell-like command
line). An explicit `MCPStdioTransport(command=...)` still takes precedence. Formal
Runs append `--bridge-port` from the registered instance, so a second instance on
another port is routed without a global `ITASCA_MCP_BRIDGE_URL`. The first formal
call validates `tools/list` by exact fingerprint when pinned to a known frozen
version, or by execution-tool/documentation capability contract when unpinned,
and fails closed on an
untested upstream version.

## Non-negotiable rules

- Accept only validated PFC2D/PFC3D Console executables for plugin-launched
  runs. Never launch or fall back to a GUI build as a Console substitute.
- A user-managed PFC GUI is supported only through the attach-only `gui`
  helpers below: HL never launches, drives or closes the GUI, and the USER
  executes the bridge snippet in the GUI IPython console.
- Discover Console identity from executable content and runtime probes, not
  only from a fixed filename.
- Treat `bridge_unavailable` as a runtime observation only. It never proves
  that PFC is absent. Use `environment diagnose` before making any installation
  claim.
- Never infer installation from a generic `itasca`/`pfc` PATH command or a
  system-Python `import itasca`. The engine module is loaded inside a PFC
  process.
- Never launch `itasca-mcp-bridge.exe` as a standalone replacement for the
  engine session. Start the Bridge inside the PFC Console/GUI embedded Python.
- Use one MCP server process per configured Bridge URL. Do not assume a single
  MCP process automatically routes across multiple engines.
- Launch Console with the official `--run <script>` arguments. Never feed
  commands through redirected stdin.
- Give every simulation a unique Run ID. Historical input, raw data and
  deliveries are immutable.
- Prefer script-embedded capture. Do not reconstruct dynamic particle data from
  later model state or interpolate missing frames.
- Preserve PFC2D as planar data. Its numeric z is not physical thickness.
- Mark missing channels `NOT_CAPTURED`, unsupported channels `NOT_SUPPORTED`,
  and invalid checks `INVALID`; never zero-fill to make a package pass.
- In PFC2D, default `load_axis` to `y` (all 2D wall z positions are zero), and
  treat bond-break FISH events as the fracture record when `itasca.dfn` is
  unavailable (`fracture_catalog_status=NOT_SUPPORTED`).
- Never resubmit a timed-out non-idempotent task automatically. Query status
  first and record `TIMEOUT_UNKNOWN` when completion is unresolved. A leftover
  signed operation receipt blocks new formal operations; inspect it with
  `workflow_reconcile`, then close it with an explicit `ABANDON` or
  `MARK_FAILED` note before continuing. `hl_interrupt_run` remains available
  while an operation receipt is open.
- Stop only a registered instance whose PID, executable and command line still
  match the recorded state. Check tasks and save the model first.
- Separate implementation, static tests, unit tests, integration tests,
  simulated tests and real PFC acceptance in every report.

When this Skill truly needs structured user input, use the shared `ask_user`
tool. It uses the host's native MCP elicitation panel when supported, otherwise
it returns a structured host-Agent handoff for the host's own question UI. Do
not create a separate web panel or infer an answer from a handoff; IT owns
decision and permit recording.

## Eight-module workflow

1. **Environment Manager**

   ```powershell
   & "<python>" "<skill>\scripts\headless.py" environment check `
     --dimension 3 --json-out "<report>.json"

   & "<python>" "<skill>\scripts\headless.py" environment diagnose `
     --dimension 3 --port 9001 --json-out "<diagnosis>.json"
   ```

   Stop if no verified Console or Bridge dependency is found.

2. **Engine Manager**

   Create or reuse an isolated registered instance:

   ```powershell
   & "<python>" "<skill>\scripts\headless.py" instance start `
     --project "<project>" --dimension 3 --port 9001 `
     --instance-id pfc3d_9001
   ```

   Formal operations require `--authorization-credential <file>` issued by IT
   through `execution_credential_issue`. The signed credential binds the
   decision/operation permit, project, model and parameter hashes, run config,
   context version and a one-time nonce. Missing, stale, revoked, replayed or
   version-drifted credentials are denied before any PFC call. A confirmed
   permit is single-use and expires within one hour; prepare, execute and
   finalize each need a freshly confirmed permit and credential.

   Never reuse a Bridge from a different working directory, product or
   dimension.

3. **Connection Manager**

   Require four evidence layers: current process identity, `/health`, PFC
   execution and an `itasca-mcp` round trip that echoes the instance nonce.
   Record current evidence with `connection record-mcp`, then run
   `connection verify`. Evidence from an older PID, command line, dimension or
   expired probe must never make a new instance `READY`.

4. **Project Manager**

   Create a Project and Case; preserve source configuration and model/script
   snapshots under each Run. `ensure_experiment_root()` hard-fails with
   `PROJECT_INSIDE_PLUGIN_ROOT` if the project is inside the installed plugin;
   experiment data and results belong to the project's `data/` and `results/`
   trees, never to the plugin. Formal execution also requires the project root
   to be explicitly listed in `PFC_PROJECT_ROOTS`; the default boundary is
   deny-by-default and does not authorize arbitrary workspace paths.

   ```powershell
   & "<python>" "<skill>\scripts\headless.py" project init ...
   & "<python>" "<skill>\scripts\headless.py" project add-case ...
   ```

5. **Simulation Manager**

   Use `run prepare` to create the immutable Run and obtain an official MCP
   operation request. Formal Runs supply `build_spec` (or restore an existing
   model); the plugin compiles the commands, so the Agent does not author PFC
   syntax. The Agent Host calls `itasca_execute_task`, then records
   the returned task with `run attach-task`. Use `run status` and
   `run interrupt` to obtain the MCP query/interrupt operations, and
   `run record-status` / `run record-interrupt` to persist returned evidence.
   Finalize only completed Runs with `run finalize`; reconcile partial data
   with `run recover`. `run prepare` submits a minimal `bridge_entry.py` that
   imports the copied `capture_case.py`, so the Bridge does not rewrite the
   full capture source. Every `itasca.command` call is recorded in
   `command_trace.jsonl` with its exact text and failure status.

   **Live runtime monitoring and emergency braking (PFCI-ARCH-6.0)**: HL is the
   sole authority for run control. While a task is cycling, use `run probe` to
   obtain an `itasca_execute_code` descriptor that reads live model state
   (`itasca.cycle/mech_age/ball.count/contact.count/ballarray.force_unbal`)
   without stopping the task; feed the returned snapshot into `run monitor`
   for L0-L3 classification, and on L3 use `run brake` to obtain the
   `itasca_interrupt_task` emergency-brake descriptor. HL saves evidence and
   emits a `runtime_event`; scientific cause attribution belongs to RE and
   user notification/authorization belongs to IT. HL never attributes a cause
   or asks the user directly. See
   `reports/HL_ROLE_AND_MONITORING_PFCI_ARCH_6_0.md`.

6. **Data Collector**

   Generate capture from the versioned `collection_plan`. The plan uses an
   allow-list of channels and registered events, including Cycle/time/event
   scheduling, Ball fields, Wall data, optional contacts, explicit native
   Histories and optional fracture events. Required unsupported channels and
   missing source files fail before execution. Before standardization,
   `static.json` must contain `balls.balls` and `walls.walls`, with finite Ball
   positions/radii and valid Wall vertex topology; missing keys fail closed.

7. **Data Manager**

   Standardize to `pfc.standardized-experiment@1.0.0` and verify
   `metadata.json`, `manifest.json`, `validation_report.json`,
   `delivery_manifest.json`, hashes, offsets and record counts:

   ```powershell
   & "<python>" "<skill>\scripts\headless.py" data verify ...
   ```

   Publish by moving to a new Run directory; never patch a published package.

8. **Feedback Manager**

   Ingest structured Findings, validate referenced artifacts and data channels,
   require explicit approval, then create a proposed Run. Track
   `APPROVED -> PROPOSED -> RUNNING -> VALIDATED/FAILED`; only successful,
   validated delivery marks the feedback consumed. Failed feedback remains
   retryable. Feedback never edits the source model directly. Findings emitted
   by the Visualization Skill may reference artifacts in an external analysis
   root; those artifacts are copied into the project feedback directory and
   hashed so both skills' read-only boundaries hold.

   Use `run retry` to create a fresh immutable Run from a FAILED /
   TIMEOUT_UNKNOWN / INTERRUPTED attempt after fixing the case configuration;
   failed Runs themselves are never overwritten.

## Standard delivery

```text
<delivery>/
|-- delivery_manifest.json
|-- experiment.json
|-- metadata.json
|-- manifest.json
|-- validation_report.json
|-- conversion_report.json
|-- schema/
`-- cases/
```

Pass only the immutable delivery root to `pfc-scientific-visualization`.
Analysis output must be outside that root.

### Experiment-cycle final delivery (end of a modelling session)
At the end of a simulation experiment cycle — wired to the bridge-connection
end-of-session gate — the plugin must leave a STANDARD result set and remove
transient files, not "keep everything":

- `scripts/headless.py delivery finalize --project <proj> [--cleanup]` builds
  `final_delivery/delivery_manifest.json` (contract `pfc.final-delivery@1.0.0`).
  The same operation is exposed to the Agent as the gateway tool
  `hl_finalize_delivery` (`workflow_dir`, `hl_delivery_root`,
  `sv_analysis_root`, optional `project_dir`/`task_id`, `cleanup`).
  It is a **read-only index** that references two authoritative sources — the
  HL standardized delivery root (`pfc.standardized-experiment@1.0.0`) and the
  SV P4 analysis root — plus the workflow's P4 seven artifacts
  (processed_data … research_conclusion), each with hashes/sizes. It never
  copies or rewrites HL/SV managed trees. Gaps are explicit (`NOT_CAPTURED`),
  `completeness` is `COMPLETE`/`PARTIAL`, and `verification=NOT_VERIFIED`
  (packaging is not scientific validation).
- `--cleanup` (or `delivery cleanup-plan` for a dry run) removes transient files
  by **whitelist KEEP, delete the rest**: keeps `state/`, `final_delivery/`,
  `artifacts/` scientific evidence, `projects/` (models/audits), driver, summary;
  deletes `mcp_evidence_*`, `live_status`, task dumps, verify_* scratch,
  intermediate jsonl/logs, proposal scratch files. Idempotent + audited.
- `hl_finalize_delivery` with `cleanup=true` also applies project retention: for
  every Run whose delivery is `VALIDATED`, it deletes `runs/<run>/data/raw/`
  (the standardized package supersedes it) and clears stopped-instance runtime
  residue. `retire_unfinalized=true` additionally removes Runs without a
  validated delivery, `drop_model_save=true` removes `*.sav` from stopped
  instances. Every removal is written to `audit/retention_<time>.json` with
  path, size and sha256 before deletion. Inspect first with
  `experiment close --project <proj>`; add `--apply` to delete.
- Order at session end: `delivery finalize --cleanup` → confirm instance STOP →
  `instance cleanup` (connection state) → write EOF marker. Final delivery is
  indexed BEFORE cleanup so nothing is lost.
- Layout 2 keeps `cases/`, `runs/`, `deliveries/`, `results/`, `audit/` and a
  disposable `.runtime/`. A layout-1 project is read through legacy fallbacks;
  `project migrate-layout --project <proj>` prints the plan and `--apply` moves
  it without overwriting any existing target.

## GUI runtime (attach-only helpers)

The `gui` domain provides read-only helpers for a user-managed PFC GUI with a
running Bridge. It never launches, drives or closes a GUI, and issues no
authorization token because it performs no formal execution:

- `headless.py instance attach --project <proj> --dimension <2|3> --port <port>
  --probe-file <json> --instance-id <id>` — register the GUI after a real broker
  probe and `/health` check. `instance stop` only detaches HL references.
- `headless.py gui bootstrap [--host --port]` — print the exact snippet the
  USER pastes into the GUI IPython console (`itasca_mcp_bridge.start(...)`).
  HL never executes it. `start()` auto-detects the GUI and installs the Qt
  timer pump; `mode="gui"` is optional.
- `headless.py gui health --port <port>` — diagnostic `GET /health` only.
  It returns status/version/runtime_mode and is NOT host identity.
- `headless.py gui identity --probe-file <json>` — normalize PID/executable/
  dimension/version from a real broker probe result (the HL read-only probe
  runs `os.getpid()` inside the engine main thread). Missing fields become
  `NOT_CAPTURED`; never invented.
- `headless.py gui route --runtime-id <id> --mode console|gui --bridge-url <url> [--bridge-port <port>]`
  — preview the MCP server command bound to one Bridge endpoint. One MCP
  server instance binds one Bridge (HTTP one-to-one); to attach N bridges,
  start N instances each with its own `--bridge-url`/`--bridge-port`.

Bridge ports are configuration, not fixed: GUI and Console may each use any
free port (e.g. a GUI observed on 9001, not 9002). Always read the banner or
`/health` and route by Runtime ID; never assume a port. GUI lifecycle stays
user-managed — `shutdown()` only detaches HL references and never closes the
user's GUI.

## References

- [references/architecture.md](references/architecture.md)
- [references/engine-lifecycle.md](references/engine-lifecycle.md)
- [references/task-management.md](references/task-management.md)
- [references/data-collection.md](references/data-collection.md)
- [references/data-contract.md](references/data-contract.md)
- [references/headless-bridge.md](references/headless-bridge.md)
- [references/standardized-delivery.md](references/standardized-delivery.md)
- [references/troubleshooting.md](references/troubleshooting.md)
- [references/pfc3d9_command_pitfalls.md](references/pfc3d9_command_pitfalls.md) — live-verified PFC3D 9.0 command/API spellings (pb_fa vs pb_fric, ball radius attribute/Python setter, contact introspection, compact-and-cure specimen forming, large-strain/wall/ballarray differences). Read before authoring any PFC3D model command.

For specimen generation, do not hand-author PFC commands. Supply a
`ModelBuildSpec` to `hl_prepare_run` (`build_spec`, or `build_spec_file` with a
plan JSON file inside the approved project) or inspect the compiled
commands first with `hl_compile_model`. The compiler owns the verified
compact-and-cure sequence (cubic packing, cylinder trim, matched platens,
bonded contact network, segmented loading) and records the spec hash, recipe
version and command hash in the Run. `scripts/specimen_builder.py` remains as
a legacy review helper; its output is not a formal model source.

See [references/model-build-spec.md](references/model-build-spec.md) for the
schema, recipes and error taxonomy.

## Completion rule

A generated package is not runtime success. Report real PFC2D/PFC3D,
Visualization, interruption and recovery evidence separately. Keep unrun gates
as `NOT_VERIFIED`.

