# 开放数据登记册（CV 训练与验证）

更新：2026-12-12。本册记录当前工作区实际使用或评估过的开放数据，作为 CV-09 数据生命周期与模型注册表的来源凭证。许可以记录页为准；再分发时保留署名与许可链接。

## 1. 已用于训练的数据

| 数据 | 来源 / DOI | 许可 | 规模 | 接触模型 / 保真 | 用途 | 状态 |
|---|---|---|---|---|---|---|
| PFC300 | Zenodo 21868039 | CC BY 4.0 | 300 条，10 细观参数 → 4 宏观响应 | PFC3D PB+SJ GBM / `NUMERICAL_PFC_SCAN` | 第一、二次训练；P1 模型升级 | 已用 |
| 4TU Yade 三轴 | 10.4121/16632559 | CC0 | 234 次模拟（215 可用）/ 67 组参数 / 3 围压 | Yade 线性接触 / `OPEN_DEM_NUMERICAL` | **第三次训练**；条件外推与多通道方法验证 | 已用；原 tar 已删除，保留 234 npy |

### PFC300
- 文件：`skills/pfc-calibration-validation/training/PFC300.csv`
- SHA-256：`4ef4be98ce0c8f065e7f03a8482fb067efe724e6d8c58b4dc43663de59a92a9c`
- 分组元数据：`training/PFC300_metadata_v1_0.csv`（`group_id`，288 组，22 条处于多记录组）
- 局限：有效秩 1.46（core5）/1.55（full10），VIF 14–176；不能支持 5 个以上参数的唯一反演。

### 4TU Yade 三轴（第三次训练）
- 原始文件：`datasets/02_4TUDEM_Triaxial/triax.tar.gz`（**2026-12-12 训练完成后删除**，可按 DOI 重新下载）
- 工作副本：`datasets/derived/02_4tu_npy/`（234 npy）
- SHA-256（原 tar，供重新下载校验）：`d9e713af26ec6e976d0b6daa6ec49cdf59e3c6a4a0355002bfe266b31af2bba9`
- 结构：`CL/<conf>/<drained|undrained>/SimData_*.npy`；每个 npy 含 `[micro, macro]` 两个 dict；macro 有 15 个通道（q、p、e、εv、配位数代理、组构各向异性等）。
- 质量：19 条曲线不完整/非有限值，训练排除但保留；193 条不排水记录的 εv 恒为 0，εv 只能作排水子集通道。
- 结果：分组分层留出 log10(q) R²=0.912、e_peak R²=0.885、a_c R²=0.870；0.5/1.0 MPa 条件留出 R²=0.986/0.962。0.2 MPa 是唯一含排水试验的工况，留出它等于留出排水机制，R²=0.818、覆盖率 0.59–0.64，已列为限制。

## 2. 已下载、用于目标/验证的数据

| 数据 | 来源 / DOI | 许可 | 规模 | 与 PFC300 的域关系 | 用途 |
|---|---|---|---|---|---|
| Sand Triaxial Database | 10.4121/086847a6-ba39-4d66-973b-6b93028c7ad8 | CC BY 4.0 | 59 材料 / 381 组；σ₃ 5–3500 kPa | E 0–0.69 GPa、q 0.02–14.1 MPa，**完全低于 PFC300 域** | 标定目标/独立验证（需新 PFC 扫描） |
| Rockfill Database | Zenodo 14665504 / 10.5281/zenodo.14665504 | CC BY 4.0 | 938 组（934 TRX + 4 DSB）；E50 仅 47 | E50 0.011–0.152 GPa，低于域；σ1 99.8% 低于域；UCS 数值重叠但非受限峰值 | 强度包络目标 |
| Cullinan Sand | Zenodo 17584463 | CC BY 4.0 | 16 组三轴（CU 10 / CD 6）；记录标题称 18 组 | E 0.006–0.095 GPa、q 0.03–1.42 MPa，低于域 | 曲线/边界值验证 |
| Multi-fidelity DEM | Zenodo 20437267 | CC BY 4.0 | 1203 条（HF 224 / LF 979） | 不规则颗粒 DEM，非 PFC | 多保真方法 A/B（未进入最终训练） | 已删除 |

**域差距结论：** 当前 PFC300 的响应域是岩石级（E 2.802–80.392 GPa，峰值 20.27–258.74 MPa）。01/03/04 的砂/堆石料刚度与峰值均低于该域；在运行新的 PFC 参数扫描（E≈0.01–1 GPa、峰值≈0.02–20 MPa）之前，不能用 PFC300 代理直接标定这些实验目标。

## 3. 使用规则

1. **不跨接触模型池化**：PFC300（PB+SJ）与 Yade（linear）、irregular-shape DEM 分别注册为独立模型；需要联合时显式加入 `contact_model` / `fidelity` 特征，不得把参数名直接对齐。
2. **拆分单位是参数组**：PFC300 用 `group_id`；Yade 用唯一 `(E,v,kr,eta,mu)`；实验数据用材料/工况/集合。
3. **保真标签**：`NUMERICAL_PFC_SCAN`、`OPEN_DEM_NUMERICAL`、`EXPERIMENT`、`SYNTHETIC` 不得混写。
4. **失败/不完整记录保留**：19 条 Yade 不完整曲线、PFC300 近重复组、03 的 E50 缺失均带 QC 标志保留，不进入训练。
5. **冷/热分层**：01/03/04 原始文件保留；02 的原始 tar 在第三次训练后已删除，工作副本为 `datasets/derived/02_4tu_npy/`（234 npy，6.1 MB），需要重跑 Yade 时按 DOI 重新下载并校验 SHA-256；`datasets/derived/` 只放可重建的 npy/CSV（见 `datasets/derived/README.md`）。
6. **许可**：CC BY 4.0 需署名并注明修改；CC0 无强制条件但建议引用；Itasca PFC 商业许可不授权数据再分发。

## 4. 复现入口

```bash
# P0 设计与元数据
python -I scripts/build_pfc300_metadata.py
python -I scripts/audit_design.py

# P1 分组模型对比
python -I scripts/train_surrogate_v2.py
python -I scripts/evaluate_channels.py

# P2 实验目标与拆分
uv run --no-project --with openpyxl --with dill --with numpy \
  python -I scripts/extract_experimental_targets.py

# P3 第三次训练（开放数据）
uv run --no-project --with numpy python -I scripts/train_open_dem_surrogate.py
```
