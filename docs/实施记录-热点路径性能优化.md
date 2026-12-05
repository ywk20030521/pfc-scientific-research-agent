# 实施记录：热点路径性能优化

**日期：** 2026-12-05  
**分支：** `fix/performance-hot-paths`  
**范围：** 完整性密钥缓存、JSON 响应瘦身、分析遍历向量化、回执归档与 history 截断。  
**约束：** 不改变签名记录内容、不改变证据重读语义、不改变正式操作的信任门槛。

## 1. 完整性密钥缓存

`workflow_integrity._load_key()` 原先在每次 `sign_record` / `verify_record` 时执行
`mkdir`、`is_file`、`read_bytes`、`chmod`。一次工具调用会验签多次，Stop Hook 还会扫描全部回执。

改为按 `(路径, st_ino, st_mtime_ns, st_size)` 缓存密钥；密钥文件被替换、轮换或改变大小后自动重读。
缓存上限 8 条，按路径与文件元数据区分，测试进程内切换 `PFC_WORKFLOW_INTEGRITY_KEY_FILE` 不会串用。

实测（500 个已关闭回执）：

| 场景 | 耗时 |
|---|---|
| 优化前 `pending()` | 5501 ms |
| 仅缓存密钥 | 132 ms |
| 缓存 + 回执归档 | 2 ms |

## 2. JSON 响应瘦身

Gateway 原先：

- `_write_message` 使用 `ensure_ascii=True`；
- `tools/call` 的 `text` 再使用 `ensure_ascii=True, indent=2`；
- 同一份完整结果同时放入 `text` 和 `structuredContent`。

中文被转义为 `\uXXXX`，实测放大 5.76 倍；`indent=2` 再放大 2.03 倍。

现在：

- 启动时 `sys.stdout.reconfigure(encoding="utf-8")`；
- 内外层均使用 `ensure_ascii=False`、`separators=(",", ":")`；
- `text` 保留紧凑 JSON，兼容只读文本的宿主。

响应中的 `workflow.history` 只保留最近 20 条，并附 `history_total` 与
`history_truncated`。完整历史仍在签名记录与 JSONL 审计中，不丢失证据。

实测（400 次对象绑定后的单次 workflow 载荷）：

| 形式 | 大小 |
|---|---|
| 旧格式（ASCII + indent） | 98.7 KiB |
| 新格式（UTF-8 紧凑） | 73.4 KiB |
| 新格式 + history 尾部 20 条 | 4.8 KiB |

## 3. 分析遍历向量化

`analysis/engine.py` 原先在逐行循环中 `np.append`，并按实体建立 Python 字典分组。

改为：

- `np.unique(..., return_index=True, return_inverse=True)` 取每个实体的首次观测；
- `_group_by_frame` 用稳定排序与 `bincount` 切分帧；
- `np.lexsort` 按实体、帧、原始行号排序，相邻行比较得到速度与加速度；
- 每帧速度/加速度统计直接分组，不再逐行追加。

参考数据 `confined_break_6k/case_17`（121,201 行、19 帧）：

| 函数 | 优化前 | 优化后 |
|---|---|---|
| 位置历史 | 558 ms | 10 ms |
| 速度 | 394 ms | 21 ms |
| 加速度 | 578 ms | 同量级下降 |
| 三者合计（含参考实现对照） | 1574 ms | 37 ms |

数值一致性：与旧实现逐元素 `allclose`，`maxdiff = 0.0`，NaN 位置一致。

## 4. 回执归档

已完成回执从 `operations/<project>/` 移入 `operations/<project>/closed/`，
`pending()` 只扫描开放目录。崩溃安全不依赖移动：写签后崩溃留下的已完成回执会在下次扫描时归档；
真正未完成的回执仍留在开放目录并继续阻断操作。

`PARTIAL` 与 `EXECUTED_UNRECORDED` 仍视为待对账，不会被归档。
对已关闭回执再次执行 `reconcile` 返回 `OPERATION_RECEIPT_NOT_PENDING`，而不是找不到。

## 5. 测试

新增：

- `tests/test_performance_hot_paths.py`：密钥缓存与轮换、历史截断、UTF-8 紧凑响应、回执归档与遗留回执迁移。
- `tests/test_analysis_traversal.py`：与旧算法逐元素对照，覆盖实体中途出现、同帧重复观测、单次观测无速度。

全量测试通过后重新生成 `build_manifest.json`。
