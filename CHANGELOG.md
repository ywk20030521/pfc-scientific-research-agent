# Changelog

## Unreleased

- HL live probes reuse an isolated, status-only adapter within each gateway.
  Each request reopens the project and verifies policy. Lost replies are
  reported without replay. Severity alone never authorizes interruption.
- Feedback checks the approved model and preflight before consuming the
  prepare credential. Operation completion and reconciliation return the
  signed receipt as stored, plus its record path.

- HL remediation PR1 (R01-R04): offline `script_compiler plan` now reads
  `--spec-file` (with `--program_spec-file` kept as an alias) and rejects
  missing, conflicting, invalid or non-object inputs with a non-zero exit and
  no residue. `hl_prepare_run` declares `build_spec_file`, confines the file
  to the approved project directory, forbids mixing it with `build_spec`,
  rejects oversized inline plans with `BUILD_SPEC_INLINE_TOO_LARGE` (use the
  file entry), and enforces `require_plan` before `execution_dispatch`.
- HL remediation PR2 (R05-R07): added regression coverage for feedback
  execution-plan sources and approval drift, connection-only MCP fallback with
  no business-error replay, and documented rollback and L3 authorization.
- Consolidated workflow stage ordering, receipt snapshots and pending statuses,
  ledger persistence, calibration grouping and benchmark sampling, and
  visualization output helpers. Existing entry points and output formats remain unchanged.
- Repository cleanup: synced `plugin.yaml`, `manifest.yaml`, `pyproject.toml`,
  `uv.lock` and the release metadata test to `plugin.json`; the Claude install
  stage is now a self-hosted marketplace with a `.mcp.json` mirror and the
  installer adds that stage instead of the repo root; removed the 38 MB
  visualization reference case; moved historical reports to `docs/history/`
  with ASCII filenames.
- PR-E2E-02 generic experiment loop and cross-session recovery: stage plans
  point at the producing tool and keep confirmed decisions; pending run
  receipts are classified from evidence (running, completed, interrupted with
  or without a recorded save) and never resubmitted before reconciliation;
  post-processing can resume from trusted data without re-solving; upstream
  model input changes mark downstream results stale; figure provenance,
  report completeness and resource disposition are verified on delivery.

## 1.5.0 - 2026-12-17

CV algorithm upgrade plan (R2) fully landed offline; CV skill version lock
released (6.0.0 -> 6.1.0).

- **Stage 1 - CV-PR1+PR2 (sensitivity + surrogate benchmark).** Three
  separated analysis spaces (Morris+Sobol with raw/CI/convergence and true
  second-order; correlated-space conditional sensitivity + Shapley effects;
  inverse-space SVD cross-check), nested grouped surrogate benchmark with
  independent calibration set and complexity gate.
- **Stage 2 - CV-PR3+PR4 (inversion + offline BO).** Normalised-coordinate
  inversion with uncertainty-aware J2 scoring, local effective rank /
  d_local=n-rank_eff(J), acquisition applicability guard (interval-only
  strategies), eta + speedup with offline/real efficiency labels separated.
- **Stage 3 - CV-PR5+PR6 (offline Pareto / explainability + closure
  contracts).** Hard constraints separated from soft objectives, preregistered
  hypervolume reference point, exact HV + nondominated archive, 5-component
  identifiability; PDP / permutation / local attribution (non-causal);
  three-level evidence state machine, two-step authorization, five-class run
  quality + backflow policy, preregistered validation protocols; PR6
  readiness gate (E1-E4) with authorized-session runbook.
- **Stage 4 - implementation review + release config.** Five-dimension
  conformance review with 21 dynamic probes; fixed 3 guard gaps (incomplete
  provenance, missing registered_at, partial channel coverage). 424/424
  tests pass; benchmarks byte-reproducible. Real PFC E2E remains NOT_RUN
  by design (requires authorization + soil-scale data + locked protocol).

## 1.4.1 - 2026-12-14

Fixes PFC workflow hooks activating on unrelated questions across every host.

- **Task-scoped activation replaces installation/session-level ignition.**
  `hooks/scope_gate.py` activates PFC scope only when a user prompt contains an
  unambiguous PFC anchor (PFC/PFC2D/PFC3D, Itasca, particle flow, 颗粒流,
  离散元, 细观参数). Generic words such as 模型/参数/实验/强度 or `model` no
  longer trigger the workflow. Unrelated prompts clear the session scope, and
  an explicit exit directive (退出/暂停/结束 PFC 工作流) also clears it.
- **SessionStart is neutral.** It records the execution marker only and no
  longer injects PFC workflow instructions; prompt hooks now own ignition.
- **Stop gate is session-scoped.** `stop_guard.block_for_hook()` blocks only
  inside a session with active PFC scope, so unrelated work in a workspace with
  a historical workflow is no longer blocked from finishing a turn.
- **Host adapters share one gate.** Claude, Codex, WorkBuddy, ZCode, Cursor
  and Gemini wrappers use the same scope gate; the Gemini `BeforeAgent` and
  `AfterAgent` wrappers now activate/clear scope and route through the same
  stop-gate helper. Rule-only hosts (Kimi, TRAE, DeepSeek Harness) carry an
  explicit applicability clause and opt-out in their rules.
- **Removed always-on onboarding and tightened skill scopes.** `plugin.json`
  no longer declares `onboardingSkill`; bundled skill descriptions explicitly
  exclude unrelated questions.
- **Preflight verifies semantics.** `hooks/hook_preflight.py` now fails when
  SessionStart injects PFC instructions for an empty prompt, when a neutral
  prompt triggers the prompt gate, when a neutral stop is blocked, or when a
  PFC prompt fails to trigger the gate.
