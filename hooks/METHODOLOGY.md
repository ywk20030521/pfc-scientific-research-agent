# 让 Agent 插件可靠提问：宿主无关的闸门方法论

> 运行适配说明：当前插件以 `WorkflowStore` 的 `workflows/*.json` 为 canonical
> 状态；`hooks/_host.py` 同时保留旧 `state/workflow.json + driver.py` 兼容路径。
> 新安装优先使用 `workflow_*` 工具，不应把旧 driver 路径当作唯一真相源。

## 问题本质

Codex 也不会提问，说明这不是字段错配，而是架构性的：

- Agent harness 的 turn 由**用户消息**驱动。没有用户消息 → 没有推理 → 没有工具调用 → 没有提问。
- `default_prompt` / `onboardingSkill` / `SessionStart` 都只是"注入上下文"。它们能否让模型开口，取决于模型自己的判断，用户下一条消息很容易把它盖过去。
- 因此**不能把"提问"寄托在模型自觉或宿主专属启动字段上**。

## 先接核心状态机，再用 Hook 审计

Hook 不能替代状态机。只增加 Stop 文本会制造“提示很多、状态不动”的假闭环。
本插件采用分层职责：

```text
Gateway 决策/阶段前置条件
  -> 受控工具执行
  -> 验证服务重读真实产物
  -> 签名 verification report
  -> WorkflowStore 原子迁移
  -> Stop Hook 检查状态/证据/产物一致性
```

- `workflow_advance` 只能推进由 `hooks/decision_gates.json` 定义的决策阶段。
- `workflow_status` 返回唯一的 `stage_entry_plan`；只有计划为 `READY` 且没有
  实质用户决策时，Agent 才直接执行下一动作，不额外询问“是否进入下一阶段”。
- `WorkflowStore.commit_transition()` 在同一互斥区间内校验 expected version、
  对象哈希、可信断言和幂等键，并原子写入状态与签名 transition receipt。
- `DATA_READY` 及之后的技术状态只能由 `scripts/pfc_plugin/verification_service.py`
  写入；调用方只能提供产物路径，不能提供 PASS 结论。
- `hl_finalize_run`、`sv_analyze`、`re_register` 成功后会自动调用同一验证服务。
- HL prepare/execute/finalize/interrupt 与 SV/RE 正式入口都必须先经过 Gateway
  统一前置检查，并写独立签名 operation receipt；部分成功只能是 `PARTIAL`。
- 执行凭据绑定 Workflow 记录哈希、转换回执和决策账本快照。HL 执行时重新读取
  两者，任何状态、版本或哈希变化都使凭据失效。
- Stop Hook 检查 canonical/display 阶段矛盾、下游产物提前出现、完成 Run 未入账
  、残留 operation receipt 和 bridge 未收尾；它不复制验证逻辑，也不产生可信断言。
- `workflow_status.resume_packet` 从签名工作流、决策账本和操作回执生成跨会话恢复游标。
  每个已激活 PFC 作用域的 UserPromptSubmit 都按当前阶段注入同一个游标；P3 不得
  重新注入 P1 问题。SessionStart 不携带用户提问，只记录执行标记，不再注入 PFC
  工作流指令。已有 task/receipt 时必须先查询，不得自动重交。
- RE M1–M6 仍是科学审查且为 `NOT_IMPLEMENTED`。技术同源链 PASS 不会把
  `scientific_validation` 提升为 PASS。

## 方法论：从"主动推送"改为"协议层闸门"

三条通用原则，适用于任何实现标准 hook 协议的宿主：

### 1. 触发点选有用户消息的地方（UserPromptSubmit），并用任务作用域门控
SessionStart 事件不携带用户提问，不能判断当前话题，因此只记录执行标记、
不注入任何 PFC 工作流指令。PFC 指令由 **UserPromptSubmit** 注入：共享的
`hooks/scope_gate.py` 只有在用户提示含明确 PFC 领域锚点（PFC/PFC2D/PFC3D、
Itasca、颗粒流、离散元、细观参数）时才激活该会话的 PFC 作用域，并用
`systemMessage` 回灌硬指令——"先由 IT 提出 P1 决策问题，禁止直接开工，
批准参数≠批准运行"。通用词（模型/参数/实验/强度等）不再触发；无关提示会清除
该会话的作用域，Stop 闸门也只在作用域激活的会话中阻断。
Input 字段是 `user_prompt`；用 `systemMessage` 非阻塞注入，保留用户原始输入。

