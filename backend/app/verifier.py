"""Correctness decisions, made only in code (CLAUDE.md §0.1, §3.4).

Every check returns a VerificationStatus:
  VERIFIED  - equivalence established (symbolically, or by the polynomial identity theorem)
  INCORRECT - non-equivalence established (differing solution sets, or a counterexample)
  UNKNOWN   - parse failure, out-of-scope functions, domain issues, ambiguity, timeout

UNKNOWN is never treated as wrong: a student is never punished for a parser limitation.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Callable, Optional

import sympy as sp
from sympy.core.function import AppliedUndef

from .mathparse import ParsedLine, parse_line
from .models import LineKind, VerificationStatus

V = VerificationStatus

TIMEOUT_S = 2.0
# Daemon worker threads: a timed-out SymPy call cannot be killed, so it is abandoned and
# its result ignored. Acceptable for a prototype (logged in CHECKPOINT.md decisions).
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sympy")


class _Unknown(Exception):
    """Internal: the check cannot decide (-> UNKNOWN)."""


@dataclass
class TransitionResult:
    status: VerificationStatus
    from_idx: int
    to_idx: int
    reason: str = ""
    lost: list[str] = field(default_factory=list)      # solutions in prev, not in cur
    gained: list[str] = field(default_factory=list)    # solutions in cur, not in prev
    hidden_substep: Optional[str] = None               # erroneous line hidden inside a jump
    jump_misconception: Optional[str] = None           # error that produced the candidate


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def fmt(e: sp.Basic) -> str:
    """Student-friendly plain text: `2*x**2` -> `2x^2`, `2*(x+3)` -> `2(x + 3)`."""
    s = sp.sstr(e).replace("**", "^")
    return re.sub(r"(?<=[0-9)])\*(?=[A-Za-z(])", "", s)


def fmt_eq(lhs: sp.Basic, rhs: sp.Basic) -> str:
    return f"{fmt(lhs)} = {fmt(rhs)}"


# ---------------------------------------------------------------------------
# Scope checks
# ---------------------------------------------------------------------------

def _scope_problem(line: ParsedLine, var: Optional[sp.Symbol]) -> Optional[str]:
    """Return a reason if the line is outside what we can verify exactly."""
    exprs = [e for e in (line.lhs_form, line.rhs_form, line.lhs, line.rhs) if e is not None]
    if line.solutions is not None:
        exprs.extend(line.solutions)
    for e in exprs:
        if e.atoms(AppliedUndef):
            return "unsupported function (trig/log/exp)"
        for p in e.atoms(sp.Pow):
            if var is not None and p.base.has(var):
                if not p.exp.is_Integer:
                    return "root of an expression in the variable (domain issue)"
                if p.exp.is_negative:
                    return "variable in a denominator (domain issue)"
    return None


def _resolve_var(prev: ParsedLine, cur: ParsedLine, var: Optional[sp.Symbol]) -> Optional[sp.Symbol]:
    if var is not None:
        extra = (prev.symbols | cur.symbols) - {var}
        if extra:
            raise _Unknown(f"more than one variable: {sorted(map(str, extra))}")
        return var
    syms = prev.symbols | cur.symbols
    if len(syms) > 1:
        raise _Unknown(f"more than one variable: {sorted(map(str, syms))}")
    return next(iter(syms)) if syms else None


# ---------------------------------------------------------------------------
# Solution sets
# ---------------------------------------------------------------------------

def solution_set(line: ParsedLine, var: Optional[sp.Symbol]) -> sp.Set:
    """Real solution set of an equation / solution-set line. Raises _Unknown."""
    if line.kind is LineKind.SOLUTION_SET:
        return line.solutions
    if line.kind is not LineKind.EQUATION:
        raise _Unknown("not an equation")
    diff = line.lhs - line.rhs
    if var is None or not diff.has(var):
        if diff.free_symbols:
            raise _Unknown("no variable to solve for")
        return sp.S.Reals if sp.simplify(diff) == 0 else sp.S.EmptySet
    res = sp.solveset(sp.Eq(line.lhs, line.rhs), var, domain=sp.S.Reals)
    if isinstance(res, sp.FiniteSet) or res in (sp.S.Reals, sp.S.EmptySet):
        return res
    raise _Unknown(f"solution set not exact: {res}")


def _same_value(a: sp.Expr, b: sp.Expr) -> bool:
    return sp.simplify(a - b) == 0


def _set_diff(a: sp.Set, b: sp.Set) -> list[sp.Expr]:
    """Elements of finite set a that are not in b (value comparison)."""
    if not isinstance(a, sp.FiniteSet):
        return []
    if b is sp.S.Reals:
        return []
    others = list(b) if isinstance(b, sp.FiniteSet) else []
    return [x for x in a if not any(_same_value(x, y) for y in others)]


def _compare_sets(s1: sp.Set, s2: sp.Set) -> tuple[VerificationStatus, list[str], list[str], str]:
    if s1 is sp.S.Reals or s2 is sp.S.Reals:
        if s1 == s2:
            return V.VERIFIED, [], [], "both true for every x"
        return V.INCORRECT, [], [], f"solution sets differ: {s1} vs {s2}"
    lost, gained = _set_diff(s1, s2), _set_diff(s2, s1)
    if not lost and not gained:
        return V.VERIFIED, [], [], f"same solutions {s1}"
    return (V.INCORRECT, [fmt(x) for x in lost], [fmt(x) for x in gained],
            f"solution set changed: {s1} -> {s2}")


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------

def _test_points(n: int) -> list[sp.Rational]:
    """n distinct exact rationals, avoiding 0 and ±1 (common special values)."""
    pts, k = [], 1
    while len(pts) < n:
        for sign in (1, -1):
            pts.append(sp.Rational(sign * (3 * k + 1), 7))
        k += 1
    return pts[:n]


def polynomial_identity(a: sp.Expr, b: sp.Expr, var: sp.Symbol) -> VerificationStatus:
    """Both polynomials of degree <= d: agreement at d+1 distinct points is a proof.
    We test d+5 exact rational points. Any disagreement is a counterexample."""
    if not (a.is_polynomial(var) and b.is_polynomial(var)):
        raise _Unknown("not polynomials")
    d = max(sp.degree(a, var) if a.has(var) else 0, sp.degree(b, var) if b.has(var) else 0)
    for pt in _test_points(int(d) + 5):
        if sp.nsimplify(a.subs(var, pt) - b.subs(var, pt)) != 0:
            return V.INCORRECT
    return V.VERIFIED


def numeric_compare(a: sp.Expr, b: sp.Expr, var: sp.Symbol) -> VerificationStatus:
    """For non-polynomials: a counterexample proves INCORRECT; agreement proves nothing."""
    for pt in _test_points(12):
        va, vb = a.subs(var, pt), b.subs(var, pt)
        if not (va.is_finite and vb.is_finite):
            continue
        if sp.simplify(va - vb) != 0:
            return V.INCORRECT
    return V.UNKNOWN


def _compare_expressions(prev: ParsedLine, cur: ParsedLine, var: Optional[sp.Symbol]):
    a, b = prev.lhs, cur.lhs
    if sp.simplify(sp.expand(a - b)) == 0:
        return V.VERIFIED, "symbolically equal"
    if var is None:
        return V.INCORRECT, "different numbers"
    if a.is_polynomial(var) and b.is_polynomial(var):
        status = polynomial_identity(a, b, var)
        return status, "polynomial identity test"
    status = numeric_compare(a, b, var)
    return status, ("counterexample found" if status is V.INCORRECT
                    else "agrees numerically but is not a polynomial: cannot prove")


# ---------------------------------------------------------------------------
# One transition
# ---------------------------------------------------------------------------

def _run_with_timeout(fn: Callable, *args):
    fut = _POOL.submit(fn, *args)
    try:
        return fut.result(timeout=TIMEOUT_S)
    except FutureTimeout:
        fut.cancel()
        raise _Unknown(f"SymPy call took longer than {TIMEOUT_S}s")


def _check(prev: ParsedLine, cur: ParsedLine, var: Optional[sp.Symbol], i: int, j: int) -> TransitionResult:
    if not prev.ok or not cur.ok:
        raise _Unknown("could not read line as maths: " + (prev.error or cur.error or ""))
    var = _resolve_var(prev, cur, var)
    for line in (prev, cur):
        problem = _scope_problem(line, var)
        if problem:
            raise _Unknown(problem)

    set_kinds = {LineKind.EQUATION, LineKind.SOLUTION_SET}
    if prev.kind in set_kinds and cur.kind in set_kinds:
        status, lost, gained, reason = _compare_sets(solution_set(prev, var), solution_set(cur, var))
        res = TransitionResult(status, i, j, reason, lost, gained)
        if status is V.INCORRECT:
            _decompose_jump(prev, cur, var, res)
        return res
    if prev.kind is LineKind.EXPRESSION and cur.kind is LineKind.EXPRESSION:
        status, reason = _compare_expressions(prev, cur, var)
        return TransitionResult(status, i, j, reason)
    raise _Unknown(f"cannot compare a {prev.kind.value} with a {cur.kind.value}")


def verify_transition(prev: ParsedLine, cur: ParsedLine, var: Optional[sp.Symbol] = None,
                      from_idx: int = 0, to_idx: int = 1) -> TransitionResult:
    """Check prev -> cur. Never raises; anything undecidable is UNKNOWN."""
    try:
        return _run_with_timeout(_check, prev, cur, var, from_idx, to_idx)
    except _Unknown as exc:
        return TransitionResult(V.UNKNOWN, from_idx, to_idx, str(exc))
    except Exception as exc:  # SymPy internals: never let a check crash a session
        return TransitionResult(V.UNKNOWN, from_idx, to_idx, f"verifier error: {exc}")


def verify_lines(prev: str, cur: str, var: Optional[str] = None) -> TransitionResult:
    """Convenience: parse and check two text lines."""
    return verify_transition(parse_line(prev), parse_line(cur), sp.Symbol(var) if var else None)


# ---------------------------------------------------------------------------
# Jump decomposition (CLAUDE.md §3.4)
# ---------------------------------------------------------------------------

def _terms(e: sp.Expr) -> tuple:
    return sp.Add.make_args(e)


def _error_candidates(prev: ParsedLine, var: sp.Symbol):
    """Single-operation lines that each contain one plausible error.
    Yields (misconception, lhs, rhs) with evaluated sides."""
    L, R = prev.lhs, prev.rhs

    # Move one term across without changing its sign.
    if len(_terms(L)) > 1:
        for t in _terms(L):
            yield "sign_error_transposition", L - t, R + t
    if len(_terms(R)) > 1 or R != 0:
        for t in _terms(R):
            if t != 0 and len(_terms(L)) >= 1:
                yield "sign_error_transposition", L + t, R - t

    # Multiply the bracket's first term only: a(b + c) -> ab + c.
    for side in ("lhs", "rhs"):
        form = prev.lhs_form if side == "lhs" else prev.rhs_form
        for node in sp.preorder_traversal(form):
            if isinstance(node, sp.Mul):
                adds = [f for f in node.args if isinstance(f, sp.Add)]
                if len(adds) != 1:
                    continue
                inner = adds[0]
                outer = sp.Mul(*[f for f in node.args if f is not inner])
                first, *rest = inner.args
                wrong = form.xreplace({node: outer * first + sp.Add(*rest)}).doit()
                if side == "lhs":
                    yield "partial_distribution", wrong, R
                else:
                    yield "partial_distribution", L, wrong

    # (a ± b)^2 -> a^2 ± b^2
    for side in ("lhs", "rhs"):
        form = prev.lhs_form if side == "lhs" else prev.rhs_form
        for node in sp.preorder_traversal(form):
            if isinstance(node, sp.Pow) and node.exp == 2 and isinstance(node.base, sp.Add):
                ts = sp.Add.make_args(node.base.doit())
                for wrong_sq in (sp.Add(*[t**2 for t in ts]),
                                 ts[0]**2 + sum((-t**2 if t.could_extract_minus_sign() else t**2) for t in ts[1:])):
                    wrong = form.xreplace({node: wrong_sq}).doit()
                    yield ("square_of_sum", wrong, R) if side == "lhs" else ("square_of_sum", L, wrong)

    # c*x = k -> x = k - c (subtract instead of divide); x + c = k -> x = k / c
    coeff, rest = L.as_coeff_Mul()
    if rest == var and coeff not in (0, 1):
        yield "wrong_inverse_operation", var, R - coeff
        yield "wrong_inverse_operation", var, R + coeff
    const = L.as_independent(var, as_Add=True)[0]
    if L - const == var and const != 0:
        yield "wrong_inverse_operation", var, R / const

    # x^2 = k -> x = sqrt(k) only
    if L == var**2 and not R.has(var):
        yield "dropped_plus_minus", var, sp.sqrt(R)

    # Divide both sides by x (loses x = 0)
    if L.has(var) and R.has(var):
        yield "divide_by_variable", sp.cancel(L / var), sp.cancel(R / var)


def _decompose_jump(prev: ParsedLine, cur: ParsedLine, var: Optional[sp.Symbol], res: TransitionResult) -> None:
    """If the broken transition is a jump, find the erroneous intermediate line that
    leads validly to the student's line. Records it on `res` (mutates)."""
    if var is None or prev.kind is not LineKind.EQUATION:
        return
    target = solution_set(cur, var)
    prev_set = solution_set(prev, var)
    for label, lhs, rhs in _error_candidates(prev, var):
        try:
            cand = ParsedLine(text="", kind=LineKind.EQUATION, lhs=lhs, rhs=rhs,
                              lhs_form=lhs, rhs_form=rhs, var=var)
            if _scope_problem(cand, var):
                continue
            cand_set = solution_set(cand, var)
            if _compare_sets(prev_set, cand_set)[0] is not V.INCORRECT:
                continue  # not actually an error
            if _compare_sets(cand_set, target)[0] is not V.VERIFIED:
                continue
        except _Unknown:
            continue
        res.jump_misconception = label
        same_line = (cur.kind is LineKind.EQUATION
                     and sp.expand(cur.lhs - lhs) == 0 and sp.expand(cur.rhs - rhs) == 0)
        if not same_line:
            res.hidden_substep = fmt_eq(lhs, rhs)
        return


