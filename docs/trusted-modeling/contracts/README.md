# C0 公共契约（docs/trusted-modeling/contracts）

**状态：v0.1.0 草案（`DRAFT_PENDING_THREE_PARTY_FREEZE`），2026-12-26 Claude 代拟，不代签。**
接口冻结（G1）需 A / B / C 三方确认后由 C 签发 `interface_freeze_v1.0.md`。

## 文件

| 文件 | 说明 |
|---|---|
| [field_mapping.json](field_mapping.json) | 机器可读字段映射：13 项必需字段、状态词表、读取判定规则 |
| [field_mapping.md](field_mapping.md) | 字段映射说明（字段 → 既有对象引用） |
| [version.md](version.md) | 版本记录、来源、待确认歧义项（AMB-01…08）、冻结条件 |
| [examples/normal.simulated.json](examples/normal.simulated.json) | 正常示例（源自 WB03 `ucs_a.csv` 的离线复算结果）→ 预期 `PASS` |
| [examples/missing.simulated.json](examples/missing.simulated.json) | 缺少载荷单位示例（`ucs_b.csv`，`LOAD_UNIT_MISSING`）→ 预期 `MISSING_EVIDENCE`（缺证） |
| [examples/failed.simulated.json](examples/failed.simulated.json) | 已知判据不满足示例（示例上限判据 `NOT_MET`）→ 预期 `FAILED`（失败） |
| [examples/expected_verdicts.json](examples/expected_verdicts.json) | 三份示例的预期读取判定与断言 |
| [test_read_contract.py](test_read_contract.py) | 读取测试（纯标准库；含 `read_record()` 读取函数） |

三份示例均标注 `simulated: true`、`evidence_type: SYNTHETIC_DRILL`，**不是真实试验、不是真实 PFC 数据、不是材料结论**。

## 运行读取测试（仓库根）

```bash
python docs/trusted-modeling/contracts/test_read_contract.py
# 或
python -m unittest discover -s docs/trusted-modeling/contracts -p "test_read_contract.py"
```

## 边界

- 本契约只定义「读什么字段、怎么判定」，**不另建正式账本**、不新增对象 ID 前缀、不改变 RE/SV/workflow 的既有 schema。
- `reading_verdict` 的 `PASS` 只表示契约读取与字段/判据表达通过，**不代表科学验证通过**；`scientific_validation` 恒为 `NOT_VERIFIED`。
- 缺证据（`MISSING_EVIDENCE`）/明确失败（`FAILED`）必须保留，不得改阈值追溯判通过。
- v0.1 未冻结：三方确认前不得作为正式评分/集成依据；后续改动只允许升版本。
