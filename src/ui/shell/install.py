"""Puts the new sidebar and pages into ok's main window.

The old navigation is only hidden.  Its pages stay in the stacked widget
but no longer open from the new window: Leo (2026-10-03) wants none of the
old pages kept, and what he uses moved to the new 设置 and 首页.  Installed
from ``Globals.on_show_main_window``, after the other window hooks and
before the window is first shown.
"""

from __future__ import annotations

from ok import Logger
from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget

from src.compat.minimized_guard import install_minimized_guard
from src.ui.shell import actions, data, theme
from src.ui.shell.motion import PageCover
from src.utils import plugin_manager

logger = Logger.get_logger(__name__)

MIN_WIDTH = 940
MIN_HEIGHT = 600
# How often the keep-awake request follows the runs (well under any sleep timeout).
KEEP_AWAKE_CHECK_MS = 5000


LATER_PAGES_DELAY_MS = 100


class LaterPages(dict):
    """The shell's pages; some are made later (see Shell.__init__).

    ``pages[key]`` / ``pages.get(key)`` for a page not made yet makes all the
    waiting ones first, in their order, so a caller never misses one.
    ``items()`` / ``values()`` list the pages made so far.
    """

    def __init__(self, add_page):
        super().__init__()
        self._waiting: list[tuple[str, object]] = []
        self._add_page = add_page

    def later(self, key: str, make) -> None:
        self._waiting.append((key, make))

    def waiting(self) -> list[str]:
        return [key for key, _ in self._waiting]

    def build_waiting(self) -> None:
        while self._waiting:
            key, make = self._waiting.pop(0)
            try:
                page = make()
            except Exception as exc:
                logger.error(f"page {key} could not be built", exc)
                continue
            dict.__setitem__(self, key, page)
            self._add_page(page)

    def __getitem__(self, key):
        if not dict.__contains__(self, key) and self._waiting:
            self.build_waiting()
        return dict.__getitem__(self, key)

    def get(self, key, default=None):
        if not dict.__contains__(self, key) and self._waiting:
            self.build_waiting()
        return dict.get(self, key, default)

    def __contains__(self, key):
        return dict.__contains__(self, key) or key in self.waiting()


def guarded_build(pages: LaterPages):
    from src.ui.shell.safe import guarded

    return guarded("build the other pages", pages.build_waiting)


def _shutdown_sidecar() -> None:
    plugin_manager.stop_sidecar_if_loaded()


