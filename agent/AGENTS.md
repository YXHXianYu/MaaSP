# AGENTS.md — `agent/`

本目录存放 MaaSP 的 **Python 扩展逻辑**（PreTask 前置启动器与 `AgentServer` 自定义动作）。

## 文件地图

| 文件 / 目录 | 运行阶段 | 核心职责 |
| :--- | :--- | :--- |
| `pretask_launch.py` | MXU PreTask（连接窗口前） | WMI 脱离拉起启动器/客户端、自动发现安装路径（失效自动回退）、热更新重启、前台过标题页与小月卡 |
| `main.py` | `AgentServer` 入口 | 注册 `sp_stamina`、`sp_coffee`、`sp_gift` 与 `sp_close` 自定义动作并启动 `AgentServer` |
| `stamina/` | `SP_StaminaDailyPrep` | 模块化清体力包：`catalog.py`（4 大类 24 本目录）、`session.py`（视觉/安全守卫）、`navigation.py`（导航/选难）、`flash_detector.py`（高频视觉黄光化解/红光闪避检测）、`hp_monitor.py`（0.5s 后台血条采样与防反免伤复核）、`combat.py`（可抢占战斗/动态信标转向/结算）、`action.py`（主编排） |
| `sp_stamina.py` | 兼容门面 | 重导出 `stamina/`，保证 `import sp_stamina` 与打包自检无缝兼容 |
| `coffee/` | `SP_CoffeeIdleClear` | 模块化咖啡工坊空闲行程防溢出包：`config.py`（720p 布局与安全红线）、`engine.py`（SIFT+HSV 配方匹配与 Step 3/4 实时控制，改编自 MIT `sp-auto-coffee`）、`navigation.py`（城中动向查余额/传送/选模式）、`settlement.py`（保留上限份额计算与安全单次领奖）、`action.py`（主编排） |
| `sp_coffee.py` | 兼容门面 | 重导出 `coffee/`，注册 `SP_CoffeeIdleClear` |
| `gift/` | `SP_GiftDailySend` | 模块化自动买礼与送礼包：`config.py`（18 种礼物目录、14 位角色内置喜好缓存与三阶段配额规划）、`vision.py`（18 模板暗底匹配、背包库存/送礼指南/事务所红心礼物栏解析）、`session.py`（背包扫描、银河商港统一补买与事务所一键传送批量送礼）、`action.py`（主编排） |
| `sp_gift.py` | 兼容门面 | 重导出 `gift/`，注册 `SP_GiftDailySend` |
| `sp_close.py` | `SP_CloseGamePC` | 通过 Win32 `WM_CLOSE` 优雅退出客户端（验证 PID 退出，可选顺带关闭官方启动器） |
| `win32_utils.py` | 共享底座 | 64 位安全 `ctypes` 窗口/进程查找、前台激活、`SendInput` 键鼠输入与无黑框 `taskkill` |
| `log_utils.py` | 共享日志 | 统一 Python `logging` 输出格式 `[MaaSP.<module> HH:MM:SS]` |

## 必守规则与工程约束

1. **进程脱离（Windows Job Object 坑）**：
   - 拉起启动器或游戏客户端必须使用 WMI `Win32_Process.Create`（挂在 `WmiPrvSE.exe` 下），避免 PreTask 退出时连带杀掉游戏进程。
2. **前台控制与输入释放保护**：
   - 标题页/热更新弹窗点击、历练自动战斗与寻路必须使用前台 `Seize` 模式（游戏会忽略部分 `PostMessage` 后台点击）。
   - 所有持续按键/鼠标按住逻辑（`W`/`A`/`D`、鼠标移动/左键）必须包在 `try ... finally` 中释放，防止异常中断导致卡键。
3. **16:10 与原生宽高比保护**：
   - `sp_stamina.py` 处理截图时保持短边 720 的原生宽度（如 `1152×720` 或 `1280×720`），**禁止强制拉伸为 `1280×720`**；地图中心标记等相对坐标按当前图像 `W // 2` 计算。
4. **历练安全红线（严禁破坏）**：
   - 严禁点击右上角体力栏 `+` 区域（`x >= 1000, y <= 65`）；检测到体力补充/购买弹窗必须立即取消退出。
   - 精力 `< 30` 或副本仅显示「追踪」（无「快速移动」）时立即安全跳过或回退，严禁死循环。
   - 战后信标追踪保留临界阻尼偏航控制（防左右摆动）与最多 1 次重传自愈，避免卡死在场地角落/障碍物处。
5. **路径自动发现与优雅关闭**：
   - `pretask_launch.py` 的 `auto_find_exe()` 依次查 MXU 历史配置、Windows 卸载注册表与常见盘符目录，保持零硬编码本机路径。
   - 不要改回 ESC 电源图标退出（游戏内该按钮仅退回标题页，需用 `WM_CLOSE` 真正退出进程）。
6. **改动后自检**：`.\.venv\Scripts\python.exe -m py_compile agent/*.py` 并通过 `tools/sync_mxu.ps1` 同步验证。
