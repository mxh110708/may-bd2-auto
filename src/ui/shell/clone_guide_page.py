"""桌面分身: what this PC needs, how to go in, and what to do when it fails.

Leo 2026-10-14 「綜合之前遇到的桌面分身問題 這樣能引導解答就好」「甚至你左邊
側邊欄多一個好看的教學」: players got stuck on the password (PIN, Microsoft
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
from src.ui.shell.widgets import Button, Card, IconLabel, Segmented, Text, hbox, t, tf, vbox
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
        return "微软账号密码（登录微软官网使用的密码），非 PIN"
    if microsoft is False:
        return "本机 Windows 开机密码，非 PIN"
    return "Windows 账户密码，非 PIN"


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
    rows = [Check("Windows", OK, "专业版，支持使用")]
    if removed:
        rows.append(Check("分身程序", BAD, "文件缺失，可能已被杀毒软件误删", "首次配置"))
    elif not ready:
        rows.append(Check("首次配置", WARN, "尚未配置", "首次配置"))
    else:
        rows.append(Check("首次配置", OK, "已配置"))
    if service == "missing":
        rows.append(Check("远程桌面服务", BAD, "当前系统缺失该服务（精简版 Windows），无法使用"))
    elif service == "disabled":
        rows.append(Check("远程桌面服务", WARN, "已被停用", "帮我打开"))
    else:
        rows.append(Check("远程桌面服务", OK, "正常"))
    shown = (account or "").removeprefix("MicrosoftAccount\\")
    if microsoft:
        rows.append(Check("登录账户", OK, tf("微软账户 {name}", name=shown).strip()))
    elif microsoft is False:
        rows.append(Check("登录账户", OK, tf("本地账户 {name}", name=shown).strip()))
    else:
        rows.append(Check("登录账户", WARN, "无法识别账户类型"))
    rows.append(Check("登录密码", OK, password_text(microsoft)))
    if hello_only:
        rows.append(Check("Windows Hello", WARN, "仅允许 Windows Hello 登录", "帮我关掉"))
    else:
        rows.append(Check("Windows Hello", OK, "支持密码登录"))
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


# (question, steps, show the 打开分身文件夹 button)
QUESTIONS = (
    (
        "提示「登录失败」",
        (
            "请输入上方「登录密码」对应的密码，而非 PIN",
            "平时仅使用 PIN 或人脸登录的电脑：按 Win+L，选择钥匙图标，使用密码登录系统一次",
            "再次点击首页「桌面分身运行」",
        ),
        False,
    ),
    (
        # Remote Desktop's own box (player 2026-11-13).  The clone now closes
        # it and says which of these it is.
        "提示「身份验证错误」「无法连接到本地安全机构」",
        (
            "密码过期：按 Ctrl+Alt+Del，选「更改密码」换一组新密码",
            "公司或学校电脑请连接对应内网后重试，如仍不可用请改用普通模式",
            "其他情况请按分身窗口中的提示操作",
        ),
        False,
    ),
    (
        # Windows' own box over the clone for a Microsoft account that only
        # ever signs in with a PIN or face (player 2026-11-30): the password
        # is right but Windows has never checked it.  The clone now does the
        # runas step itself once; these are the same steps by hand.
        "提示「你的凭据不工作」「登录没有成功」（微软账户）",
        (
            "请输入微软账户密码（登录 account.microsoft.com 的密码），而非 PIN",
            "按 Win+R，输入 runas /u:MicrosoftAccount\\你的微软邮箱 winver 后按确定",
            "在弹出的黑色窗口中输入一次微软密码（输入时不显示字符）并按 Enter，弹出 Windows 版本窗口即可",
            "再次点击首页「桌面分身运行」",
        ),
        False,
    ),
    (
        "提示「连不上桌面分身」（代码 516 等）",
        (
            "关闭程序后重新打开再试",
            "重启电脑后再试（首次配置后通常需要重启生效）",
            "使用过系统优化、精简工具或 RDP Wrapper 的电脑可能无法使用",
        ),
        False,
    ),
    (
        "提示「分身程序不见了」",
        (
            "请在杀毒软件（例如 360、火绒）中将分身文件夹加入信任区",
            "点击上方「首次配置」重新生成",
        ),
        True,
    ),
    (
        "首页没有「桌面分身运行」",
        (
            "桌面分身需要 Windows 专业版及以上，家庭版不支持",
            "请使用「一键完成日常」",
        ),
        False,
    ),
    (
        "账户未设置密码",
        (
            "Windows 要求账户必须设置密码才能登录子会话",
            "前往 Windows「设置 > 账户 > 登录选项」添加密码",
        ),
        False,
    ),
    (
        "仍无法解决",
        (
            "请前往左侧「问题反馈」导出记录",
            "或将分身文件夹中的 viewer.log 发送给我们",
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
                "打开分身文件夹", "secondary", size="sm", on_click=open_clone_folder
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
        super().__init__("shellCloneGuide", "桌面分身", "独立后台桌面运行，不占用当前键鼠；异常时可按本页排查", parent)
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
        qlayout = vbox(qcard, (18, 14, 18, 14), 8)
        qrow = hbox(None, (0, 0, 0, 0), 12)
        qtexts = vbox(None, (0, 0, 0, 0), 2)
        qtexts.addWidget(Text("桌面分身清晰度与资源占用", "h3"))
        tier = clone_quality.current_tier()
        self.quality_desc = Text(clone_quality.tier_spec(tier).summary, "muted", wrap=True)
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
        self.body.addWidget(qcard)

        self.body.addWidget(Text("首次使用步骤", "h2"))
        steps = hbox(None, (0, 0, 0, 0), 12)
        for number, text in enumerate(
            (
                "在首页点击「桌面分身运行」",
                "在 Windows 权限弹窗中点击「是」",
                "输入上方提示的密码并勾选「记住」",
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

    def _on_quality_changed(self, tier: str) -> None:
        saved = clone_quality.set_tier(tier)
        spec = clone_quality.tier_spec(saved)
        self.quality_desc.set_text(f"{spec.summary}（重开桌面分身窗口后生效）")

    def refresh(self) -> None:
        import time

        tier = clone_quality.current_tier()
        self.quality_switch.set_value(tier)
        self.quality_desc.set_text(clone_quality.tier_spec(tier).summary)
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
        if action in ("首次配置", "第一次设定"):
            clone_desktop.run_setup()
            done = "配置完成后请回到本页刷新检查"
        elif action == "帮我打开":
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

