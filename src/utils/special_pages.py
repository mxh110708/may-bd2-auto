"""通过专属标题、战斗状态和按钮位置辨认特殊玩法，避免启动后重复等待登录。"""

from __future__ import annotations

import re

from src.utils import field_battle, known_popups
from src.utils.ocr_utils import keyword_match_count, normalize_ocr_text

SOUL_LOBBY = "魂之盘大厅"
SOUL_FIGHT = "魂之盘战斗"
SOUL_RESULT = "魂之盘结算"
ARENA_LOBBY = "黄金竞技场"
FIGHT = "战斗"
FIGHT_MENU = "战斗的暂停菜单"
FIGHT_LEAVE = "战斗的离开确认"
FIGHT_RESULT = "战斗结算"
GACHA_RESULT = "无限抽抽乐结果"
TAP_RESULT = "玩法结算"
DOOM_FIGHT = "末日之书战斗"
DOOM_RESULT = "末日之书结算"
# These two have the field's key caps and are no field (no quick switch at the
# field's place, no map): see BaseBD2Task._recent_cartridge_left_no_field.
LOBBIES = (SOUL_LOBBY, ARENA_LOBBY)

SOUL_LIST_WORD = "棋盘列表"
SOUL_COUNT_WORDS = ("关卡阶段", "挑战次数")
# 魂之盘's fight says 「STAGE.5」 at the top centre, a turn fight 「TURN.7」.
SOUL_FIGHT_TITLE = re.compile(r"^stage\.?\d{1,2}$")
TOP_SHARE = 0.06
ARENA_WORDS = ("阵形设置", "胜利分")
RESULT_TITLES = ("victory", "defeat", "battleend")
GACHA_WORDS = ("再抽一次", "确定结果")
# 救赎之塔's 攻略完毕, 末日之书's 创造新纪录: any press on the picture goes on.
TAP_RESULT_WORDS = ("攻略完毕", "创造新纪录")
# 「是否中断当前进行中的战斗？」 (简中), 「確定要停止當前戰鬥嗎？」 (繁中).
LEAVE_QUESTIONS = ("是否中断当前进行中的战斗", "确定要停止当前战斗吗", "确定要停止当前战门吗")
LEAVE_WORD = "离开"
# 末日之书's fight counts 「20次中12次攻擊中」 (lower left), with TOTAL DAMAGE
# and TOP RECORD at the right.
DOOM_COUNT = re.compile(r"\d{1,2}次中\d{1,2}次攻击中")
DOOM_FIGHT_TITLES = ("totaldamage", "toprecord")
DOOM_TITLE_RATIO = 0.8
DOOM_RESULT_WORDS = ("最终伤害", "全体最高伤害")
# A result page's way out in its bottom row: 「离开」 (末日之书), 「返回」 (魔兽).
RESULT_LEAVE_WORDS = (LEAVE_WORD, "返回")
RESULT_BUTTON_ROW = 0.88


_GLYPHS = str.maketrans(
    "盤關階戰數離開確認當鬥嗎擊續暫練習結束傷創紀錄終體獲陣設勝點斷進禮買費鑽",
    "盘关阶战数离开确认当斗吗击续暂练习结束伤创纪录终体获阵设胜点断进礼买费钻",
)


def _word(box) -> str:
    return normalize_ocr_text(getattr(box, "name", "")).translate(_GLYPHS)


def _named(boxes) -> list[tuple[str, object]]:
    return [(_word(box), box) for box in boxes or ()]


def _middle(box) -> float:
    return float(box.y) + float(box.height) / 2


def _paused(named) -> bool:
    words = {word for word, _ in named}
    return bool(words & {"继续", "点击继续"}) and bool(words & {"暂停", "重新挑战", "练习结束"})


def result_leave(boxes, height: int):
    """「离开」 or 「返回」 in the bottom row of a result page, or None."""
    named = _named(boxes)
    matches = [
        box for text, box in named
        if (text in RESULT_LEAVE_WORDS or re.fullmatch(r"[a-z0-9](?:离开|返回)", text))
        and _middle(box) >= RESULT_BUTTON_ROW * height
    ]
    if len(matches) != 1:
        return None
    # 战败后的返回只能走野外战斗的严格判定，不能在这里按位置放宽。
    if any(text.strip("!！.-") == "defeat" for text, _ in named):
        if field_battle.end_button(boxes) is not matches[0]:
            return None
    return matches[0]


def obstructed(boxes) -> bool:
    """禁止透过费用、奖励或确认弹窗操作战斗画面。"""
    return any(
        word in text
        for text, _ in _named(boxes)
        for word in ("确认", "取消", "购买", "消耗钻石", "关闭", "￥", "¥", "$")
    )


def _doom_fight(named, text: str) -> bool:
    return bool(DOOM_COUNT.search(text)) or all(
        any(
            keyword_match_count(word, (title,), fuzzy_ratio=DOOM_TITLE_RATIO)
            for word, _box in named
        )
        for title in DOOM_FIGHT_TITLES
    )


def name(boxes, height: int) -> str:
    """Which special gameplay page these whole-frame boxes are, or ""."""
    named = _named(boxes)
    if not named:
        return ""
    text = "".join(word for word, _box in named)
    if any(word.rstrip("？?") in LEAVE_QUESTIONS for word, _ in named) and {"取消", "确认"} <= {
        word for word, _ in named
    }:
        return FIGHT_LEAVE
    if known_popups.is_battle_menu(boxes) or _paused(named):
        return FIGHT_MENU
    if SOUL_LIST_WORD in text:
        return SOUL_LOBBY
    if all(word in text for word in SOUL_COUNT_WORDS):
        return SOUL_RESULT
    if any(
        SOUL_FIGHT_TITLE.match(word) and _middle(box) <= TOP_SHARE * height for word, box in named
    ):
        return SOUL_FIGHT
    if all(word in text for word in ARENA_WORDS):
        return ARENA_LOBBY
    if any(word.strip("!！.-") in RESULT_TITLES for word, _ in named) or (
        "ivictory" in text and "result" in text and result_leave(boxes, height) is not None
    ):
        return FIGHT_RESULT
    if field_battle.in_battle(boxes):
        return FIGHT
    if _doom_fight(named, text):
        return DOOM_FIGHT
    if any(word in text for word in DOOM_RESULT_WORDS) and result_leave(boxes, height) is not None:
        return DOOM_RESULT
    if all(word in text for word in GACHA_WORDS):
        return GACHA_RESULT
    if any(word in text for word in TAP_RESULT_WORDS):
        return TAP_RESULT
    return ""
