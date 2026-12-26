# PFC Scientific Research Agent 1.2.4 工程缺口关闭记录

**日期：** 2026-12-04
**基线：** 清单 `unverified-pending-validation-checklist-1.2.4.md`（基于 commit 940d422；当前 HEAD 26486d3）
**性质：** 只记录有当前证据的关闭；不把单测/设计层产物升级为真实环境或科学验证。

---

## 1. 本次已关闭（有当前证据）

### FLOW-02（P0，原 `BLOCKED_CURRENT`）— 已关闭到代码+单测层
- **缺口：** `scripts/cv_inspect.py` 假定 `axial_stress_pa.max` / `axial_strain.max` 一定存在；SV 如实给出 `NOT_CAPTURED` 时抛 `KeyError: 'max'`，CV 适配器无法诚实处理缺失科学通道。
- **修复：**
  - 新增 `_metric_max()`：仅当 `status=GENERATED` 且 `max` 为有限数值才取值；否则返回 `None` 并记录 `NOT_CAPTURED` 及原因（`NO_NUMERIC_MAX` / `NON_NUMERIC_MAX` / `CHANNEL_*`）。
  - 缺失通道**不注册数值 target、不写 metric、不伪造 relation**；`data_status` 在无可用数据时为 `inferred`。
  - 报告新增 `observation_channels` / `missing_channels` / `target_registered`；`verification_status`、`calibration_status` 保持 `NOT_VERIFIED`。
  - CLI 输出新增 `missing_channels`、`target_registered`。
- **证据：**
  - 新增回归测试 `tests/test_cv_inspect_missing_channels.py`（3 项：全缺失 / 部分缺失 / 非数值 max），全部 PASS。
  - 兼容性验证：全通道 `GENERATED` 时 target、relation、metrics 与修复前一致。
  - 全量单测通过（FLOW-02 修复时为 129/129；含授权链修复后为 131/131）。
  - 重生成 `build_manifest.json`：689 文件，sha256 由 `ad87fc84…` 更新为 `70a5a3eb…`；manifest 比对恢复 PASS。
  - 修复已同步到 live gateway 实际调用的已安装插件副本 `C:/Users/L/.workbuddy/plugins/marketplaces/workbuddy-plugins-local/pfc-scientific-research-agent/scripts/cv_inspect.py`（两副本 SHA256 一致）。
- **关闭判据达成情况：** 关闭判据要求"CV 对缺失指标输出 NOT_CAPTURED，不得崩溃或伪造数值"已由单测覆盖；**真实 Run 上再次验证 CV→RE 仍属 FLOW-03，未关闭**。

### EVAL-07（本地可证范围）— 部分关闭
- 按当前补丁本地重跑全量 T01–T08 风格单测：131/131 PASS（含下列授权链新增测试）。
- **保留：** 清单关闭判据是"独立验收方按当前提交重跑并签字"；本轮为本地执行，不构成独立验收，EVAL-07 仍为 `AUTOMATED_ONLY`。

### 授权签发工具链缺口（新发现并修复）— 已关闭到代码+单测层
- **缺口：** 已安装账本 CLI 与 gateway 只能 propose/answer/status/migrate，无 `authorize` 命令；无法从已确认的用户执行决策签署 `operation_permit`，导致 `issue_execution_credential.py` 无法签发正式凭证，正式执行被 credential guard 拒绝。
- **修复：**
  - `pfc_plugin/decision_ledger.py` 新增 `DecisionLedgerStore.authorize()`：仅接受 `CONFIRMED` 且 `source=USER_INPUT`、`confirmed=True` 的决策；强制绑定 operation/target/scope、project、experiment、model/parameter/run_config 哈希、context_version、nonce、expires；写入签名账本。
  - `skills/pfc-interaction/scripts/decision_cli.py` 新增 `authorize` 子命令。
  - `pfc_gateway.py` 的 `workflow_decide` 新增 `action=authorize`（不新增工具数）。
  - 新增测试：`test_decision_ledger.py::test_authorize_requires_confirmed_user_decision`（未确认拒绝、确认后签发、账本签名）、`test_execution_credential_guard.py::test_store_authorize_produces_issuable_permit`（真实 authorize 产物可被凭证签发器接受）。
