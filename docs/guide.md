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
