"""设置: colours and language first, then notifications, the game and folders.

Leo (2026-10-03) wanted no old pages here: only what he uses, with 颜色 and
语言 right on the page and notifications limited to Windows ones.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from src.ui.shell import actions, data, theme
from src.ui.shell.page import Page
from src.ui.shell.widgets import (
    Button,
    Card,
    IconLabel,
    IconTile,
    KeyCap,
    OptionSwitch,
    Segmented,
    Select,
    Separator,
    Text,
    Toggle,
    hbox,
    shell_buttons,
    t,
    tf,
    vbox,
)
from src.utils import click_jitter, game_sound, game_status_bar, tray_mode, wait_settings
from src.utils.ui_language import LANGUAGE_LABELS, language_mode, set_language_mode


def _notification_config():
    from ok import og
    from ok.util.GlobalConfig import NOTIFICATION_OPTION_NAME

    global_config = getattr(getattr(og, "executor", None), "global_config", None)
    return global_config.get_config(NOTIFICATION_OPTION_NAME) if global_config else None


def system_notification_on() -> bool:
    from ok.util.GlobalConfig import SYSTEM_NOTIFICATION_ENABLED

    try:
        config = _notification_config()
    except Exception:
        return True
    return bool(config.get(SYSTEM_NOTIFICATION_ENABLED, True)) if config is not None else True


def set_system_notification(on: bool) -> None:
    from ok.util.GlobalConfig import SYSTEM_NOTIFICATION_ENABLED

    config = _notification_config()
    if config is not None:
        config[SYSTEM_NOTIFICATION_ENABLED] = bool(on)


# 移动方式 (Leo 2026-11-06 「设定也要可以设定移动方式」「WASD 和点击」): the same
# setting as 镜中之战's 「舞台移动方式」, which 末日之书 and 救赎之塔 read too.
MOVE_KEY = "舞台移动方式"
MOVE_LABELS = {"鼠标点击舞台": "点击", "键盘WASD走到舞台": "WASD"}


def _move_options() -> tuple[str, str]:
    from src.tasks.PVPTask import STAGE_MOVE_CLICK, STAGE_MOVE_WASD

    return STAGE_MOVE_CLICK, STAGE_MOVE_WASD


def move_mode() -> str:
    click, wasd = _move_options()
    pvp = data.task_by_class_name("PVPTask")
    try:
        mode = str(pvp.config.get(MOVE_KEY, click)) if pvp is not None else click
    except Exception:
        mode = click
    return mode if mode in (click, wasd) else click


def set_move_mode(mode: str) -> None:
    pvp = data.task_by_class_name("PVPTask")
    if pvp is not None and mode in _move_options():
        pvp.config[MOVE_KEY] = mode


# 游戏版本 (Leo 2026-12-03 「让用户选择」): with 原版 and 独立客户端 both installed
# under the Starter, the player picks which one the tool opens.  Shown only
# when more than one copy is installed.
def game_versions() -> list:
    from src.game_path import installed_games

    try:
        return installed_games()
    except Exception:
        return []


def game_version(installs: list) -> str:
    from src.game_path import get_launch_game_id

    try:
        current = get_launch_game_id()
    except Exception:
        current = ""
    ids = [install.game_id for install in installs]
    return current if current in ids else (ids[0] if ids else "")


def set_game_version(game_id: str) -> None:
    from src.game_path import set_chosen_game_id

    try:
        set_chosen_game_id(game_id)
    except OSError:
        pass


def version_button_text() -> str:
    """原版 / 独立客户端 the tool opens, 「选择」 before any copy is known."""
    from src.game_path import GAME_VERSION_LABELS, chosen_game_id

    try:
        chosen = chosen_game_id()
    except Exception:
        chosen = ""
    if chosen in GAME_VERSION_LABELS:
        return GAME_VERSION_LABELS[chosen]
    installs = game_versions()
    current = game_version(installs)
    return GAME_VERSION_LABELS.get(current, "选择")


# Hairlines between settings rows start under the text, past the icon
# (oink-ui Group, 2026-11-09): row margin 2 + icon 32 + gap 12.
ROW_INDENT = 46


class HubRow(QWidget):
    """Icon, title, one line under it, and a control or an arrow on the right."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        sub: str = "",
        on_click: Callable | None = None,
        control: QWidget | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._on_click = on_click
        layout = hbox(self, (2, 10, 2, 10), 12)
        self.setMinimumHeight(56)
        tile = IconTile(icon_name, 32, 17)
        if on_click is not None and control is None:
            tile.follow_hover(self)
        layout.addWidget(tile)
        texts = vbox(None, (0, 0, 0, 0), 1)
        texts.addWidget(Text(title, "h3"))
        self.sub = Text(sub, "muted", wrap=True)
        texts.addWidget(self.sub)
        layout.addLayout(texts, 1)
        self.sub.setVisible(bool(sub))
        if control is not None:
            layout.addWidget(control)
        elif on_click is not None:
            layout.addWidget(IconLabel("chevron-right", 16, "ink3"))
        if on_click is not None and control is None:
            self.setCursor(Qt.PointingHandCursor)

    def set_sub(self, text: str) -> None:
        self.sub.set_text(text)
        self.sub.setVisible(bool(text))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._on_click is not None:
            self._on_click()
        super().mouseReleaseEvent(event)


