# MaaSP 项目架构说明

MaaSP 基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework)（Project Interface V2）与 MXU 桌面前端构建，采用 **四层解耦架构**，尽量用声明式 Pipeline 处理标准 UI 交互，把复杂状态流与系统级操作下沉到 Python 扩展。

## 四层运行架构

```text
用户界面层   MaaSP.exe (MXU)           ── 多预设、配置持久化、托盘常驻、自动更新
                │
协议桥接层   assets/interface.json     ── PI V2：控制器、选项、PreTask、AgentServer 声明
                │
       ┌────────┴────────┐
       ▼                 ▼
声明式规则层          Python 扩展层
assets/resource/      agent/
├─ pipeline/*.json    ├─ pretask_launch.py  (连接前：WMI 启动、自动寻路与回退、热更重启)
├─ image/             ├─ main.py            (AgentServer 注册入口)
└─ model/ocr/         ├─ stamina/           (历练 16 本：catalog/session/navigation/combat/action)
                      ├─ sp_close.py        (Win32 WM_CLOSE 优雅退出客户端)
                      └─ win32_utils.py     (64 位安全 Win32 句柄/进程/SendInput 共享层)
```

## 关键设计约定

1. **OCR 优先 + 最小模板集**：常规菜单与按钮尽量使用 `ppocr_v6-small` OCR 识别，降低跨分辨率与画质差异风险；仅在文字易过曝或无文字图标场景（如 6 档难度锁标、战后白色奖励信标）辅以局部模板匹配。
2. **组合式配置节点（`attach`）**：适配 `maafw 6.0.0` 的 `pipeline_override` 行为，所有多选项任务把参数拆成独立配置节点，通过 `attach` 挂载，由 Agent 调用 `context.get_node_data(...)` 读取。
3. **16:9 与 16:10 兼容**：统一 `display_short_side: 720`，右侧边缘 ROI 使用 `w = 0` 自适应右边界，Python 图像处理保持原生宽高比不拉伸。
4. **安全红线内置**：自然精力限制、禁用付费/抽卡区域、未解锁传送点安全跳过、前台键鼠 `try ... finally` 必释放保护均固化在流程与代码中。

> 具体目录级的编码细则与防踩坑清单，请参阅对应目录的 `AGENTS.md`（根目录 [AGENTS.md](../../AGENTS.md)）。

## 上游参考文档

- [MaaFramework Pipeline 协议](https://maafw.xyz/docs/3.1-PipelineProtocol)
- [MaaFramework Project Interface V2](https://maafw.xyz/docs/3.3-ProjectInterfaceV2)
- [MaaFramework AgentServer 开发文档](https://maafw.xyz/docs/2.1-Integration)