class Shell(QObject):
    """Owns the sidebar and the new pages; keeps the sidebar on the shown page."""

    def __init__(self, window):
        super().__init__(window)
        from src.ui.shell.gacha_page import GachaPage
        from src.ui.shell.home import HomePage
        from src.ui.shell.map_page import MapPage
        from src.ui.shell.overview_page import OverviewPage
        from src.ui.shell.settings import SettingsPage
        from src.ui.shell.sidebar import Sidebar
        from src.ui.shell.skill_practice_page import SkillPracticePage
        from src.ui.shell.story_page import StoryPage
        from src.ui.shell.talos_page import TalosPage
        from src.ui.shell.task_page import TaskPage
        from src.ui.shell.trade import TradePage

        self.window = window
        self.pages = LaterPages(self._add_later_page)
        self._plugin_page_keys: set[str] = set()
        self._active_page_key: str | None = None
        self.pages["overview"] = OverviewPage(navigate=self.navigate)
        self.pages["home"] = HomePage(self.open_task, self.navigate)
        self.pages.later(
            "daily",
            lambda: TaskPage(
                "shellDaily", "日常编排", batch_name=data.DAILY_BATCH, navigate=self.navigate
            ),
        )
        self.pages.later("trade", TradePage)
        self.pages.later("map", MapPage)
        self.pages.later("story", StoryPage)
        self.pages.later("talos", TalosPage)
        self.pages.later("gacha", GachaPage)
        self.pages.later("skill_practice", lambda: SkillPracticePage(navigate=self.navigate))
        self.pages.later("plugins", self._make_plugins_page)
        self.pages.later("settings", lambda: SettingsPage(window))
        self.sidebar = Sidebar(window)
        self.sidebar.navigate.connect(self._sidebar_clicked)
        from src.ui.shell.about_page import AboutPage

        self.pages["about"] = AboutPage(
            window, self.sidebar, navigate=self.navigate, on_plugins_changed=self.sync_plugins
        )
        self.pages["about"].schedule_portable_check()
        from src.ui.shell.guide_page import GuidePage

        self.pages["guide"] = GuidePage(self.navigate, self.sidebar)
        from src.ui.shell.clone_guide_page import CloneGuidePage

        self.pages.later("clone", CloneGuidePage)
        from src.ui.shell.problem_page import ProblemPage

        self.pages.later("problem", ProblemPage)

        # Everything above only builds widgets; from here on the window changes.
        stack = window.stackedWidget
        if hasattr(stack, "setAnimationEnabled"):
            stack.setAnimationEnabled(False)
        for page in self.pages.values():
            page.setProperty("isStackedTransparent", True)
            stack.addWidget(page)
        window.hBoxLayout.insertWidget(0, self.sidebar)
        self.sync_plugins()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(_shutdown_sidecar)
        _hide_old_navigation(window)
        _silence_legacy_background(window)
        _tidy_title_bar(window)
        _use_flat_background(window)
        theme.sync_fluent_accent()
        theme.on_theme_changed(self, theme.sync_fluent_accent)
        if window.minimumWidth() < MIN_WIDTH or window.minimumHeight() < MIN_HEIGHT:
            window.setMinimumSize(
                max(window.minimumWidth(), MIN_WIDTH), max(window.minimumHeight(), MIN_HEIGHT)
            )

        self.cover = PageCover(stack)
        from src.ui.shell.nav_history import BackForward, History

        # 上一页 / 下一页 like a browser (Leo 2026-10-10).
        self.history = History()
        self.back_forward = BackForward(window, self.go_back, self.go_forward)
        _drop_old_touch_guards(window)
        stack.currentChanged.connect(self._on_page_changed)
        self._take_over_start_switch()
        actions.on_started(self._after_start)
        window.switchTo(self.pages["home"])
        self._on_page_changed(stack.currentIndex())
        from src.ui.shell import clone_flow

        clone_flow.run_pending_job_soon()
        clone_flow.watch_paused_startup(window)
        # What the run in the 桌面分身 notifies shows here (player 2026-12-03).
        clone_flow.watch_clone_notices(window)
        from src.ui.shell import player_call_card

        # 「需要你」: a run waiting for the player rings and shows a card
        # (player 2026-12-03 「提示音…弹窗提醒」).
        player_call_card.start(self)
        from src.ui.shell import sound_watch

        # 设置「跑的时候游戏静音」 (Leo 2026-10-09).
        self._sound_timer = sound_watch.start(self)
        from src.ui.shell import tray

        # 设置「最小化到托盘」 (player 2026-12-04).
        tray.start(window)
        from src.ui.shell import game_status

        # 设置「游戏里显示执行状态」 (YES-BD2 #60, Leo 2026-10-28).
        self._game_status = game_status.start(self, self._on_hotkey)
        self._start_hotkeys()
        from src.ui.shell import autorun

        # The player's 「打开工具就自动跑」 on 首页 (Leo 2026-10-09), or 定时启动
        # opened the tool (Leo 2026-10-22).
        QTimer.singleShot(1500, autorun.schedule_on_open)
        from src.ui.shell import schedule_ui

        # 定时启动 while the tool is open: the Windows task's copy exits then.
        self._schedule_watch = schedule_ui.start_watch(self)
        from src.ui.shell import new_setting_notice

        # Settings an update changed, shown once (Leo 2026-10-12).
        new_setting_notice.schedule(self)
        self._start_keep_awake()
        # Once the window has painted.
        QTimer.singleShot(LATER_PAGES_DELAY_MS, guarded_build(self.pages))

    def _add_later_page(self, page: QWidget) -> None:
        page.setProperty("isStackedTransparent", True)
        self.window.stackedWidget.addWidget(page)

    def _make_plugins_page(self) -> QWidget:
        from src.ui.shell.plugins_page import PluginsPage

        return PluginsPage(
            on_plugins_changed=self.sync_plugins,
            parent=self.window.stackedWidget,
            navigate=self.navigate,
        )

    def _make_plugin_page(self, feature: plugin_manager.PluginFeature) -> QWidget:
        from src.ui.shell.fishing_page import FishingPage
        from src.ui.shell.lastnight_page import LastNightPage
        from src.ui.shell.page import Page
        from src.ui.shell.soul_page import SoulPage
        from src.ui.shell.territory_defense_page import TerritoryDefensePage
        from src.ui.shell.territory_page import TerritoryPage

        stack = self.window.stackedWidget
        page_type = {
            "soul": SoulPage,
            "lastnight": LastNightPage,
            "fishing": FishingPage,
            "territory": TerritoryPage,
            "territorydefense": TerritoryDefensePage,
        }.get(feature.key)
        if page_type is not None:
            page = page_type(parent=stack)
            if hasattr(page, "set_navigate"):
                page.set_navigate(self.navigate)
            return page
        return Page(f"shellPlugin_{feature.key}", feature.title, parent=stack)

    def sync_plugins(self) -> None:
        features = plugin_manager.active_features()
        active_keys = {feature.key for feature in features}
        self.sidebar.sync_plugin_items([(f.key, f.title, f.icon) for f in features])
        stack = self.window.stackedWidget
        for key in self._plugin_page_keys - active_keys:
            page = self.pages[key]
            if stack.currentWidget() is page:
                self.navigate("plugins" if self.pages.get("plugins") is not None else "home")
            self.pages.pop(key)
            stack.removeWidget(page)
            page.hide()
            page.deleteLater()
            self.history.discard(key)
        self._plugin_page_keys.intersection_update(active_keys)

        for feature in features:
            if feature.key not in self.pages:
                page = self._make_plugin_page(feature)
                self.pages[feature.key] = page
                self._add_later_page(page)
                self._plugin_page_keys.add(feature.key)

        if "plugins" in self.sidebar.items:
            self.sidebar.items["plugins"].set_badge("")
        home = dict.get(self.pages, "home")
        if home is not None and hasattr(home, "refresh_tools"):
            home.refresh_tools()
        plugins = dict.get(self.pages, "plugins")
        if plugins is not None and hasattr(plugins, "refresh"):
            plugins.refresh()
        about = dict.get(self.pages, "about")
        if about is not None and hasattr(about, "refresh_plugin_status"):
            about.refresh_plugin_status()
        elif about is not None and hasattr(about, "_plugin_updates_available"):
            about._plugin_updates_available([])

    # ------------------------------------------------------------ keep awake

    def _start_keep_awake(self) -> None:
        """The PC does not sleep while a run goes (Leo 2026-10-09)."""
        from src.ui.shell.safe import guarded

        self._awake_timer = QTimer(self)
        self._awake_timer.timeout.connect(guarded("keep awake", self._keep_awake))
        self._awake_timer.start(KEEP_AWAKE_CHECK_MS)

    def _keep_awake(self) -> None:
        from src.ui.shell import clone_flow
        from src.utils import keep_awake

        task = data.current_task()
        here = (task is not None and task in data.onetime_tasks()) or data.waiting_for_login()
        paused = bool(getattr(task, "paused", False)) if task is not None else False
        level = keep_awake.level_for(
            here, paused, clone_flow.busy_in_clone(), keep_awake.on_clone_desktop()
        )
        keep_awake.apply(level)

    # ------------------------------------------------------------ hotkeys

    hotkey_pressed = Signal(str)

    def _start_hotkeys(self) -> None:
        """暂停/停止 keys anywhere, even with the game in front (Leo 2026-10-09)."""
        from src.ui.shell import hotkeys

        self.hotkey_pressed.connect(self._on_hotkey)  # queued: pressed on the hotkey thread
        hotkeys.start(self.hotkey_pressed.emit)

    def _on_hotkey(self, action: str) -> None:
        from src.ui.shell import clone_flow, hotkeys

        if (
            not data.busy()
            and clone_flow.remote_task() is not None
            and not clone_flow.front_is_ours()
        ):
            logger.info(
                f"hotkey {action}: the run is in the 桌面分身 and another app is in front, ignored"
            )
            return
        home = self.pages["home"]
        if action == hotkeys.PAUSE:
            home._pause(source="hotkey")
        elif action == hotkeys.STOP:
            home._stop(source="hotkey")

    # ------------------------------------------------------------ navigation

    def navigate(self, key: str) -> None:
        if key in ("task:跑商", "task:每日跑商", "task:循环砍价"):
            self.navigate("trade")
            return
        if key == "task:每周跑图":
            self.navigate("map")
            return
        if key.startswith("task:"):
            task_key = key[5:]
            page = self.pages.get("daily")
            if page is None:
                return
            canonical = f"task:{data.SETTLE_KEY}" if task_key in data.SETTLE_PARTS else key
            self._active_page_key = canonical
            self.window.switchTo(page)
            select = getattr(page, "select", None)
            if callable(select):
                select(task_key)
            self.history.arrived(canonical)
            self.sidebar.select(canonical)
            return
        if key == "daily":
            page = self.pages.get("daily")
            if page is None:
                return
            self._active_page_key = "daily"
            self.window.switchTo(page)
            show_overview = getattr(page, "show_overview", None)
            if callable(show_overview):
                show_overview()
            self.history.arrived("daily")
            self.sidebar.select("daily")
            return
        page = self.pages.get(key)
        if page is not None:
            self._active_page_key = key
            self.window.switchTo(page)
        else:
            from src.utils.sidecar_client import FEATURE_TITLES

            if key in FEATURE_TITLES:
                self.navigate("plugins")

    def go_back(self) -> None:
        self._go(self.history.go_back())

    def go_forward(self) -> None:
        self._go(self.history.go_forward())

    def _go(self, key: str | None) -> None:
        # The page change this causes (now or when the switch animation
        # ends) is not a new step: History expects it.
        if key is not None:
            self.navigate(key)

    def _sidebar_clicked(self, key: str) -> None:
        if key == "home":
            # Leo 2026-10-09: 首页 in the sidebar leaves a finished run's 结算.
            self.pages["home"].leave_summary()
        self.navigate(key)

    def _after_start(self) -> None:
        self.navigate("overview")

    def open_task(self, page_key: str, task_key: str) -> None:
        if page_key == "daily":
            if task_key in ("跑商", "每日跑商", "循环砍价"):
                self.navigate("trade")
                return
            if task_key == "每周跑图":
                self.navigate("map")
                return
            self.navigate(f"task:{task_key}")
            return
        page = self.pages.get(page_key)
        if page is None:
            return
        self.navigate(page_key)
        select = getattr(page, "select", None)
        if callable(select):
            select(task_key)

    def _on_page_changed(self, _index: int) -> None:
        current = self.window.stackedWidget.currentWidget()
        for key, page in self.pages.items():
            if page is current:
                effective_key = (
                    self._active_page_key
                    if key == "daily"
                    and self._active_page_key
                    and self._active_page_key.startswith("task:")
                    else key
                )
                self.history.arrived(effective_key)
                self.sidebar.select(effective_key)
                return
        if current is getattr(self.window, "about_tab", None):
            # ok opens its old About page after an update or a copyright
            # notice; the new one has its update controls and notes.
            QTimer.singleShot(0, lambda: self.window.switchTo(self.pages["about"]))
        elif current is not None:
            # An old page ok itself switched to: its start page (window,
            # capture and interaction lists, developer tools) when the game
            # window was minimized or the game did not start.  Leo 2026-10-10
            # saw it pop up: 「这画面应该要移除掉」.  Its message still shows
            # as a bar over the window. Keep the run on the overview.
            logger.info(f"ok opened an old page ({type(current).__name__})")

            def return_to_overview():
                if self.window.stackedWidget.currentWidget() is current:
                    self.navigate("overview")

            QTimer.singleShot(0, return_to_overview)

    # ------------------------------------------------------------ start / pause

    def _take_over_start_switch(self) -> None:
        """ok jumps to its old task list on start; keep the unified overview visible."""
        from ok.core.events import communicate

        communicate.executor_paused.disconnect(self.window.executor_paused)
        communicate.executor_paused.connect(self._executor_paused)

    def _executor_paused(self, paused: bool) -> None:
        window = self.window
        if not paused and window.stackedWidget.currentWidget() is getattr(
            window, "start_tab", None
        ):
            self.navigate("overview")
        window.show_notification(
            window.tr("Start Success.") if not paused else window.tr("Pause Success."), tray=False
        )


