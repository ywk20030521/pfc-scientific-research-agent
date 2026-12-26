# CC04 单轴压缩（UCS）与巴西劈裂（BTS）可信指标方法说明

- 适用模块：`skills/pfc-scientific-visualization/scripts/analysis/rock_mechanics.py`（`METHOD_VERSION = "cc04-1.1"`，CC04-R1 边界修订单）
- 性质：**离线指标算法与合成自测**；不启动 PFC、不读取真实盲测答案；合成结果不构成真实材料结论。
- 测试：`tests/test_trusted_physics.py`（24 项 = CC04 原 10 项 + CC05 诊断 8 项 + CC04-R1 边界回归 6 项）；事前规则与参考值：`output/claude-code/CC04/20261222-222609/rules_preregistered.md`；CC04-R1 整改记录：`output/claude-code/CC04-R1/20261223-072553/`。
- 事前输入摘要：`inputs_summary.json`（仅 `docs/trusted-modeling/evaluation/examples/ucs_a.csv`、`ucs_b.csv`；未打开 `reference.md`、评分表或答案材料）。

## 1. 现有函数审查（假设与差异）

| 文件 | 现有内容与假设 | 与 CC04 的关系 |
|---|---|---|
| `analysis/physics.py` | 仅由声明/名称推断物理语境（`rock_ucs` → `uniaxial_compression`），并做图表冗余/覆盖分析；无任何应力、应变、模量计算 | 未修改；无 BTS 语境模式（跨模块接线留 Codex） |
| `analysis/channels.py` | `sample.axial_strain`：压缩为正工程应变，需初始高度 + 同帧压板间距；`sample.axial_stress`：名义工程应力，需压板接触力 + 初始截面积，单位 Pa；明文“未知名称不得约定为应力/应变” | 新模块沿用其压缩为正、名义应力、工程应变约定；未向注册表强行注册新指标（避免越界接线） |
| `analysis/units.py` | 显式单位定义（`m/mm/um/km`、`N/kN/MN`、`Pa/kPa/MPa/GPa` 等）与可逆换算 `conversion_factor`/`convert_values`，缺失值保留 | **直接复用**做全部载荷/长度换算；未知或量纲不符单位报错并转为缺失原因 |
| `analysis/engine.py`（只读审查，未改） | 从标准化 NPZ 派生：`ε=(H0-H)/H0`（`geometry.height0` 与 `platen_distance_m`）；3D `σ=0.5*(top_force_n+bottom_force_n)/area0`，2D 为线载荷 `load/area0`（N/m，不是 Pa）；通道说明写 `0.5*(\|F_top\|+\|F_bottom\|)` 但代码为带符号均值、无绝对值 | 新模块不复制该带符号均值/无符号差异：要求显式 `compression_sign`，按声明取压缩量值，符号矛盾或缺失即不计算；2D 线载荷不冒充 Pa 应力。engine 的说明/实现差异作为既有问题报告给 Codex |
| `analysis/requested_scope.py`（只读审查，未改） | `peak_axial_stress_pa=max(stress)`、`peak_axial_strain=strain[argmax]`、`initial_axial_stiffness_pa` 取峰值前 10%–50% 峰值的线性最小二乘斜率，缺点时依次回退到 5%–95%、全正支、0→峰值割线 | 新模块沿用**同一 10%–50% 峰值最小二乘**斜率定义与峰值/峰值应变定义；但 CC04 要求事前声明区间，**关闭回退**：区间内 <3 点或应变无差异 → 模量 `NOT_COMPUTED (INSUFFICIENT_FIT_POINTS)`，峰值仍输出。两者不混用：本模块输出位于独立文件/返回结构，不改 requested_scope 现有行为 |
| `analysis/intelligence.py`（只读审查，未改） | 图表候选/选择与展示单位换算（Pa→MPa），无峰值/模量计算 | 未修改 |

## 2. 函数入口

