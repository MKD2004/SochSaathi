"""Stall ladder content (stall.py) and its wiring into the session + renderer."""

import pytest

from app import llm, render
from app.models import Intent as I, Outcome, UnitStatus as US, UnitType
from app.stall import box_answer_lines, first_moves, moves_text, peel
from app.verifier import verify_lines
from tests.test_session import Student


# --- S4 / S5: peeling --------------------------------------------------------

def test_peel_bracket():
    p = peel("2(x+3) = 14")
    assert (p.sub_problem, p.rebuild, p.next_line, p.box) == ("2·□ = 14", "x + 3 = □", "x + 3 = 7", "x + 3")


def test_peel_linear_constant():
    p = peel("3x + 5 = 20")
    assert (p.sub_problem, p.rebuild, p.next_line) == ("□ + 5 = 20", "3x = □", "3x = 15")


def test_peel_quadratic_two_numbers():
    p = peel("x^2 - 5x + 6 = 0")
    assert p.sub_problem == "□·△ = 6, □ + △ = -5"
    assert p.rebuild == "x^2 - 5x + 6 = (x + □)(x + △)"
    assert p.box is None   # two boxes: no single-number answer translation


@pytest.mark.parametrize("q", ["2(x+3) = 14", "3x + 5 = 20", "x^2 - 5x + 6 = 0", "14 = 2(x+3)", "x/2 = 3", "x^2 + x = 6"])
def test_peel_next_line_is_a_valid_step(q):
    assert verify_lines(q, peel(q).next_line).status.value == "verified"


def test_peel_variable_on_both_sides_is_not_peeled():
    assert peel("3x - 5 = 2x") is None


def test_peel_fraction_coefficient_reads_naturally():
    assert peel("x/2 = 3").sub_problem == "□/2 = 3"


# --- S3: valid first moves ---------------------------------------------------

def test_first_moves_bracket_offers_expand_and_divide():
    words = [w for w, _ in first_moves("2(x+3) = 14")]
    assert words == ["expand the bracket", "divide both sides by $2$"]


def test_first_moves_never_mention_numbers_not_on_the_page():
    # 6 only appears after expanding; it must not be offered as "subtract 6"
    assert all("6" not in w for w, _ in first_moves("2(x+3) = 14"))


@pytest.mark.parametrize("q", ["2(x+3) = 14", "3x + 5 = 20", "x^2 - 5x + 6 = 0", "3x - 5 = 2x", "14 = 2(x+3)", "x^2 + x = 6"])
def test_every_offered_move_is_valid(q):
    moves = first_moves(q)
    assert moves
    for _, line in moves:
        assert verify_lines(q, line).status.value == "verified"


def test_first_moves_quadratic_factorises():
    assert [w for w, _ in first_moves("x^2 - 5x + 6 = 0")] == ["factorise"]


def test_moves_text_joins_with_or():
    assert moves_text([("a", ""), ("b", ""), ("c", "")]) == "a, b, or c"


# --- Box answers -------------------------------------------------------------

def test_box_answer_becomes_full_line():
    assert box_answer_lines("2(x+3) = 14", ["7"]) == ["x + 3 = 7"]
    assert box_answer_lines("2(x+3) = 14", ["□ = 7"]) == ["x + 3 = 7"]


def test_full_lines_and_quadratics_are_left_alone():
    assert box_answer_lines("2(x+3) = 14", ["x + 3 = 7"]) == ["x + 3 = 7"]
    assert box_answer_lines("x^2 - 5x + 6 = 0", ["2"]) == ["2"]


# --- Session flow ------------------------------------------------------------

def _to_s4(st):
    st.say(I.CONFUSED)          # S2
    st.say(I.CONFUSED)          # double confused: S4
    assert st.units[0].level == 4


def test_blank_page_s4_box_answer_counts_as_progress():
    st = Student(steps=[])
    _to_s4(st)
    r = st.say(I.ATTEMPT, "7")
    assert r.debug["verdict"] == "FIXED" and "stall_progress" in r.debug["events"]
    assert st.s.frontier.raw_latex == "x + 3 = 7"
    st.say(I.ATTEMPT, "x = 4")
    assert st.s.status == "done" and st.units[0].outcome is Outcome.RESOLVED


def test_wrong_box_answer_is_tutored_as_a_break_not_unknown():
    st = Student(steps=[])
    _to_s4(st)
    r = st.say(I.ATTEMPT, "6")
    assert r.debug["verdict"] == "NEW_ERROR"
    live = [u for u in st.units if u.type is UnitType.BREAK]
    assert live and live[0].to_step.raw_latex == "x + 3 = 6" and live[0].status is US.ACTIVE


# --- Rendering (template path; the LLM is made to fail) ----------------------

@pytest.fixture
def no_llm(monkeypatch):
    def fail(*a, **k):
        raise llm.LLMError("offline")
    monkeypatch.setattr(render.llm, "generate_json", fail)


@pytest.mark.parametrize("level, expected", [
    (3, "expand the bracket, or divide both sides by $2$"),
    (4, r"$2 \cdot \square = 14$"),
    (5, r"$x + 3 = \square$"),
])
def test_stall_levels_render_code_made_maths(no_llm, level, expected):
    st = Student(steps=[])
    st.units[0].level = level
    msg = render.opening(st.s)
    assert expected in msg
    assert "x = 4" not in msg and "$4$" not in msg
