# MaaSP

基于 **[MaaFramework](https://github.com/MaaXYZ/MaaFramework)** 开发的《白银之城》（*Silver Palace*）PC 端日常自动化助手，开箱适配 **[MXU](https://github.com/MistEO/MXU)** 桌面界面。

> 🟢 维护者本人 [@YXHXianYu](https://github.com/YXHXianYu) 目前每天 **06:30** 使用 MaaSP 定时自启动，完成全套日常后自动关闭，稳定运行中...

<!-- 暂已停用 Review & PR Agent，后续重新启用时取消注释即可
> [!TIP]
> **🤖 AI Review & PR Agent 自动协作模式**：本 GitHub 仓库已部署独立的自动化 **Review & PR Agent**。如果你在使用中遇到识别问题、小 Bug 或想补充新功能，欢迎直接向 `main` 分支提交 PR —— Agent 会自动进行 Code Review 并评估是否可以直接合并。此外，你可以选择是否同意 Review Agent 自动修复发现的问题。在 Agent 确认安全无误后，会尽快自动合并（高风险或重大架构变更需要由人工确认）。
-->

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

| 模块 | 当前状态 |
| :--- | :---: |
| 🚀 启动游戏 (PC) | ✅ 已实机验证 |
| ⚔️ 历练清体力 | ✅ 已满体力实机验证 |
| ☕ 空闲行程（咖啡工坊防溢出） | ✅ 已实机验证 |
| 📬 领取邮件 | ✅ 已实机验证 |
| 🎉 活动签到 | ✅ 已实机验证 |
| 🏛️ 城市地产（普通收益 / 协助一键续派） | ✅ 已实机验证 |
| 🏛️ 地产阶段计划 | 🧪 待实机校准 |
| 🎁 自动送礼（背包扫描 / 银河商港补买 / 事务所送礼） | ✅ 已实机验证 |
| 📋 城中漫游（待办事项） | ✅ 已实机验证 |
| 🎖️ 侦探行令 | ✅ 已实机验证 |
| 🏠 返回大世界 | ✅ 已实机验证 |
| ❌ 关闭游戏 (PC) | ✅ 已实机验证 |

---

## 安全红线设计

- **只消耗自然精力与自然空闲行程**：绝不点击体力/空闲行程栏 `+` 按钮、绝不购买体力、绝不使用恢复药剂或消耗品；若意外弹出补充/购买弹窗，立即取消并安全退出。空闲行程支持自定义保留上限（默认 `≤ 240` 防溢出），余额未超上限时秒跳，结算扣费按钮每次仅点一次并二次核对账单。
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
- [sp-auto-coffee](https://github.com/Qian0318/sp-auto-coffee)（MIT License）— 咖啡工坊（`agent/coffee/`）的 SIFT 订单配方匹配、火候控制与牛奶打发核心算法参考及改编（详见 [agent/coffee/SP_AUTO_COFFEE_LICENSE](agent/coffee/SP_AUTO_COFFEE_LICENSE)）；图像模板全部由本机实机重新采集
- `ok-sp` — 仅作洁净室（clean-room）游戏交互流程与防呆思路参考，本仓库未复制其代码或 `.npz` 素材

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
