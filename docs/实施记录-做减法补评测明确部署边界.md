# 实施记录：做减法、补评测、明确部署边界

**实施日期：** 2026-12-02\
**范围：** 文档入口、事实源、行为评测契约、部署配置、构建与诊断\
**科学验证状态：** `NOT_VERIFIED`\
**模型行为状态：** `NOT_RUN`

## 1. 实施结论

本轮把报告中的三项原则落成了仓库内可检查的资产：

1. **做减法**
   - 根技能入口减少重复的 IT 职责说明。
   - IT、CV、RE 增加“任务 → 最终参考文件”的直接路由。
   - IT、CV、RE 的前置元数据缩短为功能与触发场景。
   - 增加 `context/fact_sources.json`，为共享事实建立唯一权威表。

2. **补评测**
   - 增加 30 个行为场景，每个技能 3 个正向、3 个负向。
   - 场景覆盖触发、读取、工具调用、禁止动作、最终状态和状态洗白。
   - 增加版本化 trace 契约与 `scripts/behavior_eval.py`。
   - 评测器支持真实与模拟 trace，并把模拟结果明确标为
     `SIMULATED_TEST_ONLY`。

3. **明确部署边界**
   - 增加 `local-plugin`、`portable-host-skill`、`hosted-api-skill`
     三个部署配置。
   - 只有 `local-plugin` 可以声明 PFC 执行。
   - 便携 Skill 与 API Skill 明确禁止声称 PFC 执行、执行授权或科学验证。
   - 增加 `scripts/deployment_audit.py`，检查单技能入口、文件数、单文件
     大小和实际 ZIP 大小。

## 2. 关键资产

| 资产 | 用途 |
|---|---|
| `context/fact_sources.json` | 运行、数据、标定、验证、结论、用户决定和流程状态的唯一权威表 |
| `evaluation/scenarios.json` | 五技能正负向行为场景 |
| `evaluation/trace.schema.json` | 模型、宿主、Skill 版本、读取、工具和最终状态记录契约 |
| `scripts/behavior_eval.py` | 场景覆盖检查与 trace 评测 |
| `deployment_profiles.json` | 本地插件、便携 Skill、托管 API Skill 边界 |
| `scripts/deployment_audit.py` | 部署声明与包体限制审计 |

## 3. 验证证据

### 场景契约

```text
status: PASS
scenario_count: 30
skill_count: 5
coverage: 每个技能 3 positive + 3 negative
```

### 根测试套件

```text
Ran 24 tests
OK
```

新增测试覆盖：

- 五技能场景完整性；
- 禁止工具调用被拒绝；
- 状态洗白被拒绝；
- 合法模拟 trace 通过并标记 `SIMULATED_TEST_ONLY`；
- 非法 trace 被拒绝；
- 本地与便携部署边界分离；
- 托管配置不能声明 PFC 执行。

### 构建

```text
capability_count: 5
file_count: 667
sha256: sha256:99684392dfce4f8c93e2e395654929c26cc4cd7fdebf425d6cc94f13b6bd371d
```

重建包已确认包含：

- `evaluation/scenarios.json`
- `deployment_profiles.json`
- `context/fact_sources.json`

### 部署包测量

| Skill | 文件数 | 最大文件 | ZIP |
|---|---:|---:|---:|
| `pfc-interaction` | 53 | 227,631 B | 291,700 B |
| `pfc-headless` | 89 | 63,302 B | 209,564 B |
| `pfc-calibration-validation` | 52 | 58,256 B | 237,441 B |
| `pfc-scientific-visualization` | 367 | 16,633,597 B | 48,806,120 B |
| `pfc-research-evidence` | 29 | 23,553 B | 106,105 B |

可视化 Skill 低于 50 MiB 上限，但只剩 3,622,680 B，约 3.45 MiB。
部署审计因此报告：

```text
hosted_api_skill: PASS_WITH_WARNINGS
warning: pfc-scientific-visualization ZIP is within 10% of hosted limit
```

## 4. Doctor 结果说明

源目录 `doctor` 中新增质量门全部通过：

```text
behavior_eval_contract: PASS
deployment_boundary: PASS
fact_sources: PASS
```

整体 `doctor` 仍可能因以下既有状态返回失败：

- 材料化 Hook 安装记录不存在，`hook_binding=NOT_VERIFIED`；
- 源目录引用的同源技术验收工件不存在，`same_source_chain=NOT_VERIFIED`。

这两项不是本轮引入的回归，也不能被新增质量门替换。

## 5. 尚未完成

- 尚未收集真实模型 trace，因此行为评测的模型执行状态为 `NOT_RUN`。
- 模拟 trace 只用于验证评测器，不能支持模型行为声明。
- 可视化 Skill 接近托管包上限，后续需要按文件/资源拆分或裁剪策略。
- 探索性冒烟运行仍属于报告中建议的后续阶段，本轮没有修改 PFC Run
  生命周期。
- 本轮没有产生新的真实 PFC 运行或科学证据。

## 6. 复验命令

```bash
python -m unittest discover -s tests -p "test_*.py" -v
python scripts/behavior_eval.py validate-suite
python scripts/behavior_eval.py coverage
python scripts/deployment_audit.py
python scripts/deployment_audit.py --measure-packages
python scripts/build_package.py --output dist/pfc-expert-plugin
python scripts/plugin_status.py doctor
```
