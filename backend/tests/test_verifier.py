import time

import pytest
import sympy as sp

from app import verifier
from app.mathparse import normalise, parse_line
from app.models import LineKind, VerificationStatus as V
from app.verifier import analyse, numeric_compare, polynomial_identity, verify_lines

x = sp.Symbol("x")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    (r"2x &= 14 \\", "2x = 14"),
    (r"x = \frac{17}{2}", "x = ((17)/(2))"),
    (r"x^{2} - 5x + 6 = 0", "x^(2) - 5x + 6 = 0"),
    (r"x = 2 \text{ or } x = -3", "x = 2 or x = -3"),
    ("2x − 6 = 0", "2x - 6 = 0"),
    ("x² = 9", "x^2 = 9"),
    (r"\begin{aligned} 2x &= 8 \end{aligned}", "2x = 8"),
    (r"2 \cdot (x+3)", "2 * (x+3)"),
])
def test_normalise_latex_artefacts(raw, expected):
    assert normalise(raw) == expected


def test_line_kinds():
    assert parse_line("2(x+3) = 14").kind is LineKind.EQUATION
    assert parse_line("x^2 + 6x + 9").kind is LineKind.EXPRESSION
    for s in ("x = 2 or x = -3", "x = 2, -3", "x = 2, x = -3", r"x = \pm 3"):
        line = parse_line(s)
        assert line.kind is LineKind.SOLUTION_SET, s
        assert line.solutions == sp.FiniteSet(2, -3) or line.solutions == sp.FiniteSet(3, -3)


def test_student_form_is_kept():
    line = parse_line("2x - 6 + 6 = 0 + 6")
    assert line.lhs == 2 * x                      # evaluated value
    assert line.lhs_form != line.lhs              # the student's form is not simplified away
    assert "6" in str(line.lhs_form)


def test_decimals_become_exact():
    assert parse_line("x = 8.5").rhs == sp.Rational(17, 2)


@pytest.mark.parametrize("bad", [
    "__import__('os').system('echo hi')",
    "x = lambda: 1",
    "exec(1)",
    "2x +* = 3",
    "",
])
def test_unsafe_or_garbage_input_is_a_parse_error_not_a_crash(bad):
    line = parse_line(bad)
    assert not line.ok
    assert line.sympy_repr() is None


# ---------------------------------------------------------------------------
# Transitions
# ---------------------------------------------------------------------------

def test_two_break_example_breaks_at_lines_1_and_2_only():
    a = analyse("2(x+3) = 14", ["2x + 3 = 14", "2x = 14 + 3", "2x = 17", "x = 8.5"])
    statuses = [t.status for t in a.transitions]
    assert statuses == [V.INCORRECT, V.INCORRECT, V.VERIFIED, V.VERIFIED]   # 3, 4 carried forward
    assert [(b.from_idx, b.to_idx) for b in a.breaks] == [(0, 1), (1, 2)]
    assert a.breaks[0].jump_misconception == "partial_distribution"
    assert a.breaks[1].jump_misconception == "sign_error_transposition"
    assert a.breaks[0].hidden_substep is None and a.breaks[1].hidden_substep is None
    assert a.complete and a.stall_frontier is None


def test_long_route_is_valid():
    a = analyse("2x - 6 = 0", ["2x - 6 + 6 = 0 + 6", "2x = 6", "x = 3"])
    assert all(t.status is V.VERIFIED for t in a.transitions)
    assert a.breaks == [] and a.complete


@pytest.mark.parametrize("prev, cur", [
    ("2(x+3) = 14", "x = 4"),             # shortcut straight to the answer
    ("2(x+3) = 14", "x + 3 = 7"),          # divide first instead of expanding
    ("2(x+3) = 14", "2x + 6 = 14"),        # expand first
    ("x^2 - 5x + 6 = 0", "(x-2)(x-3) = 0"),
    ("(x-2)(x-3) = 0", "x = 2 or x = 3"),
    ("x^2 + x - 6 = 0", "x = 2, -3"),
    ("x^2 = 9", r"x = \pm 3"),
    ("x/2 = 3", "x = 6"),
])
def test_any_valid_route_is_accepted(prev, cur):
    assert verify_lines(prev, cur).status is V.VERIFIED


def test_lost_root_when_dividing_by_x():
    r = verify_lines("x^2 = 3x", "x = 3")
    assert r.status is V.INCORRECT
    assert r.lost == ["0"] and r.gained == []


