<div align="center">

<img src="assets/logo.svg" width="76" alt="PFC Scientific Research Agent">

# PFC Scientific Research Agent

在 PFC2D 和 PFC3D 中规划实验、标定模型并运行模拟。每项结论都能追溯到对应的数据和研究决策。

[![CI](https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml) · Python 3.11+ · [MIT](LICENSE)

[English](README.md) · **简体中文** · [快速开始](#快速开始) · [使用指南](docs/guide.zh-CN.md)

</div>

## 科研工作流

```mermaid
flowchart LR
    P1["P1 · 研究规划"] --> P2["P2 · 参数标定与验证"]
    P2 --> P3["P3 · PFC 数值模拟"]
    P3 --> P4["P4 · 分析与证据"]
    P4 --> O["科研成果"]
    P4 -. 反馈 / 重新计算 .-> P2
```

- **规划**实验，记录研究者对模型范围、边界条件和方案的选择。
- **标定**参数，用独立观测数据验证模型。
- **运行**经授权的模拟，实验数据单独保存在项目工作区。
- **复核**图表、运行记录与证据，可从已签名的记录恢复工作。

## 五大专业 Skills

| Skill | 职责 |
|---|---|
| [`pfc-interaction`](skills/pfc-interaction/SKILL.md) | 科研交互、用户决策与工作流编排 |
| [`pfc-headless`](skills/pfc-headless/SKILL.md) | PFC Console/Bridge 执行与标准化实验数据 |
| [`pfc-calibration-validation`](skills/pfc-calibration-validation/SKILL.md) | 参数标定与独立验证 |
| [`pfc-scientific-visualization`](skills/pfc-scientific-visualization/SKILL.md) | 结果分析、交互式 Viewer 与论文级图件 |
| [`pfc-research-evidence`](skills/pfc-research-evidence/SKILL.md) | 科研证据、研究发现与可追溯记录 |

## 快速开始

请激活 Python 3.11 或更高版本的虚拟环境。运行模拟还需要已授权的 PFC Console 和 `itasca-mcp`。

```bash
git clone https://github.com/ywk20030521/pfc-scientific-research-agent.git
cd pfc-scientific-research-agent
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

也可以用 `uv sync` 安装依赖，激活生成的 `.venv` 后继续。以下以 Codex 为例。

**Windows PowerShell**

```powershell
.\install.ps1 -Host codex
```

**Linux / macOS**

```bash
bash ./install.sh --host codex
```

检查安装状态和可用功能。

```bash
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
```

安装检查用于确认软件就绪情况。科研结论仍需独立验证。

## 宿主接入

将命令中的 `codex` 替换为对应的安装参数。

| 接入方式 | 安装参数 |
|---|---|
| 插件管理器 | `codex`, `claude` |
| 本地插件 | `workbuddy` |
| 生成插件目录，需在宿主中加载 | `zcode` |
| 项目钩子 | `cursor`, `gemini` |
| 项目指令 (`AGENTS.md`) | `kimi`, `trae`, `deepseek-harness` |

其他客户端可通过标准输入输出接入[通用 MCP 适配器](host_adapters/generic-mcp/adapter.json)。

## 文档导航

- [架构与验证](docs/guide.zh-CN.md) · [工具说明](docs/tools/README.md) · [决策面板](docs/ASK_USER_PANEL.md)
- [更新日志](CHANGELOG.md) · [贡献指南](.github/CONTRIBUTING.md) · [安全策略](.github/SECURITY.md) · [行为准则](.github/CODE_OF_CONDUCT.md)

## 许可证

[MIT](LICENSE)
