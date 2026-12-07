# PFC 6.0 C++ FISH Intrinsic 插件技术报告

> 用编译期 DLL 替换 FISH 解释型内循环：组构张量计算的实测加速与工程化落地

**版本**：v1.0　|　**日期**：2026-12-04　|　**平台**：PFC 2D / 3D 6.0 · Windows x64 · MSVC　|　**主题**：数值模拟性能工程

---

## 目录

1. [摘要与结论](#1-摘要与结论)
2. [性能瓶颈机理](#2-性能瓶颈机理)
3. [技术方案](#3-技术方案)
4. [实测与验证](#4-实测与验证)
5. [实施步骤](#5-实施步骤工程化流程)
6. [能力边界](#6-能力边界)
7. [适用性与选型](#7-适用性与选型判据)
8. [风险与复现](#8-风险与复现)
9. [附录：参考](#9-附录参考资料)

---

## 1 摘要与结论

PFC 的 FISH 语言擅长流程调度，但不适合承载对上万元素逐条执行的重循环。PFC 6.0 提供 **C++ FISH intrinsic 插件**机制：将 C++ 编译为 DLL 并注册为 FISH 函数，由 FISH 单次调用触发编译后的机器码完成整段遍历。实测表明，在约 3.5 万活动接触的二维试样上，组构张量单趟计算由 146.3 ms 降至 4.19 ms，**加速 34.9 倍**，且 A、φ、N 三项结果逐点零差异。

**关键指标**

| 指标 | 数值 |
|---|---|
| 聚合加速倍数 | **34.9×** |
| FISH 单趟（35k 接触） | 146.3 ms |
| C++ 单趟（35k 接触） | 4.19 ms |
| A / φ / N 最大偏差 | 0 |

### 核心结论

- **不是替代，是分工。** C++ 插件不重写整个脚本，只替换最热的一层内循环；数据仍在 PFC 中，流程仍在 FISH 中，结果由 DLL 返回。
- **正确性等价。** 同一公式、同一批活动接触，两种实现输出完全一致，差异为 0，说明加速不牺牲精度。
- **收益随规模放大。** 26 次采样总耗时由 3804 ms 降至 109 ms，差距在长时间加载、多次采样的算例中直接反映为墙钟时间节省。
- **门槛可控。** 官方模板 + 三个脚本（生成 / 编译 / 验证）即可工程化，2D 与 3D 均已实机跑通。

---

## 2 性能瓶颈机理

FISH 是**解释执行**语言。在 `loop foreach` 的每一圈中，`contact.normal(c)`、`comp.x(...)`、数组下标访问都要经历一次名字查找与参数类型转换。单次开销很小，但乘以数万至数十万次迭代后即成为主导成本。

这属于解释器的**固有成本**，而非脚本写法问题。据此可明确语言定位：

| 角色 | 擅长 | 不擅长 |
|---|---|---|
| **FISH（调度员）** | 读参数、加边界、控制加载、注册监测、流程编排 | 对 3 万个接触逐个做十几次浮点运算 |
| **C++（外包工人）** | 对大量元素执行同一套运算的紧密内循环 | 高层流程控制与交互式调参 |

形象地说：FISH 把「这一批接触的组构张量算一下」交出去，C++ 算完把三个数带回来。

---

## 3 技术方案

### 3.1 机制概览

编写 DLL 实现 `IFishLibrary` 接口，通过 `program load function` 加载；加载后 DLL 注册的函数成为 FISH 中的普通函数（如 `myfish.fabric`）。FISH 仅发起一次调用，整段遍历在编译后的机器码中完成。

### 3.2 必须导出的四个函数

DLL 需导出 `getName`、`getMajorVersion`、`getMinorVersion`、`createInstance`；真正决定「FISH 里叫什么名字」的是 `createIntrinsics`：

```cpp
// 注册 myfish.fabric：无参数，返回三浮点向量，只读
QStringList createIntrinsics(IFish *fish) {
    fish->registerLibrary(
        new FishMyfish(FabricFunction, "myfish.fabric", 0, "v3flt", true));
    return {};
}
```

其中 `"v3flt"` 声明返回三浮点向量；`get()` 在函数位于等号右侧时调用，`set()` 在左侧时调用，算法主体写在 `get()` 的 `switch` 分支内。

### 3.3 核心遍历循环

```cpp
IModuleBall *m = prog->findInterface<IModuleBall>();
const IContainerContact *cc = m->getIContainerBallBallContact();
double fxx = 0, fyy = 0, fxy = 0;
quint64 nn = 0;
for (ICIterator<IContact> it(cc->getIContainer()); !it.atEnd(); ++it) {
    if (!it->getActive()) continue;      // 关键：只统计活动接触
    DVect n = it->getNormal();
    double sx = -n.y(), sy = n.x();      // 走向向量 s=(-ny, nx)
    fxx += sx*sx; fyy += sy*sy; fxy += sx*sy; ++nn;
}
*p = DVect3(A, phi, double(nn));
```

> **易错点：** `getActive()` 过滤不可省。FISH 的 `contact.list('ball-ball')` 仅返回活动接触，而 C++ 容器同时包含非活动接触；不过滤会导致接触数 N 偏大、各向异性 A 偏移，两种实现结果不再一致。

### 3.4 FISH 侧调用与对照实现

```fish
; C++ 版取值
local v = myfish.fabric
local A   = comp.x(v)
local phi = comp.y(v)
local N   = comp.z(v)

; FISH 版算法（结构几乎一致，区别只在解释器 vs 机器码）
loop foreach local c contact.list('ball-ball')
    local n = contact.normal(c)
    local sx = -comp.y(n)
    local sy =  comp.x(n)
    fxx = fxx + sx*sx; fyy = fyy + sy*sy; fxy = fxy + sx*sy; nn = nn + 1
endloop
```

---

## 4 实测与验证

### 4.1 测试对象与算法

采用 Oda 组构张量描述接触网络取向。二维中对每个接触法向 n=(nx,ny) 取走向向量 s=(−ny, nx)：

| 量 | 定义 | 物理含义 |
|---|---|---|
| F_ij | 平均(s_i·s_j) | 接触取向二阶张量 |
| A | (λ₁−λ₂)/(λ₁+λ₂) | 越接近 0 越各向同性，越接近 1 越定向 |
| φ | 主走向角 | 优势接触方向 |

### 4.2 模型与加载方案

- 二维盒式试样：18,725 个球，约 35,000 个活动 ball-ball 接触；
- 顶板分 25 级下压，每级 20 µm，每级后运行 200 cycle 松弛；
- 总竖向应变 0.5%，共 26 个采样点；
- 每个采样点分别用 FISH 与 C++ 各算一遍，均只遍历活动 ball-ball 接触。

### 4.3 性能对比

| 指标 | FISH | C++ intrinsic |
|---|---|---|
| 单趟耗时（35k 接触） | 146.3 ms | 4.19 ms |
| 26 次采样总耗时 | 3804 ms | 109 ms |
| 加速倍数 | — | **34.9×** |
| 最大 \|A 差异\| | 0 | 0 |
| 最大 \|φ 差异\| | 0 | 0 |
| 接触数 N | 逐点相同 | 逐点相同 |

### 4.4 结论解读

A 与 φ 随轴向应变的演化曲线，两种实现完全重合（橙色空心圆为 FISH，蓝色实线为 C++）。本报告比较的是「算得快不快」，正确性由 A、φ、N 的逐点零差异单独回答。

> **适用边界提示：** 该组加载为加速的分步位移，仅用于让接触网络在可接受时间内演化，非力学强度研究。A 绝对值很小（0.0024–0.0041），φ 对微小各向异性高度敏感，**不应据此组曲线下物理结论**。

---

## 5 实施步骤（工程化流程）

官方安装目录提供模板 `pluginfiles/templatefiles/function.zip`，含 `IFishLibrary` 骨架、四个必导出函数与 ball/contact 遍历示例。整套流程已封装为 `pfc-fish-cpp` 技能的三条命令：

| 步骤 | 命令 | 说明 |
|---|---|---|
| 1 生成工程 | `python gen_fish_plugin.py --name myfish --out D:/dev` | 复制模板、替换工程名 / 类名 / DLL 命名，产出 .h / .cpp / .vcxproj |
| 2 编译 DLL | `python build_fish_plugin.py --proj myfish.vcxproj --cfg Release2D` | 自动定位 MSBuild、SDK、Qt，分别编 2D / 3D |
| 3 验证 | `python verify_fish_plugin.py --name myfish --dll … --dim 2d` | 建最小算例 → PFC 无头运行 → 日志验收 |
| 4 实算例使用 | `model configure plugins` + `program load function '…dll'` | 之后 `myfish.fabric` 即普通 FISH 函数 |

**编译配置与产物**

| 配置项 | 产物 |
|---|---|
| `--cfg Release2D` | `x64/Release2D/functionmyfish2d006.dll`（PFC2D） |
| `--cfg Release` | `x64/Release/functionmyfish006.dll`（PFC3D） |

### 关键注意事项

- **源码必须纯 ASCII**，注释用英文。MSVC 按系统代码页解析中文注释时可能吞掉下一行。
- **2D 与 3D 的 DLL 不能混用。**
- `model configure plugins` 不可省；否则加载不报错，首次调用才报「Must be configured for C++ plugins」。
- 在已有 `.sav` 上续算：**先 `load`，再 `restore`**；若 `.sav` 本身未开 plugins，restore 后需再次执行 `model configure plugins`。
- 验收标志：日志出现 `function plugin myfish loaded` 与 `CHECK fabric A=`。

---

## 6 能力边界

拿到 `IProgram` 后可访问 PFC 元素接口，插件能力远超纯数学计算：

| 对象 | C++ 可执行操作 |
|---|---|
| 球 ball | 读写位置、速度、角速度、位移、朝向、半径、密度、fix、外力、接触力；可新建球 |
| 接触 contact | 遍历全部 / 活动接触；读法向力、切向力、gap、模型名；可换模型、改属性、设力 |
| 墙 wall | 创建、删除、移动、设速度、设朝向、整套 servo |
| clump / pebble | 遍历、读接触与能量、整体缩放 / 旋转 |
| 分组 / 测量圆 | 读写 group、FISH extra；读应力、孔隙率、配位数 |

> **两处缺口：** 删除球没有直接 C++ 接口，需发 `ball delete` 命令；逐 cycle 自动回调无注册入口，仍须用 FISH `fish callback` 转调 C++。

---

## 7 适用性与选型判据

| 适用场景 | 不适用场景 |
|---|---|
| 几万个接触 / 颗粒的重复统计 | 每接触、每 cycle 的本构计算（应使用 UDM） |
| 每次存盘都要算的组构、配位数、损伤 | 逐 cycle 自动回调（用 FISH callback 调 C++） |
| FISH 缺失的算法：KD-tree、并查集、SVD、图算法 | 几千个元素的小模型（编译调试不划算） |
| — | 批量改球 / 墙 / 分组、复杂加载控制（用 FISH 更合适） |
| — | 需要跨 PFC 版本分发的工具 |

> **一条简单判据：** 如果一段 FISH 循环要跑很多次，且每次都要遍历上万个元素，就值得搬到 C++。

---

## 8 风险与复现

- **正确性风险**——活动接触过滤遗漏、2D/3D DLL 误用、plugins 未配置，均会导致结果偏移或运行期报错；由 verify 脚本与日志检查兜底。
- **编码风险**——非 ASCII 注释在 MSVC 下可能破坏相邻代码行，须强制英文注释。
- **可复现性**——模板内置组构张量与性能基准示例，可直接替换为自定义统计量；基准数据见 `fabric_benchmark.csv`，加载脚本见 `fabric_evolve_box.dat`。
- **版本依赖**——机制依赖 PFC 6.0 的 `IFishLibrary` / `program load function` 接口，跨版本分发需重新编译验证。

---

## 9 附录：参考资料

- PFC 6.0 文档：**C++ FISH Intrinsic Plug-ins**（`program load function`、`IFishLibrary`）。
- 实测工程与基准：`_archive/fish-cpp-plugin-test`（含 `fabric_evolve_box.dat`、`fabric_benchmark.csv`）。
- 技能：`~/.claude/skills/pfc-fish-cpp`（生成 / 编译 / 验证三脚本）。
- 原始素材：VibePFC 社区文章《FISH 太慢？用 C++ 封装它，35k 接触快 35 倍》。

---

*技术报告 · PFC 6.0 C++ FISH Intrinsic 插件 · 数据均来自原文实测*