### 2. 在 Stop 事件设置阻塞闸门（关键）
标准 hook 协议支持：
```json
{"decision": "block", "reason": "<把下一个该问的问题作为 reason 回灌>", "systemMessage": "..."}
```
宿主会把 `reason` 作为新输入喂回模型，模型被迫继续本轮。ralph-loop 就是用这个机制阻止会话退出。
本插件的 `stop_guard.py` 采用同样机制：工作流声明 `WAITING_FOR_USER` 且阶段必答问题未确认时，阻止收尾并回灌具体问题。

#### bridge 连接收尾闸门（建模流程的最后一个问题）
一次建模流程的全部科研决策完成后，Stop 闸门还会检查是否留下 PFC bridge 连接残留。
`bridge_probe.py`（纯 stdlib）扫描插件根下所有 `projects/*/instances/*/instance.json`，
把实例分为 `LIVE`（ATTACHED/READY/RUNNING）、`RESIDUAL`（STOPPED 但连接运行态文件仍在）、
`CLEAN`（已清理）。存在 LIVE/RESIDUAL 时，闸门 block 并要求用提问工具问用户
「是否结束本次 bridge 连接并清理残留」——这是**强制收尾项**，不能默认保留，
也不能不询问就直接结束本轮。

- 答「结束」：确认实例 STOP 后执行 `headless.py instance cleanup --project <proj> --instance-id <id>`，
  只删连接运行态（`.itasca-mcp-bridge/`、nonce、instance.json、bootstrap/runtime/log），
  保留 `.sav` 模型、生命周期审计、run 数据；再写会话级 marker。
- 答「保留」：直接写 marker。
- marker（`state/bridge_eof_marker.json`）绑定当前待处置连接集合的指纹，
  仅作「本轮已询问」回执，**不进签名决策账本**；连接变化即失效，清理后自动删除。
-  实现位置：`hooks/bridge_probe.py`、`hooks/stop_guard.py::_bridge_gate`、
  `skills/pfc-headless/scripts/pfc_headless/connection_cleanup.py`。

### 2b. 慢提问·快建模（建模就绪清单）
两台阶边坡任务的四次推倒重来复盘发现：每个返工点（维度选择、对照与反证、
成模工艺重叠爆炸、接触网络与粘结时序、几何量级/缩放、稳定性判据）其实都能在
提问阶段发现。为此把"慢提问、快建模"固化为机制：

- `hooks/decision_gates.json` + `hooks/readiness.py` 定义 P1/P2 建模就绪清单，每项带
  "为什么问/防什么返工"的理由，并区分强制项与条件项：
  - `mandatory`：材料对象、科学问题、实验类型、仿真维度、验证基准；P2 为强度目标、
    几何尺寸、粘结模型、参数方案批准、成模工艺、颗粒尺度匹配。必须提问、必须确认、
    不可延后。2D/3D 在 P1 作为强制问题提出，但 P1 只核对问题已被真实回答；
    PFC2D/PFC3D 唯一性的内容硬校验在 P3 启动路径闸门（从 `P3.HL启动路径`
    的真实回答中解析）。
  - `conditional`：观测通道、对照与反证、几何量级、标定参数、接触与粘结时序、
    稳定性判据。只在已确认研究内容触发 `required_when` 时提问；
    用户可明确回答"不适用 + 理由"关闭该项。
  - Gate（`stop_guard.py`）只阻塞强制项和已触发的条件项，并按
    `next_question_group` 返回同组 1–3 个问题；不把全部未决项一次性罗列。
- **P1 管科学一致性**（问题/反证/通道/维度/对照/量级），**P2 管技术可行性**
  （成模工艺/接触时序/颗粒尺度/稳定性判据/参数批准）。
- RE 逐项专业确认：`readiness.re_confirmation_slots(stage)` 生成每项确认槽位，
  RE 填 PASS/CONFLICT/NOT_CAPTURED/NOT_VERIFIED；任一 CONFLICT 回灌 IT 追问，
  解决后才进下一阶段。IT 不得预填、不得把 NOT_VERIFIED 洗成 PASS。
- 效果：把矛盾消灭在讨论阶段，减少建模后推倒重来（磨刀不误砍柴工）。

### 2c. 实验周期收尾：标准成果框架 + 临时文件清理
一次仿真实验周期结束后不能"什么都留着"：要有标准构成的最终成果，临时文件/记录/日志清理掉。
接在 bridge 连接收尾闸门之后执行（用户答"结束连接"时）：