```python
from analysis.rock_mechanics import compute_ucs_metrics, compute_bts_metrics, METHOD_VERSION
```

### `compute_ucs_metrics(frames, loads, *, load_unit, compression_sign, diameter, diameter_unit="mm", displacements=None, displacement_unit="mm", initial_height=None, height_unit="mm", paired_loads=None, fit_interval=(0.10, 0.50), min_fit_points=3, failure_evidence=None)`

返回：`status`（逐指标 `COMPUTED`/`NOT_COMPUTED`）、`reasons`、`values`、`records`（含公式/拟合点/门槛）、`conventions`、`series`、`missing_inputs`、`method_version`、`synthetic_scope_note`。

| 指标 | 公式 / 规则 | 依据与假设 |
|---|---|---|
| 初始面积 `initial_area_m2` | `A0 = π D² / 4`，D 由 `diameter_unit` 转 m 且 D>0 | ASTM D7012 类圆柱试样名义强度用初始截面积；不随变形修正 |
| 峰值载荷 `peak_load_N` | 先按同一 `compression_sign` 对各通道逐路校验压缩方向（`sign*F` 必须非负，任一路为负即 `INVALID_COMPRESSION_SIGN` 并拒绝峰值/应力/模量/强度换算），再对双压板合成 `P_i=0.5·(sign·F_top,i+sign·F_bottom,i)`；峰值帧取合成压缩序列最大值（并列取最早帧）；`peak_load_N` 为同一合成序列峰值换算到 N | 单载荷计或两压板同符号约定通道；不取绝对值掩盖符号冲突；原始通道读数（`peak_load_raw_channel_values`、`series.raw_channel_1_source/raw_channel_2_source`）与合成序列（`peak_load_synthesized_source_value`、`series.synthesized_compression_source`）分列保留；载荷单位缺失只报原始值 |
| 峰值帧 `peak_frame` | 峰值载荷所在 `frame` | 原始记录帧号，不外推 |
| 名义峰值应力 `peak_nominal_stress_pa` | `σ_peak = P_peak / A0`（Pa，压为正） | 名义工程应力≠真实接触应力张量；仅名义值，无破坏证据时标 `NOMINAL_PEAK_STRESS_ONLY` |
| 峰值位移 `peak_displacement_m` | 峰值帧位移（转 m） | 位移可独立于高度报告 |
| 工程应变 `peak_strain` / `series.strain` | `ε_i = (d_i - d_0) / H0`，零点为记录首帧位移，H0>0 且 `height_unit` 显式给出 | 压缩为正；显式 `height_unit=None`/空串不补默认 `m`，应变/模量留空并报 `DIMENSION_UNIT_MISSING`，峰值与名义应力仍保留；缺位移/位移单位/初始高度则不推断；空记录报 `NO_RECORDS` |
| 区间模量 `modulus_pa` | 峰值前（含峰值点）且 `σ ∈ [0.10, 0.50]·σ_peak` 的点做 `σ = E·ε + c` 一次最小二乘；区间内有效点 ≥3 且应变至少 2 个不同值；闭区间端点含 `1e-12` 相对浮点容差（不扩宽区间）；无回退；拟合选区与应力序列均来自同一合成压缩载荷序列 | 沿用 `requested_scope` 的 10%–50% 峰值区间斜率约定；区间在调用时声明；显式 `fit_interval=None` 仅停算模量（`FIT_INTERVAL_MISSING`），已算峰值/应力/应变保留；拟合不足则模量为空 |

### `compute_bts_metrics(frames, loads, *, load_unit, compression_sign, diameter, diameter_unit="mm", thickness, thickness_unit="mm", paired_loads=None, contact_geometry=None, failure_evidence=None)`

