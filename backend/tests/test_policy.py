"""policy.py: every verdict x intent combination, every guardrail, and the precedence
conflicts listed in CLAUDE.md §11. Expected actions are written out by hand from §5."""

import pytest

from app.models import Action, ActionType as A, Intent as I, Unit, UnitStatus, UnitType, Verdict as V
from app.policy import escalation_target, fade_start_level, next_action, update_counters


def unit(level=2, **kw) -> Unit:
    u = Unit(id=0, type=UnitType.BREAK, status=UnitStatus.ACTIVE, level=level, start_level=1)
    for k, v in kw.items():
        setattr(u, k, v)
    return u


def turn(u: Unit, verdict: V, intent: I) -> Action:
    """One turn exactly as session.step runs it: counters, policy, then last_intent."""
    update_counters(u, verdict, intent)
    action = next_action(u, verdict, intent)
    u.last_intent = intent
    return action


ESC3 = (A.ESCALATE, 3)
SWITCH3 = (A.SWITCH, 3)
HOLD = (A.HOLD, None)
REDIAG = (A.HOLD, "rediagnose")

# Fresh unit at L2, no history. Hand-derived from the §5 table + precedence.
EXPECTED = {
    V.UNKNOWN:    {i: (A.CLARIFY, None) for i in I},
    V.FIXED:      {i: (A.FADE, None) for i in I},
    V.SAME_ERROR: {I.ATTEMPT: ESC3, I.CONFUSED: ESC3, I.DEFENDS: SWITCH3, I.ASKS_ANSWER: ESC3, I.OFF_TOPIC: ESC3},
    V.NEW_ERROR:  {I.ATTEMPT: REDIAG, I.CONFUSED: REDIAG, I.DEFENDS: SWITCH3, I.ASKS_ANSWER: REDIAG, I.OFF_TOPIC: REDIAG},
    V.NO_MATH:    {I.ATTEMPT: HOLD, I.CONFUSED: ESC3, I.DEFENDS: SWITCH3, I.ASKS_ANSWER: ESC3, I.OFF_TOPIC: HOLD},
}


@pytest.mark.parametrize("verdict", list(V))
@pytest.mark.parametrize("intent", list(I))
def test_every_verdict_intent_combination(verdict, intent):
    action = turn(unit(), verdict, intent)
    kind, extra = EXPECTED[verdict][intent]
    assert action.type is kind, (verdict, intent, action)
    if extra == "rediagnose":
        assert action.rediagnose
    elif extra is not None:
        assert action.level == extra
    if action.type is A.SWITCH:
        assert action.strategy == "self_check"


# --- precedence conflicts (CLAUDE.md §11) ------------------------------------

def test_fixed_beats_defends_and_two_prior_confused():
    u = unit()
    turn(u, V.NO_MATH, I.CONFUSED)
    turn(u, V.NO_MATH, I.CONFUSED)
    assert turn(u, V.FIXED, I.DEFENDS).type is A.FADE


def test_reveal_threshold_beats_defends():
    u = unit(no_progress_streak=3)
    assert turn(u, V.NO_MATH, I.DEFENDS).type is A.REVEAL


def test_double_confused_at_l4_reveals():
    u = unit(level=4, last_intent=I.CONFUSED)
    assert turn(u, V.NO_MATH, I.CONFUSED).type is A.REVEAL


def test_double_confused_at_l3_skips_to_l5():
    u = unit(level=3, last_intent=I.CONFUSED)
    a = turn(u, V.NO_MATH, I.CONFUSED)
    assert (a.type, a.level) == (A.ESCALATE, 5)


def test_confused_after_a_different_intent_is_not_double():
    u = unit(level=2, last_intent=I.ATTEMPT)
    a = turn(u, V.NO_MATH, I.CONFUSED)
    assert (a.type, a.level) == (A.ESCALATE, 3)


def test_same_error_then_fixed_does_not_escalate():
    u = unit(level=2)
    assert turn(u, V.SAME_ERROR, I.ATTEMPT).type is A.ESCALATE
    assert turn(u, V.FIXED, I.ATTEMPT).type is A.FADE


@pytest.mark.parametrize("verdict, intent", [(V.UNKNOWN, I.ATTEMPT), (V.UNKNOWN, I.CONFUSED),
                                             (V.NO_MATH, I.OFF_TOPIC)])
def test_unknown_and_off_topic_do_not_move_no_progress_streak(verdict, intent):
    u = unit(no_progress_streak=2)
    for _ in range(2):
        turn(u, verdict, intent)
    assert u.no_progress_streak == 2


