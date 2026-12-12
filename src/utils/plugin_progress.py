"""Plugin progress formatting shared by the JSONL client and the UI."""

FISHING_ACTIONS = {
    "CastPress": "抛竿蓄力",
    "CastRelease": "放竿",
    "Hook": "提竿",
    "FightClick": "收线",
    "HoldPress": "长按收线",
    "HoldRelease": "结束长按",
    "ClosePopup": "关闭弹窗",
    "SellFish": "售鱼",
    "UseBait": "使用鱼饵",
    "TravelLobby": "返回大厅",
    "TravelReturn": "返回海域",
    "TravelTarget": "前往目标海域",
    "ApproachWater": "靠近钓区",
}

FISHING_STATES = {
    "None": "等待抛竿",
    "Casting": "抛竿中",
    "WaitingForBite": "等待咬钩",
    "BiteDetected": "鱼已咬钩",
    "Pause": "等待收线",
    "Caught": "结算钓获",
    "Auto": "游戏内自动钓鱼",
    "Fighting": "收线中",
}

TERRITORY_PHASES = {
    "Idle": "待机",
    "Harvesting": "收获",
    "Planting": "播种",
    "Gathering": "采集",
    "Processing": "加工",
}

DEFENSE_STATES = {
    "ready": "已就绪",
    "connecting": "正在连接游戏",
    "disconnected": "未连接",
    "observation-wait": "等待游戏状态同步",
    "paused": "已暂停",
    "starting": "正在启动",
    "needs-entry": "请先进入领地保卫战界面",
    "tutorial-active": "请先完成领地保卫战引导教程",
    "bag-full": "圣物背包已满",
    "bag-full-protected": "背包已满（剩余均为受保护圣物）",
    "bag-full-no-crystals": "背包已满且结晶不足，无法继续合成",
    "dismantle-none-selected": "开启自动清理后请至少勾选 1 星或 2 星",
    "preparing": "正在准备进场",
    "selecting-character": "正在选择角色",
    "selecting-stage": "正在选择关卡",
    "entering-battle": "正在进入战斗",
    "loading": "关卡加载中",
    "upgrading-skill": "正在升级技能",
    "equipping-gear": "正在装配圣物",
    "upgrading-gear": "正在强化圣物",
    "farming-stamina-set": "备战第五关：正在第 3 关刷取耐力装",
    "farming-boss5-gear": "开荒回刷：正在安全关刷宝提升练度",
    "fighting": "战斗中",
    "rush-boss": "直奔首领中",
    "fight-boss": "首领战中",
    "fight-mob": "清理野怪中",
    "dodge": "闪避中",
    "dash-dodge": "冲刺闪避",
    "dash-lunge-counter": "冲刺反击",
    "dash-iframe": "无敌帧躲避",
    "dash-sprint": "冲刺赶路",
    "dash-uncrowd": "脱离包围",
    "unstick": "脱困调整中",
    "skill-1": "施放技能 1",
    "skill-2": "施放技能 2",
    "skill-3": "施放技能 3",
    "move": "移动中",
    "looting": "拾取战利品",
    "boss-cutscene": "等待首领演出",
    "collecting-drops": "收集掉落中",
    "settling": "结算中",
    "retrying": "重试关卡中",
    "next-stage": "前往下一关",
    "returning-prep": "返回准备界面",
    "switching-stage": "切换关卡中",
    "restarting-farm": "重新开始扫荡",
    "restarting-stage": "清野折返无伤害超时，正在自动重开本关",
    "field-cleared": "野怪已清完",
    "bag-full-exit": "背包已满，退出清理",
    "dismantling": "自动分解圣物中",
    "merging": "自动合成圣物中",
    "claiming": "领取奖励中",
    "resuming": "清理完成，继续续刷",
    "round-limit": "已达到设定轮次上限",
    "progression-complete": "全部关卡已通关",
    "progression-blocked": "当前战力受阻，已停止推图",
    "treasure-complete": "当前已解锁关卡的图鉴圣物已集齐",
    "treasure-needs-diff2": "自动寻宝需先解锁困难难度（2-1）",
    "defeat-limit": "连续战败次数达到上限，已停止",
    "stage-locked": "目标关卡尚未解锁",
    "enter-timeout": "进入战斗超时",
    "dismantle-timeout": "自动清理超时",
    "invalid-mode": "模式设置无效",
    "runtime-error": "运行出现异常",
    "lease-expired": "游戏控制权已释放",
}

COMMAND_NAMES = {
    "start": "开始", "stop": "停止", "pause": "暂停", "connect": "连接游戏",
    "read": "读取数据", "save": "保存配装", "optimize": "计算配装", "refresh": "刷新数据",
    "configure": "更新设置", "queue.set": "设置练习队列", "preview": "预览布局",
    "apply": "应用布局", "craft": "制作设施", "generate_preset": "生成预设",
    "import_code": "导入布局", "export_code": "导出布局", "load_file": "读取布局",
    "save_file": "保存布局", "set_clear_mode": "设置清理方式",
    "get_state": "读取状态", "state": "读取状态",
}


def soul_location(status: dict) -> str:
    dungeon = status.get("dungeon")
    order = status.get("dungeons") or ()
    if not isinstance(dungeon, int) or dungeon <= 0:
        return ""
    if isinstance(order, (list, tuple)) and dungeon in order[:5]:
        chapter = order.index(dungeon) + 1
    elif not order:
        # Compatibility with snapshots that only carry the season's numeric ID.
        chapter = (dungeon - 1) % 5 + 1
    else:
        return ""
    wave, total = status.get("wave"), status.get("waveCount")
    return f"第 {chapter} 关" + (f" · {wave}/{total} 波" if wave and total else "")


def progress_text(feature: str, status: dict, message: str, busy: bool) -> str:
    """Summarize meaningful progress without logging raw payloads or every frame."""
    parts = [message]
    if feature == "soul":
        parts.insert(0, soul_location(status))
    elif feature == "fishing" and busy:
        parts.append(FISHING_ACTIONS.get(status.get("lastAction"), ""))
    elif feature == "territory" and busy:
        parts.append(TERRITORY_PHASES.get(status.get("workPhase"), ""))
    elif feature == "territory.layout" and status.get("total"):
        parts.append(f"进度 {status.get('done', 0)}/{status['total']}")
    counts = {
        "soul": ("completed", "已通关"),
        "lastnight": ("bestDamage", "最佳伤害"),
        "fishing": ("catches", "已钓获"),
        "territory": ("completedBatches", "已完成批次"),
        "territorydefense": ("completedRounds", "已完成轮数"),
        "practice": ("completedUses", "已练习次数"),
    }
    if feature in counts:
        key, label = counts[feature]
        if status.get(key) and (feature != "lastnight" or not busy):
            parts.append(f"{label} {status[key]}")
    return " · ".join(dict.fromkeys(part for part in parts if part))
