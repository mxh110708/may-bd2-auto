"""Data models and configuration helpers for pure-vision skill practice."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

MAX_SKILL_ROUNDS = 500
MAX_LEVEL_SAFETY_CAP = 500
SAFE_CHAPTERS: tuple[str, str] = ("Q_sp1", "Q_sp2")
PRACTICE_MODE_KEY = "训练模式"
MAX_LEVEL_MODE = "max_level"
CUSTOM_COUNT_MODE = "custom_count"
SKILL_INTERVAL_KEY = "技能间隔秒数"
SKILL_INTERVAL_DEFAULT = 1.2
SKILL_INTERVAL_RANGE = (0.5, 2.0)
AUTO_USE_BOOK_KEY = "自动使用天赋书升星"


@dataclass(frozen=True)
class SkillSpec:
    key: str
    label: str
    kind: str  # "field" or "bargain"
    config_key: str
    enable_key: str
    description: str


PRACTICE_SKILLS: tuple[SkillSpec, ...] = (
    SkillSpec(
        "search",
        "探查",
        "field",
        "练习_探查次数",
        "练习探查",
        "在安全区施放探查天赋，切图后重置",
    ),
    SkillSpec(
        "sprint",
        "飞奔",
        "field",
        "练习_飞奔次数",
        "练习飞奔",
        "在安全区施放飞奔天赋，切图后重置",
    ),
    SkillSpec(
        "swift",
        "疾速",
        "field",
        "练习_疾速次数",
        "练习疾速",
        "在安全区施放疾速天赋，切图后重置",
    ),
    SkillSpec(
        "danger",
        "危险侦测",
        "field",
        "练习_危险侦测次数",
        "练习危险侦测",
        "在安全区施放危险侦测天赋，切图后重置",
    ),
    SkillSpec(
        "stealth",
        "隐身",
        "field",
        "练习_隐身次数",
        "练习隐身",
        "在安全区施放隐身天赋，切图后重置",
    ),
    SkillSpec(
        "bargain",
        "砍价",
        "bargain",
        "练习_砍价次数",
        "练习砍价",
        "前往第 1 章商人循环砍价，不购买商品",
    ),
)

PRACTICE_SKILLS_BY_KEY: dict[str, SkillSpec] = {spec.key: spec for spec in PRACTICE_SKILLS}
LEGACY_SKILL_KEYS = {"sprint": "dash", "stealth": "hide"}
PRACTICE_SKILLS_BY_KEY.update(
    {old: PRACTICE_SKILLS_BY_KEY[new] for new, old in LEGACY_SKILL_KEYS.items()}
)
FIELD_SKILL_KEYS: tuple[str, ...] = tuple(
    spec.key for spec in PRACTICE_SKILLS if spec.kind == "field"
)
BARGAIN_SKILL_KEY = "bargain"


def practice_mode(config: Mapping[str, Any] | None) -> str:
    mode = (config or {}).get(PRACTICE_MODE_KEY)
    return CUSTOM_COUNT_MODE if mode == CUSTOM_COUNT_MODE else MAX_LEVEL_MODE


def build_selected_skills(config: Mapping[str, Any] | None) -> list[str]:
    source = config or {}
    return [spec.key for spec in PRACTICE_SKILLS if source.get(spec.enable_key) is True]


def clamp_count(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(MAX_SKILL_ROUNDS, parsed))


def clamp_interval(value: Any) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return SKILL_INTERVAL_DEFAULT
    low, high = SKILL_INTERVAL_RANGE
    return round(max(low, min(high, parsed)), 2)


def build_plan(config: Mapping[str, Any] | None) -> dict[str, int]:
    """Return ordered mapping of skill_key -> target rounds (> 0)."""
    source = config or {}
    plan: dict[str, int] = {}
    for spec in PRACTICE_SKILLS:
        count = clamp_count(source.get(spec.config_key, 0))
        if count > 0:
            plan[LEGACY_SKILL_KEYS.get(spec.key, spec.key)] = count
    return plan


@dataclass
class PracticeProgress:
    targets: dict[str, int]
    done: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    chapter_switches: int = 0
    books_used: int = 0
    stop_reason: str = ""
    mode: str = CUSTOM_COUNT_MODE
    completed: set[str] = field(default_factory=set)
    max_rank: set[str] = field(default_factory=set)
    attempts: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for key in self.targets:
            self.done.setdefault(key, 0)

    def remaining(self, key: str) -> int:
        if key in self.completed or key in self.skipped:
            return 0
        if self.mode == MAX_LEVEL_MODE and key in self.targets:
            return max(0, MAX_LEVEL_SAFETY_CAP - self.attempts.get(key, 0))
        return max(0, self.targets.get(key, 0) - self.done.get(key, 0))

    def has_remaining_field(self) -> bool:
        return any(key != BARGAIN_SKILL_KEY and self.remaining(key) > 0 for key in self.targets)

    def round_text(self, key: str) -> str:
        current = self.done[key] + 1
        return (
            f"第 {current} 次" if self.mode == MAX_LEVEL_MODE else f"{current}/{self.targets[key]}"
        )

    def record_cast(self, key: str) -> None:
        self.done[key] += 1
        if self.mode == CUSTOM_COUNT_MODE and self.done[key] >= self.targets[key]:
            self.completed.add(key)

    def total_target(self) -> int:
        return sum(self.targets.values())

    def total_done(self) -> int:
        return sum(self.done.get(key, 0) for key in self.targets)

    def summary_text(self) -> str:
        parts = []
        for key, target in self.targets.items():
            label = PRACTICE_SKILLS_BY_KEY[key].label
            done = self.done[key]
            note = self.skipped.get(key)
            if self.mode == MAX_LEVEL_MODE:
                text = f"{label} 已施放 {done} 次"
                if key in self.max_rank:
                    note = "已满级"
                elif key in self.completed:
                    note = "经验已满"
            else:
                text = f"{label} {done}/{target}"
            parts.append(f"{text}（{note}）" if note else text)
        base = "、".join(parts) if parts else "未选择技能"
        if self.books_used > 0:
            return f"{base}（自动升星 {self.books_used} 次）"
        return base
