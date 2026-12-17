<div align="center">

# PFC Scientific Research Agent

**面向 PFC2D / PFC3D 的 Human-in-the-loop 智能科研工作流。**

让实验规划、参数标定、数值模拟、结果分析与科研证据管理，在一个协同的 Agent 工作流中衔接起来。

**简体中文** · [English](README.md)

</div>

---

## 项目简介

PFC Scientific Research Agent 是面向 Particle Flow Code（PFC）科研工作的可安装 Agent Plugin。它将科研阶段引导、专业 Skills、受控 PFC 操作、工作流管理与证据管理整合为一个协同系统。

Agent 仍然是科研推理和与研究者协作的主体；插件提供完成这些工作的工作流、Skills、工具、策略、共享契约和宿主适配器。

**项目目标不只是执行 PFC 命令，而是让科研过程更结构化、更便于审核，也更具可追溯性。**

## 科研工作流

```mermaid
flowchart LR
    P1["P1 · 研究规划"] --> P2["P2 · 参数标定与验证"]
    P2 --> P3["P3 · PFC 数值模拟"]
    P3 --> P4["P4 · 分析与证据"]
    P4 --> O["科研成果"]
    P4 -. 反馈 / 重新计算 .-> P2
```

| 阶段 | 核心任务 | 典型工作 |
|---|---|---|
| **P1 · 研究规划** | 明确研究任务 | 研究问题、实验设计、模型范围与关键决策 |
| **P2 · 标定与验证** | 建立模型可信度 | 参数标定、独立验证与结果对比 |
| **P3 · 数值模拟** | 执行数值实验 | PFC Console/Bridge 操作、运行记录与标准化数据 |
| **P4 · 分析与证据** | 解释并记录结果 | 可视化、研究发现、证据审核与科研报告 |

工作流采用 Human-in-the-loop 模式：用户决策与正式操作授权均显式处理。工具调用成功本身并不等于科学结论有效。

## 五大专业 Skills

| Skill | 职责 |
|---|---|
| `pfc-interaction` | 科研交互、用户决策与工作流编排 |
| `pfc-headless` | PFC Console/Bridge 执行与标准化实验数据 |
| `pfc-calibration-validation` | 参数标定与独立验证 |
| `pfc-scientific-visualization` | 结果分析、交互式 Viewer 与论文级图件 |
| `pfc-research-evidence` | 科研证据、研究发现与可追溯记录 |

`pfc-interaction` 是工作流编排层，而不是另一个执行引擎。它负责识别当前科研阶段、定位尚未解决的决策，并将工作交给相应能力模块。

## 整体架构

```text
研究者
  │
  ▼
AI Agent Host
  │
  ▼
pfc-interaction ── 工作流协调与决策处理
  │
  ▼
受控 MCP Gateway（pfc-expert）
  │
  ├── pfc-headless
  ├── pfc-calibration-validation
  ├── pfc-scientific-visualization
  └── pfc-research-evidence
  │
  ▼
PFC 运行环境 · 实验数据 · 分析结果 · 科研证据
```

Gateway 对 Agent 提供受控的 `pfc-expert` 工具接口。上游原始 PFC 执行工具不会直接暴露给 Agent。正式操作需要通过项目边界检查与明确授权。

## 面向科研可追溯性的设计

- **显式决策：** 研究者的决策通过决策工作流记录，不由 Agent 擅自推断或伪造。
- **受控执行：** 正式操作需要有效、短时、绑定操作上下文的授权凭据。
- **可验证的状态迁移：** 工作流推进前需要核验相关成果文件与操作回执。
- **跨会话恢复：** 后续 Agent 会话可以发现并恢复已签名的工作流记录。
- **实验数据隔离：** 实验项目与结果保存在实验工作区，不写入插件安装目录。
- **状态如实报告：** 安装就绪、软件测试、Agent 行为和科学验收分别报告，不混为一谈。

这些机制提升的是过程控制与可追溯性，**并不自动证明模型、参数标定或科学结论正确。**

## 快速开始

### 1. 获取仓库

```bash
git clone https://github.com/ywk20030521/pfc-scientific-research-agent.git
cd pfc-scientific-research-agent
```

### 2. 安装运行依赖

需要 Python **3.11 或更高版本**。

```bash
uv sync
```

也可以使用 pip 安装运行依赖：

```bash
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

### 3. 安装到 Agent Host

仓库提供针对不同宿主的安装脚本。例如：

**Windows PowerShell**

```powershell
.\install.ps1 -Host codex
```

**Linux / macOS**

```bash
./install.sh --host codex
```

将 `codex` 替换为你实际使用的宿主。部署工具会根据宿主采用对应的目录布局。查看当前支持的目标：

```bash
python hooks/deploy_host.py --list
```

### 4. 检查安装状态

使用安装依赖时对应的 Python 环境运行：

```bash
python scripts/plugin_status.py doctor
```

查看插件整体状态：

```bash
python scripts/plugin_status.py status
```

**注意：** `installation_ready` 不等于科学验收通过。若尚未获得所需的真实运行证据与验证结果，科学验收状态仍可能是 `NOT_VERIFIED`。

## 兼容性与集成

- 面向 **PFC2D 与 PFC3D** 科研工作流。
- 通过宿主专用适配器和部署布局接入多种 AI Agent Host。
- 通过受控 Gateway 调用上游 `itasca-mcp` 服务。
- 上游服务的测试默认版本与兼容性约束由仓库中的版本和契约配置管理。

针对具体 Agent Host 或 Itasca 版本部署前，请以仓库当前安装器输出和兼容性配置为准。

## 验证与状态说明

常用检查命令：

```bash
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
python scripts/mcp_host_smoke.py
python scripts/behavior_eval.py validate-suite
python scripts/deployment_audit.py
python hooks/deploy_host.py --verify
```

行为场景定义可以在不运行模型的情况下进行校验。只有收集真实 Agent 轨迹后，Agent 行为状态才会从 `NOT_RUN` 更新。模拟轨迹会标记为 `SIMULATED_TEST_ONLY`，不会冒充真实环境验证。

项目明确区分以下状态：

| 状态类别 | 含义 |
|---|---|
| 安装状态 | 插件运行依赖与宿主配置是否就绪 |
| 软件验证 | 已定义的软件测试与契约检查是否通过 |
| Agent 行为 | 是否已评估真实 Agent 运行轨迹 |
| 科学验收 | 所需运行环境证据与科学验证是否完成审核 |

## 文档与资源

- [更新日志](CHANGELOG.md)
- [用户提问与决策面板说明](ASK_USER_PANEL.md)
- [贡献指南](CONTRIBUTING.md)
- [安全策略](SECURITY.md)
- [许可证](LICENSE)

如需单独复用某项能力，五个 Skills 位于 [`skills/`](skills/) 目录。本仓库提供的是经过协同集成的完整插件包；建议使用仓库内配套版本，不要随意混用独立组件仓库中的不同版本。

## 参与贡献

欢迎提交 Issue、问题报告与代码贡献。提交变更前请阅读[贡献指南](CONTRIBUTING.md)。涉及安全问题时，请遵循 [SECURITY.md](SECURITY.md) 中的报告流程。

---

<div align="center">

**为可复现、可审核、可追溯的 PFC 科研工作流而构建。**

[简体中文](README.zh-CN.md) · [English](README.md)

</div>
