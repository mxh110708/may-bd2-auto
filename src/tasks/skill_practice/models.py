"""Data models and configuration helpers for pure-vision skill practice."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

MAX_SKILL_ROUNDS = 500
SAFE_CHAPTERS: tuple[str, str] = ("chapter1", "chapter2")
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
    description: str


PRACTICE_SKILLS: tuple[SkillSpec, ...] = (
    SkillSpec(
        "search",
        "探查",
        "field",
        "练习_探查次数",
        "在安全区施放探查天赋，切图后重置",
    ),
    SkillSpec(
        "dash",
        "飞奔",
        "field",
        "练习_飞奔次数",
        "在安全区施放飞奔天赋，切图后重置",
    ),
    SkillSpec(
        "swift",
        "疾速",
        "field",
        "练习_疾速次数",
        "在安全区施放疾速天赋，切图后重置",
    ),
    SkillSpec(
        "danger",
        "危险侦测",
        "field",
        "练习_危险侦测次数",
        "在安全区施放危险侦测天赋，切图后重置",
    ),
    SkillSpec(
        "hide",
        "隐身",
        "field",
        "练习_隐身次数",
        "在安全区施放隐身天赋，切图后重置",
    ),
    SkillSpec(
        "bargain",
        "砍价",
        "bargain",
        "练习_砍价次数",
        "前往第 1 章商人循环砍价，不购买商品",
    ),
)

PRACTICE_SKILLS_BY_KEY: dict[str, SkillSpec] = {spec.key: spec for spec in PRACTICE_SKILLS}
FIELD_SKILL_KEYS: tuple[str, ...] = tuple(
    spec.key for spec in PRACTICE_SKILLS if spec.kind == "field"
)
BARGAIN_SKILL_KEY = "bargain"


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
            plan[spec.key] = count
    return plan


@dataclass
class PracticeProgress:
    targets: dict[str, int]
    done: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    chapter_switches: int = 0
    books_used: int = 0
    stop_reason: str = ""

    def __post_init__(self) -> None:
        for key in self.targets:
            self.done.setdefault(key, 0)

    def remaining(self, key: str) -> int:
        return max(0, self.targets.get(key, 0) - self.done.get(key, 0))

    def has_remaining_field(self) -> bool:
        return any(
            key not in self.skipped and self.remaining(key) > 0
            for key in FIELD_SKILL_KEYS
            if key in self.targets
        )

    def total_target(self) -> int:
        return sum(self.targets.values())

    def total_done(self) -> int:
        return sum(self.done.get(key, 0) for key in self.targets)

    def summary_text(self) -> str:
        parts = []
        for spec in PRACTICE_SKILLS:
            if spec.key not in self.targets:
                continue
            target = self.targets[spec.key]
            done = self.done.get(spec.key, 0)
            note = self.skipped.get(spec.key)
            if note:
                parts.append(f"{spec.label} {done}/{target}（{note}）")
            else:
                parts.append(f"{spec.label} {done}/{target}")
        base = "、".join(parts) if parts else "未选择技能"
        if self.books_used > 0:
            return f"{base}（自动升星 {self.books_used} 次）"
        return base
