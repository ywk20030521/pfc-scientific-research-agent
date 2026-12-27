# PFC Scientific Research Agent 1.2.4 补丁说明

**日期：** 2026-12-03  
**补丁类型：** 决策完整性、宿主审计、安装完整性与版本兼容性  
**源码/构建包版本：** 1.2.4  
**科学验证状态：** `NOT_VERIFIED`

## 1. 修复范围

### 1.1 正式决策写入链路

- 新增 `scripts/pfc_plugin/decision_ledger.py`。
- 新增 `skills/pfc-interaction/scripts/decision_cli.py`。
- 新增网关工具 `workflow_decide`。
- 支持 `propose`、`answer`、`status`、`migrate`。
- 决策账本写入 `state/decision_ledger.json`，使用现有 HMAC 工作流密钥签名。
- 决策账本会绑定到签署工作流对象。
- Hooks 只读取完整性校验通过的决策账本。
- 未签名旧账本必须显式迁移：

```bash
python skills/pfc-interaction/scripts/decision_cli.py \
  --state-dir <state-dir> --project-id <project> migrate
```

### 1.2 宿主中立安装发现

- 新增 `scripts/pfc_plugin/installation.py`。
- `plugin_status.py`、`pfc_gateway.py` 和 `final_audit.py` 共用同一发现逻辑。
- 支持 Codex、WorkBuddy 和 filesystem 模式。
- 缺少 Codex CLI 时返回结构化结果，不再抛出未捕获异常。
- 安装版本与源码版本不一致时，安装状态返回 `NOT_VERIFIED`。

### 1.3 安装态完整性

- `build_manifest.json` 继续表示不可变分发包。
- 新增签名 `install_manifest.json`，记录宿主改写后的完整安装树。
- WorkBuddy 安装和所有宿主 Hook 最终化完成后都会生成安装清单。
- `doctor` 校验：
  - 安装树文件；
  - 安装清单签名；
  - 分发包清单 SHA；
  - 安装清单聚合 SHA。
- 最终审计同时报告分发清单和安装清单状态。

### 1.4 自测不可变性

- `evaluate_training.py` 默认只输出摘要到 stdout。
- 写报告必须显式指定外部 `--report` 路径。
- JSON 输出固定 LF 换行。
- 标准自测不再改写安装目录中的 `evaluation_report.json`。

### 1.5 版本兼容矩阵

- 新增 `version_matrix.json`。
- 声明：
  - 插件发布版本；
  - 五个 Skill 版本；
  - Codex/generic host adapter 版本；
  - invocation/result/MCP tools 契约版本；
  - `itasca-mcp` 支持范围与测试版本；
  - Bridge 和 PFC Console 的运行时探测策略。
- HL/SV `SKILL.md` 补齐 `metadata.version`。
- `common_check_compatibility`、`research_route` 和 `plugin_status.py check`
  支持 Skill、宿主和依赖版本检查。
- 越界版本返回 `DEPENDENCY_TOO_OLD/TOO_NEW` 并阻断。
- 缺失实际版本保持 `NOT_VERIFIED`，不会隐式 PASS。

### 1.6 可信技术验证与跨阶段接线

- 新增 `scripts/pfc_plugin/verification_service.py` 与网关工具
  `workflow_verify`。
- 验证服务重读真实 Run、标准交付、SV 索引、CV 结果和 RE 台账；调用方只传
  路径，不传 PASS 报告。
- verification report 使用 HMAC 签名，绑定 assertion、对象类型、对象路径和
  内容哈希。未签名报告、对象串换和断言错配均拒绝。
- `hl_finalize_run`、`sv_analyze`、`re_register` 成功后自动调用验证服务并
  原子推进 `DATA_READY`、`ANALYSIS_READY`、`EVIDENCE_REVIEW`。
- `REPORT_READY` 仍需用户签名的“结论范围”决策，随后由验证服务写入。
- 通用 `workflow_advance` 不能再写技术状态；P1/P2/P3 推进读取签名决策账本和
  `hooks/decision_gates.json`。

### 1.7 执行凭证阶段绑定

- `issue_execution_credential.py` 新增必需的 `--state-dir`。
- 凭证签发要求签名工作流严格处于 `SIMULATION_READY`。
- 决策账本必须签名并绑定到工作流；模型、参数集、run config 与授权哈希必须
  同时匹配当前工作流对象。
- 未签名账本、阶段绕过、对象哈希漂移均返回结构化 FAIL。

### 1.8 Hook 一致性审计

- SessionStart 注入当前 display stage、canonical state 和待决事项。
- UserPromptSubmit 明确禁止手工推进技术状态。
- Stop Hook 增加：
  - canonical/display 阶段矛盾；
  - `DATA_READY` 前出现标准交付；
  - `ANALYSIS_READY` 前出现 SV 产物；
  - 已完成或已 finalize 的 Run 没有验证入账；
  - 原有 bridge 收尾检查。
