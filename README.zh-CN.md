<h1 align="center">PFC Scientific Research Agent</h1>

<p align="center">
  面向 PFC2D 与 PFC3D 的科研智能体插件。从结果图追溯到模拟记录、细观参数和试验决策。
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#宿主接入">宿主接入</a> ·
  <a href="docs/guide.zh-CN.md">使用指南</a>
</p>

![从圆柱试样的颗粒建模，到压缩下的斜向破坏带，再到应力–应变曲线](assets/particle-compression.png)

<p align="center"><sub>AI 生成的单轴压缩示意图，未使用实测或仿真数据。</sub></p>

## 从一条应力–应变曲线开始

安装后，在宿主中新建会话，把下面这段话发给智能体。

> 我有一组砂岩单轴压缩曲线，想用 PFC3D 复现峰值强度和峰后软化。哪些细观参数能从这组数据中确定？哪些还需要独立试验？请先列出缺失信息和标定方案，等我确认后再运行。

| 研究环节 | 你可以核对什么 |
| --- | --- |
| [试验设计](skills/pfc-interaction/SKILL.md) | 试样尺寸、加载方式和已确认的假设 |
| [参数标定](skills/pfc-calibration-validation/SKILL.md) | 可辨识的参数和独立验证工况 |
| [模拟执行](skills/pfc-headless/SKILL.md) | 授权范围、运行记录和原始数据 |
| [结果绘图](skills/pfc-scientific-visualization/SKILL.md) | 应力–应变曲线、破坏过程及原始数据 |
| [证据复核](skills/pfc-research-evidence/SKILL.md) | 结论依据、适用范围和待验证问题 |

## 快速开始

使用已激活的 **Python 3.11+** 虚拟环境。实际运行模拟还需要已授权的 PFC Console 和 `itasca-mcp`。

```bash
git clone https://github.com/ywk20030521/pfc-scientific-research-agent.git
cd pfc-scientific-research-agent
python -m pip install "numpy>=2.0" "psutil>=7.0" "PyYAML>=6.0"
```

也可以用 `uv sync` 代替最后一行，然后激活生成的 `.venv`。

**安装到宿主**　以 Codex 为例，其他宿主请替换 [安装参数](#宿主接入)。

```powershell
# Windows PowerShell
.\install.ps1 -Host codex
```

```bash
# Linux / macOS
bash ./install.sh --host codex
```

**检查安装**　运行以下命令后，在宿主中新建会话。

```bash
python scripts/plugin_status.py doctor
python scripts/plugin_status.py list
```

安装检查只确认软件是否就绪。模型能否用于新的工况，仍需独立试验验证。

## 宿主接入

| 接入方式 | 安装参数 |
| --- | --- |
| 插件安装 | `codex` · `claude` · `workbuddy` |
| 生成插件目录，由宿主加载 | `zcode` |
| 项目钩子 | `cursor` · `gemini` |
| 项目指令（`AGENTS.md`） | `kimi` · `trae` · `deepseek-harness` |

项目级安装可用 `-ProjectDir`（PowerShell）或 `--project`（Bash）指定项目目录。其他客户端可通过标准输入输出接入[通用 MCP 适配器](host_adapters/generic-mcp/adapter.json)。

---

## 候选边界与 1.5.0 发布状态

- **冻结候选 E（历史审核对象）：** commit `fc76add4d5db0a54088886076fe1b4bfc66f4096`，清单摘要 `e133fcee4f85195f271b609ed3a0350f8bf397722a23f0f4e92a031b628a3ee0`（560 文件）。分支合并与构建不会改动候选 E 的冻结快照及其签署记录。
- **独立审核结论（2026-12-26，Codex 隔离实例）：验收未通过。** K1 6/7（85.71% < 90%）、K2 35/42（83.33% 通过）、K3 6/6（通过）、K4 恢复演练通过；K5 残余检查待补证，K6 暂无到期项不可评估。候选 E 下 B06 仍缺两张静态图（`dual-line`/`rose`），报告范围未通过。详见发布分支中的 `docs/general-simulation/results.md`。
- **发布规则：** 在全新构建并冻结的候选满足原阈值、且 Codex 复验签署通过前，本 PR 保持草稿，不合并发布、不宣称“验收通过”、不降低阈值。详细技术说明见 [docs/guide.md](docs/guide.md)。

<p align="center">
  <a href="https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml"><img src="https://github.com/ywk20030521/pfc-scientific-research-agent/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a><br>
  <a href="docs/guide.zh-CN.md">使用指南</a> · <a href="docs/tools/README.md">工具说明</a> · <a href="docs/ASK_USER_PANEL.md">决策面板</a> · <a href="CHANGELOG.md">更新日志</a><br>
  <a href=".github/CONTRIBUTING.md">贡献指南</a> · <a href=".github/SECURITY.md">安全策略</a> · <a href=".github/CODE_OF_CONDUCT.md">行为准则</a> · <a href="LICENSE">MIT 许可证</a>
</p>
