# MaaSP PR 贡献规范

欢迎向 **MaaSP** 提交 Pull Request（PR）！提交前请了解以下基本约定：

## 基本原则

- **分支模型与目标分支**：本仓库采用双分支模型——`main` 为日常开发分支（所有 PR 默认提交到 `main`），`release` 为发行分支（仅在发版时由维护者从 `main` 合并更新并打版本 tag）。
- **范围单一**：一个 PR 聚焦解决一个明确问题或功能，避免混入无关格式化或大规模无关改动。
- **安全与洁净室红线**：
  - 严禁引入任何点击体力 `+`、购买体力、消耗恢复药剂、抽卡或付费的操作逻辑。
  - 严禁直接复制无开源协议的第三方代码或提取外部图像资源；模板图须为本机裁剪并严格隐藏 UID/昵称。
- **自己负责**：可以使用 AI 辅助开发，但提交者必须理解并能解释 PR 中的核心改动，如实区分“静态校验通过”与“实机验收通过”。

## 分支与提交信息

遵循 [约定式提交（Conventional Commits）](https://www.conventionalcommits.org/zh-hans/v1.0.0/)：

```text
<type>(<scope>): <subject>
```

示例：`feat(stamina): support gear dungeon`、`fix(events): handle obtain cutscene`、`docs: update FAQ`。

## 提交前必跑校验

```powershell
# 1. Pipeline & Interface JSON Schema 校验
.\.venv\Scripts\python.exe tools/validate_schema.py --schema-dir deps/tools

# 2. MaaFramework 资源包加载校验
.\.venv\Scripts\python.exe tools/check_resource.py assets/resource

# 3. Python 语法与代码风格检查
.\.venv\Scripts\python.exe -m py_compile agent/*.py tools/*.py
.\.venv\Scripts\ruff.exe check agent tools tests

# 4. 单元测试
.\.venv\Scripts\pytest.exe
```

## PR 描述要点

- **关联 Issue**（如有）：`Fixes #123` / `Closes #123`。
- **变更摘要**：用 2～5 条要点说明修改动机与影响范围。
- **验证记录**：勾选已执行的静态校验、单元测试与实机验证情况（涉及实机识别或界面修复时，请附脱敏截图或关键日志片段）。
