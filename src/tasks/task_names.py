"""User-facing task names and stable keys shared by schedules and history."""

# Existing account switches, slots, sidebar routes and ledgers use this key.
GUILD_CHILD_KEY = "公会、小屋、酒馆"
GUILD_NAME = "公会签到"
# 新账号及旧配置缺少这些选项时均须主动开启。
OPT_IN_DAILIES = frozenset({"领取免费钻石", "格鲁Talk"})


def task_label(name: str) -> str:
    return GUILD_NAME if name == GUILD_CHILD_KEY else name


def record_key(name: str) -> str:
    return GUILD_CHILD_KEY if name == GUILD_NAME else str(name)