- Regression tests cover the screenshot prompt, generic questions, scope
  activation/deactivation, stop-hook scoping and the Gemini wrapper.
  Scientific status is unchanged (`NOT_VERIFIED`).

## 1.4.0 - 2026-12-11

Migrates the still-unmerged end-to-end validation work (`fix/e2e-validation-gaps`)
into main, after auditing every change against 1.3.1. Changes that main already
had in a newer form were not carried over.

- **P4 analysis scope is enforced.** `sv_analyze(analysis_scope=...)` and
  `run_pipeline.py --analysis-scope` report every approved item as `COMPUTED`,
  `NOT_CAPTURED` or `UNSUPPORTED` (`analysis/requested_scope.py`) instead of
  silently returning whatever was easy to compute.
- **Nominal stress records its area basis.** `area_m2` and `area_basis` are
  written next to the stress formula; cylindrical specimens use the measured
  side-wall radius (`pfc_headless/geometry.py`, `sample_cross_section`).
- **Physical plausibility gate.** A pre-load gate (`check_physics_gate`,
  `install_physics_gate`) rejects a bonded specimen whose bonds carry no
  stiffness, and the bond-event channel distinguishes "no event" from
  "capture failed".
- **Static publication figures.** `charts/static_render.py` renders the chart
  plan to SVG without a browser, so a figure can be produced when headless
  browser acceptance is unavailable; unsupported chart types are reported, not
  invented.
- **Workflow key rotation no longer orphans signed state.** The integrity key is
  archived under a `key_id`, an explicit rotation marker gates the keyring, and
  `workflow_repair.py` records the rotation. Without this, replacing
  `workflow-state.key` made every older record permanently unverifiable.
- **Final delivery is a gateway tool.** `hl_finalize_delivery` exposes the
  existing `delivery finalize` implementation, and P4 artifacts that SV names
  differently are resolved from the SV analysis root instead of being reported
  as gaps.
- **CV condition provenance is honest.** Unrecorded condition fields are
  `NOT_RECORDED` instead of hardcoded contact model, gradation and shape;
  version probes prefer real `itasca` sources and report a failed probe as
  `NOT_CAPTURED`.
- **Capture contact stride.** `contact_capture_stride` thins contact frames for
  fish capture; a python-capture run that requests a stride is rejected instead
  of silently ignoring it.
- Not carried over: the stale `.mcp.json` and `.claude-plugin/marketplace.json`
  packaging files, and a redundant `pb_deformability` command (main already
  sets `pb_kn`/`pb_ks` explicitly, verified by the 1.2.8 live run).

Code and tests are migrated; scientific status is unchanged (`NOT_VERIFIED`)
because no new real PFC run has been executed.

## 1.3.1 - 2026-12-07

Fixes the publication-figure side of 1.3.0: the chart set used to compose
`composed_figure.svg` could disagree with `figure_plan.json`.

- **The publication plan no longer drops a user-selected chart.** The pipeline
  passed `max_panels_per_figure=6`, so a 7-chart run planned 6 panels and
  recorded the seventh as omitted, while the composer rendered all 7. The
  pipeline now plans every chart in the user-confirmed selection
  (`max_panels_per_figure=None`, policy `ALL_USER_SELECTED_CHARTS_PER_CASE`).
- **Composition obeys the plan.** `compose_publication_svg(..., chart_ids=...)`
  (CLI `--chart-ids`) composes only the charts the plan lists; any other export
  is recorded in `excluded_exports` instead of being silently appended.
  `run_acceptance` passes the plan's chart ids and records
  `planned_chart_count`, `composed_panel_count` and `plan_consistent`; a
  mismatch makes the acceptance `PARTIAL` instead of `ACCEPTED`.
- The chart-selection card limit is documented as 4 options per question (the
  code and host limit), not 5.
- Corrected the README version-namespace list, which had placed `CHANGELOG.md`
  under the fixed 1.0.0 portable-tooling version.

Verified on `run-brazilian-003`: the plan now reports 7 selected / 0 omitted,
browser acceptance is PASS, and the composed figure has 7 panels with
`plan_consistent=true`. Root suite: 292 tests pass.

This is a visualization-composition fix; scientific status is unchanged
(`NOT_VERIFIED`).

## 1.3.0 - 2026-12-07

Two user-facing gaps left over from the 1.2.8 live audit: a blocked stage could
leave the operator with no result and no explanation, and the charts rendered in
the viewer were an Agent choice rather than a user decision.

- **Chart choice is now a user decision.** `sv_analyze` gains `plan_only=true`:
  it analyzes the verified delivery, applies the existing data gates, and writes
  `01_chart_plan/chart_plan.json` with the charts the real data supports,
  grouped by analysis goal, each with its channels/point count/unit as evidence.
  The same call returns `question_panels` — multi-select cards batched to at most
  4 options per question and 3 questions per panel — so the Agent asks rather
  than chooses. The user's answer is recorded as a CONFIRMED decision, and
  `sv_analyze(chart_selection={decision_id, chart_ids})` renders only that list.
  A selection the recorded answer does not contain is rejected with
  `CHART_SELECTION_MISMATCH`; a chart the data supports but the user did not pick
  is recorded as `NOT_SELECTED` with a reason instead of disappearing.
- **Gate denials now tell the user why.** Every blocked formal operation returns
  `user_notice` (`message`, `reason`, `next_action`, `must_relay_to_user`) for
  stage mismatch, unresolved operation receipts, missing verified objects,
  incomplete decisions and rejected execution credentials. A gate that refuses
  an operation is no longer visible only to the Agent.