def test_off_topic_cannot_unlock_the_reveal():
    u = unit(no_progress_streak=3)
    actions = [turn(u, V.NO_MATH, I.OFF_TOPIC).type for _ in range(2)]
    assert A.REVEAL not in actions and u.no_progress_streak == 3


def test_three_off_topic_in_a_row_pauses():
    u = unit()
    assert [turn(u, V.NO_MATH, I.OFF_TOPIC).type for _ in range(3)] == [A.HOLD, A.HOLD, A.PAUSE]


def test_off_topic_streak_resets_on_engagement():
    u = unit()
    turn(u, V.NO_MATH, I.OFF_TOPIC)
    turn(u, V.NO_MATH, I.OFF_TOPIC)
    turn(u, V.NO_MATH, I.ATTEMPT)
    assert turn(u, V.NO_MATH, I.OFF_TOPIC).type is A.HOLD


# --- guardrails -------------------------------------------------------------

def test_failed_turn_at_l5_reveals():
    assert turn(unit(level=5), V.SAME_ERROR, I.ATTEMPT).type is A.REVEAL
    assert turn(unit(level=5), V.NO_MATH, I.ASKS_ANSWER).type is A.REVEAL


def test_asks_answer_escalates_never_reveals_early():
    u = unit(level=1)
    levels = []
    for _ in range(3):
        a = turn(u, V.NO_MATH, I.ASKS_ANSWER)
        assert a.type is A.ESCALATE
        u.level = a.level
        levels.append(a.level)
    assert levels == [2, 3, 4]
    assert turn(u, V.NO_MATH, I.ASKS_ANSWER).type is A.REVEAL    # 4th no-progress turn


def test_repeat_cap_escalates():
    u = unit(level=3, failed_attempts_at_level=1)
    a = turn(u, V.SAME_ERROR, I.ATTEMPT)
    assert u.failed_attempts_at_level == 2 and (a.type, a.level) == (A.ESCALATE, 4)


def test_new_error_resets_no_progress_streak():
    u = unit(no_progress_streak=3)
    turn(u, V.NEW_ERROR, I.ATTEMPT)
    assert u.no_progress_streak == 0


def test_fixed_resets_no_progress_streak():
    u = unit(no_progress_streak=3)
    turn(u, V.FIXED, I.ATTEMPT)
    assert u.no_progress_streak == 0


def test_clarify_then_mark_unverified_after_two_failed_clarifications():
    u = unit()
    assert [turn(u, V.UNKNOWN, I.ATTEMPT).type for _ in range(3)] == [A.CLARIFY, A.CLARIFY, A.MARK_UNVERIFIED]
    assert u.level == 2 and u.no_progress_streak == 0      # never escalates on UNKNOWN


def test_clarify_count_resets_when_a_line_is_understood():
    u = unit()
    turn(u, V.UNKNOWN, I.ATTEMPT)
    turn(u, V.UNKNOWN, I.ATTEMPT)
    turn(u, V.SAME_ERROR, I.ATTEMPT)
    assert turn(u, V.UNKNOWN, I.ATTEMPT).type is A.CLARIFY


def test_after_reveal_transfer_pass_fail_and_hold():
    for verdict, expected in [(V.FIXED, A.FADE), (V.SAME_ERROR, A.FLAG), (V.NEW_ERROR, A.FLAG),
                              (V.NO_MATH, A.HOLD), (V.UNKNOWN, A.CLARIFY)]:
        u = unit(level=5, status=UnitStatus.REVEALED, no_progress_streak=4)
        assert turn(u, verdict, I.ATTEMPT).type is expected, verdict


def test_next_action_is_pure():
    u = unit(level=3, no_progress_streak=2, last_intent=I.CONFUSED, failed_attempts_at_level=1)
    before = u.model_dump()
    for v in V:
        for i in I:
            next_action(u, v, i)
    assert u.model_dump() == before


# --- fade rule ---------------------------------------------------------------

def test_fade_start_levels():
    assert fade_start_level("sign_error_transposition", []) == (1, None)
    # different misconception from the last resolved unit -> one level lower
    assert fade_start_level("sign_error_transposition", [("partial_distribution", 3)]) == (2, None)
    assert fade_start_level("sign_error_transposition", [("partial_distribution", 1)]) == (1, None)
    # same misconception as a resolved unit -> L1, remember the level that worked
    assert fade_start_level("partial_distribution", [("partial_distribution", 4), ("other", 2)]) == (1, 4)


def test_recurring_misconception_jumps_to_level_that_worked():
    u = unit(level=1, recall_level=4)
    assert escalation_target(u, 2) == 4
    u.level = 2
    assert escalation_target(u, 3) == 3
