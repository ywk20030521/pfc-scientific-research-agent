# training/ — CV 代理模型训练数据（PR0 门控重训）

本目录存放 CV Skill 自身训练所需的数据，使 Skill 可脱离工作区 `data/external/` 独立复现训练。

## 数据集

| 项 | 内容 |
|---|---|
| 文件 | `PFC300.csv` |
| 来源 | Zenodo 21868039（GBM / grain-based model，PFC3D） |
| 许可 | CC BY 4.0 |
| 原始出处 | `data/external/raw/zenodo/GBM_GA-BP/supplementary.zip` → `supplementary/PFC300.csv` |
| 记录数 | 300 条（sample_id 1–300） |
| SHA-256 | `4ef4be98ce0c8f065e7f03a8482fb067efe724e6d8c58b4dc43663de59a92a9c` |
| 数据边界 | `REAL_PFC`（数值 PFC 参数扫描，非实测岩样配对真值） |
| 保真标签 | `NUMERICAL_PFC_SCAN`（按总索引 §7.3） |

附：`split_membership_5runs.csv`（官方 180/60/60 划分，run 1 / seed 42；源自 GA-BP.zip），用于真实留出评估。

**PR0 发现：** 该官方划分存在分组泄漏——近重复参数向量 `['s1','s9','s23']` 跨 train/test，`['s175','s289']` 跨 validation/test。训练脚本因此同时报告原始留出和"分组清洁留出"（剔除与 train 同组的测试记录），以后者作为更严格的判据。

## 分组元数据（P0，2026-12-12）

`PFC300_metadata_v1_0.csv` 为 300 条记录分配稳定的 `group_id`（core5 与 full10 近重复组的并集，共 288 组，22 条处于多记录组），并记录 `fidelity`、`contact_model`、`data_version`、`source_record`。该文件不修改 `PFC300.csv`，因此后者的 SHA-256 保持不变。

生成脚本：`scripts/build_pfc300_metadata.py`；设计审计：`scripts/audit_design.py` → `assets/reports/design_audit_2026-12-12.json`。

**审计结论：** core5 VIF 14.2–46.4、有效秩 1.46、PC1 80.8%；full10 VIF 19.0–176.3、有效秩 1.55、PC1 78.6%；官方 5 组划分全部存在近重复组跨 split。继续增加同设计样本不能解决 ν/强度的可辨识性。

## 模型升级与第三次训练

- `scripts/train_surrogate_v2.py`：5 seed × 分组 70/30，二次面 / RBF 核岭回归 / GP，内层分组 CV 选参 + conformal 90% 区间；结果见 `assets/reports/surrogate_v2_2026-12-12.json`。
- `scripts/evaluate_channels.py`：把未使用的 `fractal_dimension` 作为第 4 观测通道评估；结果见 `assets/reports/channel_diagnostic_2026-12-12.json`。
- `scripts/train_open_dem_surrogate.py`：第三次训练使用 4TU Yade DEM 开放数据（CC0，DOI 10.4121/16632559），独立注册为 `DEM_YADE_LINEAR`，不与 PFC300 合并；结果见 `assets/reports/open_dem_training_2026-12-12.json`。

## 字段

- 宏观响应：`E_GPa`、`poisson_ratio`、`peak_strength_MPa`、`fractal_dimension`；
- 细观参数（PB/SJ）：`PB_c1_MPa`、`PB_E_GPa`、`PB_sigma_t_MPa`、`PB_c2_MPa`、`PB_c3_MPa`、`PB_c4_MPa`、`PB_kn_ks_ratio`、`PB_phi_deg`、`SJ_kn_1e9_Pa_per_m`、`SJ_phi_deg`。

训练方向为 **细观参数 → 宏观响应**（`θ_micro → ŷ_macro`），即 CV-09 的正向代理模型 A；公开数据附带的 GA-BP 脚本做的是反方向，二者互补。

## 诚实边界

- 这批数据有细观标签，但来源是**数值 PFC 模型**，学到的是一类模型的映射形状，不是真实岩石材料；
- 公开数据不存在「真实岩样细观参数 ↔ 实测宏观响应」配对真值，因此不能据此训练真实材料反演模型；
- 训练出的模型状态为 `TESTED_NOT_REAL_ENV` / `REAL_DATA_TRAINED`（数据边界 REAL_PFC），**不是** `REAL_ENV_VERIFIED`，不构成任何真实材料标定或独立验证证据；
- 单次材料、单一接触模型的数据无法支持跨材料/跨工况泛化声明；分组留出评估见训练报告。

## 复现

```bash
# 基线与设计审计
python scripts/train_pfc300_surrogate.py
python scripts/build_pfc300_metadata.py
python scripts/audit_design.py

# 5-seed 分组模型对比 + 第 4 通道
python scripts/train_surrogate_v2.py
python scripts/evaluate_channels.py

# 第三次训练（开放 Yade DEM，需 numpy）
uv run --no-project --with numpy python -I scripts/train_open_dem_surrogate.py
```

脚本读取本目录 `PFC300.csv`，输出机器可读结果到 `assets/reports/`。第三次训练读取工作区 `datasets/derived/02_4tu_npy/`，数据来源与许可见 `references/OPEN_DATA_REGISTER.md`。
