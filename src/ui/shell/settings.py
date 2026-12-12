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

# Supported UI languages: Simplified Chinese, English, or follow system.
LANGUAGE_LABELS = {
    "zh_CN": "简体中文",
    "en_US": "English",
    "auto": "跟随系统",
}


def _language_enum():
    from ok.ui.qt.common.config import Language

    return {
        "zh_CN": Language.CHINESE_SIMPLIFIED,
        "en_US": Language.ENGLISH,
        "auto": Language.AUTO,
    }


def language_mode() -> str | None:
    """The saved UI language as a LANGUAGE_LABELS key (None for others)."""
    try:
        from ok.ui.qt.common.config import cfg

        current = cfg.get(cfg.language)
    except Exception:
        return None
    for mode, language in _language_enum().items():
        if language == current:
            return mode
    return None


def set_language_mode(mode: str) -> None:
    from ok.ui.qt.common.config import cfg
    from qfluentwidgets import qconfig

    language = _language_enum().get(mode)
    if language is not None and cfg.get(cfg.language) != language:
        qconfig.set(cfg.language, language)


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
        self.reset_split_button = Button(
            "恢复默认", "secondary", "rotate-ccw", size="sm", on_click=self._reset_run_split
        )
        self.run_split_row = HubRow(
            "arrow-left-right",
            "首页运行栏宽",
            "",
            control=self.reset_split_button,
        )
        self._refresh_run_split()
        look.addWidget(self.run_split_row)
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
        # Leo 2026-12-11: the player chooses; off unless turned on here
        # (src/utils/click_jitter.py).
        self.jitter_toggle = Toggle(click_jitter.enabled())
        self.jitter_toggle.toggled.connect(click_jitter.set_enabled)
        game.addWidget(
            HubRow(
                "crosshair",
                "点击随机偏移和延迟",
                "普通点击随机偏移 3～5 像素，延迟浮动 10～30 毫秒。抽抽乐、救赎之塔、跑商和天赋技能练习保持原位",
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
                "查看结算截图与问题诊断截图（每次启动自动清理 15 天前文件）",
                on_click=lambda: actions.open_folder("screenshots"),
            )
        )
        self.body.addStretch(1)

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
        """Desktop Clone quality tiers, optional GPU/FPS boost, and undo."""
        from src.utils import clone_desktop, clone_quality

        self._clone = clone_desktop
        self._clone_quality = clone_quality
        self.clone_section = Text("桌面分身", "eyebrow")
        self.body.addWidget(self.clone_section)
        self.clone_card = Card()
        column = vbox(self.clone_card, (16, 8, 16, 8), 0)
        self.body.addWidget(self.clone_card)

        tier = clone_quality.current_tier()
        fps = clone_quality.current_fps(tier)
        self._shown_clone_profile = (tier, fps)
        self.clone_quality_switch = Segmented(
            list(clone_quality.TIERS),
            tier,
            labels={k: clone_quality.TIER_SPECS[k].label for k in clone_quality.TIERS},
        )
        self.clone_quality_switch.changed.connect(self._set_clone_quality)
        self.clone_quality_row = HubRow(
            "monitor",
            "画质与性能档位",
            clone_quality.tier_summary(tier, fps),
            control=self.clone_quality_switch,
        )
        column.addWidget(self.clone_quality_row)

        column.addWidget(Separator(indent=ROW_INDENT))
        fps_choices = clone_quality.fps_options(tier)
        self.clone_fps_switch = Segmented(
            [str(v) for v in fps_choices],
            str(fps),
            labels={str(v): f"{v} FPS" for v in fps_choices},
        )
        self.clone_fps_switch.changed.connect(self._set_clone_fps)
        self.clone_fps_row = HubRow(
            "sliders-horizontal",
            "目标帧率",
            clone_quality.fps_hint(tier, fps),
            control=self.clone_fps_switch,
        )
        column.addWidget(self.clone_fps_row)

        column.addWidget(Separator(indent=ROW_INDENT))
        self.clone_boost_button = Button(
            "应用到系统", "secondary", "sparkles", size="sm", on_click=self._apply_clone_boost
        )
        self.clone_boost_row = HubRow(
            "zap",
            "系统级流畅度优化",
            "可选：按当前档位与目标帧率写入 Windows 远程桌面 GPU 硬件编码与帧率上限（需管理员权限，还原分身时自动恢复）",
            control=self.clone_boost_button,
        )
        column.addWidget(self.clone_boost_row)

        self.clone_undo_sep = Separator(indent=ROW_INDENT)
        column.addWidget(self.clone_undo_sep)
        self.clone_undo_row = HubRow(
            "rotate-ccw",
            "还原桌面分身",
            "将首次配置修改的 Windows 系统设置全部恢复默认",
            control=Button(
                "还原", "secondary", "rotate-ccw", size="sm", on_click=self._clone_undo
            ),
        )
        column.addWidget(self.clone_undo_row)
        self._refresh_clone()

    def _sync_clone_fps_switch(self, tier: str, fps: int) -> None:
        choices = self._clone_quality.fps_options(tier)
        self.clone_fps_switch.set_options(
            [str(v) for v in choices],
            str(fps),
            labels={str(v): f"{v} FPS" for v in choices},
        )

    def _set_clone_quality(self, tier: str) -> None:
        saved = self._clone_quality.set_tier(tier)
        fps = self._clone_quality.current_fps(saved)
        self._shown_clone_profile = (saved, fps)
        self._sync_clone_fps_switch(saved, fps)
        self.clone_quality_row.set_sub(f"{self._clone_quality.tier_summary(saved, fps)}（重开桌面分身窗口后生效）")
        self.clone_fps_row.set_sub(self._clone_quality.fps_hint(saved, fps))

    def _set_clone_fps(self, fps_text: str) -> None:
        tier = self._clone_quality.current_tier()
        saved_fps = self._clone_quality.set_fps(fps_text, tier=tier)
        self._shown_clone_profile = (tier, saved_fps)
        self.clone_quality_row.set_sub(self._clone_quality.tier_summary(tier, saved_fps))
        self.clone_fps_row.set_sub(self._clone_quality.fps_hint(tier, saved_fps))

    def _apply_clone_boost(self) -> None:
        tier = self._clone_quality.current_tier()
        fps = self._clone_quality.current_fps(tier)
        ok = self._clone_quality.apply_system_optimization(tier, fps)
        spec = self._clone_quality.tier_spec(tier)
        if ok:
            self.clone_boost_row.set_sub(f"已应用「{spec.label} · {fps} FPS」系统优化，重启桌面分身窗口后生效")
        else:
            self.clone_boost_row.set_sub("未完成系统优化（已取消权限确认或写入失败）")

    def _refresh_clone(self) -> None:
        clone = self._clone
        supported = clone.supported() and not clone.in_clone()
        ready = clone.ready()
        self.clone_section.setVisible(supported)
        self.clone_card.setVisible(supported)
        self.clone_undo_sep.setVisible(ready)
        self.clone_undo_row.setVisible(ready)
        tier = self._clone_quality.current_tier()
        fps = self._clone_quality.current_fps(tier)
        self.clone_quality_switch.set_value(tier)
        self._sync_clone_fps_switch(tier, fps)
        if self._shown_clone_profile != (tier, fps):
            self._shown_clone_profile = (tier, fps)
            self.clone_quality_row.set_sub(self._clone_quality.tier_summary(tier, fps))
            self.clone_fps_row.set_sub(self._clone_quality.fps_hint(tier, fps))

    def _clone_undo(self) -> None:
        from qfluentwidgets import MessageBox

        box = MessageBox(
            t("还原桌面分身"),
            t("确定要恢复桌面分身的全部系统设置吗？分身内的游戏与工具将一并关闭。"),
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

    def _reset_run_split(self) -> None:
        theme.set_run_timeline_width(None)
        self._refresh_run_split()

    def _refresh_run_split(self) -> None:
        custom = theme.run_timeline_width()
        if custom is None:
            self.run_split_row.set_sub(
                "当前使用默认宽度。运行时可拖动看板与任务列表之间的分割线调整宽度"
            )
            self.reset_split_button.setEnabled(False)
        else:
            self.run_split_row.set_sub(
                tf("当前任务列表宽度 {px}px；可点击右侧按钮恢复默认分配", px=custom)
            )
            self.reset_split_button.setEnabled(True)

    def refresh(self) -> None:
        self.font_scale_switch.set_value(theme.font_scale())
        self._refresh_run_split()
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
