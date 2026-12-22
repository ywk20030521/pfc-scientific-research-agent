# 架构与验证

[返回首页](../README.zh-CN.md) · [English](guide.md)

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

## 源码与安装包

仓库将工作流、执行策略、契约和版本矩阵集中在 `config/`。评测场景在 `verification/evaluation/`，验收材料在 `verification/acceptance/`。构建时会恢复原有安装路径。例如，源码中的 `config/policies/execution_boundary.json` 对应安装包中的 `policies/execution_boundary.json`。

WorkBuddy 安装器读取 `.workbuddy-plugin/plugin.json`。准备安装目录时会根据根目录的 `plugin.json` 生成这份清单。项目级安装请用 PowerShell 的 `-ProjectDir` 或 Bash 的 `--project` 指定目标目录，默认使用当前目录。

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
