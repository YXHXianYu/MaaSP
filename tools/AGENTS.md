# AGENTS.md — `tools/`

本目录存放 MaaSP 的 **本地校验、MXU 同步、窗口探测与便携包构建工具**。

## 文件地图

| 文件 | 用途 |
| :--- | :--- |
| `validate_schema.py` | 对 `assets/interface.json` 与 `assets/resource/pipeline/*.json` 执行 JSON Schema 校验（依赖 `deps/tools/*.schema.json`） |
| `check_resource.py` | 使用 `maafw` 实际加载 `assets/resource` 资源包，验证全部节点可解析无坏引用 |
| `sync_mxu.ps1` | 同步 `maafw` DLL、`interface.json` 与 `resource`/`agent` NTFS Junction 到本地 `mxu/`；自动将旧 `mxu.exe` 重命名为 `MaaSP.exe`，仅在本地无配置时预置 `minimizeToTray: true` |
| `build_release.py` | 构建自包含 Windows x64 便携包 `dist/MaaSP-win-x86_64-<tag>.zip`（内置 `MaaSP.exe`、独立 Python 3.12、`maafw/`、`resource/`、`agent/`）并执行隔离双自检 |
| `dev_runner.py` | 开发期命令行直连运行单任务的轻量调试工具 |
| `probe_win32.py` | 探测游戏/启动器 Win32 窗口句柄、类名与分辨率的工具 |

依赖清单位于仓库根目录 `requirements.txt` 与 `requirements-dev.txt`。

## 打包与发版硬规则

1. **严禁将 `config/` 打进 Release 压缩包**：
   - MXU 原地覆盖更新不会自动跳过压缩包内的 `config/` 目录。`build_release.py` 必须排除 `config/`，否则客户端内自动更新会覆盖老用户的任务配置、路径与 CDK。
2. **强制通过 `python -I` 双模式独立自检**：
   - `build_release.py` 必须在隔离环境分别验证 **AgentServer 模式** 与 **PreTask/Framework 模式**（必须拆分为两个子进程，否则 `MaaAgentServer` 与 `MaaFramework` 同进程加载会冲突）。
3. **版本与自动化发版约定**：
   - 双分支发版：先在 `main` 完成校验与版本号更新，再合并至 `release` 分支并在 `release` 上打对应版本 tag 推送发布。
   - 正式与公测版本号必须 `>= 1.0.0`（如 `v1.0.0-beta.1`、`v1.0.0`），否则 MXU 会按开发版跳过自动更新。
   - 压缩包命名严格遵循 `MaaSP-win-x86_64-<tag>.zip`，根目录直接包含 `MaaSP.exe` 与 `interface.json`（不套外层目录），以匹配 MXU 与 `.github/workflows/mirrorchyan_release.yml`。
   - 发版说明按 `.github/RELEASE_TEMPLATE.md` 编写，文末保留 Mirror酱 高速下载链接（`https://mirrorchyan.com/zh/projects?rid=MaaSP`）。