def test_dropped_plus_minus():
    r = verify_lines("x^2 = 9", "x = 3")
    assert r.status is V.INCORRECT
    assert r.lost == ["-3"]
    assert r.jump_misconception == "dropped_plus_minus"


def test_gained_solution_recorded():
    r = verify_lines("2x = 8", "x = 8 - 2")
    assert r.status is V.INCORRECT
    assert r.lost == ["4"] and r.gained == ["6"]


def test_jump_decomposition_finds_hidden_substep():
    r = verify_lines("2x - 6 = 0", "x = -3")
    assert r.status is V.INCORRECT
    assert r.hidden_substep == "2x = -6"
    assert r.jump_misconception == "sign_error_transposition"


def test_expression_to_expression():
    assert verify_lines("(x+3)^2", "x^2 + 6x + 9").status is V.VERIFIED
    assert verify_lines("(x+3)^2", "x^2 + 9").status is V.INCORRECT
    assert verify_lines("2(x+3)", "2x + 3").status is V.INCORRECT


def test_equation_to_solution_set():
    assert verify_lines("x^2 - 5x + 6 = 0", "x = 2 or x = 3").status is V.VERIFIED
    r = verify_lines("x^2 - 5x + 6 = 0", "x = 2 or x = -3")
    assert r.status is V.INCORRECT and r.lost == ["3"] and r.gained == ["-3"]


# ---------------------------------------------------------------------------
# UNKNOWN: never punish a parser limitation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("prev, cur", [
    ("2x = 8", "x = ??"),                     # unparsable
    ("sin(x) = 0", "x = 0"),                  # trig
    ("log(x) = 1", "x = 10"),                 # log
    ("sqrt(x) = 3", "x = 9"),                 # root with a domain issue
    ("(x^2 - 1)/(x - 1)", "x + 1"),           # variable in a denominator
    ("2x + y = 4", "x = 2"),                  # two variables
    ("2(x+3) = 14", "2x + 6"),                # equation vs expression: ambiguous
])
def test_out_of_scope_is_unknown_never_incorrect(prev, cur):
    assert verify_lines(prev, cur).status is V.UNKNOWN


def test_timeout_is_unknown(monkeypatch):
    def slow(*args):
        time.sleep(0.5)
        raise AssertionError("should have timed out")
    monkeypatch.setattr(verifier, "TIMEOUT_S", 0.05)
    monkeypatch.setattr(verifier, "_check", slow)
    r = verify_lines("2x = 8", "x = 4")
    assert r.status is V.UNKNOWN and "longer than" in r.reason


def test_polynomial_numeric_proof():
    # Agreement at d+1 (we use d+5) exact points proves a polynomial identity.
    assert polynomial_identity((x + 1) ** 3, x**3 + 3 * x**2 + 3 * x + 1, x) is V.VERIFIED
    assert polynomial_identity((x + 1) ** 2, x**2 + 1, x) is V.INCORRECT


def test_non_polynomial_numeric_agreement_is_unknown_never_verified():
    a = (x**2 - 1) / (x - 1)       # equals x + 1 everywhere except x = 1
    assert numeric_compare(a, x + 1, x) is V.UNKNOWN
    assert numeric_compare(a, x + 2, x) is V.INCORRECT   # a counterexample is still proof


def test_unreadable_line_does_not_create_a_break_and_checking_continues():
    a = analyse("2x = 8", ["x = ??", "x = 4"])
    assert [t.status for t in a.transitions] == [V.UNKNOWN, V.VERIFIED]
    assert a.transitions[1].from_idx == 0      # compared with the last readable line
    assert a.breaks == []


# ---------------------------------------------------------------------------
# Stalls
# ---------------------------------------------------------------------------

def test_blank_page_is_a_stall_at_line_0():
    a = analyse("2(x+3) = 14", [])
    assert a.breaks == [] and not a.complete and a.stall_frontier == 0


def test_correct_lines_then_nothing_is_a_stall_at_the_last_line():
    a = analyse("2(x+3) = 14", ["2x + 6 = 14", "2x = 8"])
    assert a.breaks == [] and not a.complete and a.stall_frontier == 2


def test_wrong_then_incomplete_has_break_and_trailing_stall():
    a = analyse("2(x+3) = 14", ["2x + 3 = 14"])
    assert len(a.breaks) == 1 and a.stall_frontier == 1
