# CV-PR6 预注册独立验证协议模板（土尺度，草案）

> 状态：**DRAFT — 未锁定**（本模板不是协议本体；正式协议在拿到新土尺度 PFC
> 扫描与实测多工况目标后，按本模板逐字段填写，经 `ValidationProtocol.create(...)
> .lock()` 生成内容哈希并在 `assets/protocols/PREREGISTERED_PROTOCOL_*.json`
> 登记，登记时间必须早于任何验证运行）。
> 依据：R2 §8.2.2 —— 看到结果后再定阈值属于事后偏差；协议锁定后不可追溯修改，
> 修订只能新建版本（`revise()`），不重新裁判历史结果。

---

## 1. 协议标识（必填，锁定后不可变）

| 字段 | 值（模板占位） |
|---|---|
| protocol_id | `PROTO-SOILSCALE-<材料>-<年份>-<序号>` |
| version | 1（修订递增） |
| registered_at | `<ISO 8601，必须早于第一次验证运行的 executed_at>` |

## 2. 模型条件定义 condition_definition（必须与运行回执的配置逐项一致）

- 材料：`<目标土样标识；不得使用 PFC300 的 BALL 材料替代>`
- 尺度：`<土尺度试样几何，如圆柱 d×h；与标定模型同维度 2D/3D>`
- 接触模型与细观生成规则：`<与标定模型一致，写入 condition_fingerprint>`
- 加载工况：`<每工况的加载路径、边界、速率；逐工况单列>`
- 工具链：`<PFC 版本、求解设置、seed 策略>`

## 3. 通道容限 channel_tolerances（预注册数值，不得在看到结果后修改）

| 通道 | 容限 | 依据（来自新扫描的先导数据/实测不确定度） |
|---|---|---|
| `<如 peak_deviatoric_stress_kPa>` | `<数值>` | `<先导扫描 RMSE / 实测重复性区间>` |
| `<如 strain_at_peak>` | `<数值>` | `<同上>` |
| `<如 破坏模式判据>` | 文本判据 | `<机制判据：裂纹类型/破坏带/起裂位置（CV-07 四维验证）>` |

## 4. 失效模式判据 failure_mode_criteria

- 正常破坏模式：`<预期机制描述>`
- 异常判据：`<何种偏差判 FAILURE_MODE_ANOMALY（保留记录、人工审核，不回流）>`

## 5. 重复性 repeatability

- n_repeats：`<≥3>`
- 允许离散度：`<如关键通道相对离散度 ≤ 0.15>`
- seed 策略：`<每重复独立 seed；记录于回执>`

## 6. 适用范围 applicability_scope

- 仅对 `condition_fingerprint` 一致的模型条件有效；
- 跨材料 / 跨接触模型 / 2D-3D 越界即 `OUT_OF_DOMAIN`（`check_trust_boundary`）；
- 适用域扩张需新预注册协议，不得引用旧协议外推。

## 7. 目标隔离

- calibration_target_ids：`<标定用工况/通道清单>`
- validation_target_ids：`<独立验证用工况/通道清单，不得与标定重叠>`
- 创建时由 `assert_target_isolation` 强制校验。

## 8. 验收规则

- acceptance_rule：`ALL_CHANNELS`（所有通道容限同时满足 + 重复性满足 +
  失效模式正常，方可 `SCIENTIFICALLY_VALIDATED`）；
- 任一条款不满足：如实记录 `VALIDATION_FAILED`，**不得**放宽阈值或重复
  用验证集调参直至通过；如需再验证，重新标定或新建请求。

## 9. 锁定与登记流程（操作顺序）

1. 填写本模板全部字段（占位符清零）；
2. `proto = ValidationProtocol.create(...)`（目标隔离在此强制）；
3. `proto.lock()` → 得到内容哈希 `protocol_hash`；
4. JSON 落盘 `assets/protocols/PREREGISTERED_PROTOCOL_<id>.json`
   （含 `locked: true`、`protocol_hash`、`registered_at`）；
5. `ledger.register_protocol(proto, request_ids=[...])`；
6. 之后才允许执行验证运行；`registered_at > executed_at` 将被判
   `PREREGISTRATION_VIOLATION`。
