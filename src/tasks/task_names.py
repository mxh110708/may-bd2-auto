"""User-facing task names and stable keys shared by schedules and history."""

# Existing account switches, slots, sidebar routes and ledgers use this key.
GUILD_CHILD_KEY = "公会、小屋、酒馆"
GUILD_NAME = "公会签到"
# 新账号及旧配置缺少这些选项时均须主动开启。
OPT_IN_DAILIES = frozenset({"领取免费钻石", "格鲁Talk", "自动采集"})


def ticked(config, key: str) -> bool:
    """可选日常只接受明确勾选。旧账号缺键或保存的布尔值损坏时保持关闭。"""
    if key in OPT_IN_DAILIES:
        return config.get(key) is True
    return bool(config.get(key, True))


def task_label(name: str) -> str:
    return GUILD_NAME if name == GUILD_CHILD_KEY else name


def record_key(name: str) -> str:
    return GUILD_CHILD_KEY if name == GUILD_NAME else str(name)
