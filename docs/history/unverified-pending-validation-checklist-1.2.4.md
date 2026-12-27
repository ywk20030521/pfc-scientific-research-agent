# PFC Scientific Research Agent 未验证与待连接验证清单

**报告日期：** 2026-12-04
**代码基线：** `940d422`（`fix: validate real bridge capture lifecycle`）
**发布版本：** 1.2.4
**报告性质：** 验收缺口清单，不是通过证明
**科学结论：** `NOT_VERIFIED`
**正式 Finding：** `NOT_IMPLEMENTED`

---

## 1. 报告目的

本报告集中记录当前仍不能客观宣称完成的部分，包括：

- 尚未验证的科学结论与证据强度；
- 已写代码、已有单元测试，但没有真实跨阶段运行证据的连接；
- 当前真实环境运行后暴露、尚未修复的阻塞点；
- 已安装宿主的版本、Hook、MCP 绑定和安装清单缺口；
- 性能、稳定性、异常恢复、安全、用户身份和跨平台边界；
- 历史验收材料与当前 1.2.4 源码不一致、不能继续当作现行证据的部分。

报告中的 `PASS` 只用于已经被当前证据直接覆盖的范围。单测通过、模拟轨迹通过或文件生成成功，均不自动升级为真实环境或科学验证通过。

---

## 2. 状态定义

| 状态 | 含义 |
|---|---|
| `VERIFIED_TECH_ONLY` | 技术链有真实证据，但不包含科学验证 |
| `AUTOMATED_ONLY` | 有单元、集成或对抗测试，但没有相应真实环境证据 |
| `SIMULATED_ONLY` | 仅使用构造数据或模拟 Agent 轨迹 |
| `NOT_RUN` | 测试尚未执行 |
| `NOT_CAPTURED` | 运行存在，但所需科学/数据通道没有采集 |
| `NOT_IMPLEMENTED` | 对应实现尚不存在 |
| `NOT_VERIFIED` | 实现或产物存在，但证据不足以通过验收 |
| `BLOCKED_CURRENT` | 当前真实运行/部署存在明确阻塞 |

---

## 3. 当前可以声明与不能声明

### 3.1 当前可以声明

1. 五大能力注册完整，五份 Skill 可被 Gateway 发现。
2. 1.2.4 源码和构建包的全量自动测试通过：120 项，119 PASS，1 SKIP，0 FAIL。
3. 发布清单共 689 个文件，三组 manifest 比较 PASS。
4. Generic MCP stdio host smoke：26 个工具、5 个资源，PASS。
5. 隔离真实 PFC3D 9.0.0 + Bridge 0.6.18 技术链通过：
   - 无手工 JSON、路径或 Run ID 修改；
   - `bridge_entry.py` 提交；
   - 15 帧、396 颗粒、2 墙板、84 墙顶点行；
   - Run `COMPLETED`，finalize `VALIDATED`，validation `PASS`；
   - 来源分类 `FORMAL_AUTHORIZED_RUN`；
   - 可信验证推进 `DATA_READY`；
   - 正式 SV 工具自动推进 `ANALYSIS_READY`。
6. 真实运行中定位并修复了：
   - solve 命令列表被传成字符串；
   - Bridge 将正常 `SystemExit(0)` 判为失败；
   - 连续 Run 命中旧 Python 模块缓存；
   - solve 阶段新增墙板导致静态拓扑失配。

### 3.2 当前不能声明

1. 不能声明插件已经完成科学意义的端到端科研闭环。
2. 不能声明 CV 标定、独立验证、参数冻结或材料结论成立。
3. 不能声明 RE M1–M6 科学审查或正式 Finding 已完成。
4. 不能声明真实 Run 已自动推进到 `REPORT_READY`。
5. 不能声明当前 Codex/WorkBuddy 正式安装态已完整使用 1.2.4。
6. 不能声明当前版本已完成性能、并发、长时间稳定性或异常恢复验收。
7. 不能声明 `source=USER_INPUT` 已获得密码学意义上的真实用户身份证明。
8. 不能声明任意 PFC 模型、PFC2D、GUI 路径或复杂 FISH 模型都已兼容。