def _noop(*_args, **_kwargs) -> None:
    return None


def _drop_old_touch_guards(window) -> None:
    """Take the old pages' touch-scroll guards off the application.

    Every old ok page installs one app-wide Python event filter, so every
    paint, hover and timer event in the whole app ran through a dozen Python
    calls (about 40% of a repaint here).  The old pages no longer open from
    the new window, so their guards only cost time.
    """
    from PySide6.QtWidgets import QAbstractScrollArea, QApplication

    app = QApplication.instance()
    dropped = 0
    for area in window.findChildren(QAbstractScrollArea):
        guard = getattr(area, "_touch_scroll_click_guard", None)
        if guard is not None and app is not None:
            app.removeEventFilter(guard)
            dropped += 1
    logger.info(f"dropped {dropped} old touch-scroll guards")


def _hide_old_navigation(window) -> None:
    """Hide ok's navigation for good, including its pop-over menu mode."""
    nav = window.navigationInterface
    panel = nav.panel
    for target in (nav, panel):
        target.expand = _noop
        target.toggle = _noop
    # The panel watches window resizes to collapse/expand itself.
    window.removeEventFilter(panel)
    if panel.parent() is not nav:
        # A narrow window had already popped the panel over the pages.
        panel.hide()
        panel.setParent(nav)
        panel.move(0, 0)
    nav.hide()