1. **封装成果**：`headless.py delivery finalize --project <proj> --cleanup` 生成
   `final_delivery/delivery_manifest.json`（`pfc.final-delivery@1.0.0`）。它是只读索引，
   引用 HL 标准交付根与 SV 的 P4 分析根 + workflow 的 P4 七项产物，带哈希/大小；
   缺口显式标 NOT_CAPTURED，`verification=NOT_VERIFIED`（封装≠科学验证）。
2. **白名单清理**：保留 state/final_delivery/科学证据/模型/审计/driver，其余临时文件
   （mcp_evidence_*、live_status、task dump、verify_* scratch、中间 jsonl/日志、
   proposal scratch）删除。`delivery cleanup-plan` 可先 dry-run 看清单。
3. **顺序**：先封装成果再清理（final_delivery 索引建立后才删临时文件），
   然后确认实例 STOP → `instance cleanup` 清连接状态 → 写 EOF marker。

### 3. 问题由持久化状态机给出，不由模型自由发挥
- `state/decision_ledger.json` 维护签名后的 IT 决策账本；使用
  `workflow_decide` 或 `decision_cli.py propose/answer` 记录每个真实用户回答。
- 闸门读取状态，计算"还缺哪些决策 topic"，生成精确问题。
- 模型无需记住流程，也无从跳过——闸门用状态而不是提示词来判断。
- canonical `workflows/*.json` 由 `WorkflowStore` 使用 HMAC 签名。项目内手工伪造、
  修改或复制旧状态会触发完整性失败，Stop 闸门失败关闭而不是放行。

## 为什么不靠加强训练

- `training/questions.jsonl` 是规范参考与评测语料，不是运行时权重；训练数据教模型"应该问什么"，闸门保证"必须问"。
- CV 代理模型训练只提升代理域拟合，不改变结构性可辨识性（5 参数 > 3 观测通道，自由度 ≥2，12/12 等效解）。
- 调参成败的决定因素是**观测通道设计**，靠 P1 条件触发的观测通道提问 + P2 前 `cv_calibrate` 诊断解决，不靠训练量。

## 落地检查清单

1. `hooks/hooks.json` 注册 SessionStart（记录执行标记）+ UserPromptSubmit（作用域门控后回灌）+ Stop（作用域内强制闸门）
2. `hooks/session_start.py` 输出空的 `hookSpecificOutput.additionalContext`，不点火 PFC 工作流
3. `hooks/stop_guard.py` 输出 `decision:block` + `reason`（下一个问题）
4. 持久化状态 `state/workflow.json` 是唯一真相源，位置由 `_host.py` 运行时发现
5. 每个用户回答用 `workflow_decide` 或 `decision_cli.py propose/answer` 入账，禁止预置
6. 新会话验证 `state/hook_fired.txt` 与 `state/stop_guard.log` 确认宿主执行
7. 换宿主/换机器后用 `python hooks/deploy_host.py --host <name> --plugin-root <root>`
   重新物化绝对绑定；不要手工改写或复制静态 hook 模板
8. `mcp.json` 也必须在安装后由 `finalize_host_hooks.py` 物化为绝对解释器与 launcher；
   `plugin_status.py doctor` 会校验该绑定

## 通用性边界（重要）

Hook **协议**是通用的（SessionStart / UserPromptSubmit / Stop + block/reason），
绝大多数主流 agent 都实现。部署层不再使用宿主根变量，也不依赖 PATH 查找：

| 曾经的风险 | 现在 | 消除机制 |
|---|---|---|
| `D:\WorkBuddy\...\pfc_workflow\state\workflow.json` | 运行时发现 | `hooks/_host.py`：`PFC_WORKFLOW_DIR` 覆盖 → 指针文件 → 有界搜索 |
| `${CODEBUDDY_PLUGIN_ROOT}` 等宿主变量被错误展开 | 绝对目标绑定 | `hook_manifest.json` 是唯一真源；物化器写入安装树的绝对 launcher 路径 |
| PATH 中的 `python` 被项目目录劫持 | 绝对解释器绑定 | 安装时固定绝对 Python，并以 `-I` 隔离模式运行 |
| 手工复制的静态宿主变体过期 | 无私用部署模板 | 源包 hook 槽保持惰性；所有宿主只经物化器和预检落盘 |