---

## 4. 当前真实 E2E 的准确结束位置

真实 E2E `bridge_e2e_r7` 已达到：

```text
FORMAL_AUTHORIZED_RUN
-> finalize VALIDATED
-> DATA_READY
-> sv_analyze
-> ANALYSIS_READY
```

未达到：

```text
ANALYSIS_READY
-> real CV result
-> real RE technical verification
-> EVIDENCE_REVIEW
-> real user conclusion decision
-> REPORT_READY
```

原因之一已明确复现：`scripts/cv_inspect.py` 假定
`statistics.axial_stress_pa.max` 和 `statistics.axial_strain.max` 一定存在。
当 SV 如实给出 `axial_stress_pa: NOT_CAPTURED` 时，CV 适配器在
[cv_inspect.py](../../scripts/cv_inspect.py:88)抛出 `KeyError: 'max'`。

因此当前准确结论是：**P3→P4 的技术状态接线已验证到 `ANALYSIS_READY`；CV→RE→REPORT 的真实连接尚未验证，且对当前 E2E 数据存在明确阻塞。**

---

## 5. 全量未验证与待连接矩阵

### 5.1 科学结论与科研证据

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| SCI-01 | P0 | `NOT_VERIFIED` | 所有技术报告均明确科学状态未验证 | 没有实验室靶值、独立工况或科学审查结论 | 用户确认科学问题、靶值、判别标准；RE 给出可追溯审查结论 |
| SCI-02 | P0 | `NOT_IMPLEMENTED` | `re.m1_m6_review` 注册为 `NOT_IMPLEMENTED` | M1–M6 科学审查模块不存在 | 六项模块实现并针对真实证据运行 |
| SCI-03 | P0 | `NOT_IMPLEMENTED` | `formal_findings=NOT_IMPLEMENTED` | 只能生成技术 evidence，不能生成正式 Finding | Finding 有对象引用、反证、不确定性、范围和审批记录 |
| SCI-04 | P0 | `NOT_VERIFIED` | 单点数值试样，无实验标定 | 无实验室目标、多参数敏感性、可辨识性和独立验证 | 完成真实多 Run 标定、leave-one-condition-out 或等价独立验证 |
| SCI-05 | P0 | `NOT_VERIFIED` | 真实 E2E 是数值兼容试样 | 不是材料试样，不能建立材料强度结论 | 材料身份、尺度、边界、加载和实验依据全部可追溯 |
| SCI-06 | P1 | `NOT_VERIFIED` | 单 Run 无重复性研究 | 没有同条件重复、随机种子对比和波动区间 | 至少预注册重复次数，报告均值、离散度和异常 Run |
| SCI-07 | P1 | `NOT_CAPTURED` | 当前 E2E 未采 contact/fracture；SV 也无轴向应力/应变统计 | 破坏模式、裂纹演化和接触网络证据缺失 | 采集 contact/fracture 并验证其拓扑、事件和物理单位 |
| SCI-08 | P1 | `NOT_VERIFIED` | 五个手工 UCS 数据仅能说明数值能力 | 手工数据不是正式授权 Run，不能作为正式验收链 | 把每个正式样本重新作为独立授权 Run 采集和登记 |