| 指标 | 公式 / 规则 | 依据与适用条件 |
|---|---|---|
| 峰值载荷 | 同 UCS 符号/单位规则（`P` 为径向压缩载荷） | 单载荷计或双压板同符号平均 |
| 名义巴西劈裂应力 `nominal_brazilian_stress_pa` | `σt,nom = 2P / (π D t)`，P [N]、D [m]、t [m] | ISRM 巴西圆盘试验经典解：均质各向同性线弹性圆盘、两刚性平压板对径线加载、沿加载直径劈裂、忽略接触区局部应力。**不使用** UCS 的 `P/A0=4P/(πD²)` |
| 接触证据状态 `contact_status` | 区分 `NOT_DECLARED`（省略/`None`/空串，原因 `CONTACT_GEOMETRY_NOT_DECLARED`）、`UNKNOWN`（显式 `unknown`/`unspecified`/`not_reported`/`unreported`，原因 `CONTACT_GEOMETRY_UNKNOWN`）、`UNSUPPORTED`（其他非对径线接触，原因 `UNSUPPORTED_LOADING_CONTACT`）与 `CONFIRMED_DIAMETRAL_LINE`（`contact_geometry == "diametral_line"`） | 不默认接触证据已存在；未确认对径线加载时不做依赖该接触条件的名义换算（名义值与强度均为 `null`） |
| 经证据支持的劈裂强度 `brazilian_splitting_strength_pa` | 仅当接触状态为 `CONFIRMED_DIAMETRAL_LINE` 且 `failure_evidence == "splitting_along_loading_diameter"` 时取名义值并标 `ACCEPTED_WITH_FAILURE_EVIDENCE`；接触未确认或破坏证据未确认均为 `null`并分别给出原因 | 名义换算≠经破坏模式证据支持的强度；未确认破坏证据只报名义值，不报认可强度 |

## 3. 单位、通道与状态码

| 量 | 接受输入 | 换算 | 输出单位 |
|---|---|---|---|
| 载荷 | `N`/`kN`/`MN`（`load_unit` 或列名后缀） | 经 `units.conversion_factor` | N（原始值同时保留） |
| 位移/直径/高度/厚度 | `m`/`mm`/`um` | 同上 | m（面积 m²、应力 Pa；展示 MPa/GPa 由调用方换算） |
| 应变 | 长度/长度 | — | 1 |

`NOT_COMPUTED` 原因码：`NO_RECORDS`、`RECORD_LENGTH_MISMATCH`、`SIGN_CONVENTION_UNKNOWN`、`INVALID_COMPRESSION_SIGN`、`NON_FINITE_LOAD`、`LOAD_UNIT_MISSING`、`UNIT_UNKNOWN`/`UNIT_INCOMPATIBLE`、`INVALID_DIMENSION`、`DIMENSION_UNIT_MISSING`/`DIMENSION_UNIT_UNKNOWN`、`MISSING_DISPLACEMENT`、`NON_FINITE_DISPLACEMENT`、`DISPLACEMENT_UNIT_MISSING`、`MISSING_INITIAL_HEIGHT`、`PEAK_UNAVAILABLE`、`ZERO_PEAK_STRESS`、`FIT_INTERVAL_MISSING`、`INVALID_FIT_INTERVAL`、`INSUFFICIENT_FIT_POINTS`、`INSUFFICIENT_FAILURE_EVIDENCE`、`CONTACT_GEOMETRY_NOT_DECLARED`、`CONTACT_GEOMETRY_UNKNOWN`、`UNSUPPORTED_LOADING_CONTACT`。

通道对应：本模块输入为列/序列（`axial_load*`、`displacement*`、`initial_diameter*`、`initial_height*`、`thickness*`、`compression_sign`、`contact_geometry`、`failure_evidence`）；与 `channels.py` 的 `sample.axial_stress` / `sample.axial_strain` 语义一致。返回值不写入标准化 NPZ，也不改动 `CHANNEL_REGISTRY`；跨模块接线（requested_scope/可视化/采集）由 Codex 决定。

## 4. WB03 合成输入事前预期与复算

