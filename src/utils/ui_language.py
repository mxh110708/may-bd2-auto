"""设置页与问题摘要共用的界面语言配置。"""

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