### 5.2 跨阶段状态机与正式连接

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| FLOW-01 | P0 | `VERIFIED_TECH_ONLY` | 真实 E2E 到 `ANALYSIS_READY` | 未到 `EVIDENCE_REVIEW`/`REPORT_READY` | 一个正式 Run 自动通过全部技术状态并留下签名审计 |
| FLOW-02 | P0 | `BLOCKED_CURRENT` | `cv_inspect.py` 对 `NOT_CAPTURED` 统计字段抛 `KeyError` | CV 适配器不能诚实处理缺失科学通道 | CV 对缺失指标输出 `NOT_CAPTURED`，不得崩溃或伪造数值 |
| FLOW-03 | P0 | `AUTOMATED_ONLY` | `re_register` 与 `verify_evidence` 有自动调用单测 | 无真实 CV 结果进入真实 RE 台账 | 使用真实 delivery、SV、CV 和 RE ledger 推进 `EVIDENCE_REVIEW` |
| FLOW-04 | P0 | `AUTOMATED_ONLY` | `report_scope` 的要求和拒绝路径有单测 | 无真实用户“结论范围”决策和真实 `REPORT_READY` | 用户真实回答入账，验证服务推进 `REPORT_READY` |
| FLOW-05 | P1 | `AUTOMATED_ONLY` | P1/P2 决策账本与 Gateway 闸门有测试 | E2E 使用测试夹具授权，没有真实宿主提问/回答 | 在真实 Codex/WorkBuddy 会话说完整 P1–P3 决策 |
| FLOW-06 | P1 | `VERIFIED_TECH_ONLY` | Console 路径 E2E 已通过 | GUI 启动路径未跑真实 E2E | GUI 两行 bootstrap、连接 marker、端口监听、正式 Run 全部通过 |
| FLOW-07 | P1 | `NOT_RUN` | 异常态和恢复状态存在 | 9 类异常场景未真实注入 | 运行异常、进程中断、采集失败、通信中断、超时、检查点恢复等全部通过 |
| FLOW-08 | P1 | `NOT_RUN` | interrupt/brake 代码存在 | 没有真实长时间任务中的低延迟中断证据 | 在运行中实测 interrupt/brake、任务状态和证据落盘 |
| FLOW-09 | P1 | `AUTOMATED_ONLY` | nonce 拒重放有单测 | 并发、双宿主同时提交、进程崩溃时重放未验证 | 并发执行下 nonce 唯一消费且不误杀合法操作 |
| FLOW-10 | P1 | `AUTOMATED_ONLY` | findings Run ID、artifact staging、hash 校验有测试 | 1.2.4 修复后的 findings→feedback ingest 没有再次真实 E2E | 真实 Run 的 findings 自动归档并被 Headless ingest 接受 |
| FLOW-11 | P1 | `NOT_RUN` | Stop Hook 有一致性单测 | 真实宿主 Stop 的连续多轮行为未在 1.2.4 安装态验证 | 真实宿主中阶段矛盾、产物泄漏和完成 Run 未入账都能阻断 |

### 5.3 数据、模型与 SV

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| DATA-01 | P1 | `NOT_RUN` | 1.2.4 只验证 PFC3D Console | PFC2D 全链未验证 | 同等级 PFC2D Run、标准交付、SV 和状态推进通过 |
| DATA-02 | P1 | `NOT_VERIFIED` | 一个简化 PFC3D 案例通过 | 不覆盖多面墙、复杂 FISH、动态颗粒增删、多 history、复杂 facet | 建立模型兼容矩阵并逐类真实运行 |
| DATA-03 | P1 | `NOT_VERIFIED` | 当前 E2E 单 case | 多 case、多实验和批量标准化未真实验证 | 多 case delivery 的 manifest、索引和 SV 全部通过 |
| DATA-04 | P1 | `NOT_CAPTURED` | 当前 E2E contact/fracture 通道未采 | 无法验证接触网络和破裂事件链 | 采集且验证 contact endpoint、force、fracture event/catalog |
| DATA-05 | P1 | `NOT_CAPTURED` | 当前 E2E 无 native history 行 | History 单位、时间基准和物理语义未验证 | 使用已声明 history 的真实模型并验证单位/时间轴 |
| DATA-06 | P1 | `NOT_VERIFIED` | 真实 E2E 15 帧；r4 的 168 个 SV 科学文件通过 | 大规模帧、颗粒、接触和 NPZ 资源边界未测 | 压力数据集的耗时、峰值内存、失败恢复和 hash 校验通过 |
| DATA-07 | P1 | `NOT_VERIFIED` | Viewer 文件可生成 | 浏览器渲染、交互、导出实际验收未知 | Playwright/浏览器测试完成加载、交互、帧切换和导出 |
| DATA-08 | P1 | `NOT_IMPLEMENTED` | 当前输出契约明确 PDF 不支持 | composed SVG/PNG/PDF 发布链路未完成 | 可追溯导出后端及逐文件验收 |
| DATA-09 | P1 | `AUTOMATED_ONLY` | 旧标准兼容路径有测试 | 旧真实交付迁移未在 1.2.4 复测 | 至少一份旧版本真实交付完成迁移和校验 |
| DATA-10 | P1 | `NOT_VERIFIED` | 新增来源分类器 | 历史手工 UCS 数据尚未按新分类重评分 | 正式验收只接受 `FORMAL_AUTHORIZED_RUN`，手工数据单独报告 |