Verification on the real `run-brazilian-003` delivery: the plan reported 9
data-supported charts in 5 groups, 5 unsupported charts with reasons (no
fracture events, no PFC2D line load, single case), and 5 questions in 2 panels.
A selection of 2 charts produced a viewer payload containing exactly those 2
(`04_viewer/data/cases/case_0/charts.js`) with the other 7 recorded as
`NOT_SELECTED`. The root suite passes, including 10 new chart-selection and
gate-notice tests.

This is an analysis-layer change: it does not run PFC and does not alter any
scientific conclusion. The Brazilian pilot remains `NOT_VERIFIED`.

## 1.2.8 - 2026-12-07

Fixes found by running the Brazilian-splitting project end to end against a
real PFC3D 9.0 Console (`pfc3d9_console.exe`, PFC 9.0.0, bridge 0.6.18), not by
static review. Three defects were fatal in the live engine and are now fixed;
each is backed by a before/after measurement from the same project.

- **BUG-18 (P0)** The Python capture path never defined the two FISH helpers
  the fracture observer's bond-break callback calls. PFC3D 9.0 rejects a call
  to an undefined symbol at compile time ("You cannot create a new symbol
  except as part of a direct assignment"), so every Run with
  `fracture_observer=true` aborted in `install_bond_capture_fish` before the
  solve started. `_init_python_capture_fish_globals()` now installs
  `_pfc_live_capture_endpoint_ball_id`, `_pfc_live_capture_z`, the
  `_pfc_live_capture_3d` flag they read, and a no-op `_pfc_live_capture_frame`
  stub. Live: the command failed in `run-brazilian-001` and passes in
  `run-brazilian-002`/`-003`.
- **BUG-19 (P0)** `contact cmat default model linearpbond method deformability
  emod ...` derives only the linear contact stiffness. In PFC3D 9.0 the bonds
  were created with `pb_kn = pb_ks = 0`, so a 3,674-ball specimen carried no
  load and no bond could ever break. The compiler now emits `pb_kn`/`pb_ks`
  derived from E·A/L (A = πr², L = 2r) and records them in
  `manifest.bond_stiffness`. Live: top-platen force went from 4.8e-5 N
  (`run-brazilian-002`, peak over 465,000 cycles) to 432 N (`run-brazilian-003`
  at cycle 6,000); a controlled 10 µm compression now yields 696 N on the top
  platen and 947 N reaction at the bottom.
- **BUG-20** A segmented `model solve time T` whose timestep cannot reach T
  inside `solve_max_segments` burned the entire cycle budget (~17 min) before
  failing. The solve now measures the real timestep from the first segment and
  raises `SEGMENTED_SOLVE_TARGET_INFEASIBLE` with the projected segment count.

Verification: `run-brazilian-003` completed 465,000 cycles in 490 s, captured
94 frames, finalized to an immutable delivery, and `data verify` returned PASS
on every contract check (`manifest_covers_data_files`,
`metadata_file_index_complete`, `experiment_hash_matches`, immutability and
read-only consumer checks).

Scientific status is unchanged: the pilot used a rate-affected loading
(0.1 s, strain rate 0.1/s) chosen so the Run could finish in wall-clock time,
and the specimen did not reach bond failure (0 of 9,228 bonds broken), so no
BTS value is reported and all scientific claims remain `NOT_VERIFIED`.

## 1.2.7 - 2026-12-07

Fixes from the console3D Brazilian-splitting P1–P4 audit. Scientific status is
unchanged: no real PFC run was performed, so the Brazilian recipe and all
execution claims remain `REAL_ENV_VERIFIED=NOT_VERIFIED`.

- **BUG-01 (P0)** `workflow_create` now adopts a supplied `experiment_id` into
  an existing workflow whose value is unset, recording an
  `ADOPT_EXPERIMENT_ID` history event. A non-null value is immutable. P3
  credential issuance reports `EXECUTION_WORKFLOW_EXPERIMENT_UNSET` with the
  exact adoption call instead of an opaque mismatch.
- **BUG-02 (P0)** Added the `brazilian_disc@1.0.0` ModelBuildSpec recipe:
  cylinder in the x-y plane, tangent platens at `+/- radius` on `x` or `y`,
  diametral-strain velocity (`2R`, not thickness), `load_axis` propagation, and
  axis-aware platen adjustment in `capture_case.py`. Command-form only; a real
  PFC3D Run is still required for acceptance.
- **BUG-03 (P0)** Installation/doctor output now reports
  `project_roots=FAIL/PROJECT_ROOTS_UNSET` when neither the policy nor
  `PFC_PROJECT_ROOTS` names a root. `common_installation_status` cannot return
  PASS for formal execution in that state.
- **BUG-04** Transition validators now execute. `workflow_advance` runs each
  declared validator, stores `PASS/FAIL/NOT_IMPLEMENTED` plus details in the
  receipt, and blocks on FAIL. `verification_service` records its own
  post-verification result instead of a bare validator ID.
- **BUG-05** P1/P2 close-out now requires a bound `re_design_review` whose
  stage matches and whose slots contain no `CONFLICT`. Passing reviews still
  carry `verification=NOT_VERIFIED` and the M1–M6 capability baseline.
- **BUG-06** `dedup_check.py` maps `仿真维度`/`模拟维度`/`引擎维数` to the
  same key as `引擎维度`, so `console3D` is not asked twice.
- **BUG-07** The Claude adapter prefers its native agent question tool over
  MCP elicitation, which Claude Code can auto-reject before the panel reaches
  a user. Hosts that genuinely prefer elicitation keep that path.
- **BUG-08** Agent handoff instructions now distinguish a pending decision
  (answer directly) from no pending decision (propose first, then answer).
- **BUG-09** `参数方案批准` is removed from `next_question_group` while its
  `calibration_plan` object is missing; the plan asks `workflow_bind` first.
- **BUG-10** `观测通道` now triggers on 巴西劈裂 / 劈裂 / 抗拉 / 峰值 /
  峰值力.
- **BUG-11** `recipe_id` is no longer a JSON-Schema `const`; an unknown recipe
  reaches `MODEL_RECIPE_UNKNOWN` and lists supported recipes.
- **BUG-12** `workflow_bind` accepts `project_path`, rejects
  model/parameter_set/run_config outside it, and records
  `boundary_verified=false` when no root is known. The execution-bundle
  validator re-checks paths at P3 entry.
- **BUG-13** Credential failures now include the expected and actual
  experiment id, run-config hash, and object path/hash.
- **BUG-14** `workflow_status` and `workflow_advance` default to a compact
  workflow view (no full history or receipt decision lists); `view=full`
  returns the previous shape.
- **BUG-15** Re-binding an unchanged object (notably `decision_ledger`) no
  longer writes a new signed record version.
- **BUG-16** Verified already correct: `workflow_verify` lists every missing
  required argument for the selected kind. No code change.
- **BUG-17** `workflow_status`/`workflow_advance` now include
  `state_semantics` with `operation_permit_required=true` and
  `executable=false` at `SIMULATION_READY`.

## Unreleased

- Removed the checked-in `03_analysis_viewer/` output from the visualization
  reference case. It is generated from `02_standardized_data` with
  `run_pipeline.py`; keeping it made the repository and package about 32 MB
  larger without adding runtime or test capability.
- Split the P1/P2 readiness policy into `mandatory`, `conditional` and
  `advisory` topics in `hooks/decision_gates.json`. Mandatory decisions
  (material object, scientific question, experiment type, engine dimension,
  validation baseline, and the P2 modelling set including particle-scale
  matching) must be asked and confirmed; conditional decisions are asked only
  when the confirmed research context triggers `required_when`, and users may
  close them with an explicit `NOT_APPLICABLE` reason. The Stop gate and
  `stage_entry_plan` now expose `next_question_group`, so the Agent asks one
  related group of 1–3 questions at a time instead of dumping the full
  checklist. P1 asks the PFC2D/PFC3D dimension as a mandatory question but only
  checks that the topic was answered; the unique-dimension content check stays
  in the P3 launch-path gate, so an answer such as "单轴压缩" still blocks P3.
- P3 launch-path gating now states that 2D/3D and Console/GUI are mandatory,
  and the bridge end-of-session gate is marked as a mandatory close-out item.
- Raw `ask_user.questions` now pass the same card-quality validation as
  factory/cards (title/description caps, 2–5 unique options). Host adapters are
  clamped to the product cap of three related questions per panel.
- Added a detached Bridge watch (`bridge_session` actions `watch_start`,
  `watch_status`, `watch_stop`). The watcher holds one resident MCP session and
  writes `metadata/bridge_watch.json`; status polling is a file read, so it no
  longer blocks the gateway for the solve timeout or pays a new `uvx`
  handshake per poll.
- `solve_segment_cycles` now defaults to 5000 for both `model solve time T`
  and `model solve cycles N`. Ratio-based solves remain unsplit because a
  ratio limit inside a segment would change the criterion. The result records
  `mode`, requested target and segment count.
- Added `capture_engine: "python"`, which writes frames at solve-segment
  boundaries with `itasca.ballarray` NumPy arrays instead of a per-cycle FISH
  callback and per-ball object calls. The ModelBuildSpec compiler selects it.
- The compiled specimen build now moves both platens onto the actual particle
  envelope after setup and re-derives the loading velocity from the measured
  height. This closes the cubic-packing plate gap (BUG-005) without a
  hand-written Python snippet.
- `run_case.py` now standardizes with `auto=True`, using the columnar path for
  large captures instead of the legacy estimator.
- Standardization entity-change reporting and file hashing were vectorized and
  cached: per-frame ID sets now use NumPy set operations, and SHA-256 is reused
  for an unchanged `(path, mtime, size)`.
- Added a deterministic `ModelBuildSpec` compiler for the `bonded_specimen`
  recipe. `hl_compile_model` turns scientific parameters into a versioned PFC
  command sequence without executing PFC; `hl_prepare_run` accepts
  `build_spec` and records `spec_sha256`, `commands_sha256`, the recipe
  version, warnings and the full command list in the Run and
  `input/build_manifest.json`. Formal Runs without a build spec now fail with
  `MODEL_BUILD_SPEC_REQUIRED` unless they restore an existing model or set the
  diagnostic `allow_freeform_model` flag. The Agent no longer authors PFC
  syntax for the supported specimen workflow.
- Formal Runs now reject an empty model build before execution. A config must
  provide non-empty `setup`, `restore_initial: true`, or the explicit
  diagnostic flag `allow_empty_model`; a solve is required unless
  `allow_no_solve` is set; zero solve targets are rejected. The engine must
  contain at least one Ball after setup and advance cycle or mechanical time
  during solve, otherwise the Run fails with `MODEL_BUILD_EMPTY` or
  `MODEL_SOLVE_NO_PROGRESS`. Post-run validation applies the same checks, so a
  zero-ball / zero-progress capture can no longer be reported as complete.
- The default upstream command is now `uvx itasca-mcp@0.11.8`, the tested
  current surface (7 tools). 0.8.1 remains allowlisted in the frozen contract
  and can be selected with `PFC_ITASCA_MCP_COMMAND`. Both versions pass the
  runtime `tools/list` validation.
- Corrected the itasca-mcp boundary reference: 0.8.1 exposes five
  documentation tools (not four), 0.11.8 exposes two, and `_context` is
  attached to execution responses only on 0.11.8 when Bridge context is
  available.
- Upstream `tools/call` replies are now unwrapped at the private gateway
  boundary. A business failure such as `{"ok": false, "error": {"code":
  "bridge_unavailable"}}` raises `UpstreamToolError` with the code and message
  instead of being stored as a successful response. Evidence validation also
  inspects `result.structuredContent`, so older full-reply evidence fails
  closed.
- Formal Run calls build the upstream MCP command from the registered
  instance's `bridge_port` (`--bridge-port`) instead of relying on the default
  9001. `PFC_ITASCA_MCP_COMMAND` is still honored, and a missing instance
  record fails closed.
- The private MCP client validates the live `tools/list` surface against the
  frozen contract before its first tool call. Unknown tools, missing required
  parameters, or a changed fingerprint raise `UPSTREAM_TOOL_CONTRACT_REJECTED`.
- Cached the workflow integrity key by file identity (`path`, inode, mtime,
  size) instead of re-reading and `chmod`-ing it on every signature check.
  A replaced or rotated key is still detected. Scanning 500 closed operation
  receipts dropped from 5.5 s to 2 ms.
- JSON-RPC responses now use UTF-8 instead of `\uXXXX` escaping and compact
  separators; the `content[].text` copy is no longer pretty-printed. Chinese
  payloads are about 5.8x smaller before the history cap is applied.
- Responses carry only the last 20 workflow history entries plus
  `history_total` and `history_truncated`. The signed record and JSONL audit
  keep the complete history.
- Closed operation receipts move to `operations/<project>/closed/`, so
  `pending()` no longer scans every receipt ever written. `PARTIAL` and
  `EXECUTED_UNRECORDED` receipts remain in the open set. Legacy closed receipts
  are archived on the next scan; re-reconciling a closed receipt reports
  `OPERATION_RECEIPT_NOT_PENDING`.
- Vectorized displacement, velocity and acceleration derivation in
  `analysis/engine.py`. On the 121k-row reference case the three functions
  dropped from 1.57 s to 37 ms, with element-wise identical output.
- Added `workflow_resume`, a no-argument discovery entry point for sessions
  that do not know `state_dir` or `project_id`. It follows
  `PFC_WORKFLOW_DIR` -> workspace pointer -> bounded workspace search, verifies
  the signed record, refuses to search the plugin root, and fails with
  `WORKFLOW_PROJECT_AMBIGUOUS` instead of choosing between projects.
- `workflow_create` writes a workspace-scoped `.pfc_workflow_ref.json` so the
  next session can discover the workflow. The pointer is best-effort and is
  never trusted until the pointed record passes signature verification.
- Pending operation receipts are now reported by resume packets in every
  workflow state, not only at P3. A pending receipt blocks new formal
  operations, `workflow_verify` and `workflow_advance` until reconciliation;
  `hl_interrupt_run` remains available for safety.
- Added `workflow_reconcile` to inspect interrupted receipts and close them
  with an explicit signed `ABANDON` or `MARK_FAILED` disposition plus a note.
  It never converts an unknown outcome into success, and it records a signed
  `reconciliations.jsonl` audit event.
- Operation receipts now persist the non-secret identifiers needed for
  reconciliation (`project`, `run_id`, `package`, `input`, `output`, ...).
- Successful formal operations, verification, advance and status calls now
  return `stage_handoff` with the new state, target stage, next tool calls and
  next question topics, so the conversation can continue without a separate
  status round trip.
- `RECOVERY_REQUIRED -> SIMULATION_READY` now requires a confirmed
  `RECOVERY_PERMIT` / `RECOVERY_CONDITION` decision for a recovery topic.
- Host adapters declare `resume_continuity`: hookless hosts
  (Kimi, TRAE, DeepSeek Harness, generic MCP) mark
  `bootstrap_required=true`, and the interaction Skill requires
  `workflow_resume` as their first action.
- Operation permits are now single-use. `DecisionLedgerStore.authorize` refuses
  to reuse a confirmed `OPERATION_PERMIT`, caps credential lifetime at one hour,
  and the credential issuer rejects an operation that differs from the
  authorization. Reissuing after a consumed nonce fails at issue time.
- The gateway credential precheck now rejects expired credentials and already
  consumed nonces before beginning an operation receipt, instead of leaving the
  stricter check to the CLI subprocess.
- Added `run.start` to the standing boundary and removed the inert
  `authorized.operations` / `requirements` policy blocks, so the policy file no
  longer advertises checks that no code performs. `PFC_WORKFLOW_DIR` alone no
  longer authorizes a project; explicit `PFC_PROJECT_ROOTS` registration is
  required.
- Resume packets now expose `next_tool_calls` containing only real gateway
  tools. `SAFETY_STOPPED` routes to `CANCELLED` instead of suggesting a recovery
  question the state machine forbids, and `RECOVERY_REQUIRED` recommends
  `workflow_decide` before `workflow_advance`.
- `bridge_session` setup/probe calls are explicitly labelled
  `formal_operation=false` instead of silently looking like authorized
  execution.
- Streamed large-file hashing and capture validation: authorization, issuance
  and capture block checks now use one chunked pass; frame validation seeks
  per-frame instead of loading `ball_frames.bin` into memory; CSV spool parsing
  no longer reads the whole file.
- `task_id` is no longer a required tool argument because the gateway already
  supplies one when the envelope omits it.
- Added a host question-transport registry driven by
  `host_adapters/*/adapter.json`. Capability keys, host name patterns and the
  host Agent's structured-question limits are now configuration instead of
  hard-coded gateway logic. Added adapters for Claude, Gemini, Cursor, ZCode,
  Kimi, TRAE and DeepSeek Harness alongside Codex, WorkBuddy and generic MCP.
- `ask_user` handoffs now include `host_handoff.host_action`, a ready-to-call
  payload for the host Agent's native structured-question tool (for example
  `AskUserQuestion`). Cards that exceed the tool's question or option limits
  route explicitly to chat instead of being silently truncated.
