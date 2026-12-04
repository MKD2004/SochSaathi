"""Stall ladder content, made in code (CLAUDE.md §6 Stall ladder).

S3: valid first moves from the frontier (each checked by the verifier).
S4: peel the outermost operation into a simpler puzzle with a box: 2(x+3) = 14 -> 2·□ = 14.
S5: connect back: the box holds (x + 3), so x + 3 = □.
A bare number typed at S4/S5 is read as "the box equals this" and turned back into a full line,
which then goes through the normal verifier (so a wrong box value is judged like any line).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import sympy as sp

from .mathparse import parse_line
from .models import LineKind, VerificationStatus
from .verifier import _guarded, fmt, fmt_eq, problem_var, verify_lines


@dataclass
class Peel:
    sub_problem: str            # simpler puzzle, e.g. "2·□ = 14"
    rebuild: str                # back in the student's problem, e.g. "x + 3 = □"
    next_line: str              # the valid line the student should reach (never sent to the LLM)
    box: Optional[str] = None   # what the box stands for (linear peels only)


def _signed(c: sp.Expr) -> str:
    return f"- {fmt(-c)}" if c.could_extract_minus_sign() else f"+ {fmt(c)}"


def _sides(text: str):
    """(var_side_form, constant_value, var) or None. Unevaluated form keeps 2(x+3) intact."""
    line = parse_line(text)
    var = problem_var(line)
    if not line.ok or var is None or line.kind is not LineKind.EQUATION:
        return None
    if line.lhs.has(var) and not line.rhs.has(var):
        return line.lhs_form, line.rhs, var
    if line.rhs.has(var) and not line.lhs.has(var):
        return line.rhs_form, line.lhs, var
    return None


def _quadratic_peel(e: sp.Expr, k: sp.Expr, var: sp.Symbol) -> Optional[Peel]:
    poly = sp.Poly(sp.expand(e.doit() - k), var)
    if poly.degree() != 2 or poly.LC() != 1:
        return None
    _, b, c = poly.all_coeffs()
    roots = sp.roots(poly)
    if sum(roots.values()) != 2 or not all(r.is_integer for r in roots):
        return None
    m, n = sorted((-r for r in roots for _ in range(roots[r])), key=lambda v: (abs(v), v))
    left = fmt(poly.as_expr())
    return Peel(sub_problem=f"□·△ = {fmt(c)}, □ + △ = {fmt(b)}",
                rebuild=f"{left} = (x + □)(x + △)".replace("x", fmt(var)),
                next_line=f"({fmt(var + m)})({fmt(var + n)}) = 0")


def peel(frontier: str) -> Optional[Peel]:
    def run():
        sides = _sides(frontier)
        if sides is None:
            return None
        e, k, var = sides
        if sp.Poly(sp.expand(e.doit()), var).degree() == 2:
            return _quadratic_peel(e, k, var)
        if isinstance(e, sp.Add):
            const = sp.Add(*[t for t in e.args if not t.has(var)]).doit()
            inner = sp.Add(*[t for t in e.args if t.has(var)], evaluate=False)
            if const == 0:
                return None
            sub, value = f"□ {_signed(const)} = {fmt(k)}", k - const
        elif isinstance(e, sp.Mul):
            coeff = sp.Mul(*[f for f in e.args if not f.has(var)]).doit()
            inner = sp.Mul(*[f for f in e.args if f.has(var)], evaluate=False)
            if coeff in (0, 1) or not coeff.is_number:
                return None
            puzzle = f"□/{fmt(1 / coeff)}" if coeff.is_Rational and coeff.p == 1 else f"{fmt(coeff)}·□"
            sub, value = f"{puzzle} = {fmt(k)}", k / coeff
        else:
            return None
        box = fmt(inner)
        return Peel(sub_problem=sub, rebuild=f"{box} = □", next_line=f"{box} = {fmt(value)}", box=box)
    return _guarded(run)


# ---------------------------------------------------------------------------
# S3: valid first moves
# ---------------------------------------------------------------------------

def _shift(t: sp.Expr) -> str:
    return f"add ${fmt(-t)}$ to both sides" if t.could_extract_minus_sign() else f"subtract ${fmt(t)}$ from both sides"


def first_moves(frontier: str, limit: int = 3) -> list[tuple[str, str]]:
    """[(words, resulting line)] for useful single moves from the frontier, each VERIFIED."""
    def run():
        line = parse_line(frontier)
        var = problem_var(line)
        if not line.ok or var is None or line.kind is not LineKind.EQUATION:
            return []
        L, R, Lf, Rf = line.lhs, line.rhs, line.lhs_form, line.rhs_form
        if R.has(var) and not L.has(var):            # 14 = 2(x + 3): work on the x side
            L, R, Lf, Rf = R, L, Rf, Lf
        quadratic = sp.Poly(L - R, var).degree() == 2
        options: list[tuple[str, tuple]] = []
        if any(isinstance(n, sp.Mul) and any(isinstance(f, sp.Add) for f in n.args) for n in sp.preorder_traversal(Lf)):
            options.append(("expand the bracket", (sp.expand(L), R)))
        if any(isinstance(n, sp.Pow) and isinstance(n.base, sp.Add) for n in sp.preorder_traversal(Lf)):
            options.append(("expand the square", (sp.expand(L), R)))
        coeff = L.as_coeff_Mul()[0] if not isinstance(Lf, sp.Add) else sp.Integer(1)
        if isinstance(Lf, sp.Mul):
            coeff = sp.Mul(*[f for f in Lf.args if not f.has(var)]).doit()
        if coeff.is_number and coeff not in (0, 1):
            words = (f"multiply both sides by ${fmt(1 / coeff)}$" if coeff.is_Rational and coeff.p == 1
                     else f"divide both sides by ${fmt(coeff)}$")
            options.append((words, (sp.cancel(L / coeff), R / coeff)))
        if isinstance(Lf, sp.Add) and not quadratic:  # constants written next to the x terms
            for t in Lf.args:
                t = t.doit()
                if not t.has(var) and t != 0:
                    options.append((_shift(t), (L - t, R - t)))
        for t in sp.Add.make_args(R):                # x terms on the other side
            if t.has(var):
                options.append((_shift(t), (L - t, R - t)))
        if quadratic and R != 0 and not R.has(var):
            options.append((_shift(R), (L - R, sp.Integer(0))))
        if quadratic and sp.factor(L - R) != sp.expand(L - R):
            options.append(("factorise", (sp.factor(L - R), sp.Integer(0))))
        out, seen = [], set()
        for words, sides in options:
            result = fmt_eq(*sides)
            if words in seen or verify_lines(frontier, result).status is not VerificationStatus.VERIFIED:
                continue
            seen.add(words)
            out.append((words, result))
        return out[:limit]
    return _guarded(run, default=[])


def moves_text(moves: list[tuple[str, str]]) -> str:
    words = [w for w, _ in moves]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + ", or " + words[-1]


# ---------------------------------------------------------------------------
# Box answers at S4/S5
# ---------------------------------------------------------------------------

_BOX_ANSWER = re.compile(r"^\s*(?:(?:□|box|\[\s*\])\s*=\s*)?(-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*$", re.I)


def box_answer_lines(frontier: str, lines: list[str]) -> list[str]:
    """`7` (or `□ = 7`) for the puzzle 2·□ = 14 -> ['x + 3 = 7']. Anything else is unchanged."""
    if len(lines) != 1:
        return lines
    m = _BOX_ANSWER.match(lines[0])
    if not m:
        return lines
    p = peel(frontier)
    if p is None or p.box is None:
        return lines
    return [f"{p.box} = {m.group(1)}"]
