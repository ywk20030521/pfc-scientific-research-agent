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
python scripts/train_pfc300_surrogate.py
```

脚本读取本目录 `PFC300.csv`，输出机器可读结果到 `assets/reports/`，并生成训练报告。
