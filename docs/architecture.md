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

## 打包与分发

本项目仅维护 Windows 便携版（`may-bd2-auto-portable-win64.zip`），通过 `scripts/build_portable.ps1` 组装独立 Python 运行时、锁定依赖与 `MayBD2Auto.exe` 启动器，并内置 GitHub Releases 自动更新检查。