def _silence_legacy_background(window) -> None:
    """Stop ok-script's hidden legacy update checks, dialogs and polling timers.

    Without this, ok's hidden MainWindow schedules a legacy update check 30 s
    after startup, keeps hidden TaskTab 1-second timers and StartCard's 100 ms
    hotkey thread running, lets legacy StartCard status bars or copyright
    dialogs flash, and emits idle 'Game Exited' popups when no task is active.
    """
    timer = getattr(window, "update_check_timer", None)
    if timer is not None and hasattr(timer, "stop"):
        try:
            timer.stop()
        except Exception:
            pass

    try:
        from ok.core.events import communicate
    except Exception:
        communicate = None

    old_copyright = getattr(window, "show_update_copyright", None)
    if communicate is not None and callable(old_copyright):
        try:
            communicate.copyright.disconnect(old_copyright)
        except Exception:
            pass

    for attr in (
        "_schedule_update_check",
        "show_startup_version_change_notice",
        "show_update_copyright",
    ):
        if hasattr(window, attr):
            try:
                setattr(window, attr, _noop)
            except Exception:
                pass

    cfg = getattr(window, "main_window_config", None)
    ver = getattr(window, "version", None)
    if cfg is not None and ver is not None:
        try:
            cfg["last_version"] = ver
        except Exception:
            pass

    about_tab = getattr(window, "about_tab", None)
    if about_tab is not None:
        if hasattr(about_tab, "check_for_updates"):
            try:
                about_tab.check_for_updates = _noop
            except Exception:
                pass
        update_card = getattr(about_tab, "update_card", None)
        if update_card is not None and hasattr(update_card, "check_for_updates"):
            try:
                update_card.check_for_updates = _noop
            except Exception:
                pass

    legacy_tabs = []
    for tab_name in (
        "onetime_tab",
        "trigger_tab",
        "schedule_tab",
    ):
        tab = getattr(window, tab_name, None)
        if tab is not None:
            legacy_tabs.append(tab)
    grouped = getattr(window, "grouped_task_tabs", None)
    if isinstance(grouped, (list, tuple)):
        legacy_tabs.extend(t for t in grouped if t is not None)
    imported = getattr(window, "imported_tabs", None)
    if isinstance(imported, dict):
        legacy_tabs.extend(t for t in imported.values() if t is not None)

    for tab in legacy_tabs:
        tab_timer = getattr(tab, "timer", None)
        if tab_timer is not None and hasattr(tab_timer, "stop"):
            try:
                tab_timer.stop()
            except Exception:
                pass
        schedule_manager = getattr(tab, "schedule_manager", None)
        stop_sync = getattr(schedule_manager, "stop_background_sync", None)
        if callable(stop_sync):
            try:
                stop_sync()
            except Exception:
                pass

    start_card = getattr(getattr(window, "start_tab", None), "start_card", None)
    if start_card is not None:
        status_bar = getattr(start_card, "status_bar", None)
        if status_bar is not None:
            rotate = getattr(status_bar, "rotateTimer", None)
            if rotate is not None and hasattr(rotate, "stop"):
                try:
                    rotate.stop()
                except Exception:
                    pass
            try:
                status_bar.hide()
                status_bar.show = _noop
            except Exception:
                pass

        if communicate is not None:
            for sig_name, slot_name in (
                ("window", "update_status"),
                ("executor_paused", "update_status"),
                ("task", "update_task"),
            ):
                sig = getattr(communicate, sig_name, None)
                slot = getattr(start_card, slot_name, None)
                if sig is not None and callable(slot):
                    try:
                        sig.disconnect(slot)
                    except Exception:
                        pass

        for attr in ("check_hotkey", "update_status", "update_task"):
            if hasattr(start_card, attr):
                try:
                    setattr(start_card, attr, _noop)
                except Exception:
                    pass

        handler = getattr(start_card, "handler", None)
        stop_handler = getattr(handler, "stop", None)
        if callable(stop_handler):
            try:
                stop_handler()
            except Exception:
                pass

    _install_notification_guards(window, getattr(communicate, "notification", None))