- Hook 只审计一致性，不产生可信断言，不替代验证服务。

### 1.9 采集、路径与来源分类

- `run prepare` 生成最小 `bridge_entry.py`，并在提交前复制
  `capture_preflight.py`。
- 所有采集命令写入 `command_trace.jsonl`；失败记录包含精确命令、标签、异常
  类型和原始消息。
- `static.json` 在标准化前校验 `balls.balls`、`walls.walls`、Ball 坐标/半径与
  Wall 顶点拓扑。
- `emit_findings.py` 新增必需 `--run-id`，不再用 experiment ID 冒充 Run ID。
- findings 默认把 SV 证据复制到
  `project/analysis/findings/<feedback_id>/artifacts/`，并记录逐文件 SHA-256。
- Headless feedback ingest 校验 Run、delivery manifest、experiment ID 和每个
  引用产物的哈希。
- 证据来源分为 `FORMAL_AUTHORIZED_RUN`、`MANUAL_PFC_EXECUTION`、
  `AD_HOC_ACCEPTANCE_DATA`；只有正式授权且完成 finalize 的 Run 能推进技术状态。

## 2. 影响文件

核心新增：

- `scripts/pfc_plugin/decision_ledger.py`
- `scripts/pfc_plugin/installation.py`
- `scripts/pfc_plugin/install_manifest.py`
- `scripts/pfc_plugin/compatibility.py`
- `skills/pfc-interaction/scripts/decision_cli.py`
- `version_matrix.json`

核心修改：

- `hooks/_host.py`
- `hooks/prompt_gate.py`
- `hooks/METHODOLOGY.md`
- `scripts/pfc_gateway.py`
- `scripts/plugin_status.py`
- `scripts/final_audit.py`
- `scripts/finalize_host_hooks.py`
- `scripts/install_workbuddy.py`
- `skills/pfc-interaction/scripts/evaluate_training.py`
- `host_adapters/codex/adapter.json`
- `host_adapters/generic-mcp/adapter.json`

## 3. 验证证据

- 全量测试（PFC Python 3.10）：120 项，119 PASS，1 SKIP，0 FAIL。
- 发布包：689 个文件。
- 根构建清单 SHA：
  `sha256:f86fddd7accf4b8c1635418c6bdfaf11cc8a98e2db654c41e4683b9530cca16e`。
- `build_package.py --check-manifest`：committed/tree、packaged/tree、
  committed/packaged 三组比较均 PASS。
- Generic MCP smoke：26 个工具、5 个 Skill 资源、PASS。
- 真实 PFC3D r4 标准交付独立复核：
  - delivery manifest
    `sha256:eb2c8995ca05657d30cbf05219e19ce1657ebe2520316b194e673e2ca708b326`；
  - SV scientific index 168 个文件全部通过哈希校验。
- 隔离真实 PFC3D E2E（无手工 JSON/路径/Run ID 修改）：
  - PFC3D 9.0.0 Console + Bridge 0.6.18；
  - `bridge_entry.py` 提交、15 帧、396 颗粒、2 墙板、84 墙顶点行；
  - Run `bridge_e2e_r7` 完成并 finalize，validation PASS；
  - 来源分类 `FORMAL_AUTHORIZED_RUN`；
  - 验证服务重读交付后推进 `DATA_READY`；
  - 正式 `sv_analyze` 成功后自动推进 `ANALYSIS_READY`；
  - 详情见 `verification/real_e2e_20261204.json`。
- 临时 WorkBuddy 安装：
  - 安装 PASS；
  - doctor PASS；
  - package install PASS；
  - hook binding PASS；
  - installed-tree integrity PASS；
  - version matrix PASS。
- 在移除 Codex CLI、保留 `uvx` 的临时环境中：
  - final audit 不再崩溃；
  - official install PASS；
  - doctor PASS；
  - build manifest PASS；
  - install manifest PASS；
  - installed tree PASS；
  - second host PASS；
  - 技术链仍如实报告 `NOT_VERIFIED`。

## 4. 当前边界

- 当前机器上正式安装的 Codex/WorkBuddy 插件仍可能是旧版；源码与构建包已更新，
  但正式安装目录需要重新安装/最终化后才能获得本轮新增入口。
- 模型行为 trace 尚未采集，保持 `NOT_RUN`。
- 真实 E2E 仅证明 Bridge/采集/标准化/工作流技术链；不是材料标定或科学验证。
- 科学验证保持 `NOT_VERIFIED`。
- `install_manifest.json` 用于发现安装/测试导致的漂移；它不是远程签名的供应链证明。
- `source=USER_INPUT` 仍依赖宿主如实传递真实用户回答，CLI 无法独立证明用户身份。
