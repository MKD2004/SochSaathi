"""The fixed misconception taxonomy and the deterministic labelling rules (CLAUDE.md §3.5).

Labels only describe *what kind* of error a transition is. Whether it IS an error is
decided by the verifier; nothing here can change that.
"""

from __future__ import annotations

from typing import Optional

import sympy as sp

from .mathparse import ParsedLine
from .models import LineKind
from .verifier import TransitionResult

# label -> (short name for the summary, description for prompts)
TAXONOMY: dict[str, tuple[str, str]] = {
    "partial_distribution": ("opening brackets",
                             "multiplied only the first term inside the bracket, e.g. 2(x+3) -> 2x+3"),
    "sign_error_transposition": ("signs when moving terms",
                                 "moved a term to the other side without changing its sign"),
    "unbalanced_operation": ("doing the same to both sides",
                             "did an operation to one side of the equation but not the other"),
    "wrong_inverse_operation": ("undoing operations",
                                "used the wrong inverse operation, e.g. subtracted instead of dividing"),
    "square_of_sum": ("squaring brackets", "wrote (a+b)^2 as a^2+b^2, missing the 2ab term"),
    "divide_by_variable": ("dividing by x", "divided both sides by x and lost the solution x = 0"),
    "dropped_plus_minus": ("square roots (±)", "took a square root but kept only the positive root"),
    "arithmetic_slip": ("arithmetic", "a calculation slip (adding, subtracting, multiplying numbers)"),
    "factorisation_error": ("factorising", "factorised incorrectly"),
    "quadratic_formula_error": ("the quadratic formula", "used the quadratic formula incorrectly"),
    "combining_unlike_terms": ("like terms", "combined terms that are not like terms, e.g. 2x + 3 = 5x"),
    "guessing": ("guessing", "wrote an answer that does not follow from the previous line"),
    "other": ("checking each step", "an error that does not fit the other categories"),
}

LABELS = tuple(TAXONOMY)

METHODS = ("transpose", "balance", "expand", "factor", "formula", "square_root", "simplify", "other")


def friendly(label: str) -> str:
    return TAXONOMY.get(label, TAXONOMY["other"])[0]


def describe(label: str) -> str:
    return TAXONOMY.get(label, TAXONOMY["other"])[1]


def rule_label(prev: ParsedLine, cur: ParsedLine, result: TransitionResult) -> Optional[str]:
    """Deterministic rules. None means "no rule matched" (LLM fallback may try)."""
    # Lost-root rules are the most specific.
    if result.lost == ["0"] and not result.gained:
        return "divide_by_variable"
    if len(result.lost) == 1 and not result.gained and prev.kind is LineKind.EQUATION:
        try:
            lost = sp.sympify(result.lost[0])
            if lost.is_negative and prev.lhs is not None and prev.lhs.has(sp.Pow):
                return "dropped_plus_minus"
        except (sp.SympifyError, TypeError):
            pass
    # Structural rules from the verifier's single-operation error candidates.
    if result.jump_misconception:
        return result.jump_misconception
    return None


def method_label(prev: ParsedLine, cur: ParsedLine) -> str:
    """How the student was working, so hints speak their method (transpose vs balance)."""
    if not (prev.ok and cur.ok):
        return "other"
    if cur.kind is LineKind.SOLUTION_SET:
        return "square_root" if "sqrt" in cur.text or "+-" in prev.text else "factor"
    if prev.kind is not LineKind.EQUATION or cur.kind is not LineKind.EQUATION:
        return "simplify"
    # Balance: the same operation is visible on both sides (form differs from value on both).
    if cur.lhs_form != cur.lhs and cur.rhs_form != cur.rhs and not cur.lhs_form.has(sp.Pow):
        lt, rt = sp.Add.make_args(cur.lhs_form), sp.Add.make_args(cur.rhs_form)
        if set(lt) & set(rt) or (len(lt) > 1 and len(rt) > 1):
            return "balance"
    if any(isinstance(n, sp.Mul) and any(isinstance(f, sp.Add) for f in n.args)
           for n in sp.preorder_traversal(prev.lhs_form)):
        if not any(isinstance(n, sp.Mul) and any(isinstance(f, sp.Add) for f in n.args)
                   for n in sp.preorder_traversal(cur.lhs_form)):
            return "expand"
    if any(isinstance(n, sp.Mul) and sum(isinstance(f, sp.Add) for f in n.args) >= 2
           for n in sp.preorder_traversal(cur.lhs_form)):
        return "factor"
    if "sqrt" in cur.text:
        return "formula" if "/" in cur.text else "square_root"
    return "transpose"