- `ask_user` can now open the pending `OPEN` decision itself when the caller
  supplies `project_id` and `topic`, so the documented
  `workflow_decide action=answer` path no longer fails with
  `DECISION_INTERACTION_NOT_FOUND`.
- Added `scripts/host_panel_probe.py` to record which transport each adapter
  resolves to and whether the native or Agent payload path was exercised.
- Added the formal `ask_user` MCP tool. It converts official
  `question_cards.py` factories and serialized cards into the host's native MCP
  elicitation panel and returns card-linked values.
- Added a two-transport `ask_user` router. Hosts without MCP elicitation now
  receive `outcome=host_handoff` with the exact cards for the host Agent's own
  structured-question UI; host errors and timeouts are never silently converted
  into chat fallbacks. The handoff remains explicitly unrecorded until
  `workflow_decide`.
- The native panel path has no browser, loopback server, Node, Bun, npm shim,
  MCP sidecar or external ask-user-questions checkout. The gateway keeps reading
  JSON-RPC while an elicitation is pending, so multiple bundled Skills can ask
  concurrently without deadlocking.
- Added an explicit WorkBuddy adapter for native MCP form elicitation. WorkBuddy
  5.12.3+ renders the request in its own question UI; older hosts receive the
  common Agent handoff contract.
- Added `environment diagnose` to separate installation, engine dependency and
  Bridge runtime evidence, so `bridge_unavailable` cannot be reported as PFC
  absence.
