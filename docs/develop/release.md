# MaaSP 发版与 Mirror酱 同步流程

## 版本号规范

- 必须使用 **`>= 1.0.0`** 的 SemVer 标签（如 `v1.0.0`、`v1.0.1`、`v1.0.0-beta.1`），否则 MXU 会按开发版跳过客户端内自动更新。
- **正式版（`vX.Y.Z`）**：面向 `stable` 与 `beta` 全部用户推送。
- **公测版（`vX.Y.Z-beta.N` / `-rc.N`）**：发布时须勾选 GitHub **Pre-release**，仅面向切换至 `beta` 频道的用户推送。

## 发版检查清单

1. **升级版本号并校验**：
   - 更新 `assets/interface.json` 中的 `"version"`（不带 `v` 前缀，如 `"1.0.0"`）。
   - 运行校验：
     ```powershell
     .\.venv\Scripts\python.exe tools/validate_schema.py --schema-dir deps/tools
     .\.venv\Scripts\python.exe tools/check_resource.py assets/resource
     pwsh -NoProfile -ExecutionPolicy Bypass -File tools/sync_mxu.ps1
     ```
   - 提交并推送至 `origin/main`。
2. **构建 Windows x64 绿色便携包**：
   ```powershell
   .\.venv\Scripts\python.exe tools/build_release.py v<VERSION>
   ```
   - 确认输出 `dist/MaaSP-win-x86_64-v<VERSION>.zip` 通过 **AgentServer** 与 **PreTask/Framework** 双隔离自检。
   - 确认压缩包根目录直接含 `MaaSP.exe` 与 `interface.json`，且**不包含 `config/` 目录**（防止自动更新覆盖老用户配置）。
   - 计算 SHA-256：`(Get-FileHash -Algorithm SHA256 dist\MaaSP-win-x86_64-v<VERSION>.zip).Hash`。
3. **打标签并发布 GitHub Release**：
   - 按 [.github/RELEASE_TEMPLATE.md](../../.github/RELEASE_TEMPLATE.md) 填写更新说明（保留底部 Mirror酱 高速下载链接）。
   - 推送 tag 并创建 Release（公测版加 `--prerelease`）：
     ```powershell
     git tag -a v<VERSION> -m "Release v<VERSION>"
     git push origin v<VERSION>
     gh release create v<VERSION> dist\MaaSP-win-x86_64-v<VERSION>.zip --title "MaaSP v<VERSION>" --notes-file <notes.md>
     ```
4. **确认 Mirror酱 自动同步**：
   - Release 发布后会自动触发 `.github/workflows/mirrorchyan_release.yml` 与 `mirrorchyan_release_note.yml`（依赖仓库 Secret `MirrorChyanUploadToken`）。
   - 可在 GitHub Actions 确认两个工作流均为绿灯，并通过 API 验证最新版本号已生效：
     ```text
     https://mirrorchyan.com/api/resources/MaaSP/latest?os=win&arch=x86_64&channel=stable&user_agent=MXU
     ```
