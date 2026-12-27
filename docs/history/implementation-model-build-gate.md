# 实施记录：建模构建门禁

**日期：** 2026-12-05  
**分支：** `fix/model-build-guards`

## 问题

正式 Run 的构建契约此前只校验配置结构，不校验“是否真的建了模型”：

- `setup: []` 且 `restore_initial: false` 可以通过；
- `solve` 为空或 `model solve time 0` 可以通过；
- 静态拓扑允许 0 球、0 墙；
- 采集结果允许 0 球、cycle/mechanical time 不前进，仍可能被标记完成。

因此“PFC 脚本里没有建模命令”只能在运行后由 Agent 诊断，属于插件门禁缺失，而不是理论或假设错误。

## 门禁

在三个层次加入同一组约束：

1. **配置准备**：`validate_capture_config` 与 `preflight_config`
   - 必须有非空 `setup`、`restore_initial: true`，或显式 `allow_empty_model`；
   - 必须有 `solve`，除非显式 `allow_no_solve`；
   - 拒绝 `model solve time 0` / `model solve cycles 0`。
2. **引擎内构建后、采集前**：`capture_case.main`
   - `pre_snapshot.balls > 0`，否则 `MODEL_BUILD_EMPTY`；
   - solve 后 cycle 或 mechanical time 至少一项前进，否则
     `MODEL_SOLVE_NO_PROGRESS`。
3. **结果验证**：`validate_capture.validate` 与 `validate_static_topology`
   - 首帧 0 球 → `MODEL_EMPTY`；
   - 首末帧 cycle 与 mechanical time 都不前进 → `MODEL_SOLVE_NO_PROGRESS`；
   - 静态拓扑 0 球 → `STATIC_BALL_COUNT_ZERO`。

`allow_empty_model` / `allow_no_solve` 只用于诊断构建问题，不能出现在正式科研运行中。

## 测试

- 新增 `tests/test_model_build_guards.py`：空构建、缺 solve、零目标、restore 例外、显式逃生开关、零球静态拓扑。
- 全量测试：`Ran 236 tests — OK`。
- `pfc-headless` 测试：`Ran 32 tests — OK`。
- 更新示例配置与 `data-format.md`，示例不再以空 `setup` 出现。