- Unified PR7 Console discovery with the verified executable detector and added
  `D:\Itasca`/`PFC_INSTALL_ROOT` coverage.
- Added `workflow_status.resume_packet` and injected the same signed recovery
  cursor through SessionStart and UserPromptSubmit.
- Made PromptGate stage-aware: P2/P3/P4 no longer receive the fixed P1 question
  template, and P3 query-first behavior prevents duplicate task submission.
- Added cross-process recovery tests and bridge-down/installation-present
  environment regression tests.
- Added `.github/workflows/release.yml`: a `v*` tag must match `plugin.json`
  and have a matching `CHANGELOG.md` section, then the workflow runs the tests,
  verifies the built manifest, and creates the GitHub release with the packaged
  plugin. Version, tag and release can no longer drift apart silently.
- Removed the tracked `runtime/python-path.txt`, which recorded one machine's
  absolute interpreter path. The installer still writes this pointer locally;
  it is now covered by the existing `/runtime/` ignore rule.
- Ignored the local `.pfc_workflow/` directory. It holds signed workflow state,
  decision ledgers and operation receipts, and must never be committed.

## 1.2.6 - 2026-12-04

- Added a single deterministic `stage_entry_plan` for P1→P4 routing. The plan
  exposes only real unresolved scientific decisions, selects the next action,
  and prevents generic "continue to next stage?" prompts.
