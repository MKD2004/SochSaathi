"""Scripted text-only runs of the session engine. The LLM pieces (intent classification and
message rendering) are stubbed here, in tests only; all maths and flow decisions are real."""

import pytest

from app import session as S
from app.mathparse import parse_line
from app.models import ActionType as A, Intent as I, Outcome, Session, UnitStatus as US, UnitType, Verdict as V
from app.verifier import _error_candidates, fmt_eq, next_valid_step, problem_var

DEMO_Q = "2(x+3) = 14"
DEMO_STEPS = ["2x + 3 = 14", "2x = 14 + 3", "2x = 17", "x = 8.5"]


def render(ctx, session):
    return f"{ctx.action.type.value}|{','.join(ctx.events)}"


class Student:
    """Plays a scripted student: each reply is (intent, [math lines])."""

    def __init__(self, question=DEMO_Q, steps=DEMO_STEPS):
        self.s = Session(id="a" * 32)
        S.start_tutoring(self.s, question, [(l, None) for l in steps])
        self.log = []

    def say(self, intent, *lines, text="..."):
        reply = S.Reply(intent=intent, math_lines=list(lines))
        res = S.step(self.s, text, classify=lambda t, u, s: reply, render=render)
        self.log.append(res.debug)
        return res

    @property
    def units(self):
        return self.s.units

    def unit(self, uid):
        return next(u for u in self.s.units if u.id == uid)


def wrong_version(question: str, label: str) -> str:
    line = parse_line(question)
    cand = next(c for c in _error_candidates(line, problem_var(line)) if c.label == label)
    return fmt_eq(*cand.wrong)


# ---------------------------------------------------------------------------
# Confirm
# ---------------------------------------------------------------------------

def test_confirm_activates_break_1_and_protects_answer_and_corrected_step():
    st = Student()
    b1, b2 = st.units
    assert (b1.status, b2.status) == (US.ACTIVE, US.DETECTED)
    assert b1.level == 1 and b1.corrected_step == "2x + 6 = 14"
    assert st.s.protected == ["x = 4", "2x + 6 = 14"]
    assert st.s.frontier.raw_latex == DEMO_Q


def test_all_correct_work_ends_immediately_with_summary():
    st = Student(steps=["2x + 6 = 14", "2x = 8", "x = 4"])
    assert st.s.status == "done" and st.s.units == []
    assert st.s.summary["solved"] is True


# ---------------------------------------------------------------------------
# Demo Student 1: gets it quickly (CLAUDE.md §12)
# ---------------------------------------------------------------------------

def test_quick_student_flow():
    st = Student()
    r = st.say(I.ATTEMPT, "2x + 6 = 14")
    assert r.debug["verdict"] == "FIXED" and r.debug["action"] == "fade"
    b1, b2 = st.units[0], st.units[1]
    assert (b1.outcome, b1.resolved_at_level) == (Outcome.RESOLVED, 1)
    assert b2.status is US.STALE                              # upstream fix -> stale
    cont = st.s.active_unit
    assert cont.type is UnitType.STALL and cont.level == 1     # "carry on" at the lightest level

    st.say(I.ATTEMPT, "2x = 8")
    assert b2.outcome is Outcome.SELF_CORRECTED              # did the sign step right this time

    r = st.say(I.ATTEMPT, "x = 4")
    assert st.s.status == "done" and "session_done" in r.debug["events"]
    summary = st.s.summary
    assert summary["solved"] and summary["self_corrected"] == ["Break 2"]
    assert [u["outcome"] for u in summary["units"]] == ["resolved", "self_corrected", "resolved"]
    assert len(st.log) == 3


def test_fix_and_continue_in_one_reply_self_corrects_immediately():
    st = Student()
    st.say(I.ATTEMPT, "2x + 6 = 14", "2x = 8", "x = 4")
    assert st.s.status == "done"
    assert [u.outcome for u in st.units] == [Outcome.RESOLVED, Outcome.SELF_CORRECTED]


# ---------------------------------------------------------------------------
# Demo Student 2: stays confused (CLAUDE.md §12)
# ---------------------------------------------------------------------------

