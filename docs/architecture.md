# 项目架构

`May BD2 Auto` 是基于 `ok-script` 与 `PySide6` 的《棕色尘埃2》Windows PC 端图像识别自动化工具（个人定制便携版）。项目自身负责游戏窗口适配、模板匹配/OCR 规则、鼠标键盘交互、任务状态机、自定义 Shell 界面、便携版自更新以及桌面分身集成。

## 运行链路

```text
MayBD2Auto.exe (便携版启动器) / main.py
        ↓
启动前置保护（ASCII 路径映射、禁止控制台闪烁、提权、单实例、日志清理、依赖自检）
        ↓
src.config.config（加载 compat 补丁、任务注册表与全局配置）
        ↓
ok.OK(config) -> src.globals.Globals.on_show_main_window()
        ↓
src.ui.shell.install.install_shell()（自定义侧边栏与页面）
        ↓
src.tasks.*（一键日常 / 跑商 / 跑图 / 推剧情 / 塔洛斯 / 无限抽抽乐等）
```

## 目录职责

- `main.py` / `main_debug.py`：正式入口与开发者调试入口（仅调试入口加载探针任务）。
- `src/config.py`：全局配置、版本读取（唯一事实来源为 `pyproject.toml`）、任务注册表与兼容性补丁安装。
- `src/compat/`：Windows 启动保护、GDI/WGC/HDR 截图修复、OpenVINO OCR 内存上限、任务栏图标、单实例、测试本机保护等。
- `src/capture/` & `src/interaction/`：HDR 截图转换与后台窗口交互封装。
- `src/tasks/`：全部日常、周常、跑商、跑图、推剧情、塔洛斯教材、装备强化分解、抽卡等自动化任务与子模块。
- `src/ui/shell/`：自定义 PySide6 界面（首页、今日报表、任务设置、跑商、跑图、推剧情、塔洛斯、无限抽抽乐、使用说明、问题反馈、桌面分身、设置、关于）。
- `src/utils/`：便携版更新器、桌面分身控制与画质档位、定时启动、日志/截图清理、视觉识别与 OCR 工具函数。
- `scripts/`：便携版构建（`build_portable.ps1`）、依赖锁校验与刷新、翻译编译、发布说明生成与提交归属校验。
- `tools/`：桌面分身与便携版 C# 启动器源码、i18n 词表工具、角色数据抓取与开发辅助脚本。

## 任务执行与进度

- `tasks/login_resume.py` 把等待登录、恢复入队和实际执行绑定到同一次运行及同一工具账号。停止、登录超时和配置保护必须一起清理等待标志、执行器队列与启用状态。测试需要再调用执行器选取下一项，确认任务不会被重新选中。
- `tasks/task_names.py` 中的 `ticked` 统一处理旧账号和新时段的可选日常。时段的显式任务清单优先，空清单与未配置分开处理。涉及购买、出售、重置和兑换的任务在提交前重新核实授权。
- `BaseBD2Task` 处理启动检查、停止信号、玩家接管和失败恢复。`DailyBatchTask` 按勾选与时段调度子任务，区分本轮完成、此前已完成、跳过和失败。临时配置在子任务退出时还原。
- `task_config.py` 管理任务配置的读取、校验与保存。分身重载共用任务配置规则。跨版本修改须同时验证旧文件首次加载、再次启动、分身重载和写入失败后的恢复。
- `MainStoryTask` 为每次运行建立独立的卡带状态。重挑战后先确认珍藏集中的当前卡带与Ⅲ标记，再查找同排未通关的卡带。等待画面稳定时禁止盲按。
- `map_trade/collector.py` 分开处理卡带队列、地图路线、完成复核和技能额度。重试受限时保留失败原因。`navigator_sandbox.py` 负责箱庭识别、传送与徒步回退。

## 识别与展示

- `utils/task_vision.py` 与 `utils/image_utils.py` 提供模板匹配及分数校验。非有限或超出容差的归一化分数按无效处理。各任务保留自己的识别阈值和缓存。
- `ui/shell/overview_queue.py` 汇总本地、定时和分身任务，给出队列快照与日志焦点。`overview_page.py` 负责渲染和响应操作。
- `utils/clone_logs.py` 负责分身日志编解码与去重。发布端传递来源和运行标识，接收端按进程、会话与序号重放。旧格式的序号回退规则仅用于兼容历史消息。

## 打包与分发

本项目仅维护 Windows 便携版（`may-bd2-auto-portable-win64.zip`），通过 `scripts/build_portable.ps1` 组装独立 Python 运行时、锁定依赖与 `MayBD2Auto.exe` 启动器，并内置 GitHub Releases 自动更新检查。

## 选择性同步上游时的定制核对清单

按功能拆分上游提交。一个提交同时包含新功能和保护措施时，分别核对两部分，记录采用、改写或跳过的原因。即使文件能自动合并，也要检查它对下列行为的影响。

| 范围 | 本仓约定 | 回归入口 |
| --- | --- | --- |
| 首页与总览 | 首页保留日常和周常看板。总览展示调度器、运行中和待运行队列，按实际子任务与本次运行编号汇总日志，隔离主桌面和分身 | `test_home_summary`、`test_overview_page`、`test_unified_log_and_feedback` |
| 专项玩法 | 纯视觉任务，保留剧情暂停、战败人工接管和同排推进。钓鱼默认按次数，魂之盘保护手动开局 | `test_story_page`、`test_fishing_page`、`test_soul_wager_task` |
| 付费与处置 | 免费钻石、格鲁Talk、付费钥匙、稀有鱼出售、自动购买和筹码兑换均需明确选择。保留抽抽乐支付区与天赋练习购买拦截 | `test_free_diamond`、`test_glu_talk`、`test_redemption_tower_count`、`test_fishing_task`、`test_gacha_page`、`test_skill_practice` |
| 分身 | 分辨率、帧率、窗口缩放独立设置。默认 1080p、60 FPS、原始尺寸。保留软件编码、GPU 渲染、WDDM、AVC444、轮播保护与分身铺满。编码变化只记录，刷新和重连由用户发起 | `test_clone_display`、`test_game_size`、`check_clone_display.ps1`、`check_clone_wallpaper.py` |
| 任务恢复 | 登录等待绑定账号，网络加载保留 60 秒总限时。区分空帧、卡屏和确实离开页面。跑商保留价格、库存和金币复核，跑图未完成时保留进度 | `test_login_resume_guard`、`test_network_delay`、`test_sell_wait_gold`、`test_map_trade_progress` |
| 界面与发布 | 保留霞鹜文楷、三档字号、明暗主题和中英文界面。用户文案使用大陆简体，游戏 OCR 样本与配置键保持原义。正式版跟踪 main，测试版跟踪 beta | `test_app_font`、`test_ui_design_language`、`test_translations`、`test_portable_updater` |

发布前复查 `.github/workflows/build.yml` 的测试清单，并为新增保护补充失败用例。离线截图、模拟执行器和真实游戏验证应分别记录。