- **证据：** 131/131 全量单测 PASS；source/live 三文件同步一致。
- **保留：** 这只是工具链能力；不代表任何具体 Run 已被正确授权或执行。

---

## 2. 已核查但未关闭（附真实原因，不得升级）

| ID | 状态 | 原因 |
|---|---|---|
| FLOW-03 | 未关闭 | 需要真实 CV 结果进入真实 RE 台账；本轮未跑任何 PFC Run，且 CV→RE 链路仍需真实连接验证。 |
| FLOW-04 | 未关闭 | 需要真实用户"结论范围"决策并推进 `REPORT_READY`；尚未产生。 |
| FLOW-10 | 未关闭 | `verify_feedback_loop.py` 需要真实 headless 项目的 `runs/<id>` 与 `deliveries/<id>`；仓库只有参考样例，无可用真实 Run 夹具；不伪造夹具。 |
| EVAL-04 | 未关闭 | `acceptance/final_audit.json` 确为陈旧（672 文件、1.1.2 安装路径、doctor FAIL），但 `verification/final_audit.json` 已是 PASS；`final_audit.py` 必须针对正确安装态运行，当前 WorkBuddy 安装为 1.2.3（DEP-02 FAIL），重跑仍会 FAIL。需先重装 1.2.4 才能诚实重生成。 |
| PERF-08 | 未关闭 | 仓库无可复现评分器；38.25/100 是历史人工分，清单要求独立验收方按最新补丁重评分。 |
| SCI-01~08 | 未关闭 | 需真实用户科学问题/靶值/判别标准、真实多 Run 标定与独立验证；P1/P2 本轮锁定的只是设计层且科学状态 `NOT_VERIFIED`。 |
| DATA-01 | 未关闭 | PFC2D 全链未验证；本轮仅完成环境预检（引擎与 bridge 存在、check PASS），未跑真实 Run。 |
| DEP-01/02/03 | 未关闭 | 安装态未最终化：install_manifest 缺失、Hook unmaterialized、WorkBuddy 1.2.3 ≠ 源码 1.2.4、source-tree doctor FAIL。 |
| DEP-04~10 / FLOW-05~11 / PERF-01~07 / SEC-* / EVAL-01~03,05,06,08 | 未关闭 | 均需真实宿主、真实 Run、跨平台环境、性能/并发/稳定性或独立验收，本轮无可证证据。 |

---

## 3. 本轮 P1/P2/P3 规划状态（设计层，非科学验证）

- P1：8 项用户决策入账；设计层 RE 一致性回执标记 RE M1–M6 `NOT_IMPLEMENTED`；观测通道 CONFLICT 由用户裁决"接受边界仅方法学演示"。
- P2：CV 真实反演诊断 `inverse_unique=false`、`null_space_dimension_lower_bound=2`；9 项就绪主题入账；参数策略 nominal 不标定不冻结；工作流推进到 `CALIBRATION_READY`。
- P3：用户批准"仅 PFC2D Console 方法学演示 Run"，路径闸门 PASS（`P3.HL启动路径 = Console + PFC2D`），环境预检 PASS；工作流推进到 `SIMULATION_READY`。
- **正式 Run 被三个真实前置条件阻塞**：`PFC_PROJECT_ROOTS` 未配置；账本 CLI/网关无 `authorize` 命令，无法签署 `operation_permit`、无法签发凭证；无已验证的 PFC2D 试样脚本（specimen_builder 仅 PFC3D，`pfc2d_smoke.json` 非 UCS）。
- 未伪造凭证、未伪造 Run、未手工拼造授权记录。

---

## 4. 当前可声明 / 不可声明

**可声明：**
- FLOW-02 的 KeyError 已在源码与 live 插件副本修复，并由 3 项回归测试 + 129 项全量单测覆盖。
- build manifest 与当前源码树一致（689 文件）。
- P1/P2/P3 的用户决策、设计层回执与工作流状态均为真实入账，`NOT_VERIFIED` 明确。

**不可声明：**
- 插件已通过科学闭环 / CV→RE→REPORT 真实连接 / RE M1–M6 / 正式 Finding。
- PFC2D 或 GUI 路径已真实验收；性能、并发、稳定性、异常恢复已验收。
- 当前正式安装态已完整使用 1.2.4；用户身份已获可信证明。
