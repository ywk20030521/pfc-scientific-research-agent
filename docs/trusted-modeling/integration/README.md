# 公共契约集成目录（docs/trusted-modeling/integration）

按三方任务书，`docs/trusted-modeling/integration/` 用于存放 C0 公共契约的**读取回执 / 回放日志 / 对接记录**。
2026-12-26 审计指出本目录缺失；本次离线收尾只补最小读取回执，不冒充已冻结集成。

## 现有内容

| 文件 | 说明 |
|---|---|
| [readback_20261226.md](readback_20261226.md) | 对 contracts v0.1.0 三份示例的读取回执（B 侧回读） |
| [readback_20261226.json](readback_20261226.json) | 上述回执的机器可读结果 |

## 状态

- 契约版本：`0.1.0` 草案（未冻结）。
- 读取回执结论：normal → `PASS`、missing → `MISSING_EVIDENCE`（缺证）、failed → `FAILED`（失败），与 `examples/expected_verdicts.json` 一致。
- 未完成（仍需三方）：A 的可观察性确认单；B 按 v1.0 的三类模拟输出；C 的 `interface_freeze_v1.0.md` 签发。
- 未启动 PFC、未改工作流状态、未代签。
