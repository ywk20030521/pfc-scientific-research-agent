# PR Roadmap — RE-Skill 实施状态

| PR | 内容 | 状态 | 验收要点 |
|---|---|---|---|
| PR-RE-0 | 代码级审计与边界冻结 | TESTED | 三 Skill 能力矩阵、重叠裁定、10 项待决策结论；见 `pr_re0_audit.md` |
| PR-RE-1 | 统一科研数据契约 | TESTED | 13 对象、状态机、错误码、幂等、版本、哈希、29/29 测试；见 `pr_re1_acceptance.md` |
| PR-RE-2 | M1 Hypothesis + M2 Verification | NOT_IMPLEMENTED | 结构化假设、实现/数值/数据/物理四类验证报告 |
| PR-RE-3 | M3 Calibration & Validation | NOT_IMPLEMENTED | 标定集与独立验证集分离，记录适用范围 |
| PR-RE-4 | M4 Sensitivity & Uncertainty | NOT_IMPLEMENTED | 参数矩阵、重复试验、随机性、稳健性报告 |
| PR-RE-5 | M5 Findings & Evidence | NOT_IMPLEMENTED | 证据登记、反证、冲突、E0–E4、完整追溯 |
| PR-RE-6 | M6 Research Feedback | NOT_IMPLEMENTED | 带输入、判据、预期指标、成本与风险的下一轮建议 |
| PR-RE-7 | 发布验收 | NOT_IMPLEMENTED | 单元/集成/真实 PFC E2E；至少一个真实多轮闭环 |

## 规则

- 测试通过不等于真实环境验证；`TESTED` 不得写成 `REAL_ENV_VERIFIED`。
- 未实现模块必须返回 `NOT_IMPLEMENTED`；不得用契约对象或设计文档冒充验证结果。
- PR-RE-2 及之后必须消费 Headless 的 Run/Dataset 与 Visualization 的 Analysis，不自建计算引擎。
- 真实 PFC E2E 不可用合成数据替代；无真实 E2E 时保持 `NOT_VERIFIED`。
