"""Pure-vision talent skill practice (野外 5 项天赋技能 + 第 1 章商人砍价)."""

from __future__ import annotations

from src.tasks.skill_practice.models import (
    BARGAIN_SKILL_KEY,
    FIELD_SKILL_KEYS,
    MAX_SKILL_ROUNDS,
    PRACTICE_SKILLS,
    PRACTICE_SKILLS_BY_KEY,
    SAFE_CHAPTERS,
    SKILL_INTERVAL_DEFAULT,
    SKILL_INTERVAL_KEY,
    SKILL_INTERVAL_RANGE,
    PracticeProgress,
    SkillSpec,
    build_plan,
    clamp_count,
    clamp_interval,
)

__all__ = [
    "BARGAIN_SKILL_KEY",
    "FIELD_SKILL_KEYS",
    "MAX_SKILL_ROUNDS",
    "PRACTICE_SKILLS",
    "PRACTICE_SKILLS_BY_KEY",
    "SAFE_CHAPTERS",
    "SKILL_INTERVAL_DEFAULT",
    "SKILL_INTERVAL_KEY",
    "SKILL_INTERVAL_RANGE",
    "PracticeProgress",
    "SkillSpec",
    "build_plan",
    "clamp_count",
    "clamp_interval",
]