- Made Workflow transitions versioned, concurrency-locked, idempotent, replay
  safe, and atomic with signed transition receipts. Failed writes do not move
  state or create a receipt.
- Added one Gateway formal-operation precheck for HL prepare/execute/finalize/
  interrupt plus SV/RE entries. Formal actions now emit independent signed
  operation receipts with `STARTED`, `SUCCEEDED`, `FAILED`, or `PARTIAL` status.
- Split decision kinds into stage continuation, scientific approval,
  authorization intent, operation permit, recovery condition, and recovery
  permit. Legacy decisions migrate as `LEGACY_UNCLASSIFIED` and cannot become
  execution credentials without a new explicit operation permit.
- Bound execution credentials to the Workflow record hash, workflow version,
  `CALIBRATION_READY -> SIMULATION_READY` transition receipt, and decision-ledger
  snapshot. HL revalidates all snapshots and nonce state at execution time.
- Extended Stop-hook fallback checks to unfinished operation receipts, report
  scope artifacts produced too early, and existing downstream-artifact checks.
- Added transaction, concurrency, credential invalidation, decision-kind,
  Gateway guard, Hook fallback, and P1→P4 continuity regression tests.
- Fixed Windows execution-credential verification to compare equivalent
  project directory spellings by resolved path semantics instead of raw
  strings, covering short/long paths, case normalization and redundant path
  segments without weakening the remaining strict binding fields.

## 1.2.5 - 2026-12-04

- Made wall-topology validation fail closed across the complete standardized
  pipeline, not only in the capture preflight. Offline conversion now reuses
  the same topology contract for every case and independently validates the
  emitted `static.json` in `validation_report.json`.
