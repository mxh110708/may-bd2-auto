"""仅为历史非国服截图统一 OCR 字形，保留原始识别位置、置信度和数值。"""

from __future__ import annotations

import ctypes


def fixture_text(text: str) -> str:
    if not text:
        return text
    buf = ctypes.create_unicode_buffer(2 * len(text) + 2)
    if not ctypes.windll.kernel32.LCMapStringEx(
        "zh-CN", 0x02000000, text, -1, buf, len(buf), None, None, 0
    ):
        raise ctypes.WinError()
    return (buf.value.replace("伺服器", "服务器").replace("连线", "连接")
            .replace("谘询纪录", "谈心记录").replace("後", "后"))