- `ucs_a.csv`：`axial_load_kN` → kN 可解析；峰值 `138.6 kN @ frame 7`；`D=50 mm` → `A0=0.001963495408493621 m²`；`σ_peak=70,588,400.36011742 Pa (70.588400 MPa)`；无初始高度列 → 应变/模量 `NOT_COMPUTED (MISSING_INITIAL_HEIGHT)`；峰值位移 `0.035 mm = 3.5e-05 m`；仅名义峰值。
- `ucs_b.csv`：`axial_load` 无单位后缀/元数据 → 单位缺失；原始峰值 `138.6 @ frame 7` 保留为 `peak_load_source_value`，`peak_load_N=null`、`peak_nominal_stress_pa=null (LOAD_UNIT_MISSING)`；面积仍由同文件 `initial_diameter_mm` 计算；模量 `NOT_COMPUTED (MISSING_INITIAL_HEIGHT)`；**不从 ucs_a 推定 kN**。
- 两份输入均 `SYNTHETIC`，局部 `specimen_id` 相同不用于跨文件合并；输出见 `wb03_independent_results.json`（由 `recompute_wb03.py` 生成，并与脚本内独立手算参考在 1e-6 相对容差内核对）。
- CC04-R1 复算：使用 `cc04-1.1` 重新独立处理两份 CSV，数值结果与 CC04 交付完全一致（`ucs_a.csv` 峰值 138.6 kN @ frame 7、应力 70,588,400.36011742 Pa、应变/模量缺失；`ucs_b.csv` 峰值原始 138.6、`LOAD_UNIT_MISSING`、峰值帧 7）；差异仅为新增的原始通道/合成载荷分列字段、`method_version` 与 `module_sha256` 变化。见 `output/claude-code/CC04-R1/20261223-072553/wb03_diff_vs_cc04.json`。

## 5. 最小补采需求（面向后续 T4a 真实复算；本轮 T4a 延期）

若要在真实 UCS/BTS Run 上复算上述指标，至少需要（全部显式单位）：

1. UCS：帧/循环序号；初始直径 D（或 2D 试样的宽度及明确是否仅报线载荷 N/m）；轴向位移或压板间距（同帧）与**初始试样高度 H0**；轴向载荷：单载荷计或上/下压板沿加载轴的力分量及压缩正负号约定（仅反力模长不足以定峰值方向，需核查 T0 旧数据是否只有模长）；采样间隔/帧间对应关系。
2. BTS：圆盘直径 D、厚度 t、对径线加载接触方式证据（两压板对径加载，而非弧形/分布加载）；峰值径向载荷及符号约定；试样初始几何：加载直径 D 位于圆盘盘面内，厚度 t 垂直盘面（沿试样轴向）测量，二者不可混用。
3. 破坏证据：沿加载直径劈裂的破坏模式记录（后处理观测、裂纹/键破坏事件通道及模式；事件通道为空不等于零破坏）；UCS 对应轴向劈裂/剪切带等观测。缺证据时只报名义值。
4. 拟合区间声明（默认 10%–50% 峰值）与数据采样密度，确保区间内 ≥3 点；采样过稀时不得外推模量。
5. 不得用合成数据填补缺失通道；缺失时按 `missing_inputs`/原因码记录并申请最小补采。

## 6. 未交付 / 依赖

- T4a 真实交付复算按 CC04 提示词延期（`NOT_RUN`）；WB04-B/WB04-B-R1 目录未被本轮读取或修改。
- C0 公共契约（`docs/trusted-modeling/contracts/`）仍缺失，本模块不定义跨模块公共契约，仅记录依赖。
- CC04-R1 外部复核内容：Codex 反例 8 项全部通过（`check_boundaries_after.log`），原 CC04 10 项、CC05 8 项与 CC04-R1 新增 6 项回归全部通过。
- `analysis/engine.py` 第 538–545 行带状均值的实现/说明差异属既有接线问题，仅登记，不在 CC04-R1 修改。
