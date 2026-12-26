# PFC Scientific Research Agent 1.2.6
## 完整测试与 WorkBuddy 本地部署验收报告

- 日期：2026-12-04
- 本地候选提交：`ed652b7 fix: close P1-P4 workflow continuity gaps`
- 插件版本：`1.2.6`
- 安装目标：`C:\Users\L\.workbuddy\plugins\marketplaces\workbuddy-plugins-local\pfc-scientific-research-agent`
- 安装方式：仓库 `install.ps1 -Host workbuddy -Force`

## 一、结论

1. `1.2.6` 的源码测试、构建、分发清单和 Host 安装准备全部通过。
2. WorkBuddy 本地插件文件已从 `1.2.5` 覆盖为 `1.2.6`，安装登记、启用状态、MCP 绑定和三类 Hook 均通过验证。
3. `plugin_status.py doctor` 返回 `installation_ready=true`、`status=PASS`。
4. 额外的 `final_audit.py` 仍返回 `FAIL`，原因是 WorkBuddy 合并安装保留了旧开发目录，并且当前 4 个 Gateway 进程仍加载旧的 `1.2.4` 缓存。该结果不能解释为 1.2.6 文件缺失或损坏，但在重启 WorkBuddy 并复核前，不能把“运行态完全升级”标记为 PASS。
5. 本报告只证明插件、工程和安装链，不把真实 PFC 科研结论升级为已验证。科学验证仍为 `NOT_VERIFIED`。

## 二、需要测试的内容

与仓库 CI 对齐的必需门禁如下：

| 门禁 | 目的 |
|---|---|
| 分发清单校验 | 确认源码树、提交清单和实际构建文件逐文件一致 |
| 根测试集 | 覆盖 Gateway、工作流、授权、Hook、安装器、拓扑和版本契约 |
| Headless 测试集 | 覆盖 PFC 执行、证据、生命周期、连接与数据交付 |
| Research Evidence 测试集 | 覆盖校准记录、图表变体与去重契约 |
| 部署边界审计 | 确认本地插件、便携 Skill 与 Hosted API 边界 |
| 行为场景契约 | 确认五个 Skill 都有正负场景覆盖 |
| 插件构建 | 生成 1.2.6 可分发包 |
| 分发包验证 | 验证构建树与提交、内置清单一致 |

安装后还需要检查：

- 官方清单与 WorkBuddy 清单版本一致；
- WorkBuddy 安装登记、市场登记和启用状态一致；
- `.venv`、依赖和 `uvx` 可执行；
- `pfc-expert` MCP 指向已安装的 1.2.6 Gateway；
- SessionStart、UserPromptSubmit、Stop Hook 均可执行；
- 安装清单的声明 SHA-256 与实际树一致；
- 已安装树最终审计；
- 当前运行进程是否已加载新版本。

## 三、测试结果

### 3.1 Python 3.15 本地完整门禁

| 项目 | 结果 |
|---|---|
| 分发清单 | PASS，691 个文件，无缺失、额外或哈希差异 |
| 根测试 | PASS，155 项 |
| Headless 测试 | PASS，28 项 |
| Research Evidence 测试 | PASS，3 项 |
| 部署边界审计 | PASS |
| 行为场景契约 | PASS，5 个 Skill、30 个场景、每个 3 正 3 负 |
| 插件构建 | PASS，691 个文件 |
| 分发包验证 | PASS |
| 构建总 SHA-256 | `sha256:769fbbdd01633f7af9769c0ef15558332964fb2c1a7277d9b97ad35ec071c6ef` |

### 3.2 Python 3.12 复验

使用一次性 Python `3.12.13` 环境复验：

- 根测试：155 项 PASS；
- Headless 测试：28 项 PASS；
- Research Evidence 测试：3 项 PASS；
- 分发清单：PASS。

本机没有 Python 3.11，也没有 Linux 执行环境，因此本报告不声称本地已覆盖完整的 3.11/3.12 × Windows/Ubuntu CI 矩阵。跨平台矩阵仍需 GitHub Actions。

## 四、WorkBuddy 安装结果

| 检查项 | 结果 |
|---|---|
| `plugin.json` | `1.2.6` |
| `.workbuddy-plugin/plugin.json` | `1.2.6` |
| WorkBuddy 安装登记 | `1.2.6`，已启用 |
| 本地市场登记 | `1.2.6` |
| 安装状态 | PASS |
| 变更文件数 | 42 |
| 安装清单 | PASS，2140 个文件 |
| 安装清单 SHA-256 | `sha256:dff5ec04aa092573394fa60e14257cba1af5aad11289d2d88a337246c9e3b236` |
| 包清单 SHA-256 | `sha256:6b6a889b7890aa346a4415e5369237a1d1defe5f9c2b6d0d90259e46a63689e8` |
| MCP Server | `pfc-expert` |
| MCP 启动脚本 | 已安装目录下的 `scripts/start_gateway.py` |
| Hook | SessionStart、UserPromptSubmit、Stop 全部 PASS |
| `doctor` | PASS，`installation_ready=true` |
| 第二 Host 冒烟 | PASS，5 个 Skill、26 个实时工具 |

安装前差异已备份：

```text
C:\Users\L\.workbuddy\plugin-backups\pfc-scientific-research-agent\20261204T143156Z
```

## 五、仍为 FAIL / NOT_VERIFIED 的项目

### 5.1 已安装树最终审计

`final_audit.py --installed <target> --host workbuddy` 当前仍为 `FAIL`：

- `official_install=PASS`
- `doctor=PASS`
- `build_manifest=PASS`
- `install_manifest=PASS`
- `second_host=PASS`
- `installed_tree=FAIL`

`installed_tree` 有 20 个额外文件被列出，主要是合并安装保留的旧开发目录，例如 `.github/`、`acceptance/`、`dist/`、`.gitignore` 和贡献指南。它们不是 1.2.6 包内缺失或变更文件，但严格树一致性审计不会忽略它们。

### 5.2 当前运行中的 Gateway

安装后检测到 4 个既有 Gateway 进程仍从旧缓存加载：

```text
C:\Users\L\.codex\plugins\cache\pfc-local\pfc-scientific-research-agent\1.2.4\scripts\pfc_gateway.py
```

新安装的 `mcp.json` 已指向 1.2.6 安装目录，因此这些进程属于安装前启动的旧会话。必须重启 WorkBuddy 或启动新 Agent 会话，才能实际加载 1.2.6。

### 5.3 非代码验收

以下项目本次没有作为部署 PASS 的依据：

- 真实 PFC 数值重跑与科学有效性：`NOT_VERIFIED`
- Viewer 全量浏览器验收：`NOT_VERIFIED`
- Linux 和 Python 3.11 本地运行：`NOT_VERIFIED`
- GitHub 远端同步：本地 `1.2.6` 提交仍未推送

## 六、后续动作

1. 重启 WorkBuddy 或新建 Agent 会话。
2. 确认新 Gateway 命令来自 1.2.6 安装目录，而不是 `1.2.4` 缓存。
3. 重新执行已安装树 `doctor` 和 `final_audit.py`。
4. 如要求 `final_audit` 的严格 tree diff 为 PASS，需要在不删除主机运行数据的前提下清理合并目录中的旧开发文件，或改用干净目标目录安装。