### 5.4 部署与宿主

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| DEP-01 | P0 | `NOT_VERIFIED` | Codex cache 有 1.2.4 目录 | `install_manifest.json` 不存在；`hooks.json` 仍为 `unmaterialized`；`mcp.json` 仍是 `python + ${PLUGIN_ROOT}` | 1.2.4 Codex 安装后生成签名安装清单、绝对 Hook/MCP 绑定并 `doctor` PASS |
| DEP-02 | P0 | `NOT_VERIFIED` | WorkBuddy 安装为 1.2.3 | 与源码 1.2.4 版本不匹配；`install_manifest.json` 不存在 | 重新安装 1.2.4 并完成 Hook、MCP、版本和安装树校验 |
| DEP-03 | P0 | `FAIL` | 当前 source-tree `doctor` 为 FAIL | `portable_mcp=false`；MCP binding 错误；package install 为 `NOT_VERIFIED` | `doctor` 在目标安装根完整 PASS |
| DEP-04 | P1 | `NOT_VERIFIED` | Hook 安装器有临时布局测试 | 真实 1.2.4 宿主会话中的 SessionStart/UserPromptSubmit/Stop 未验证 | 真实宿主连续多轮会话触发三个事件并有执行 marker |
| DEP-05 | P1 | `NOT_VERIFIED` | 有 manifest 和契约测试 | Claude/Cursor/Gemini/Kimi/TRAE/DeepSeek 未真实验收 | 每个声明支持宿主至少完成一次安装、启动、Hook 和 Gateway smoke |
| DEP-06 | P1 | `NOT_MEASURED` | hosted API 仅为可选 profile | 包尺寸、字段白名单、无 PFC 执行边界未实测 | 打包、上传约束检查和无执行能力声明通过 |
| DEP-07 | P1 | `NOT_VERIFIED` | portable skill 无 PFC 执行 | 真实便携宿主能否正确降级未验证 | 在无 PFC 环境验证只读知识/计算模式并明确阻断执行 |
| DEP-08 | P1 | `NOT_VERIFIED` | 本地 HMAC key 机制 | 密钥备份、轮换、丢失、跨机器迁移未验收 | 有密钥生命周期方案和恢复/轮换测试 |
| DEP-09 | P1 | `NOT_RUN` | 安装器有单元/临时安装测试 | 升级、回滚、卸载、残留旧 Gateway 进程未真实验收 | 1.2.3→1.2.4 升级/回滚和卸载后无残留 |
| DEP-10 | P1 | `NOT_VERIFIED` | 主要验证在 Windows | Linux/macOS 路径、权限、进程和 Hook 未验证 | 跨平台 CI 与至少一台非 Windows 真实验收 |

### 5.5 性能、稳定性与资源

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| PERF-01 | P1 | `NOT_RUN` | 旧 1.2.3 基线约 avg 368ms/P95 378ms | 1.2.4 新增 `workflow_verify` 后未重测 | 固定硬件、固定输入、冷/热启动延迟和工具调用分布 |
| PERF-02 | P1 | `NOT_RUN` | 无当前 2 小时数据 | 长时间运行稳定性未测 | 连续 2 小时 Run/Hook/Gateway 无泄漏和状态漂移 |
| PERF-03 | P1 | `NOT_RUN` | 无并发测试 | 多 Agent、多会话、多 Run 并发会争用状态、nonce 和 Bridge | 定义并发上限并验证隔离、锁、重试和失败恢复 |
| PERF-04 | P1 | `NOT_RUN` | 只有一个 15 帧 E2E | 大型数据导入和 168+ 到更大规模 SV 未测 | 数据规模阶梯测试并给出阈值 |
| PERF-05 | P1 | `NOT_RUN` | 无 RSS/峰值内存曲线 | 长 Run、批量标准化和 Viewer payload 内存未知 | 报告峰值 RSS、磁盘峰值和内存回归阈值 |
| PERF-06 | P1 | `NOT_RUN` | `command_trace` 可记录 solve | 长 solve 的 Bridge 心跳、interrupt 延迟未测 | 长任务中实测响应时间、中断延迟和一致性 |
| PERF-07 | P1 | `NOT_RUN` | 单 Run 仅约 1 秒求解 | 无真实大规模 PFC 吞吐数据 | 不同颗粒数、接触数、帧数下的 cycles/s 和总耗时 |
| PERF-08 | P0 | `NOT_RUN` | 历史总分为 38.25/100 | 该分数来自旧版本、旧范围，不是当前 1.2.4 复评分 | 按最新补丁重新执行完整评分 |

