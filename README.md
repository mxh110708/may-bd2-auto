<p align="center">
  <img src="icons/icon.png" alt="May BD2 Auto" width="140">
</p>

<h1 align="center">May BD2 Auto</h1>

<p align="center"><b>基于 <a href="https://github.com/nobell001/YES-BD2">YES-BD2</a> 的《棕色尘埃2》PC 端自动化日常工具个人定制版</b></p>

<p align="center">
  <a href="https://github.com/mxh110708/may-bd2-auto/releases/latest"><img src="https://img.shields.io/github/v/release/mxh110708/may-bd2-auto?label=%E4%B8%8B%E8%BD%BD&color=8b7fd6" alt="下载"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-8b7fd6" alt="Windows">
  <img src="https://img.shields.io/badge/1080p%20%7C%202K%20%7C%204K-8b7fd6" alt="1080p 2K 4K">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/GPL--3.0-8b7fd6" alt="GPL-3.0"></a>
</p>

> [!IMPORTANT]
> **绿色便携版免安装**：前往 [Releases](https://github.com/mxh110708/may-bd2-auto/releases/latest) 下载 `may-bd2-auto-portable-win64.zip`，解压到任意**英文路径**（如 `D:\MayBD2Auto`），双击 **`MayBD2Auto.exe`** 即可直接运行。
>
> **仅支持 PC 桌面版《棕色尘埃2》**（不支持手机与模拟器）；**请将游戏语言设为简体中文，画面比例设为 16:9（FHD / 2K / 4K）**。

---

## 相对上游 YES-BD2 的定制改进

本项目以独立仓库维护，定期选择性同步上游 [nobell001/YES-BD2](https://github.com/nobell001/YES-BD2) 的游戏适配与修复，并在交互、性能与分发方式上做了全面重构：

- **绿色便携版（免安装）**：内置独立 Python 3.12 运行时与 `MayBD2Auto.exe` 启动器，解压即用，不写入系统安装目录。
- **内置便携版自动更新器**：在「关于」页提供一键检测更新与自动下载重启更新，默认自动读取 Windows 系统代理，也支持手动配置代理地址或直连。
- **首页 Alas 风格多行滚动日志**：移除首页高占用的实时画面预览与后台高频截图写入，改为可滚动查看、带日志级别配色、支持自动滚动开关与清空的多行实时日志面板。
- **霞鹜文楷默认字体 + 三档全局字号**：内置 SIL OFL 1.1 开源字体 `LXGW WenKai Screen`（霞鹜文楷），并在「设置 → 外观 → 字体大小」提供 **小号 / 标准（默认）/ 大号** 三档字号，切换后即时生效。
- **桌面分身体验重构**：
  - 正式应用图标与 `PerMonitorV2` 高清 DPI 适配，彻底消除高缩放屏幕模糊；
  - 新增 **节能低占用 / 均衡 / 高清流畅** 三档画质与帧率调节（可选应用 Windows GPU/AVC 硬件编码优化）；
  - 修复 Windows 11 关闭桌面分身导致主桌面壁纸变黑的问题；
  - 桌面分身内自动禁用游戏悬浮操作条，仅在常规前台模式显示；
  - 全面重写分身配置脚本与关闭确认弹窗为简体中文，并修复高 DPI 下关闭弹窗文字截断。
- **界面流畅度与稳定性优化**：关闭整页位移动画与惯性滚动代理、移除无父级控件初始化时的启动闪窗，实现零卡顿点击与滚轮滑动。
- **精简语言与文案重构**：仅保留**简体中文**与**英文**（含界面、内置字体与文本管道），全面按中国大陆习惯重写界面文案；「回报问题」重构为「问题反馈」并支持单条删除与清空全部；每次启动自动清理 `logs/` 与 `screenshots/` 中超过 15 天的过期文件。

---

## 核心自动化功能

- **一键日常 & 周常**：每日结算（快速狩猎、免费抽抽乐、收菜、常客圣石、内容奖励）、公会签到、镜中之战、活动战斗、救赎之塔、低星装备强化分解、每日精炼、亲密度谈心、每日跑商、通行证、邮件、活动奖励、人气投票，以及周常（制作装备、末日之书、每周跑图）。
- **每周跑图**：自动释放吸收、召集、压制等天赋技能，按周进度分摊到每日执行。
- **每日跑商**：自动购入、烹饪料理、按出售日历卖出，支持自定义保留库存。
- **推剧情**：自动跳过对话、快速探索、自动寻路与交互，战斗与需手动环节弹窗/提示音提醒。
- **塔洛斯教材**：按内置攻略自动挑战每月 9 关，已通关自动跳过。
- **无限抽抽乐**：设定目标服装与 UR 数量条件后自动重抽。
- **桌面分身**：利用 Windows 专业版子会话在独立后台桌面运行游戏与脚本，最小化不中断，不抢占当前鼠标键盘。
- **定时启动 & 多账号**：支持 Windows 计划任务定时托管与多账号独立进度记录。

---

## 快速开始

### 1. 绿色便携版（推荐）
1. 前往 [Releases](https://github.com/mxh110708/may-bd2-auto/releases/latest) 下载 **`may-bd2-auto-portable-win64.zip`**。
2. 解压至任意**纯英文路径**（例如 `D:\MayBD2Auto`）。
3. 将《棕色尘埃2》游戏语言设为**简体中文**，分辨率保持 16:9。
4. 双击 **`MayBD2Auto.exe`** 启动（按提示授予管理员权限），在首页点击「**一键完成日常**」或「**桌面分身运行**」即可。

### 2. 自动更新与代理设置
- 打开「**关于**」页点击「**检查更新**」即可检测 GitHub 上游 `main` 分支的最新版本。
- 网络代理默认选择「**系统代理**」（自动读取 Windows 系统代理，如 Clash 等），也可切换为「**手动代理**」（如 `http://127.0.0.1:7890`）或「**直连**」。
- 点击「**立即更新**」后将自动下载更新包并重启应用，本地 `configs/` 与 `logs/` 数据完整保留。

### 3. 桌面分身配置要求
- 需要 **Windows 10 / 11 专业版、企业版或教育版**（家庭版不支持）。
- 需要系统已启用「远程桌面服务」（`TermService`），且当前 Windows 账户已设置密码（Microsoft 账户使用微软密码，不能使用 PIN）。
- 首次使用时在「桌面分身」页或首页点击「**首次配置**」，按提示完成一次授权即可；如需恢复系统默认设置，可在「设置 → 还原桌面分身」中一键还原。

### 4. 从源码运行（开发者）

```powershell
git clone https://github.com/mxh110708/may-bd2-auto.git
cd may-bd2-auto
uv sync --frozen --python 3.12
.\.venv\Scripts\python.exe main.py
```

构建绿色便携版压缩包：

```powershell
.\scripts\build_portable.ps1
```

---

## 免责声明

- **免费开源**：本项目仅用于学习 Python、计算机视觉与桌面自动化技术，完全免费开源，严禁任何形式的倒卖、代练或商业盈利用途。
- **纯画面识别**：仅通过截屏识别与模拟键鼠操作运行，不读取、不修改游戏内存与客户端文件。
- **风险自负**：自动化工具可能违反游戏或平台服务条款，使用本工具所产生的任何账号风险均由使用者自行承担。

## 致谢与开源协议

- 本项目遵循 **[GPL-3.0](./LICENSE)** 开源协议，保留上游版权声明与第三方许可说明（见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)）。
- 感谢上游项目 **[YES-BD2](https://github.com/nobell001/YES-BD2)** 及核心框架 **[ok-script](https://github.com/ok-oldking/ok-script)**。
- 桌面分身模块参考自 **[ChildStream](https://github.com/mattxslv/childstream)**（MIT License）。
- 内置字体 **[霞鹜文楷（LXGW WenKai Screen）](https://github.com/lxgw/LxgwWenKai-Screen)** 采用 SIL Open Font License 1.1。