def test_confused_student_flow_reveal_transfer_reconfirm_fade():
    st = Student()
    b1, b2 = st.units

    r = st.say(I.DEFENDS, text="but 2x + 3 = 14 is right")
    assert (r.debug["action"], b1.level) == ("switch", 3)                 # L3 self-check
    r = st.say(I.ATTEMPT, "2x + 5 = 14")                                  # a guess
    assert (r.debug["verdict"], r.debug["action"], b1.level) == ("SAME_ERROR", "escalate", 4)
    r = st.say(I.CONFUSED, text="I don't get it")
    assert (r.debug["action"], b1.level) == ("escalate", 5)
    r = st.say(I.ATTEMPT, "2x + 3 = 14")                                  # fails at L5
    assert r.debug["action"] == "reveal"
    assert b1.status is US.REVEALED and b1.transfer_question
    assert st.s.protected == ["x = 4"]                     # only this unit's step was released
    assert st.s.frontier.raw_latex == "2x + 6 = 14"

    # transfer question: same misconception, new numbers
    answer = next_valid_step(b1.transfer_question)
    r = st.say(I.ATTEMPT, answer)
    assert "transfer_passed" in r.debug["events"]
    assert b1.outcome is Outcome.RESOLVED_AFTER_REVEAL
    assert b2.status is US.STALE

    # carries on and repeats the sign error -> Break 2 RECONFIRMED, starts faded (L4 < L5)
    r = st.say(I.ATTEMPT, "2x = 14 + 6")
    assert f"reconfirmed:{b2.id}" in r.debug["events"]
    assert st.s.active_unit is b2 and b2.status is US.ACTIVE and b2.level == 4
    assert b2.from_step.raw_latex == "2x + 6 = 14" and b2.to_step.raw_latex == "2x = 14 + 6"

    st.say(I.ATTEMPT, "2x = 8")
    assert (b2.outcome, b2.resolved_at_level) == (Outcome.RESOLVED, 4)
    st.say(I.ATTEMPT, "x = 4")
    assert st.s.status == "done"
    assert st.s.summary["patterns"] == ["partial_distribution", "sign_error_transposition"]


# ---------------------------------------------------------------------------
# NEW_ERROR handling
# ---------------------------------------------------------------------------

def test_fix_then_new_error_resolves_and_reconfirms_the_stale_break():
    st = Student()
    b1, b2 = st.units
    r = st.say(I.ATTEMPT, "2x + 6 = 14", "2x = 14 + 6")
    assert r.debug["verdict"] == "NEW_ERROR"
    assert b1.outcome is Outcome.RESOLVED
    assert st.s.active_unit is b2 and b2.level == 1        # fade: resolved at L1 -> starts at L1


def test_different_mistake_on_the_same_step_is_rediagnosed_in_place():
    st = Student()
    b1 = st.units[0]
    st.say(I.CONFUSED)                                     # L2
    wrong = wrong_version(DEMO_Q, "sign_error_transposition")
    r = st.say(I.ATTEMPT, wrong)
    assert (r.debug["verdict"], r.debug["action"]) == ("NEW_ERROR", "hold")
    assert "rediagnosed" in r.debug["events"]
    assert b1.misconception == "sign_error_transposition" and b1.level == 2 and b1.status is US.ACTIVE
    assert b1.no_progress_streak == 0


def test_new_unrelated_live_break_is_created_and_tutored():
    st = Student(question="3x + 5 = 20", steps=["3x = 15"])        # correct but unfinished
    stall = st.s.active_unit
    assert stall.type is UnitType.STALL
    r = st.say(I.ATTEMPT, "x = 12")                                 # subtract instead of divide
    live = st.s.active_unit
    assert live.type is UnitType.BREAK and live.source.value == "live"
    assert live.misconception == "wrong_inverse_operation"
    assert stall.status is US.DETECTED                              # parked, comes back after
    st.say(I.ATTEMPT, "x = 5")
    assert st.s.status == "done"


# ---------------------------------------------------------------------------
# Guardrails in the engine
# ---------------------------------------------------------------------------