### 5.6 安全、审批与用户身份

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| SEC-01 | P0 | `NOT_VERIFIED` | `source=USER_INPUT` 由调用通道声明 | CLI/服务不能密码学证明回答来自特定自然人 | 宿主签名事件 ID、用户会话绑定或等价可信身份通道 |
| SEC-02 | P1 | `PARTIAL` | HMAC 防未签名修改，报告绑定 hash | 本地密钥持有者可生成签名，不是远程供应链证明 | 明确威胁模型；高安全部署使用外部 KMS/签名服务 |
| SEC-03 | P1 | `NOT_VERIFIED` | 密钥文件权限有代码路径 | Windows ACL、备份泄露、轮换和并发写未验收 | 密钥生命周期审计和异常权限测试 |
| SEC-04 | P0 | `AUTOMATED_ONLY` | nonce 拒重放有单测 | 真实并发、崩溃窗口和重复提交未验证 | 并发重放测试及跨进程原子性证明 |
| SEC-05 | P1 | `NOT_RUN` | 网关声明不暴露 raw itasca 工具 | 未做正式安全威胁模型、路径 TOCTOU、symlink 攻击测试 | 完成仓库威胁模型和安全扫描 |
| SEC-06 | P1 | `NOT_RUN` | Skill 指令有边界声明 | 提示注入、恶意模型文件、恶意 case 命令未做真实对抗测试 | 构造恶意 case/Hook/artifact 测试并 fail-closed |
| SEC-07 | P1 | `NOT_VERIFIED` | 审计日志存在 | 日志防篡改、保留期、敏感信息清理未验收 | 审计链签名、保留与脱敏策略通过 |

### 5.7 行为评测与测试质量

| ID | 优先级 | 当前状态 | 当前证据 | 缺失证据/阻塞 | 关闭判据 |
|---|---|---|---|---|---|
| EVAL-01 | P1 | `NOT_RUN` | behavior contract PASS | 真实模型行为 trace 未采集 | 每个 Skill 至少采集真实成功和失败轨迹 |
| EVAL-02 | P1 | `SIMULATED_ONLY` | 30 个场景契约、107 个评测样本 | 轨迹是构造的，不是真实 Agent 行为 | 用真实模型运行轨迹替代模拟轨迹复评 |
| EVAL-03 | P2 | `NOT_RUN` | 1 项测试因隔离解释器不可用而 SKIP | 隔离解释器边界未执行 | 在具备独立 base executable 的环境复跑 |
| EVAL-04 | P0 | `NOT_VERIFIED` | 旧 `final_audit`、`same_source_acceptance` 仍含旧版本/旧工具数 | 历史文件不是 1.2.4 当前证据 | 重新生成全部 acceptance/verification 工件并标记 commit |
| EVAL-05 | P1 | `NOT_RUN` | 本地 Windows 测试 PASS | CI 未跑 Linux/macOS 全量 | CI 矩阵覆盖主要 OS |
| EVAL-06 | P1 | `NOT_VERIFIED` | 依赖兼容矩阵存在 | 只声明范围，未覆盖全部允许版本 | 每个支持版本在 CI 或隔离环境 smoke |
| EVAL-07 | P0 | `NOT_RUN` | 补丁后全量单测 PASS | 没有独立验收方重跑完整 T01–T08 | 独立验收方按当前提交重跑并签字 |
| EVAL-08 | P2 | `NOT_VERIFIED` | 仓库只保留真实 E2E 摘要哈希 | 原始临时 Run 和命令轨迹不在稳定长期位置 | 归档一份不可变 E2E 证据包或明确保留策略 |

