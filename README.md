<p align="center">
  <img src="icons/icon.png" alt="May BD2 Auto" width="140">
</p>

<h1 align="center">May BD2 Auto</h1>

<p align="center"><b>基于 <a href="https://github.com/nobell001/YES-BD2">YES-BD2</a> 的《棕色尘埃2》Windows PC 端自动化日常工具</b></p>

<p align="center">
  <a href="https://github.com/mxh110708/may-bd2-auto/releases/latest"><img src="https://img.shields.io/github/v/release/mxh110708/may-bd2-auto?label=%E4%B8%8B%E8%BD%BD&color=8b7fd6" alt="下载"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-8b7fd6" alt="Windows">
  <img src="https://img.shields.io/badge/1080p%20%7C%202K%20%7C%204K-8b7fd6" alt="1080p 2K 4K">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/GPL--3.0-8b7fd6" alt="GPL-3.0"></a>
</p>

> [!IMPORTANT]
> 前往 [Releases](https://github.com/mxh110708/may-bd2-auto/releases/latest) 下载 `may-bd2-auto-portable-win64.zip`，解压至任意**纯英文路径**（如 `D:\MayBD2Auto`），运行 **`MayBD2Auto.exe`**。
>
> 仅支持 Windows PC 端《棕色尘埃2》（不支持手机与模拟器）；请将游戏语言设为**简体中文**，画面比例保持 **16:9**（1080p / 2K / 4K）。

---

## 核心功能

- **一键日常 & 周常**：每日结算（快速狩猎、免费抽抽乐、收菜、常客圣石、内容奖励）、公会签到、镜中之战、活动每日战斗、救赎之塔、低星装备强化分解、每日精炼、亲密度谈心、每日跑商、通行证、邮件、活动奖励、人气投票，以及周常（每周制作装备、末日之书、每周跑图）。
- **专项任务**：每周跑图（天赋技能按周分摊）、每日跑商（购入、烹饪与按出售日历卖出，支持库存保留）、推剧情（自动跳过对话、寻路与交互）、塔洛斯教材（自动挑战每月 9 关）、无限抽抽乐（按目标服装与 UR 条件自动重抽）。
- **桌面分身**：借助 Windows 专业版子会话在后台独立桌面运行游戏与脚本，不抢占主桌面键鼠，支持节能低占用 / 均衡 / 高清流畅三档画质调节。
- **定时托管 & 多账号**：支持 Windows 计划任务定时启动，多账号独立记录运行进度。

---

## 相对上游 YES-BD2 的定制改进

本项目以独立仓库维护，定期选择性同步上游 [nobell001/YES-BD2](https://github.com/nobell001/YES-BD2) 的游戏适配与修复，并在交互、性能与代码结构上做了持续定制：

- **首页实时日志与运行视图**：移除高占用的画面预览与高频截图写入，改为宽屏多行滚动实时日志（支持级别配色、自动滚动与清空）搭配紧凑的右侧任务执行列表。
- **内置自动更新与代理配置**：在「关于」页检测 GitHub Releases 最新版本并一键更新重启，自动保留本地 `configs/` 与 `logs/`；默认读取 Windows 系统代理，也支持手动配置代理或直连。
- **霞鹜文楷默认字体与全局字号**：内置 SIL OFL 1.1 字体 `LXGW WenKai Screen`，在「设置 → 外观 → 字体大小」提供小号 / 标准 / 大号三档字号，切换即时生效。
- **桌面分身增强**：独立应用图标与 `PerMonitorV2` 高清 DPI 适配、三档画质与帧率控制（可选 GPU/AVC 硬件编码优化）、修复 Windows 11 关闭分身导致主桌面壁纸变黑、分身内自动隐藏游戏悬浮操作条。
- **原生简体中文与文案重构**：仅保留简体中文与英文，全面按中国大陆习惯重写界面、日志与问题反馈文案；「问题反馈」支持本地生成问题摘要卡片（复制/保存）、单条删除与清空全部；启动时自动清理超过 15 天的过期日志与截图。
- **代码精简与流畅度优化**：关闭整页位移动画与惯性滚动代理、消除启动闪窗、移除历史升级引导与冗余依赖。

---

## 使用指南

### 1. 下载与运行
1. 前往 [Releases](https://github.com/mxh110708/may-bd2-auto/releases/latest) 下载 **`may-bd2-auto-portable-win64.zip`**。
2. 解压至任意**纯英文路径**（例如 `D:\MayBD2Auto`）。
3. 将《棕色尘埃2》游戏语言设为**简体中文**，画面比例保持 **16:9**。
4. 双击 **`MayBD2Auto.exe`**，按提示授予管理员权限启动，在首页点击「**一键完成日常**」或「**桌面分身运行**」即可。

### 2. 自动更新与代理
- 在「**关于**」页点击「**检查更新**」即可检测最新版本并一键更新重启，本地配置与日志自动保留。
- 网络代理默认「**系统代理**」（自动读取 Windows 系统代理），也可按需切换为「**手动代理**」（如 `http://127.0.0.1:7890`）或「**直连**」。

### 3. 桌面分身环境要求
- 需要 **Windows 10 / 11 专业版、企业版或教育版**（家庭版不支持）。
- 需要系统已启用「远程桌面服务」（`TermService`），且当前 Windows 账户已设置密码（Microsoft 账户须使用微软密码，不能使用 PIN）。
- 首次使用时在「桌面分身」页完成一次授权即可；如需恢复系统默认设置，可在「设置 → 还原桌面分身」一键还原。

---

## 从源码运行与打包（开发者）

```powershell
git clone https://github.com/mxh110708/may-bd2-auto.git
cd may-bd2-auto
uv sync --frozen --python 3.12
.\.venv\Scripts\python.exe main.py
```

构建发布包：

```powershell
.\scripts\build_portable.ps1
```

更多目录结构与运行链路说明见 [docs/architecture.md](./docs/architecture.md)。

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
