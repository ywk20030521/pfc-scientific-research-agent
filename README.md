<div align="center">

<img src="assets/logo.svg" width="76" alt="PFC Scientific Research Agent">

# PFC Scientific Research Agent

Plan, calibrate and run PFC2D and PFC3D experiments. Trace each finding back to the data and decisions behind it.

[![CI](https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml) · Python 3.11+ · [MIT](LICENSE)

**English** · [简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Guide](docs/guide.md)

</div>

## Research workflow

```mermaid
flowchart LR
    P1["P1 · Research Planning"] --> P2["P2 · Calibration & Validation"]
    P2 --> P3["P3 · PFC Simulation"]
    P3 --> P4["P4 · Analysis & Evidence"]
    P4 --> O["Research Outputs"]
    P4 -. feedback / rerun .-> P2
```

- **Plan** an experiment and record the researcher's decisions before running it.
- **Validate** parameters against independent observations.
- **Run** authorized operations in a separate experiment workspace.
- **Review** figures, run records and supporting evidence. Resume from a signed record.

## Five specialized Skills

| Skill | Responsibility |
|---|---|
| [`pfc-interaction`](skills/pfc-interaction/SKILL.md) | Research dialogue, user decisions, and workflow orchestration |
| [`pfc-headless`](skills/pfc-headless/SKILL.md) | PFC Console/Bridge execution and standardized experiment data |
| [`pfc-calibration-validation`](skills/pfc-calibration-validation/SKILL.md) | Parameter calibration and independent validation |
| [`pfc-scientific-visualization`](skills/pfc-scientific-visualization/SKILL.md) | Result analysis, interactive Viewer, and publication figures |
| [`pfc-research-evidence`](skills/pfc-research-evidence/SKILL.md) | Research evidence, findings, and traceable records |

## Quick start

Use Python 3.11+ in an activated virtual environment. Running simulations also requires a licensed PFC Console and `itasca-mcp`.

```bash
git clone https://github.com/ywk20030521/pfc-scientific-research-agent.git
cd pfc-scientific-research-agent
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

Alternatively, run `uv sync` and activate the resulting `.venv` before installing. The examples use Codex.

**Windows PowerShell**

```powershell
.\install.ps1 -Host codex
```

**Linux / macOS**

```bash
bash ./install.sh --host codex
```

Check the installation and available capabilities.

```bash
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
```

Installation checks cover software readiness. Scientific conclusions still require independent validation.

## Host integration

Replace `codex` with the relevant installer argument.

| Integration | Installer argument |
|---|---|
| Plugin manager | `codex`, `claude` |
| Local plugin | `workbuddy` |
| Prepared plugin directory | `zcode` |
| Project hooks | `cursor`, `gemini` |
| Project instructions (`AGENTS.md`) | `kimi`, `trae`, `deepseek-harness` |

Other clients can use the [generic MCP adapter](host_adapters/generic-mcp/adapter.json) over stdio.

## Documentation

- [Architecture and verification](docs/guide.md) · [Tools](docs/tools/README.md) · [Decision panel](docs/ASK_USER_PANEL.md)
- [Changelog](CHANGELOG.md) · [Contributing](.github/CONTRIBUTING.md) · [Security](.github/SECURITY.md) · [Code of conduct](.github/CODE_OF_CONDUCT.md)

## License

[MIT](LICENSE)