class CloneDisplayControls:
    """Shared by both settings entry points."""

    def __init__(self, column):
        from src.utils import clone_quality

        self.model = clone_quality
        profile = clone_quality.load()
        self.switches = {}
        for key, icon, title in (
            ("resolution", "monitor", "分身分辨率"),
            ("fps", "sliders-horizontal", "目标帧率"),
            ("scaling", "monitor", "窗口显示方式"),
        ):
            labels = clone_quality.OPTIONS[key]
            switch = Segmented(list(labels), str(getattr(profile, key)), labels=labels)
            switch.changed.connect(lambda value, name=key: self.change(name, value))
            self.switches[key] = switch
            row = HubRow(icon, title, control=switch)
            setattr(self, key, row)
            column.addWidget(row)
            column.addWidget(Separator(indent=ROW_INDENT))
        self.boost = HubRow(
            "zap", "系统级流畅度优化",
            control=Button("应用到系统", "secondary", "sparkles", size="sm", on_click=self.apply),
        )
        column.addWidget(self.boost)
        self.refresh()

    def change(self, key, value):
        from dataclasses import replace

        try:
            parsed = int(value) if key == "fps" else value
            self.model.save(replace(self.model.load(), **{key: parsed}))
        except OSError:
            self.refresh()
            self.boost.set_sub("设置保存失败，请检查配置目录权限")
            return
        self.refresh()

    def apply(self):
        from src.utils import clone_guard

        problem = clone_guard.conflict(maintenance=True)
        if problem:
            self.boost.set_sub(t(problem))
            return
        self.refresh(self.model.apply_system_optimization(self.model.load().fps))

    def refresh(self, applied=None):
        profile = self.model.load()
        for key, switch in self.switches.items():
            switch.set_value(str(getattr(profile, key)))
        size = "1920×1080" if profile.resolution == "1080" else "2560×1440"
        self.resolution.set_sub(f"{size} · 32 位色，修改后重开分身生效")
        self.fps.set_sub({
            30: "适合后台挂机，可减少画面更新负载",
            60: "推荐设置，兼顾流畅度与资源占用",
        }.get(profile.fps, "高刷新率目标，实际帧率受系统、游戏和显卡性能限制"))
        self.scaling.set_sub(
            "仅在空间不足时等比缩小，重开分身生效" if profile.scaling == "native"
            else "随窗口等比放大或缩小，重开分身生效"
        )
        hint = self.model.policy_hint(profile.fps, applied)
        self.boost.set_sub(f"RDP 软件编码 · GPU 渲染 · AVC444 · {hint}")


