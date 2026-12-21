# AGENTS.md — MaaSP

**MaaSP** 是基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework)（Project Interface V2 + Python `AgentServer`）开发的《白银之城》（*Silver Palace*）PC 端日常自动化助手，运行在 MXU 桌面前端（打包后命名为 `MaaSP.exe`）。

> 本仓库采用**分层 `AGENTS.md` + 按需渐进披露**结构：改动某一目录前，先阅读该目录下的 `AGENTS.md`。

## 目录导航

| 目录 / 文件 | 一句话职责 | 深入指南 |
| :--- | :--- | :--- |
| `assets/` | PI V2 接口定义 (`interface.json`)、7 套日常 Pipeline JSON 与局部模板图 | [assets/AGENTS.md](assets/AGENTS.md) |
| `agent/` | Python 扩展：PreTask 启动器、AgentServer 入口、历练清体力与优雅关游戏 | [agent/AGENTS.md](agent/AGENTS.md) |
| `tools/` | 本地 Schema/资源校验、MXU 同步、Win32 探测与 Windows 绿色便携包打包 | [tools/AGENTS.md](tools/AGENTS.md) |
| `tests/` | 纯逻辑单元测试（精力解析、安全红线、路径回退、JSONC 与 Pipeline 静态图/16:10 ROI 校验） | — |
| `docs/` | 面向用户的 FAQ、开发者架构/发版文档与脱敏实机截图 | [docs/AGENTS.md](docs/AGENTS.md) |
| `.github/` | CI 校验 (`check.yml`)、云端构建 (`install.yml`)、Mirror酱 同步与 Release 模板 | [docs/develop/release.md](docs/develop/release.md) |
| `deps/tools/` | MaaFramework 官方 JSON Schema（由 `sync_schema_files.yml` 定时同步，勿手改） | — |

## 常用校验与同步命令（Windows PowerShell）

改动 `assets/` 或 `agent/` 后必须执行：

```powershell
# 1. Schema 校验（interface.json 与全部 pipeline）
.\.venv\Scripts\python.exe tools/validate_schema.py --schema-dir deps/tools

# 2. MaaFramework 资源包加载校验
.\.venv\Scripts\python.exe tools/check_resource.py assets/resource

# 3. Python 代码检查与单元测试
.\.venv\Scripts\ruff.exe check agent tools tests
.\.venv\Scripts\pytest.exe

# 4. 同步至本地 mxu/ 运行目录（若 MaaSP.exe 正在运行，需重启生效）
pwsh -NoProfile -ExecutionPolicy Bypass -File tools/sync_mxu.ps1
```

## 全局硬红线（ALWAYS / NEVER）

- **自然精力红线（NEVER）**：严禁点击体力栏 `+`、购买体力、消耗恢复药剂或触发任何付费/抽卡/买地产操作；精力 `< 30` 或副本未解锁（仅显示「追踪」）必须安全跳过，严禁死循环。
- **洁净室规则（NEVER）**：参考其他开源项目仅限思路与 UI 交互流，严禁复制无开源协议的代码或提取外部图像资源；所有 Pipeline、Agent 与模板图均须自主编写与本机采集。
- **隐私与仓库卫生（NEVER）**：所有提交进仓库的截图必须彻底打码遮挡游戏左下角 UID 与昵称；严禁提交 `mxu/`、`dist/`、`samples/`、`.venv/`、日志文件或 `assets/resource/model/ocr/` 大模型。
- **验证诚实原则（ALWAYS）**：明确区分“静态校验通过”与“实机跑通”；未实机校准的功能须在 `interface.json` 默认关闭并标注 `待实机校准`。
- **分支模型（ALWAYS）**：`main` 为日常开发分支（所有 PR 默认合入 `main`）；`release` 为发行分支，每次正式/公测发版时将 `main` 合入 `release` 并在 `release` 上打对应版本 tag（`vX.Y.Z` / `vX.Y.Z-beta.N`）。
- **提交规范（ALWAYS）**：使用 Conventional Commits（`feat` / `fix` / `chore` / `docs` / `ci` 等），与 `.github/cliff.toml` 保持一致。