def _install_notification_guards(window, notification_signal) -> None:
    original = getattr(window, "show_notification", None)
    _guard_idle_notifications(window)
    install_minimized_guard(window)
    guarded = getattr(window, "show_notification", None)
    if notification_signal is not None and guarded is not original:
        # Qt retains the callable it connected during MainWindow construction.
        notification_signal.disconnect(original)
        try:
            notification_signal.connect(guarded, Qt.ConnectionType.QueuedConnection)
        except TypeError:
            notification_signal.connect(guarded)


def _guard_idle_notifications(window) -> None:
    """Suppress spurious idle 'Game Exited' popups when no task is running."""
    orig = getattr(window, "show_notification", None)
    if not callable(orig) or getattr(orig, "_may_bd2_idle_notify_guard", None) is True:
        return

    def guarded_show_notification(
        message,
        title=None,
        error=False,
        tray=False,
        show_tab=None,
        params=None,
        images=None,
    ):
        if message == "Game Exited" and not data.busy() and not data.waiting_for_login():
            logger.info("suppressed idle 'Game Exited' notification")
            return None
        return orig(message, title, error, tray, show_tab, params, images)

    guarded_show_notification._may_bd2_idle_notify_guard = True
    try:
        window.show_notification = guarded_show_notification
    except Exception:
        pass


def _tidy_title_bar(window) -> None:
    """The sidebar shows the name; keep the title bar for dragging and buttons."""
    bar = getattr(window, "titleBar", None)
    if bar is None:
        return
    for name in ("iconLabel", "titleLabel"):
        label = getattr(bar, name, None)
        if label is not None:
            label.hide()
    bar.raise_()


def _use_flat_background(window) -> None:
    """Plain ground colour instead of Windows 11 Mica, in both themes."""
    try:
        window.setMicaEffectEnabled(False)
    except Exception as exc:
        logger.warning(f"shell: mica off failed: {exc}")
    window.setCustomBackgroundColor(QColor(theme.LIGHT["bg"]), QColor(theme.DARK["bg"]))


def install_shell(window) -> Shell | None:
    if getattr(window, "_bd2_shell", None) is not None:
        return window._bd2_shell
    try:
        shell = Shell(window)
    except Exception as exc:
        logger.error("new main window pages failed, keeping the old ones", exc)
        return None
    window._bd2_shell = shell
    logger.info("new main window pages installed")
    return shell
