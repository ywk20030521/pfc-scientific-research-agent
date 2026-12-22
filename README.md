<h1 align="center">PFC Scientific Research Agent</h1>

<p align="center">
  An agent plugin for PFC2D and PFC3D. Trace each figure back to the run, parameters and decisions behind it.
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#host-integration">Hosts</a> ·
  <a href="docs/guide.md">Guide</a>
</p>

![A particle model of a cylindrical specimen, a diagonal shear band under compression and a stress–strain curve](assets/particle-compression.png)

<p align="center"><sub>Uniaxial compression · AI-generated concept illustration. No experimental or simulation data shown.</sub></p>

## Start with a stress–strain curve

After installation, open a new session in your host and try this prompt.

> I have uniaxial compression curves for sandstone. I want to reproduce peak strength and post-peak softening in PFC3D. Which particle and contact parameters can these curves constrain? Which need independent tests? List the missing inputs and propose a calibration plan. Wait for my approval before running anything.

| Research step | What you can review |
| --- | --- |
| [Experiment design](skills/pfc-interaction/SKILL.md) | Specimen dimensions, loading conditions and assumptions you approved |
| [Calibration and validation](skills/pfc-calibration-validation/SKILL.md) | Candidate parameters, identifiability and conditions reserved for validation |
| [Simulation](skills/pfc-headless/SKILL.md) | Authorized operations, run records and raw data |
| [Visualization](skills/pfc-scientific-visualization/SKILL.md) | Stress–strain curves, fracture progression and the data behind each figure |
| [Evidence review](skills/pfc-research-evidence/SKILL.md) | Evidence for each finding, limits of applicability and open questions |

## Quick start

Activate a **Python 3.11+** virtual environment. Running simulations also requires a licensed PFC Console and `itasca-mcp`.

```bash
git clone https://github.com/ywk20030521/pfc-scientific-research-agent.git
cd pfc-scientific-research-agent
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

Alternatively, replace the last line with `uv sync` and activate the resulting `.venv`.

**Install for your host.** The examples use Codex. Substitute the [argument for your host](#host-integration).

```powershell
# Windows PowerShell
.\install.ps1 -Host codex
```

```bash
# Linux / macOS
bash ./install.sh --host codex
```

**Check your installation.** Run these commands, then start a new session in your host.

```bash
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
```

These checks cover software readiness. Independent tests are still needed to validate a model under new conditions.

## Host integration

| Integration | Installer argument |
| --- | --- |
| Plugin installation | `codex` · `claude` · `workbuddy` |
| Plugin directory loaded by the host | `zcode` |
| Project hooks | `cursor` · `gemini` |
| Project instructions (`AGENTS.md`) | `kimi` · `trae` · `deepseek-harness` |

For project installs, set the destination with `-ProjectDir` (PowerShell) or `--project` (Bash). Other clients can use the [generic MCP adapter](host_adapters/generic-mcp/adapter.json) over stdio.

---

<p align="center">
  <a href="https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml"><img src="https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a><br>
  <a href="docs/guide.md">Guide</a> · <a href="docs/tools/README.md">Tools</a> · <a href="docs/ASK_USER_PANEL.md">Decision panel</a> · <a href="CHANGELOG.md">Changelog</a><br>
  <a href=".github/CONTRIBUTING.md">Contributing</a> · <a href=".github/SECURITY.md">Security</a> · <a href=".github/CODE_OF_CONDUCT.md">Code of conduct</a> · <a href="LICENSE">MIT License</a>
</p>
