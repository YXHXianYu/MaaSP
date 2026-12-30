# AGENTS.md — `assets/`

本目录存放 MaaSP 的 **Project Interface V2 配置**、**声明式 Pipeline 状态机** 与 **局部图像模板**。

## 目录与文件地图

- `interface.json`：MXU 前端界面、控制器（`Win32-Front` / `Win32-Background`）、任务选项、预设、PreTask、AgentServer 与 Mirror酱（`mirrorchyan_rid: "MaaSP"`）总入口。
- `resource/pipeline/`（9 个模块，共 115 节点）：
  - `common.json`：大世界状态检测、弹窗清理、ESC/通用返回主界面（`SP_EnsureMainWorld`）。
  - `mail.json`：邮箱一键领取（`SP_ClaimMail`）。
  - `events.json`：活动签到（`SP_ClaimEvents`，「十四日推演」与「开幕签到」）。
  - `estate.json`：城市地产普通收益与协助一键续派（`SP_ClaimEstate`）及默认关闭的阶段计划骨架。
  - `gift.json`：自动买礼物与事务所送礼入口与 1~10 顺位 `attach` 配置节点（桥接 `agent/sp_gift.py`）。
  - `todo.json`：`F2 → 城中漫游` 活跃任务与档位领奖（`SP_ClaimTodo`）。
  - `pass.json`：侦探行令纪事经验与行录免费档（`SP_ClaimPass`）。
  - `stamina.json`：历练清体力入口与 `attach` 选项配置节点（桥接 `agent/sp_stamina.py`）。
  - `coffee.json`：空闲行程（咖啡工坊防溢出）入口与 `attach` 选项配置节点（桥接 `agent/sp_coffee.py`）。
- `resource/image/`：局部模板图（`stamina/` 锁标与白色奖励信标、`coffee/` 日常锁标与 Step 3/4 图标/箭头、`gift/` 18 种礼物洁净室暗底图标模板）。
- `resource/model/ocr/`：本地 `ppocr_v6-small` 模型目录（已 gitignore，绝不提交）。

## 必守规则与踩坑备忘

1. **分辨率与 16:10 兼容**：
   - `display_short_side: 720`，同时覆盖 16:9（`1280×720`）与 16:10（`1152×720`）。
   - **所有靠右边缘的 ROI 必须写 `w = 0`（自适应到右边界）或保证 `x + w <= 1152`**，禁止写出在 `1152×720` 下触发 `roi is out of range` 的坐标。
2. **`maafw 6.0.0` `pipeline_override` 机制**：
   - 覆盖 `custom_action_param` 会整块替换整个对象。多选项任务（如历练、关闭游戏）必须拆分为独立的配置节点（`SP_Stamina_Cfg*`、`SP_CloseGame_Cfg`），通过 `attach` 字段传递，在 Agent 中用 `context.get_node_data(...)` 聚合读取。
3. **MXU 界面防溢出**：
   - `interface.json` 中 `select` 选项和子选项的 `label` 控制在 **4–6 个汉字以内**，避免窄窗口下右侧开关/下拉框横向裁切。
4. **OCR 优先与游戏实机坑点**：
   - 活动签到可领按钮文案为 **`待领取`**（不是 `可领取`），且需等待角色/坐骑获得过场（`点击空白处继续`）结束后再继续下一天；「十四日推演」ROI 需收窄避免误匹配「奇案推演」。
   - `SP_CloseGame_Run` 的 `next` 必须保持 `[]`，避免窗口关闭后 MaaFramework 继续截图报错。
5. **修改后必跑校验**：
   - `.\.venv\Scripts\python.exe tools/validate_schema.py --schema-dir deps/tools`
   - `.\.venv\Scripts\python.exe tools/check_resource.py assets/resource`
   - 本地 `assets/interface.json` 中 `agent.child_exec` 与 `pretask.exec` 指向开发虚拟环境 `../.venv/Scripts/python.exe`（发布打包时由 `tools/build_release.py` 自动改写为 `./python/python.exe`）。
