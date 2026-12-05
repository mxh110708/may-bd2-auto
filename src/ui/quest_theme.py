"""App fonts: bundled LXGW WenKai Screen (霞鹜文楷) first, Windows UI fonts as fallback.

Only Simplified Chinese (zh_CN) and English (en_US) are supported; both share
the same unified font stack so Chinese and Latin characters stay visually
consistent across the whole application.
"""

from __future__ import annotations

from pathlib import Path

APP_FONT_FAMILIES = (
    "LXGW WenKai Screen",
    "LXGW WenKai",
    "Segoe UI",
    "Microsoft YaHei UI",
)
_FONT_FILES = ("LXGWWenKaiScreen.ttf",)


def font_families(_locale_name: str | None = None) -> tuple[str, ...]:
    """Unified font stack for Simplified Chinese and English."""
    return APP_FONT_FAMILIES


def _install_framework_fonts(families_list: tuple[str, ...]) -> None:
    """Keep upstream QSS from overriding the application's UI font families."""
    from ok.ui.qt.common.style_sheet import StyleSheet
    from ok.ui.qt.start.LogWindow import LogWindow
    from ok.ui.qt.util import app as app_module

    if getattr(StyleSheet, "_bd2_fonts_installed", False):
        return
    original_content = StyleSheet.content
    original_log_theme = LogWindow._apply_theme
    original_init = app_module.init_app_config
    families = ", ".join(f"'{family}'" for family in families_list)

    def content(self, *args, **kwargs):
        qss = original_content(self, *args, **kwargs)
        qss = qss.replace("'Segoe UI', 'Microsoft YaHei', 'PingFang SC'", families)
        qss = qss.replace(
            '"Segoe UI SemiBold", "Microsoft YaHei", \'PingFang SC\'',
            families,
        )
        return qss.replace("'Microsoft YaHei Light'", families + "; font-weight: 300")

    def log_theme(self):
        original_log_theme(self)
        self.status_label.setStyleSheet(f"font-family: {families};")

    def init_app_config():
        result = original_init()
        apply_app_font()
        return result

    from qfluentwidgets import StrongBodyLabel, getFont

    StrongBodyLabel.getFont = lambda self: getFont(14)

    StyleSheet.content = content
    LogWindow._apply_theme = log_theme
    app_module.init_app_config = init_app_config
    StyleSheet._bd2_fonts_installed = True


def apply_app_font() -> None:
    """Apply the project font stack before qfluentwidgets builds controls."""
    from ok.ui.qt.common.config import cfg as _cfg  # noqa: F401
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import setFontFamilies

    app = QApplication.instance()
    if app is not None and not app.property("bd2_bundled_font_loaded"):
        from PySide6.QtGui import QFontDatabase

        folder = Path(__file__).resolve().parents[2] / "assets/fonts"
        font_ids = [QFontDatabase.addApplicationFont(str(folder / name)) for name in _FONT_FILES]
        app.setProperty("bd2_bundled_font_loaded", all(font_id >= 0 for font_id in font_ids))

    families = list(font_families())
    setFontFamilies(families, save=False)
    _install_framework_fonts(tuple(families))

    if app is None:
        return
    font = app.font()
    font.setFamilies(families)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