- PFC3D wall geometry with duplicated cross-Wall vertices or missing facets is
  rejected even when `wall_vertices.csv` explicitly declares `wall_id`, closing
  the path that previously produced `validation=PASS` for malformed geometry.
- Added regression coverage for the explicit-`wall_id` bypass, valid explicit
  ownership, output-contract checks, and full standardization of a legitimate
  two-platen fixture.

## 1.2.4 - 2026-12-03

- Added a signed `workflow_decide` path and `decision_cli.py` for proposing,
  answering, inspecting and migrating IT decisions. Hooks now load only
  integrity-signed decision ledgers; legacy ledgers require explicit migration.
- Replaced host-specific final-audit discovery with shared Codex, WorkBuddy and
  filesystem discovery. Missing Codex CLI no longer crashes final audit.
- Split immutable distribution integrity from post-install runtime binding with
  a signed `install_manifest.json`; `doctor` now verifies the installed tree.
- Added `version_matrix.json` and compatibility checks for Skill, host-adapter
  and dependency versions. HL/SV Skill metadata now declare their versions.
- Stopped training evaluation from writing into installed plugin trees by
  default; file output must use an explicit external `--report` path.
- Added a deterministic verification service and `workflow_verify`. Technical
  states are now advanced only after re-reading signed artifact evidence;
  caller-supplied PASS evidence and generic technical-state advancement fail.
- Wired successful `hl_finalize_run`, `sv_analyze` and `re_register` calls to
  automatic verification. Execution credentials now require a signed workflow
  in `SIMULATION_READY` with matching model, parameter and run-config bindings.
- Extended Stop-hook auditing for canonical/display inconsistency, downstream
  artifacts produced before their state, completed Runs without verification,
  and bridge cleanup.
- Added a minimal Bridge-compatible capture entry, exact command trace, static
  topology preflight, actual Run IDs in findings, automatic analysis-evidence
  staging, artifact hash validation on feedback ingest, and provenance classes
  for formal, manual and ad-hoc numerical data.
- Hardened PFC3D wall geometry from capture through rendering: static topology
  checks now reject missing facets, invalid facet ownership, degenerate faces,
  inconsistent normals and ambiguous cross-Wall vertex ownership. Offline
  standardization fails on the same ambiguity instead of resolving it to the
  last Wall, and the Viewer marks PFC3D wall topology loss as `NOT_CAPTURED`
  while keeping the PFC2D line fallback.

## 1.2.3 - 2026-12-03

- Bound WorkBuddy hooks, MCP startup and the install record to the runtime
  inside the installed plugin rather than the source checkout used to run the
  installer.
- Added WorkBuddy post-install finalization on Windows and Unix so copied or
  relocated plugin trees cannot retain stale source-interpreter bindings.
- Added regression coverage for distinct source and installed interpreters and
  for source-path leakage into installed Hook configuration.

## 1.2.2 - 2026-12-03

- Made the distribution-manifest test build into a temporary directory instead
  of depending on the Git-ignored `dist/` tree, restoring clean-checkout CI.
- Made package manifest ordering independent of host filesystem case rules so
  Windows and Linux produce the same aggregate SHA-256.
- Upgraded GitHub Actions checkout and setup-python to v7 to remove the
  Node.js 20 deprecation warnings.

## 1.2.1 - 2026-12-03

- Isolated workflow discovery to the current or explicitly configured
  workspace. A legacy plugin-root pointer is now ignored when its target lies
  outside that workspace.
- Added `state/decision_ledger.json` as a standard decision-ledger location,
  with explicit signed-workflow bindings taking priority over path conventions.
- Split the SV analysis, RE evidence review and conclusion-scope Stop gates by
  canonical workflow state, and removed instructions that referenced the
  removed `driver.py`.
- Exposed the RE technical chain and `NOT_IMPLEMENTED` M1-M6 scientific review
  as separate machine-readable capability components.
- Added mandatory `contact method bond` activation to the parallel-bond
  specimen builder and corrected PFC9 API notes for wall velocity, facet
  activity codes and geometry-dependent ball packing.

## 1.2.0 - 2026-12-03

- Made the installer's final doctor check reuse the installed plugin's absolute
  Python runtime when present, matching the interpreter bound to Hooks and MCP
  and avoiding false dependency failures from an unrelated PATH interpreter.
- Fixed Stop-hook state semantics: signed canonical workflows now take priority
  over legacy task views, `BLOCKED/FAILED/INTERRUPTED` no longer map to P4 plot
  authorization, and CONFIRMED IT decisions are read from the actual decision
  ledger instead of a hardcoded empty list.
- Routed every formal HL operation through a signed, short-lived execution
  credential bound to the decision, operation permit, project, operation,
  model/parameter hashes, run configuration, context version and one-time nonce.
  Model or parameter file changes now invalidate execution.
- Added `instance attach` for user-managed GUI runtimes, with broker-probe
  identity, port/dimension checks and detach-only shutdown that never closes the
  GUI.
- WorkBuddy installation now merges `pfc-expert` into the global strict MCP
  configuration while preserving host-owned servers; doctor reports the actual
  WorkBuddy install and selected plugin interpreter.
- Added GitHub repository governance files, issue/PR templates, Dependabot, and
  a cross-platform CI matrix for Python 3.11 and 3.12.

## 1.1.8 - 2026-12-03

- Extended the installer doctor retry window to ten seconds and print the
  captured failure summary if the host plugin index still has not refreshed.

## 1.1.7 - 2026-12-03

- Retried the installer's final doctor check up to three times to tolerate the
  host plugin index refresh that occurs immediately after plugin installation.

## 1.1.6 - 2026-12-03

