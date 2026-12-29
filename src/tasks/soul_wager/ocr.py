"""仅对魂之盘的 OCR 结果归一化，界面与日志统一使用简体名称。"""

from src.utils.ocr_utils import normalize_ocr_text

# 识别器可能把同一行文字读成混合字形。只处理棋盘和商店中实际出现的标签。
_VARIANTS = str.maketrans(
    "盤關階戰數棄確認級離開購買個強約書淚涙幣聖風瘋沒據點錄紀紅魯務獲領點擊畫蘆預這樣輕鬆倉庫署區",
    "盘关阶战数弃确认级离开购买个强约书泪泪币圣风疯没据点录纪红鲁务获领点击画芦预这样轻松仓库署区",
)


def read_text(text: object) -> str:
    return normalize_ocr_text(text).translate(_VARIANTS)