class SettingsPage(Page):
    interval = 3000

    def __init__(self, window):
        super().__init__("shellSettings", "设置", "外观、语言、通知与运行偏好")
        self._window = window

        look = self._section("外观")
        # 淡紫 / 深色 moved to the sidebar (Leo 2026-11-10 「移出来 放左边侧边拦」).
        self.font_scale_switch = Segmented(
            theme.FONT_SCALES,
            theme.font_scale(),
            labels=theme.FONT_SCALE_LABELS,
        )
        self.font_scale_switch.changed.connect(self._set_font_scale)
        look.addWidget(
            HubRow(
                "sliders-horizontal",
                "字体大小",
                "调整程序整体文字大小，即时生效",
                control=self.font_scale_switch,
            )
        )
        look.addWidget(Separator(indent=ROW_INDENT))
        self.language_switch = Select()  # oink-ui Select (2026-11-09)
        for mode, label in LANGUAGE_LABELS.items():
            # Native names stay as written; only 跟随系统 follows the UI language.
            self.language_switch.addItem(t(label) if mode == "auto" else label, userData=mode)
        self.language_switch.setMinimumWidth(150)
        self._show_language()
        self.language_switch.currentIndexChanged.connect(self._language_picked)
        self.language_row = HubRow(
            "languages", "语言", "切换后需重启程序生效", control=self.language_switch
        )
        look.addWidget(self.language_row)
        look.addWidget(Separator(indent=ROW_INDENT))
        # Player 2026-12-04 (relayed by Leo): off unless the player turns it on.
        self.tray_toggle = Toggle(tray_mode.enabled())
        self.tray_toggle.toggled.connect(self._set_tray)
        look.addWidget(
            HubRow(
                "minus",
                "最小化到托盘",
                "最小化时隐藏至右下角系统托盘，点击图标恢复窗口；桌面分身窗口同样生效且后台继续运行",
                control=self.tray_toggle,
            )
        )

        notify = self._section("通知")
        self.notify_toggle = Toggle(system_notification_on())
        self.notify_toggle.toggled.connect(set_system_notification)
        notify.addWidget(
            HubRow(
                "bell",
                "系统通知",
                "任务完成或发生异常时在 Windows 右下角弹出通知",
                control=self.notify_toggle,
            )
        )

        self._build_hotkeys()

        game = self._section("游戏")
        # Always here (Leo 2026-12-03): opens the 原版 / 独立客户端 card, which
        # finds each copy's folder and lets the player point at another.
        self.version_button = Button(
            version_button_text(), "secondary", "gamepad-2", on_click=self._pick_version
        )
        game.addWidget(
            HubRow(
                "gamepad-2",
                "游戏版本",
                "选择默认启动的游戏客户端与安装路径；若游戏已运行则直接接管",
                control=self.version_button,
            )
        )
        game.addWidget(Separator(indent=ROW_INDENT))
        login = data.task_by_class_name("AutoLoginTask")
        self.login_toggle = None
        if login is not None:
            self.login_toggle = Toggle(bool(getattr(login, "enabled", False)))
            self.login_toggle.toggled.connect(self._set_login)
            game.addWidget(
                HubRow(
                    "log-in",
                    "自动登录游戏",
                    "检测到游戏停留在标题/登录界面时自动进入主页",
                    control=self.login_toggle,
                )
            )
            game.addWidget(Separator(indent=ROW_INDENT))
        self.move_switch = OptionSwitch(*_move_options(), move_mode(), labels=MOVE_LABELS)
        self.move_switch.changed.connect(set_move_mode)
        game.addWidget(
            HubRow(
                "mouse",
                "移动方式",
                "镜中之战、末日之书、救赎之塔的寻路操作方式，需与游戏内设置一致",
                control=self.move_switch,
            )
        )
        game.addWidget(Separator(indent=ROW_INDENT))
        # Leo 2026-10-09: the player chooses; off unless ticked here.
        self.mute_toggle = Toggle(game_sound.enabled())
        self.mute_toggle.toggled.connect(game_sound.set_enabled)
        game.addWidget(
            HubRow(
                "volume-x",
                "运行时静音游戏",
                "任务开始时自动静音游戏，结束后恢复音量",
                control=self.mute_toggle,
            )
        )
        game.addWidget(Separator(indent=ROW_INDENT))
        self.restore_sound_row = HubRow(
            "volume-x",
            "恢复游戏声音",
            "仅解除当前游戏在已连接设备上的静音，不修改系统音量。",
            control=Button(
                "解除静音", "secondary", "rotate-ccw", size="sm", on_click=self._restore_game_sound
            ),
        )
        game.addWidget(self.restore_sound_row)
        game.addWidget(Separator(indent=ROW_INDENT))
        # Leo 2026-12-11: the player chooses; off unless turned on here
        # (src/utils/click_jitter.py).
        self.jitter_toggle = Toggle(click_jitter.enabled())
        self.jitter_toggle.toggled.connect(click_jitter.set_enabled)
        game.addWidget(
            HubRow(
                "crosshair",
                "点击随机偏移和延迟",
                "普通点击随机偏移 3～5 像素，延迟浮动 10～30 "
                "毫秒。抽抽乐、钓鱼、救赎之塔、跑商和天赋技能练习保持原位",
                control=self.jitter_toggle,
            )
        )
        game.addWidget(Separator(indent=ROW_INDENT))
        # YES-BD2 #60 (Leo 2026-10-28): off unless the player turns it on;
        # read every half second, so turning it off mid-run hides it at once.
        self.status_bar_toggle = Toggle(game_status_bar.enabled())
        self.status_bar_toggle.toggled.connect(game_status_bar.set_enabled)
        self.status_bar_row = HubRow(
            "pin",
            "游戏内显示进度条",
            "运行时在游戏画面上方显示执行进度，不遮挡点击且不影响图像识别",
            control=self.status_bar_toggle,
        )
        game.addWidget(self.status_bar_row)
        game.addWidget(Separator(indent=ROW_INDENT))
        # YES-BD2 #56 (2026-10-26): the player sets how long opening the game
        # and logging in may take, and how often to try again.
        self.wait_row = HubRow(
            "clock",
            "启动与登录超时",
            self._waits_text(),
            control=Button("设置", "secondary", size="sm", on_click=self._set_waits),
        )
        game.addWidget(self.wait_row)
        game.addWidget(Separator(indent=ROW_INDENT))
        home_task = data.task_by_name("回到主页")
        if home_task is not None:
            self.home_button = Button(
                "执行",
                "secondary",
                "play",
                size="sm",
                on_click=lambda: actions.start(home_task, self.window()),
            )
            game.addWidget(
                HubRow(
                    "undo-2",
                    "回到主页",
                    "自动关闭弹窗并连续返回，将游戏画面恢复至主页",
                    control=self.home_button,
                )
            )
        else:
            self.home_button = None
            if game.count():
                game.takeAt(game.count() - 1).widget().deleteLater()

        self._build_clone()

        tools = self._section("本地目录")
        tools.addWidget(
            HubRow(
                "scroll-text",
                "日志文件夹",
                "查看运行日志与崩溃记录文件（每次启动自动清理 15 天前文件）",
                on_click=actions.open_logs,
            )
        )
        tools.addWidget(Separator(indent=ROW_INDENT))
        tools.addWidget(
            HubRow(
                "image",
                "截图文件夹",
                "查看问题诊断、战斗及抽抽乐结果截图（每次启动自动清理 15 天前文件）",
                on_click=lambda: actions.open_folder("screenshots"),
            )
        )
        self.body.addStretch(1)

    def _restore_game_sound(self) -> None:
        from src.utils import game_process

        if data.busy() or data.waiting_for_login() or game_sound.holding():
            self.restore_sound_row.set_sub("请先停止任务，再恢复游戏声音。")
            return
        manager = getattr(data.og(), "device_manager", None)
        window = getattr(manager, "hwnd_window", None)
        pid = game_sound.pid_of(int(getattr(window, "hwnd", 0) or 0))
        opened = game_process.game_opened() if pid else None
        result = game_sound.restore_current(pid) if opened and pid in opened[0] else None
        if result is None:
            self.restore_sound_row.set_sub("未找到游戏音频，请在游戏有声音输出时重试。")
        elif result:
            self.restore_sound_row.set_sub("游戏声音已恢复。")
        else:
            self.restore_sound_row.set_sub("部分音频设备未能解除静音，请检查音量合成器。")

    def _build_hotkeys(self) -> None:
        """暂停、停止两个键（Leo 2026-10-09，F6~F12，不能重复；
        2026-10-20 可选「无」关掉）。"""
        from src.ui.shell import hotkeys

        column = self._section("快捷键")
        subs = {
            hotkeys.PAUSE: "运行时按一次暂停，再次按下继续",
            hotkeys.STOP: "运行时按下立即停止当前任务",
        }
        icons = {hotkeys.PAUSE: "pause", hotkeys.STOP: "square"}
        self.hotkey_boxes: dict[str, KeyCap] = {}
        current = hotkeys.keys()
        for index, action in enumerate(hotkeys.ACTIONS):
            if index:
                column.addWidget(Separator(indent=ROW_INDENT))
            # A key cap with a menu (oink-ui Kbd, Leo 2026-11-09).
            box = KeyCap(hotkeys.OPTIONS, current[action])
            box.changed.connect(lambda key, action=action: self._hotkey_picked(action, key))
            self.hotkey_boxes[action] = box
            row = HubRow(icons[action], hotkeys.LABELS[action], subs[action], control=box)
            column.addWidget(row)
        hotkeys.on_changed(self._show_hotkeys)

    def _hotkey_picked(self, action: str, key: str) -> None:
        from src.ui.shell import hotkeys

        hotkeys.set_key(action, key)
        self._show_hotkeys()

    def _show_hotkeys(self) -> None:
        from src.ui.shell import hotkeys

        current = hotkeys.keys()
        for action, box in getattr(self, "hotkey_boxes", {}).items():
            box.set_value(current[action])

    def _build_clone(self) -> None:
        """Desktop Clone display settings, optional GPU/FPS boost, and undo."""
        from src.utils import clone_desktop

        self._clone = clone_desktop
        self.clone_section = Text("桌面分身", "eyebrow")
        self.body.addWidget(self.clone_section)
        self.clone_card = Card()
        column = vbox(self.clone_card, (16, 8, 16, 8), 0)
        self.body.addWidget(self.clone_card)

        self.clone_display = CloneDisplayControls(column)
        self.clone_undo_sep = Separator(indent=ROW_INDENT)
        column.addWidget(self.clone_undo_sep)
        self.clone_undo_row = HubRow(
            "rotate-ccw",
            "还原桌面分身",
            "恢复首次配置前的系统设置，重新启用时使用新版画质设置",
            control=Button(
                "还原", "secondary", "rotate-ccw", size="sm", on_click=self._clone_undo
            ),
        )
        column.addWidget(self.clone_undo_row)
        self._refresh_clone()

    def _refresh_clone(self) -> None:
        clone = self._clone
        supported = clone.supported() and not clone.in_clone()
        ready = clone.ready()
        self.clone_section.setVisible(supported)
        self.clone_card.setVisible(supported)
        self.clone_undo_sep.setVisible(ready)
        self.clone_undo_row.setVisible(ready)
        self.clone_display.refresh()

    def _clone_undo(self) -> None:
        from qfluentwidgets import MessageBox

        from src.ui.shell.clone_flow import _blocked

        if _blocked(self.window(), maintenance=True):
            return
        box = MessageBox(
            t("还原桌面分身"),
            t("还原前请先结束所有桌面分身并等待注销完成。确定还原系统设置吗？"),
            self.window(),
        )
        box.yesButton.setText(t("还原"))
        box.cancelButton.setText(t("取消"))
        shell_buttons(box)
        if box.exec():
            self._clone.run_setup(undo=True)

    def _section(self, title: str):
        self.body.addWidget(Text(title, "eyebrow"))
        card = Card()
        column = vbox(card, (16, 8, 16, 8), 0)
        self.body.addWidget(card)
        return column

    def _show_language(self) -> None:
        index = list(LANGUAGE_LABELS).index(language_mode() or "auto")
        if self.language_switch.currentIndex() != index:
            self.language_switch.blockSignals(True)
            self.language_switch.setCurrentIndex(index)
            self.language_switch.blockSignals(False)

    def _language_picked(self, index: int) -> None:
        modes = list(LANGUAGE_LABELS)
        if 0 <= index < len(modes):
            set_language_mode(modes[index])
            self._offer_relaunch()

    def _offer_relaunch(self) -> None:
        """A language only loads at start: offer to reopen the tool now."""
        from qfluentwidgets import MessageBox

        if data.busy():
            self.language_row.set_sub("任务运行中，完成后重启程序即可应用新语言")
            return
        box = MessageBox(t("切换语言"), t("是否立即重启程序以应用新语言？"), self.window())
        box.yesButton.setText(t("立即重启"))
        box.cancelButton.setText(t("稍后"))
        shell_buttons(box)
        if box.exec():
            from src.ui.shell.relaunch import relaunch

            app = getattr(data.og(), "app", None)
            if app is None or not relaunch(app):
                self.language_row.set_sub("无法自动重启，请手动关闭后重新打开程序")

    def _set_waits(self) -> None:
        from src.ui.shell import wait_settings_dialog

        if wait_settings_dialog.ask(self.window()):
            self.wait_row.set_sub(self._waits_text())

    @staticmethod
    def _waits_text() -> str:
        return tf(
            "打开游戏 {start} 秒 · 登录 {login} 秒",
            start=wait_settings.get(wait_settings.START_TIMEOUT),
            login=wait_settings.get(wait_settings.LOGIN_HOME_WAIT),
        )

    @staticmethod
    def _set_tray(on: bool) -> None:
        from src.ui.shell import tray

        tray_mode.set_enabled(on)
        tray.apply_now()

    def _set_login(self, on: bool) -> None:
        login = data.task_by_class_name("AutoLoginTask")
        if login is None:
            return
        if on:
            import threading

            threading.Thread(target=login.enable, name="TaskEnable", daemon=True).start()
        else:
            login.disable()

    def _pick_version(self) -> None:
        from src.ui.shell import game_version_picker

        game_version_picker.ask(
            self.window(), lambda _saved: self.version_button.setText(t(version_button_text()))
        )

    @staticmethod
    def _set_font_scale(scale: str) -> None:
        theme.set_font_scale(scale)

    def refresh(self) -> None:
        self.font_scale_switch.set_value(theme.font_scale())
        self._show_language()
        self.notify_toggle.set_checked_quietly(system_notification_on())
        self.mute_toggle.set_checked_quietly(game_sound.enabled())
        self.jitter_toggle.set_checked_quietly(click_jitter.enabled())
        self.tray_toggle.set_checked_quietly(tray_mode.enabled())
        self.status_bar_toggle.set_checked_quietly(game_status_bar.enabled())
        self.move_switch.set_value(move_mode(), quiet=True)
        self.version_button.setText(t(version_button_text()))
        self.wait_row.set_sub(self._waits_text())
        login = data.task_by_class_name("AutoLoginTask")
        if self.login_toggle is not None and login is not None:
            self.login_toggle.set_checked_quietly(bool(getattr(login, "enabled", False)))
        if self.home_button is not None:
            self.home_button.setEnabled(actions.can_start())
        self._show_hotkeys()
        self._refresh_clone()