- Fixed the installer's final doctor check to validate the materialized host
  package when available, instead of reporting a false failure from the
  intentionally unmaterialized source hook/MCP slot.

## 1.1.5 - 2026-12-03

- Added a lazy Hook fast path so non-research prompts skip workflow directory
  discovery and log-marker creation. In the local baseline, a benign prompt
  fell from roughly 468-556 ms to 132-161 ms.
- Reused the resolved workflow directory within each Hook event. SessionStart,
  research prompts, and Stop now avoid repeated workspace scans while retaining
  signed workflow validation and fail-closed behavior.
- Added incremental `frame_index.csv` row counting to the task watchdog. The
  first sample still performs a full scan; later samples read appended bytes and
  verify a tail anchor, falling back to a full scan on truncation or rewrite.
  An 11.74 MiB fixture measured about 11.1 ms initially and 0.99 ms on the
  cached second sample.
- Removed duplicate WorkflowStore construction from `research_route`.
- Added regression tests for lazy prompt gating, single directory resolution,
  incremental frame counting, cache invalidation, and single-store routing.

## 1.1.4 - 2026-12-02

- Closed the workflow evidence and state trust boundaries: state files are
  HMAC-authenticated, unsigned or modified state fails closed, and the generic
  MCP assertion tool can no longer submit caller-authored trusted evidence.
- Routed `bridge_session` connect/status/watch operations through the standing
  project-boundary authorization service and added action-specific schema
  requirements.
- Materialized MCP startup to an absolute UTF-8 interpreter, launcher and cwd;
  runtime plugin-root overrides must match the loaded package.
- Made Hook and MCP control-plane JSON ASCII-escaped and made preflight/smoke
  checks decode strictly as UTF-8.
- Fixed final-audit evidence lookup and separated installation readiness from
  historical technical/scientific verification status.
- Excluded development-only examples from hosted single-skill size accounting,
  leaving explicit hosted-package headroom instead of a near-limit warning.
- Added a machine-readable fact-source authority map and task-direct reference
  routes for IT, CV, and RE; the root and skill metadata were shortened without
  removing execution, authorization, or evidence constraints.
- Added 30 positive/negative behavior scenarios covering all five skills, a
  versioned trace contract, and an evaluator for reads, tools, final states and
  forbidden state promotion. The scenario contract is tested; model execution
  remains `NOT_RUN` until real traces are collected.
- Added explicit `local-plugin`, `portable-host-skill`, and `hosted-api-skill`
  deployment profiles plus a deployment audit. Only `local-plugin` may execute
  PFC; portable profiles cannot claim local execution, authorization, or
  scientific validation.
- Integrated evaluation-contract, deployment-boundary, and fact-source checks
  into `plugin_status.py doctor`, and included the new assets in the lean build.
  The measured visualization skill ZIP is 48,806,120 bytes, leaving about
  3.45 MiB below the hosted 50 MiB limit.
- Closed the multi-host hook deployment boundary: installed hooks now bind to
  the absolute trusted Python interpreter, run isolated from `PYTHONPATH` and
  user site injection, and fail closed on interpreter/root/hash mismatch.
  Official host installs prefer the installed plugin's own absolute runtime.
- Removed directly deployable static host variants and made the source hook
  slot inert. Every host config is generated from `hook_manifest.json`, then
  preflighted before success; Codex/Claude official installs are rebound after
  the host manager copies the plugin.
- Separated `doctor` installation readiness from scientific acceptance so a
  fresh install can succeed while the same-source scientific chain remains
  explicitly `NOT_VERIFIED`; `status` still reports the overall verification
  state.
- Installers now require the `pfc-local` marketplace root to equal the current
  repository and replace a stale root before installing, preventing upgrades
  from silently reading a different checkout.
- Made project execution roots explicitly configured through `PFC_PROJECT_ROOTS`;
  plugin directories are never accepted as research project roots.
- Added verified object binding for workflow transitions and removed implicit
  PASS defaults from trusted assertions.
- Rejected stale/failed MCP evidence and made hook state discovery compatible
  with the canonical `workflows/*.json` store.
- Added install overwrite protection, doctor exit-code enforcement, and a
  cross-platform MCP gateway launch command.
- Fixed the PowerShell `Host` automatic-variable collision and replaced the
  unavailable `Get-FileHash` dependency with a .NET SHA-256 comparison.
- Added a cross-platform gateway launcher that validates stale runtime Python
  pointers before executing them.
- Exported `CalibrationRecord`, fixed chart-variant serialization, preserved
  historical acceptance truthfulness, and prevented stale browser PASS reuse.

## 1.0.0 - 2026-11-29

- Added Agent Plugins 1.0 `plugin.json`, root `mcp.json`, and V1.0
  `manifest.yaml`.
- Replaced direct upstream execution exposure with the controlled
  `pfc-expert` MCP Gateway.
- Added the executable workflow, Expert Profile, shared invocation/result
  contracts, IT routing, and Codex/generic host adapters.
- Preserved the five original Skills and their authoritative algorithms,
  ledgers, tests, and knowledge assets.
- Fixed dependency diagnostics, hard-coded CV/RE identifiers, preflight
  persistence, status vocabulary, package hashing, and install replacement
  safety.
- Verified official install, upgrade, uninstall/reinstall, five-skill
  discovery, real PFC3D execution, and same-source HL→SV→CV→RE handoff.
- Kept scientific validation `NOT_VERIFIED`, RE M1–M6 `NOT_IMPLEMENTED`, and
  Viewer browser acceptance `NOT_VERIFIED`.
