"""The tutoring policy (CLAUDE.md §5). PURE: no I/O, no LLM, no clock, no randomness.

`update_counters` is applied first (it mutates only the unit's counters), then
`next_action` reads the unit and returns an Action. Precedence is checked strictly in order;
the first match wins.
"""

from __future__ import annotations

from typing import Optional

from .models import MAX_LEVEL, Action, ActionType, Intent, Unit, UnitStatus, Verdict

REPEAT_CAP = 2            # failed_attempts_at_level that forces an escalation
REVEAL_STREAK = 4         # no_progress_streak that triggers REVEAL
OFF_TOPIC_PAUSE = 3       # off-topic turns in a row before pausing
MAX_CLARIFY = 2           # failed clarifications before a unit is marked UNVERIFIED

_NO_PROGRESS_INTENTS = {Intent.CONFUSED, Intent.ASKS_ANSWER, Intent.DEFENDS}


def update_counters(unit: Unit, verdict: Verdict, intent: Intent) -> None:
    """Counter definitions from CLAUDE.md §5. Does NOT touch `last_intent`
    (the policy reads it as the previous turn's intent)."""
    unit.failed_this_turn = False

    if verdict is Verdict.UNKNOWN:
        unit.clarify_attempts += 1           # no ladder change, no streak change
        return
    unit.clarify_attempts = 0

    if intent is Intent.OFF_TOPIC and verdict is Verdict.NO_MATH:
        unit.off_topic_streak += 1           # never moves no_progress_streak
        return
    unit.off_topic_streak = 0

    if verdict in (Verdict.FIXED, Verdict.NEW_ERROR):
        unit.no_progress_streak = 0
        return

    if verdict is Verdict.SAME_ERROR:
        unit.failed_attempts_at_level += 1
    if verdict is Verdict.SAME_ERROR or intent in _NO_PROGRESS_INTENTS:
        unit.no_progress_streak += 1
        unit.failed_this_turn = True


def next_action(unit: Unit, verdict: Verdict, intent: Intent) -> Action:
    """Decide the next move. `unit` counters are already updated for this turn."""
    level = unit.level

    # 1. UNKNOWN -> clarify (after 2 failed clarifications: stop tutoring this unit)
    if verdict is Verdict.UNKNOWN:
        if unit.clarify_attempts > MAX_CLARIFY:
            return Action(type=ActionType.MARK_UNVERIFIED)
        return Action(type=ActionType.CLARIFY)

    # After a REVEAL the unit is waiting for the transfer question.
    if unit.status is UnitStatus.REVEALED:
        if verdict is Verdict.FIXED:
            return Action(type=ActionType.FADE)
        if verdict in (Verdict.SAME_ERROR, Verdict.NEW_ERROR):
            return Action(type=ActionType.FLAG)
        return Action(type=ActionType.HOLD)

    # 2. FIXED beats any intent label
    if verdict is Verdict.FIXED:
        return Action(type=ActionType.FADE)

    # 3. Reveal threshold
    if unit.no_progress_streak >= REVEAL_STREAK or (level == MAX_LEVEL and unit.failed_this_turn):
        return Action(type=ActionType.REVEAL)

    # 4. DEFENDS -> self-check (evidence, not authority)
    if intent is Intent.DEFENDS:
        return Action(type=ActionType.SWITCH, level=3, strategy="self_check")

    # 5. Two consecutive CONFUSED -> skip a level
    if intent is Intent.CONFUSED and unit.last_intent is Intent.CONFUSED:
        if level + 2 > MAX_LEVEL:
            return Action(type=ActionType.REVEAL)
        return Action(type=ActionType.ESCALATE, level=level + 2)

    # 6. NEW_ERROR -> hold and re-diagnose (progress)
    if verdict is Verdict.NEW_ERROR:
        return Action(type=ActionType.HOLD, rediagnose=True)

    # 7. Repeat cap
    if unit.failed_attempts_at_level >= REPEAT_CAP:
        return Action(type=ActionType.ESCALATE, level=min(MAX_LEVEL, level + 1))

    # 8. Policy table
    if verdict is Verdict.SAME_ERROR or intent in (Intent.CONFUSED, Intent.ASKS_ANSWER):
        return Action(type=ActionType.ESCALATE, level=min(MAX_LEVEL, level + 1))
    if intent is Intent.OFF_TOPIC and unit.off_topic_streak >= OFF_TOPIC_PAUSE:
        return Action(type=ActionType.PAUSE)
    return Action(type=ActionType.HOLD)


def escalation_target(unit: Unit, proposed: int) -> int:
    """Fade rule: a recurring misconception starts at L1; if L1 fails, jump straight to the
    level that worked last time."""
    if unit.level == 1 and unit.recall_level and unit.recall_level > proposed:
        return min(MAX_LEVEL, unit.recall_level)
    return proposed


def fade_start_level(misconception: str, resolved: list[tuple[str, int]]) -> tuple[int, Optional[int]]:
    """Start level for the next unit, from (misconception, resolved_level) of resolved units,
    most recent last. Returns (start_level, recall_level)."""
    if not resolved:
        return 1, None
    for label, lvl in reversed(resolved):
        if label == misconception and misconception != "other":
            return 1, lvl
    return max(1, resolved[-1][1] - 1), None
