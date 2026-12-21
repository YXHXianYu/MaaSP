# AGENTS.md — `docs/`

本目录集中存放 MaaSP 的 **面向人类文档与图片资源**（与各代码目录的 `AGENTS.md` 分离）。

## 目录地图

| 路径 | 面向读者 | 内容 |
| :--- | :--- | :--- |
| `../README.md` | 所有访客 | 项目门面：一句话简介、实机截图、功能状态表、快速下载（GitHub + Mirror酱）与上手步骤 |
| `images/` | README 嵌入 | 脱敏后的 MXU 与实机运行截图（路径已被 `README.md` 引用，**勿随意改名或移动**） |
| `user/faq.md` | 普通用户 | 安装、管理员权限、分辨率（16:9 / 16:10）、路径发现、客户端自动更新与日志导出 FAQ |
| `develop/architecture.md` | 开发者 | MaaSP 四层运行架构、目录职责、Pipeline 与 Agent 协作流与安全红线 |
| `develop/release.md` | 维护者 | 本地与 CI 发版步骤、版本号规范（`>= 1.0.0`）、Release 模板与 Mirror酱 自动同步说明 |
| `develop/pull_request_guidelines.md` | 贡献者 | PR 提交规范（由 `.github/PULL_REQUEST_TEMPLATE.md` 引用） |
| `develop/reference/` | 开发者（扩展阅读） | 上游 MaaFramework 通用入门参考（AgentServer、自定义配置、开发基础与环境 FAQ） |
| `.markdownlint.yaml` | 文档校验 | Markdown 格式规则配置 |

## 维护规则

1. **截图隐私红线（NEVER）**：任何放入 `docs/images/` 的游戏或 MXU 截图，提交前必须彻底打码遮挡游戏左下角 UID 与角色昵称。
2. **职责边界**：面向 AI 的精确命令与约束写在各目录 `AGENTS.md`；面向人类读者的教程、FAQ 与架构说明写在 `docs/` 与 `README.md`，避免两处重复抄写导致内容漂移。
3. **同步更新**：新增或变更用户可见任务/下载方式时，顺手更新根目录 `README.md` 功能表；变更发版流程时同步更新 `docs/develop/release.md` 与 `.github/RELEASE_TEMPLATE.md`。
