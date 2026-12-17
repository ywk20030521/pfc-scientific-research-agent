<div align="center">

# PFC Scientific Research Agent

**A human-in-the-loop research workflow for PFC2D and PFC3D.**

Plan experiments, calibrate models, run simulations, analyze results, and preserve research evidence — through one coordinated Agent workflow.

[简体中文](README.zh-CN.md) · **English**

</div>

---

## What it does

PFC Scientific Research Agent is an installable Agent Plugin for Particle Flow Code (PFC) research. It brings research-stage guidance, specialized capabilities, controlled PFC operations, and evidence management into one coordinated workflow.

The Agent remains responsible for research reasoning and collaboration with the researcher. The plugin supplies the workflow, Skills, tools, policies, shared contracts, and host adapters needed to carry out that work.

**The goal is not simply to execute PFC commands. It is to make research work more structured, reviewable, and traceable.**

## Research workflow

```mermaid
flowchart LR
    P1["P1 · Research Planning"] --> P2["P2 · Calibration & Validation"]
    P2 --> P3["P3 · PFC Simulation"]
    P3 --> P4["P4 · Analysis & Evidence"]
    P4 --> O["Research Outputs"]
    P4 -. feedback / rerun .-> P2
```

| Stage | Focus | Typical work |
|---|---|---|
| **P1 · Planning** | Define the research task | Research questions, experiment design, model scope, and decisions |
| **P2 · Calibration & Validation** | Establish model credibility | Parameter calibration, independent validation, and comparison |
| **P3 · Simulation** | Execute the numerical experiment | PFC Console/Bridge operations, run records, and standardized data |
| **P4 · Analysis & Evidence** | Interpret and document results | Visualization, findings, evidence review, and research reports |

The workflow is human-in-the-loop: user decisions and operation authorization are explicit. A successful tool call is not, by itself, proof of scientific validity.

## Five specialized Skills

| Skill | Responsibility |
|---|---|
| `pfc-interaction` | Research dialogue, user decisions, and workflow orchestration |
| `pfc-headless` | PFC Console/Bridge execution and standardized experiment data |
| `pfc-calibration-validation` | Parameter calibration and independent validation |
| `pfc-scientific-visualization` | Result analysis, interactive Viewer, and publication figures |
| `pfc-research-evidence` | Research evidence, findings, and traceable records |

`pfc-interaction` is the orchestration layer, not a second execution engine. It selects the research stage, identifies unresolved decisions, and routes work to the appropriate capability.

## How the architecture fits together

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

## Quick start

### 1. Get the repository

```bash
git clone https://github.com/ywk20030521/pfc-scientific-research-agent.git
cd pfc-scientific-research-agent
```

### 2. Install runtime dependencies

Python **3.11 or newer** is required.

```bash
uv sync
```

Or install the runtime dependencies with pip:

```bash
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

### 3. Install for your Agent host

The repository provides host-aware installers. For example:

**Windows PowerShell**

```powershell
.\install.ps1 -Host codex
```

**Linux / macOS**

```bash
./install.sh --host codex
```

Replace `codex` with the host you use. The deployment tooling supports host-specific layouts; available targets and their installation requirements are documented in the installer:

```bash
python hooks/deploy_host.py --list
```

### 4. Check installation status

Run the doctor command using the Python environment in which the dependencies were installed:

```bash
python scripts/plugin_status.py doctor
```

For the overall plugin status:

```bash
python scripts/plugin_status.py status
```

**Important:** `installation_ready` is not the same as scientific acceptance. Scientific acceptance may remain `NOT_VERIFIED` until the required real-runtime evidence and validation are available.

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

## Documentation

- [Change log](CHANGELOG.md)
- [Ask-user interaction and decision panel](ASK_USER_PANEL.md)
- [Contributing](CONTRIBUTING.md)
- [Security policy](SECURITY.md)
- [License](LICENSE)

For component-level reuse, the five Skills are bundled under [`skills/`](skills/). This repository is the coordinated package; use the bundled versions together rather than mixing versions from separate component repositories.

## Contributing

Issues, bug reports, and contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) before submitting changes. For security-sensitive reports, follow [SECURITY.md](SECURITY.md).

---

<div align="center">

**Built for reproducible, reviewable PFC research workflows.**

[简体中文](README.zh-CN.md) · [English](README.md)

</div>
