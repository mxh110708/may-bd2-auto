"""桌面分身: what this PC needs, how to go in, and what to do when it fails.

Leo 2026-10-14 「综合之前遇到的桌面分身问题 这样能引导解答就好」「甚至你左边
侧边栏多一个好看的教学」: players got stuck on the password (PIN, Microsoft
account), on Windows Hello, on the 远程桌面服务, on an antivirus deleting the
clone program and on 516.  The top card checks this PC and offers the same
fixes as the 在桌面分身跑 button; the questions below give the steps.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from src.ui.shell.guide_page import StepNumber
from src.ui.shell.page import Page
from src.ui.shell.widgets import (
    Button,
    Card,
    IconLabel,
    Segmented,
    Separator,
    Text,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils import clone_desktop, clone_quality

OK, WARN, BAD = "ok", "warn", "bad"


@dataclass(frozen=True)
class Check:
    label: str
    tone: str
    text: str
    action: str = ""  # 第一次设定 / 帮我打开 / 帮我关掉


def password_text(microsoft: bool | None) -> str:
    """Which password the sign-in box wants."""
    if microsoft:
        return "微软账户密码（用于登录 account.microsoft.com），不可使用 PIN"
    if microsoft is False:
        return "本机 Windows 登录密码，不可使用 PIN"
    return "当前 Windows 账户密码，不可使用 PIN"


def checks(
    *,
    supported: bool,
    removed: bool,
    ready: bool,
    service: str,
    microsoft: bool | None,
    account: str | None,
    hello_only: bool,
) -> list[Check]:
    """This PC, one row per thing players got stuck on."""
    if not supported:
        return [Check("Windows", BAD, "家庭版不支持桌面分身，请使用「一键完成日常」")]
    rows = [Check("Windows", OK, "专业版及以上，支持使用")]
    if removed:
        rows.append(Check("分身程序", BAD, "分身程序文件缺失，可能已被安全软件误删", "重新配置"))
    elif not ready:
        rows.append(Check("首次配置", WARN, "尚未配置", "首次配置"))
    else:
        rows.append(Check("首次配置", OK, "已配置"))
    if service == "missing":
        rows.append(Check("远程桌面服务", BAD, "当前系统缺失该服务（可能为精简版系统），无法使用"))
    elif service == "disabled":
        rows.append(Check("远程桌面服务", WARN, "服务已禁用", "一键启用"))
    else:
        rows.append(Check("远程桌面服务", OK, "运行正常"))
    shown = (account or "").removeprefix("MicrosoftAccount\\")
    if microsoft:
        rows.append(Check("登录账户", OK, tf("微软账户 {name}", name=shown).strip()))
    elif microsoft is False:
        rows.append(Check("登录账户", OK, tf("本地账户 {name}", name=shown).strip()))
    else:
        rows.append(Check("登录账户", WARN, "无法识别账户类型"))
    rows.append(Check("登录密码", OK, password_text(microsoft)))
    if hello_only:
        rows.append(
            Check(
                "Windows Hello", WARN, "当前仅允许 Windows Hello 登录，需开启密码登录", "一键关闭"
            )
        )
    else:
        rows.append(Check("Windows Hello", OK, "已允许密码登录"))
    return rows


def this_pc() -> list[Check]:
    supported = clone_desktop.supported()
    if not supported:
        return checks(
            supported=False, removed=False, ready=False, service="ok",
            microsoft=None, account=None, hello_only=False,
        )
    return checks(
        supported=True,
        removed=clone_desktop.viewer_removed(),
        ready=clone_desktop.ready(),
        service=clone_desktop.remote_desktop_service(),
        microsoft=clone_desktop.microsoft_account(),
        account=clone_desktop.sign_in_account(),
        hello_only=clone_desktop.hello_only(),
    )


# (question, steps, show the 打开分身目录 button)
QUESTIONS = (
    (
        "提示「登录失败」",
        (
            "请确认输入的是上方「登录密码」对应的账户密码，而非开机 PIN 码",
            "若平时仅使用 PIN 或人脸识别登录，请按 Win+L "
            "锁屏并切换钥匙图标，使用账户密码登录系统一次",
            "完成后返回首页再次点击「桌面分身运行」",
        ),
        False,
    ),
    (
        "提示身份验证错误或无法连接本地安全机构",
        (
            "若账户密码已过期，请按 Ctrl+Alt+Del 选择「更改密码」并设置新密码",
            "若为公司或校园域控电脑，请连接对应内网后重试；如受策略限制请改用常规模式",
            "其他情况请根据分身窗口的错误提示进行排查",
        ),
        False,
    ),
    (
        "微软账户提示凭据无效或登录未成功",
        (
            "请确认输入的是微软账户密码（登录 account.microsoft.com 所用密码），而非 PIN 码",
            "按 Win+R 打开运行框，输入 runas /u:MicrosoftAccount\\你的微软邮箱 winver 后点击确定",
            "在弹出的命令行窗口中输入微软账户密码"
            "（输入时不显示字符）并按 Enter，成功弹出系统版本窗口即可",
            "返回首页再次点击「桌面分身运行」",
        ),
        False,
    ),
    (
        "无法连接桌面分身（错误码 516 等）",
        (
            "完全关闭程序后重新启动再试",
            "重启电脑后再次尝试（首次完成配置后通常需要重启系统生效）",
            "使用过系统精简工具或安装过 RDP Wrapper 的系统可能不兼容桌面分身",
        ),
        False,
    ),
    (
        "分身程序文件缺失或无法启动",
        (
            "请在安全软件（如火绒、360 等）中将分身数据目录添加至信任区",
            "点击上方环境检查中的「重新配置」按钮重新生成程序文件",
        ),
        True,
    ),
    (
        "首页未显示「桌面分身运行」按钮",
        (
            "桌面分身依赖 Windows 专业版、企业版或教育版，家庭版系统不支持此功能",
            "家庭版用户请直接使用首页「一键完成日常」",
        ),
        False,
    ),
    (
        "当前 Windows 账户未设置密码",
        (
            "Windows 子会话登录机制要求账户必须设置密码，空密码无法连接",
            "请前往 Windows「设置 → 账户 → 登录选项」为当前账户添加密码",
        ),
        False,
    ),
    (
        "排查后仍无法解决",
        (
            "前往左侧「问题反馈」页导出最近一次运行的摘要卡片或日志",
            "可一并打开分身数据目录，查看或附带其中的 viewer.log 以便定位问题",
        ),
        True,
    ),
)


class Question(QWidget):
    """A question; a click shows or hides its numbered steps."""

    def __init__(self, question: str, steps, folder_button: bool, parent=None):
        super().__init__(parent)
        column = vbox(self, (0, 0, 0, 0), 6)
        head = QWidget(self)
        head.setCursor(Qt.PointingHandCursor)
        row = hbox(head, (0, 4, 0, 4), 8)
        self.arrow = IconLabel("chevron-right", 16, "ink3")
        row.addWidget(self.arrow)
        row.addWidget(Text(question, "h3"), 1)
        head.mousePressEvent = lambda _e: self.toggle()
        column.addWidget(head)
        self.answer = QWidget(self)
        lines = vbox(self.answer, (24, 0, 0, 6), 4)
        for number, step in enumerate(steps, 1):
            lines.addWidget(Text(f"{number}. {t(step)}", "guide", wrap=True))
        if folder_button:
            button = Button(
                "打开分身目录", "secondary", size="sm", on_click=open_clone_folder
            )
            lines.addWidget(button, 0, Qt.AlignLeft)
        self.answer.hide()
        column.addWidget(self.answer)

    def toggle(self) -> None:
        shown = not self.answer.isVisible()
        self.answer.setVisible(shown)
        self.arrow.set_icon("chevron-down" if shown else "chevron-right")


def open_clone_folder() -> None:
    try:
        clone_desktop.DATA_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(clone_desktop.DATA_DIR))  # noqa: S606 - the player's own folder
    except (AttributeError, OSError):
        pass


class CloneGuidePage(Page):
    interval = 60000

    def __init__(self, parent=None):
        super().__init__(
            "shellCloneGuide",
            "桌面分身",
            "独立后台桌面运行，不占用当前键鼠；异常时可按本页排查",
            parent,
        )
        self._shown: list[Check] | None = None
        self._last_check_at: float = 0.0
        self.body.addWidget(Text("本机环境检查", "h2"))
        card = Card()
        self.rows = vbox(card, (18, 12, 18, 12), 2)
        self.body.addWidget(card)
        self.note = Text("", "guide_note", wrap=True)
        self.note.hide()
        self.body.addWidget(self.note)

        self.body.addWidget(Text("画质与性能档位", "h2"))
        qcard = Card()
        qlayout = vbox(qcard, (18, 12, 18, 12), 10)
        tier = clone_quality.current_tier()
        fps = clone_quality.current_fps(tier)
        qrow = hbox(None, (0, 0, 0, 0), 12)
        qtexts = vbox(None, (0, 0, 0, 0), 2)
        qtexts.addWidget(Text("桌面分身清晰度与资源占用", "h3"))
        self.quality_desc = Text(clone_quality.tier_summary(tier, fps), "muted", wrap=True)
        qtexts.addWidget(self.quality_desc)
        qrow.addLayout(qtexts, 1)
        self.quality_switch = Segmented(
            list(clone_quality.TIERS),
            tier,
            labels={k: clone_quality.TIER_SPECS[k].label for k in clone_quality.TIERS},
        )
        self.quality_switch.changed.connect(self._on_quality_changed)
        qrow.addWidget(self.quality_switch, 0, Qt.AlignVCenter)
        qlayout.addLayout(qrow)

        qlayout.addWidget(Separator())
        frow = hbox(None, (0, 0, 0, 0), 12)
        ftexts = vbox(None, (0, 0, 0, 0), 2)
        ftexts.addWidget(Text("目标帧率", "h3"))
        self.fps_desc = Text(clone_quality.fps_hint(tier, fps), "muted", wrap=True)
        ftexts.addWidget(self.fps_desc)
        frow.addLayout(ftexts, 1)
        fps_choices = clone_quality.fps_options(tier)
        self.fps_switch = Segmented(
            [str(v) for v in fps_choices],
            str(fps),
            labels={str(v): f"{v} FPS" for v in fps_choices},
        )
        self.fps_switch.changed.connect(self._on_fps_changed)
        frow.addWidget(self.fps_switch, 0, Qt.AlignVCenter)
        qlayout.addLayout(frow)

        qlayout.addWidget(Separator())
        brow = hbox(None, (0, 0, 0, 0), 12)
        btexts = vbox(None, (0, 0, 0, 0), 2)
        btexts.addWidget(Text("系统级流畅度优化", "h3"))
        self.boost_desc = Text(
            "按当前档位与目标帧率写入 Windows 远程桌面 GPU "
            "硬件编码与帧率上限（需管理员权限，还原分身时自动恢复）",
            "muted",
            wrap=True,
        )
        btexts.addWidget(self.boost_desc)
        brow.addLayout(btexts, 1)
        self.boost_button = Button(
            "应用到系统", "secondary", "sparkles", size="sm", on_click=self._apply_clone_boost
        )
        brow.addWidget(self.boost_button, 0, Qt.AlignVCenter)
        qlayout.addLayout(brow)
        self.body.addWidget(qcard)

        self.body.addWidget(Text("首次使用步骤", "h2"))
        steps = hbox(None, (0, 0, 0, 0), 12)
        for number, text in enumerate(
            (
                "在首页点击「桌面分身运行」",
                "在弹出的 Windows 权限确认框中点击「是」",
                "输入上方提示的账户密码，并勾选「记住凭据」",
            ),
            1,
        ):
            step = Card()
            line = hbox(step, (14, 12, 14, 12), 10)
            line.addWidget(StepNumber(number), 0, Qt.AlignTop)
            line.addWidget(Text(text, "guide", wrap=True), 1)
            steps.addWidget(step, 1)
        self.body.addLayout(steps)

        self.body.addWidget(Text("常见问题排查", "h2"))
        card = Card()
        questions = vbox(card, (18, 10, 18, 10), 4)
        for question, lines, folder in QUESTIONS:
            questions.addWidget(Question(question, lines, folder))
        self.body.addWidget(card)
        self.body.addStretch(1)

    def _sync_fps_switch(self, tier: str, fps: int) -> None:
        choices = clone_quality.fps_options(tier)
        self.fps_switch.set_options(
            [str(v) for v in choices],
            str(fps),
            labels={str(v): f"{v} FPS" for v in choices},
        )

    def _on_quality_changed(self, tier: str) -> None:
        saved = clone_quality.set_tier(tier)
        fps = clone_quality.current_fps(saved)
        self._sync_fps_switch(saved, fps)
        self.quality_desc.set_text(
            f"{clone_quality.tier_summary(saved, fps)}（重开桌面分身窗口后生效）"
        )
        self.fps_desc.set_text(clone_quality.fps_hint(saved, fps))

    def _on_fps_changed(self, fps_text: str) -> None:
        tier = clone_quality.current_tier()
        saved_fps = clone_quality.set_fps(fps_text, tier=tier)
        self.quality_desc.set_text(clone_quality.tier_summary(tier, saved_fps))
        self.fps_desc.set_text(clone_quality.fps_hint(tier, saved_fps))

    def _apply_clone_boost(self) -> None:
        tier = clone_quality.current_tier()
        fps = clone_quality.current_fps(tier)
        ok = clone_quality.apply_system_optimization(tier, fps)
        spec = clone_quality.tier_spec(tier)
        if ok:
            self.boost_desc.set_text(
                f"已应用「{spec.label} · {fps} FPS」系统优化，重启桌面分身窗口后生效"
            )
        else:
            self.boost_desc.set_text("未完成系统优化（已取消权限确认或写入失败）")

    def refresh(self) -> None:
        import time

        tier = clone_quality.current_tier()
        fps = clone_quality.current_fps(tier)
        self.quality_switch.set_value(tier)
        self._sync_fps_switch(tier, fps)
        self.quality_desc.set_text(clone_quality.tier_summary(tier, fps))
        self.fps_desc.set_text(clone_quality.fps_hint(tier, fps))
        now = time.monotonic()
        if self._shown is not None and (now - self._last_check_at) < 3.0:
            return
        self._last_check_at = now
        found = this_pc()
        if found == self._shown:
            return
        self._shown = found
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for check in found:
            self.rows.addWidget(self._row(check))

    def _row(self, check: Check) -> QWidget:
        row = QWidget()
        line = hbox(row, (0, 6, 0, 6), 10)
        icon = {OK: "circle-check", WARN: "circle-alert", BAD: "circle-x"}[check.tone]
        line.addWidget(IconLabel(icon, 18, check.tone))
        label = Text(check.label, "muted", wrap=True)
        label.setFixedWidth(110)
        line.addWidget(label)
        line.addWidget(Text(check.text, "guide", wrap=True), 1)
        if check.action:
            line.addWidget(
                Button(
                    check.action, "primary", size="sm",
                    on_click=lambda a=check.action: self._fix(a),
                )
            )
        return row

    def _fix(self, action: str) -> None:
        """The same fixes as the 桌面分身运行 button (one Windows confirmation)."""
        if action in ("首次配置", "重新配置"):
            clone_desktop.run_setup()
            done = "配置完成后请回到本页刷新检查"
        elif action == "一键启用":
            ok = clone_desktop.enable_remote_desktop_service()
            done = (
                "「远程桌面服务」已启用"
                if ok
                else "启用失败（在 Windows 权限弹窗中选择了「否」或系统限制）"
            )
        else:
            ok = clone_desktop.turn_off_hello_only()
            done = "已关闭" if ok else "关闭失败（在 Windows 权限弹窗中选择了「否」或系统限制）"
        self.note.set_text(done)
        self.note.show()
        self._shown = None
        self._last_check_at = 0.0
        self.refresh()

