# MaaSP

基于 **[MaaFramework](https://github.com/MaaXYZ/MaaFramework)**（Project Interface V2 + Python `AgentServer`）开发的《白银之城》（*Silver Palace*）PC 端日常自动化助手，开箱适配 **[MXU](https://github.com/MistEO/MXU)** 桌面界面。

> [!TIP]
> **🤖 AI Review & PR Agent 自动协作模式**：本 GitHub 仓库已部署独立的自动化 **Review & PR Agent**。如果你在使用中遇到识别问题、小 Bug 或想补充新功能，欢迎直接向 `main` 分支提交 PR —— Agent 会先在无执行沙箱中进行安全与业务红线审计，随后在隔离环境自动校验测试，小问题自动帮你补修，确认安全无误后尽快自动合并（高风险或重大架构变更由人工确认）。

> [!CAUTION]
> **免责与风险提示**：本项目为开源学习与个人辅助工具，与《白银之城》官方无任何关联。使用任何第三方自动化工具均可能违反游戏用户协议或触发账号风控，请自行评估并承担全部使用风险。

---

## 实机运行展示

### 1. MXU 全套日常运行成功结果
> 实机通过 MXU 完整执行「冷启动拉起游戏 → 历练清体力 → 领取邮件 → 活动签到 → 城市地产 → 城中漫游 → 侦探行令 → 返回大世界」，连续 2 遍 100% 全绿通过（`on_error` 为 0）。

![MXU 全套日常全部运行成功](docs/images/mxu-success.png)

### 2. MXU 主界面与「历练清体力」任务配置

![MXU 主界面配置](docs/images/mxu-config.png)

### 3. 历练清体力实机流程（自动战斗 · 追踪白色奖励信标 · 双倍结算）

| 自动战斗清怪（`10/10`） | 追踪白色信标并交互 `F 领取奖励` | 双倍奖励结算（`消耗 60 精力`） |
| :---: | :---: | :---: |
| ![历练自动战斗](docs/images/stamina-combat.png) | ![追踪奖励信标](docs/images/stamina-reward.png) | ![历练双倍结算](docs/images/stamina-settlement.png) |

---

## 功能清单与实测状态

| 模块 | 任务入口 | 说明 | 当前状态 |
| :--- | :--- | :--- | :---: |
| 🚀 启动游戏 (PC) | `LaunchGamePC` (pretask) | WMI 独立拉起官方启动器或客户端（支持多盘符与注册表自动发现），自动过热更新重启、标题页与小月卡；支持冷启动 / 托盘唤起 / 已在大世界 | ✅ 已实机验证 |
| ⚔️ 历练清体力 | `SP_ClaimStamina` | 覆盖 `F2 → 历练` 下三大分类共 **16 个** 30 精力本：**日常筹备**（经验/盎司/武器）、**手法积累**（6 种角色技能材料）、**潜质探索**（7 种角色突破材料）；自动锁标检测 6 档最高已解锁难度、自动战斗、平滑追踪奖励信标（含越障与重传自愈）、支持 `x2` 双倍与「再来一次」循环；精力 `< 30` 或传送点未解锁自动安全跳过 | ✅ 已满体力实机验证 |
| 📬 领取邮件 | `SP_ClaimMail` | 进入邮箱点击「领取全部」并清理弹窗 | ✅ 已实机验证 |
| 🎉 活动签到 | `SP_ClaimEvents` | 检查「十四日推演」与「开幕签到」，识别 `待领取` 并自动等待角色/坐骑获得过场，严格跳过「明日可领 / 待签到」 | ✅ 已实机验证 |
| 🏛️ 城市地产（普通收益） | `SP_ClaimEstate` | 仅领取左上角当前可领取收益，不触碰购买 / 升级按钮 | ✅ 已实机验证 |
| 🏛️ 地产协助派遣 / 阶段计划 | `SP_Estate_AssistDispatch_Entry` 等 | OCR 优先版骨架，默认关闭，面向高进度账号按需开启 | 🧪 待实机校准 |
| 📋 城中漫游（待办事项） | `SP_ClaimTodo` | `F2 → 城中漫游` 领取已完成活跃任务与 20/40/60/80/100 档位奖励 | ✅ 已实机验证 |
| 🎖️ 侦探行令 | `SP_ClaimPass` | 一键收取纪事经验 + 领取行录免费档（严禁触碰付费解锁 / 买等级） | ✅ 已实机验证 |
| 🏠 返回大世界 | `SP_EnsureMainWorld` | 清理残留弹窗并安全回退至大世界主界面 | ✅ 已实机验证 |
| ❌ 关闭游戏 (PC) | `SP_CloseGame` | 通过 Win32 `WM_CLOSE` 优雅退出 PC 客户端（可选顺带关闭官方启动器，默认关闭，定时托管可开启） | ✅ 已实机验证 |

---

## 安全红线设计

- **只消耗自然精力**：绝不点击体力栏 `+` 按钮、绝不购买体力、绝不使用精力恢复药剂或消耗品；若意外弹出补充/购买弹窗，立即取消并安全退出。
- **绝不触碰付费与抽卡**：侦探行令仅操作底部黑色「一键收取」；城市地产绝不购买或升级地产。
- **防卡死与自动脱困**：副本传送点未解锁（仅显示「追踪」无「快速移动」）立即回退或切换至下一个已解锁资源本，绝不死循环；战后寻路遇栏杆/花坛阻挡自动触发跳跃与侧移绕行脱困；所有键鼠输入均有 `finally` 释放保护。

---

## MXU 快速上手

### 环境要求
- Windows 10 / 11（64 位），以**管理员权限**运行 MXU（与游戏客户端权限保持一致）。
- 《白银之城》简体中文 PC 客户端，建议 **16:9 分辨率**（实机测试：`2048×1152` / `1920×1080`，已兼容常见 16:10 屏幕）与默认键位。
- **普通用户**：直接前往 [GitHub Releases](https://github.com/YXHXianYu/MaaSP/releases) 或 [Mirror酱（国内高速下载）](https://mirrorchyan.com/zh/projects?rid=MaaSP) 下载 `MaaSP-win-x86_64-v*.zip` 绿色便携包（内置 MXU、独立 Python 3.12 运行时与 OCR 模型），解压到无中文路径后右键管理员运行 `MaaSP.exe` 即可。`v1.0.0-beta.1` 及以上版本支持客户端内一键自动更新（无 CDK 自动回退 GitHub 下载，有 Mirror酱 CDK 享高速增量更新），并可在设置中开启「关闭时最小化到托盘」后台常驻。
- **源码开发**：Python 3.12 + 虚拟环境 `.venv`（执行 `pip install -r requirements-dev.txt`），并在 `assets/resource/model/ocr/` 放置 MaaFramework 官方 `ppocr_v6-small` OCR 模型。

### 运行步骤
1. 将最新配置与资源同步至本地 `mxu/` 目录：
   ```powershell
   pwsh -NoProfile -ExecutionPolicy Bypass -File tools/sync_mxu.ps1
   ```
2. 以管理员权限运行 `mxu/MaaSP.exe`。
3. 右侧控制器选择 **「电脑端 · 前台（稳定推荐）」**（支持冷启动与历练自动战斗）。
4. 在顶部预设选择 **「全套日常」**（或「快速收菜」/「全自动托管」），按需调整目标副本与精力上限，点击 **「开始任务」** 即可。

### 开发与校验命令
```powershell
# Schema 校验（interface.json 与全部 pipeline）
.\.venv\Scripts\python.exe tools/validate_schema.py --schema-dir deps/tools

# 资源包加载校验
.\.venv\Scripts\python.exe tools/check_resource.py assets/resource
```

### 更多文档
- 用户常见问题：[docs/user/faq.md](docs/user/faq.md)
- 项目架构与发版流程：[docs/develop/architecture.md](docs/develop/architecture.md) · [docs/develop/release.md](docs/develop/release.md)
- AI Agent 分层开发指南：[AGENTS.md](AGENTS.md)

---

## 鸣谢与参考

- [MaaFramework](https://github.com/MaaXYZ/MaaFramework) — 强大的跨平台图像识别与自动化核心框架
- [MXU](https://github.com/MistEO/MXU) — 现代化的 MaaFramework 桌面前端
- [MaaEnd](https://github.com/MaaEnd/MaaEnd) — 参考其 Project Interface V2、`pretask` 启动架构与校验工程实践
- `ok-sp` — 仅作洁净室（clean-room）游戏交互流程与防呆思路参考，本仓库所有代码与素材均为自主编写与本机采集

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