- 决策 CLI 写入工作区内的 `state/decision_ledger.json`，并使用工作流完整性密钥签名。
- 换机器无需改脚本：设 `PFC_WORKFLOW_DIR` 指向包含签名工作流与决策账本的工作区即可。
- 指针/搜索/覆盖全部失败时才回退历史路径，保证老安装不中断。

## 宿主差异对照

| 宿主 | 部署绑定 | SessionStart | Stop block/reason | 适配命令 |
|---|---|---|---|---|
| Codex | 官方安装后重绑定 | 支持 | 支持 | `--host codex` |
| Claude Code | 官方安装后重绑定 | 支持 | 支持 | `--host claude` |
| CodeBuddy/WorkBuddy | 安装器重绑定 | 支持 | 支持（ralph-loop 实证） | `--host workbuddy` |
| 其它 stdio host | 显式绝对路径 | 视实现 | 视实现 | `--path` |

对完全没有 hook 层的纯 stdio MCP host，服务端边界检查（`host_adapters/generic-mcp`）是兜底，
但无法强制"主动提问"——这是宿主能力边界，不是插件缺陷。

## 清单生成：逐宿主绝对绑定（默认推荐）

用户决策：**写死 hook 协议，对绝大多数 agent 强制执行**。配置不再作为可手工复制的
静态模板分发；每个宿主都由同一清单生成安装时绑定：

| 宿主 | 生成来源 | 绑定 | 事件集 | 部署目标 |
|---|---|---|---|---|
| WorkBuddy/CodeBuddy | `hook_manifest.json` | 安装后绝对路径 | SessionStart / UserPromptSubmit / Stop | `hooks/hooks.json` |
| Claude Code | `hook_manifest.json` | 安装后绝对路径 | 同上 | `hooks/hooks.json` |
| OpenAI Codex | `hook_manifest.json` | 安装后绝对路径 | 同上 | `hooks/hooks.json` |
| Cursor | `hook_manifest.json` | 项目内绝对路径 | 同上 | `.cursor/hooks.json` |
| Gemini CLI | `hook_manifest.json` | 项目内绝对路径 | SessionStart / **BeforeAgent** / **AfterAgent** | `.gemini/settings.json` |

部署命令：

```bash
python hooks/deploy_host.py --verify                      # 校验全部宿主绑定
python hooks/deploy_host.py --host claude                 # 一条命令写死到 hooks.json
python hooks/deploy_host.py --host gemini --plugin-root "C:/abs/path/to/plugin"
```

- 部署只替换宿主专属配置，**三事件强制闸门语义不变**；差异目标内容默认拒绝覆盖，需 `--force`。
- Gemini 的 `BeforeAgent` / `AfterAgent` 包装层在 `hooks/gemini/`，复用 `prompt_gate` /
  `stop_guard` 的纯函数，阻塞字段为 `decision:deny` + `reason`，并用 `stop_hook_active` 防循环。
- `adapt_host.py` 保留为移动安装后的轻量重绑定工具；`deploy_host.py` 是正式部署入口。
- `_host.py` 只解决"工作流状态在哪台机器/哪个目录"的路径问题，与宿主协议适配正交。

### 国内 agent（用户指定范围）

用户明确国内只关注：**DeepSeek Harness / Kimi / ZCode / WorkBuddy / TRAE**。

| 国内宿主 | 能力 | 实现 | 方案 |
|---|---|---|---|
| WorkBuddy | 标准 hook | `hook_manifest.json` + 安装器物化 | 硬闸门（3 事件） |
| ZCode | 标准 hook（7 事件，兼容 Claude 字段，Stop 可续跑 ≤3 轮） | `hook_manifest.json` + 绝对绑定 | 硬闸门（3 事件） |
| Kimi Code | hooks 为 TOML `[[hooks]]` + AGENTS.md | `variants/kimi.rules.md` | 规则层写死；硬闸门需按 TOML 手工注册三事件 |
| TRAE | 仅 Rules + MCP，无标准 hook | `variants/trae.rules.md` | 规则层写死 |
| DeepSeek Harness | YAML 补丁插件，无标准 hook 事件层 | `variants/deepseek-harness.rules.md` | 规则层写死 |

规则层变体部署为项目 `AGENTS.md`（Kimi/TRAE/Harness），是软闸门；
有 hook 的宿主（WorkBuddy/ZCode）用生成的绝对绑定，是硬闸门。
`python hooks/deploy_host.py --host <name>` 统一部署，`--verify` 校验全部宿主绑定。