---

## 6. 当前安装态核查

### 6.1 Codex

当前 `C:\Users\L\.codex\plugins\cache\pfc-local\pfc-scientific-research-agent\1.2.4`：

- `plugin.json` 为 1.2.4；
- `install_manifest.json` 不存在；
- `hooks/hooks.json` 仍是 inert source slot：
  - `_binding=unmaterialized`；
  - `hooks={}`；
- `mcp.json` 仍使用：
  - `"command": "python"`；
  - `"args": ["${PLUGIN_ROOT}/scripts/start_gateway.py"]`；
  - 不是安装后的绝对绑定。

判定：目录版本正确，但**不是已最终化、可验收的安装态**。

### 6.2 WorkBuddy

当前安装：

- `plugin.json` 版本为 1.2.3；
- 源码/构建包版本为 1.2.4；
- `install_manifest.json` 不存在；
- Hook 和 MCP 已写绝对路径，但因版本落后，不能代表 1.2.4 行为。

判定：绑定形式存在，但版本和安装清单验收未通过。

### 6.3 Gateway smoke

Generic MCP smoke 已验证 26 个工具和 5 个 Skill 资源可列出并完成基础调用；这不能替代真实宿主 Hook、用户决策和 PFC 正式流程验收。

---

## 7. 需要优先关闭的连接

建议按以下顺序补验：

1. **修复并验证 `cv_inspect` 对 `NOT_CAPTURED` 的处理**；
2. 在真实 Run 上生成 CV 结果并推进 `EVIDENCE_REVIEW`；
3. 实现 M1–M6，或明确其科学关闭判据；
4. 真实用户确认“结论范围”，推进 `REPORT_READY`；
5. 重装并最终化 1.2.4 Codex/WorkBuddy 安装态；
6. 在真实宿主中跑 P1 → P2 → P3 → P4 的有用户提问链路；
7. 完成异常恢复、性能、并发和稳定性测试；
8. 由独立验收方按当前 commit 重跑完整验收。

---

## 8. 不得使用的过度声明

以下表述在当前证据下不成立：

- “插件已通过全部科研闭环验收。”
- “五个模块已完成真实自主协同。”
- “RE M1–M6 已完成。”
- “PFC 数据已经得到科学验证。”
- “参数已标定并冻结。”
- “当前正式安装态已完整使用 1.2.4。”
- “已通过性能和稳定性验收。”
- “用户身份已获得可信证明。”

可以使用的表述是：

> 当前 1.2.4 已通过发布完整性、自动测试、Generic MCP smoke，以及一个隔离真实 PFC3D Console/Bridge Run 的技术采集、标准化、`DATA_READY` 和 `ANALYSIS_READY` 链条；科学验证、CV→RE→REPORT 真实续跑、性能稳定性、异常恢复和正式宿主安装仍未完成。

---

## 9. 证据索引

- [真实 PFC3D E2E 摘要](../../verification/real_e2e_20261204.json)
- [能力与科学状态](../../capabilities.json)
- [跨阶段技术报告](technical-report-cross-stage-state-machine-wiring.md)
- [1.2.4 补丁说明](patch-notes-1.2.4.md)
- [CV 缺失字段阻塞位置](../../scripts/cv_inspect.py)
- [可信验证服务](../../scripts/pfc_plugin/verification_service.py)
- [状态迁移定义](../../workflow/state_machine.json)
- [历史失败登记](D:/WorkBuddy/2026-12-03-22-11-49/acceptance_reports/09_FAILURE_REGISTER.md)
- [历史最终验收报告](D:/WorkBuddy/2026-12-03-22-11-49/acceptance_reports/10_FINAL_ACCEPTANCE_REPORT.md)
