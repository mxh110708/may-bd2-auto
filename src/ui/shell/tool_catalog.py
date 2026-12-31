"""首页专项玩法入口与运行状态。"""

from __future__ import annotations

from dataclasses import dataclass

from src.ui.shell import clone_flow, data


@dataclass(frozen=True)
class ToolEntry:
    key: str
    title: str
    icon: str
    description: str
    source: str
    kind: str = "plain"


VISION_TOOLS: tuple[ToolEntry, ...] = (
    ToolEntry(
        "story", "推剧情", "scroll-text", "自动跳过剧情、快速探索与寻路推进主线", "vision", "fight"
    ),
    ToolEntry(
        "talos", "塔洛斯教材", "sword", "按勾选顺序自动挑战本月塔洛斯关卡并领奖", "vision", "fight"
    ),
    ToolEntry(
        "gacha",
        "无限抽抽乐",
        "roulette",
        "按目标服装或 UR 条件自动重抽，绝不自动购买",
        "vision",
        "claim",
    ),
    ToolEntry(
        "fishing",
        "自动钓鱼",
        "fish",
        "选择钓场和抛竿次数，按设置补充鱼饵和整理背包",
        "vision",
        "grow",
    ),
    ToolEntry(
        "gather",
        "自动采集",
        "pickaxe",
        "在领地采矿或砍树，可加入一键日常采集一轮",
        "vision",
        "grow",
    ),
    ToolEntry(
        "soul_wager",
        "魂之盘",
        "skull",
        "自动布阵、升级并挑战棋盘，可选用筹码兑换道具",
        "vision",
        "fight",
    ),
    ToolEntry(
        "powder",
        "自动搓粉",
        "hammer",
        "按清单制作、强化并分解本轮新制的 N 级装备",
        "vision",
        "grow",
    ),
    ToolEntry(
        "skill_practice",
        "天赋技能练习",
        "flame",
        "纯视觉练习 6 类天赋技能，可选使用背包天赋书",
        "vision",
        "grow",
    ),
)


def tool_live_state(entry: ToolEntry) -> tuple[str, str]:
    report, current = clone_flow.active_run()
    task_map = {
        "story": ("", "MainStoryTask"),
        "talos": ("", "TalosTask"),
        "gacha": ("", "InfiniteGachaTask"),
        "fishing": ("自动钓鱼", "FishingTask"),
        "gather": ("自动采集", "GatherTask"),
        "soul_wager": ("魂之盘", "SoulWagerTask"),
        "powder": ("自动搓粉", "PowderTask"),
        "skill_practice": ("天赋技能练习", "SkillPracticeTask"),
    }
    name, cls_name = task_map.get(entry.key, ("", ""))
    task = data.task_by_name(name) if name else None
    if task is None and cls_name:
        task = data.task_by_class_name(cls_name)
    if current is not None and (
        current is task
        or (
            getattr(current, "remote", False)
            and getattr(current, "name", "") in (name, getattr(task, "name", ""))
        )
    ):
        return ("分身运行中" if getattr(current, "remote", False) else "运行中"), "ok"
    if report is not None and name and report.get("current") == name:
        return "运行中", "ok"
    return "待机", ""