# ---------------------------------------------------------------------------
# Whole-solution analysis: Breaks and Stalls
# ---------------------------------------------------------------------------

@dataclass
class Analysis:
    lines: list[ParsedLine]                    # index 0 = the question
    transitions: list[TransitionResult]
    breaks: list[TransitionResult]
    unknown: list[TransitionResult]
    complete: bool
    stall_frontier: Optional[int]              # line index the student is stuck at, if any
    var: Optional[str]


def _problem_var(question: ParsedLine) -> Optional[sp.Symbol]:
    syms = question.symbols if question.ok else set()
    return next(iter(syms)) if len(syms) == 1 else None


def is_solved_form(line: ParsedLine, var: Optional[sp.Symbol], question: ParsedLine) -> bool:
    """`x = <number>` (either way round) or a solution set; for expression problems,
    a fully expanded expression."""
    if not line.ok:
        return False
    if line.kind is LineKind.SOLUTION_SET:
        return True
    if line.kind is LineKind.EQUATION and var is not None:
        for a, b in ((line.lhs_form, line.rhs), (line.rhs_form, line.lhs)):
            if a == var and not b.has(var):
                return True
        return False
    if line.kind is LineKind.EXPRESSION and question.kind is LineKind.EXPRESSION:
        return line.lhs_form == sp.expand(line.lhs)
    return False


def analyse(question: str, steps: list[str]) -> Analysis:
    """Verify every transition. Breaks = INCORRECT transitions (each line is compared with
    the line before it, so carried-forward lines are VERIFIED). Unreadable lines are skipped
    as anchors so checking continues from the next readable line."""
    q = parse_line(question)
    lines = [q] + [parse_line(s) for s in steps]
    var = _problem_var(q)

    transitions: list[TransitionResult] = []
    anchor = 0
    for j in range(1, len(lines)):
        res = verify_transition(lines[anchor], lines[j], var, anchor, j)
        transitions.append(res)
        if lines[j].ok:
            anchor = j

    last_ok = max([i for i, ln in enumerate(lines) if ln.ok], default=0)
    complete = len(lines) > 1 and is_solved_form(lines[last_ok], var, q)
    return Analysis(
        lines=lines,
        transitions=transitions,
        breaks=[t for t in transitions if t.status is V.INCORRECT],
        unknown=[t for t in transitions if t.status is V.UNKNOWN],
        complete=complete,
        stall_frontier=None if complete else (last_ok if len(lines) > 1 else 0),
        var=str(var) if var is not None else None,
    )
