"""Strict quick-switch sample for matching tests across tasks.

PVP now enters via the collection. Keep the original non-tolerant
comparison against the square's brightness-tolerant button.
"""

from dataclasses import replace

from src.tasks.SquareGoddessTask import QUICK_SWITCH_TEMPLATE

QUICK_PACK_TEMPLATE = replace(QUICK_SWITCH_TEMPLATE, name="quick_pack", brightness_tolerant=False)