def test_unknown_three_times_marks_unit_unverified_and_moves_on():
    st = Student()
    b1, b2 = st.units
    for _ in range(2):
        assert st.say(I.ATTEMPT, "2x + ?? = 14").debug["action"] == "clarify"
    assert b1.level == 1
    r = st.say(I.ATTEMPT, "2x + ?? = 14")
    assert r.debug["action"] == "mark_unverified"
    assert b1.outcome is Outcome.UNVERIFIED and b2.status is US.STALE
    assert st.s.active_unit.type is UnitType.STALL                  # continue from the last valid line


def test_two_flagged_units_end_the_session():
    st = Student()
    b1, b2 = st.units
    for _ in range(4):
        st.say(I.ASKS_ANSWER, text="just tell me")
    assert b1.status is US.REVEALED
    r = st.say(I.ATTEMPT, wrong_version(b1.transfer_question, "partial_distribution"))
    assert b1.outcome is Outcome.FLAGGED and st.s.flagged_count == 1 and st.s.status == "tutoring"

    st.say(I.ATTEMPT, "2x = 14 + 6")                                 # Break 2 reconfirmed
    assert st.s.active_unit is b2
    for _ in range(4):
        st.say(I.ASKS_ANSWER, text="answer pls")
    assert b2.status is US.REVEALED
    st.say(I.ATTEMPT, wrong_version(b2.transfer_question, "sign_error_transposition"))
    assert b2.outcome is Outcome.FLAGGED
    assert st.s.status == "done" and st.s.summary["flagged"] == 2


def test_off_topic_pauses_and_resumes_without_moving_the_ladder():
    st = Student()
    b1 = st.units[0]
    actions = [st.say(I.OFF_TOPIC, text="cricket?").debug["action"] for _ in range(3)]
    assert actions == ["hold", "hold", "pause"] and st.s.status == "paused"
    assert b1.level == 1 and b1.no_progress_streak == 0
    st.say(I.ATTEMPT, "2x + 6 = 14")
    assert b1.outcome is Outcome.RESOLVED and st.s.status == "tutoring"


def test_copying_the_previous_line_is_not_progress():
    st = Student()
    r = st.say(I.ATTEMPT, DEMO_Q)
    assert r.debug["verdict"] == "NO_MATH" and st.units[0].status is US.ACTIVE


def test_finished_session_rejects_more_replies():
    st = Student()
    st.say(I.ATTEMPT, "x = 4")
    with pytest.raises(ValueError):
        st.say(I.ATTEMPT, "x = 4")


# ---------------------------------------------------------------------------
# Stalls
# ---------------------------------------------------------------------------

def test_blank_page_stall_progress_then_solved():
    st = Student(steps=[])
    stall = st.units[0]
    assert stall.type is UnitType.STALL and stall.frontier.raw_latex == DEMO_Q
    r = st.say(I.ATTEMPT, "2x + 6 = 14")
    assert "stall_progress" in r.debug["events"] and stall.status is US.ACTIVE
    st.say(I.ATTEMPT, "x = 4")
    assert st.s.status == "done" and stall.outcome is Outcome.RESOLVED


def test_stall_reveal_shows_one_step_and_continues():
    st = Student(steps=[])
    stall = st.units[0]
    st.say(I.CONFUSED)                      # L2
    st.say(I.CONFUSED)                      # double confused: L4
    r = st.say(I.CONFUSED)                  # L4 + 2 > 5 -> reveal
    assert r.debug["action"] == "reveal"
    assert st.s.frontier.raw_latex == "2x + 6 = 14" and stall.level == 1
    st.say(I.ATTEMPT, "2x = 8", "x = 4")
    assert st.s.status == "done" and stall.outcome is Outcome.RESOLVED_AFTER_REVEAL


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def test_session_survives_json_round_trip_mid_conversation():
    st = Student()
    st.say(I.DEFENDS)
    st.say(I.ATTEMPT, "2x + 5 = 14")
    restored = Session.model_validate_json(st.s.model_dump_json())
    assert restored == st.s
    st.s = restored
    st.say(I.ATTEMPT, "2x + 6 = 14")
    assert st.units[0].outcome is Outcome.RESOLVED
