"""LaTeX / typed maths -> SymPy, keeping the student's form (CLAUDE.md §3.3).

Every line is parsed twice:
  * `form`  - evaluate=False, so `2x - 6 + 6` stays as written (used for display and
              for structural rules such as partial distribution);
  * `value` - the evaluated expression (used for all correctness checks).

SECURITY: SymPy's parse_expr evaluates its input as Python. Student text therefore
passes a strict allowlist (characters AND identifiers) before it reaches SymPy.
Anything outside the allowlist is a parse failure (-> UNKNOWN), never an error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    rationalize,
    standard_transformations,
)

from .models import LineKind

TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor, rationalize)

# Functions we can read. Anything else (sin, log, ...) is out of scope -> UNKNOWN later.
KNOWN_FUNCS = {"sqrt": sp.sqrt}
UNSUPPORTED_FUNCS = {"sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "exp"}

_ALLOWED_CHARS = re.compile(r"^[0-9A-Za-z+\-*/^().=, ]*$")
_WORD = re.compile(r"[A-Za-z]+")


class ParseError(ValueError):
    pass


# ---------------------------------------------------------------------------
# LaTeX / unicode normalisation
# ---------------------------------------------------------------------------

_UNICODE = {
    "−": "-", "–": "-", "—": "-", "×": "*", "·": "*", "⋅": "*", "÷": "/",
    "²": "^2", "³": "^3", "√": "sqrt ", "±": "+-", "∓": "-+", "＝": "=",
}


def _replace_braced_command(s: str, cmd: str, nargs: int, fmt) -> str:
    """Replace `\\cmd{a}{b}` (with nested braces) using fmt(*args)."""
    while True:
        i = s.find(cmd)
        if i < 0:
            return s
        j = i + len(cmd)
        args = []
        for _ in range(nargs):
            while j < len(s) and s[j] == " ":
                j += 1
            if j >= len(s) or s[j] != "{":
                # Not in braced form (e.g. \frac12): give up on this command.
                return s[:i] + s[i + len(cmd):]
            depth, k = 0, j
            while k < len(s):
                if s[k] == "{":
                    depth += 1
                elif s[k] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            args.append(s[j + 1:k])
            j = k + 1
        s = s[:i] + fmt(*args) + s[j:]


def normalise(text: str) -> str:
    """Turn OCR LaTeX / typed maths into a plain string for the parser."""
    s = text.strip()
    for a, b in _UNICODE.items():
        s = s.replace(a, b)
    s = s.replace("$", "")
    s = re.sub(r"\\(begin|end)\{[^}]*\}", " ", s)          # align/aligned/array envs
    s = s.replace("\\\\", " ").replace("&", " ")             # line breaks, alignment
    s = re.sub(r"\\text\{([^}]*)\}", r" \1 ", s)             # \text{or} -> or
    s = re.sub(r"\\(mathrm|mathbf|mathit|operatorname)\{([^}]*)\}", r"\2", s)
    s = re.sub(r"\\(left|right|displaystyle|,|;|!|quad|qquad)", " ", s)
    s = s.replace("\\cdot", "*").replace("\\times", "*").replace("\\div", "/")
    s = s.replace("\\pm", "+-").replace("\\mp", "-+")
    s = _replace_braced_command(s, "\\dfrac", 2, lambda a, b: f"(({a})/({b}))")
    s = _replace_braced_command(s, "\\frac", 2, lambda a, b: f"(({a})/({b}))")
    s = _replace_braced_command(s, "\\sqrt", 1, lambda a: f"sqrt({a})")
    s = re.sub(r"\\([A-Za-z]+)", r"\1", s)                   # \sin -> sin (flagged later)
    s = s.replace("{", "(").replace("}", ")").replace("[", "(").replace("]", ")")
    s = re.sub(r"\s+", " ", s).strip()
    return s


# ---------------------------------------------------------------------------
# Safe parsing
# ---------------------------------------------------------------------------

def _check_safe(s: str) -> None:
    if not _ALLOWED_CHARS.match(s):
        raise ParseError(f"unsupported characters in {s!r}")
    for word in _WORD.findall(s):
        if word in KNOWN_FUNCS or word in UNSUPPORTED_FUNCS:
            continue
        if len(word) == 1 or (len(word) <= 3 and word.islower()):
            continue   # single variables or implicit products like `xy`
        raise ParseError(f"unknown word {word!r}")
    if "__" in s:
        raise ParseError("invalid input")


def _local_dict() -> dict:
    d: dict = {name: fn for name, fn in KNOWN_FUNCS.items()}
    d.update({name: sp.Function(name) for name in UNSUPPORTED_FUNCS})
    # Ensure single letters are plain symbols, never SymPy built-ins (E, I, S, N, O, Q...).
    for ch in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ":
        d[ch] = sp.Symbol(ch)
    return d


def parse_expression(s: str, evaluate: bool) -> sp.Expr:
    s = s.strip()
    if not s:
        raise ParseError("empty expression")
    _check_safe(s)
    try:
        expr = parse_expr(s, local_dict=_local_dict(), transformations=TRANSFORMS, evaluate=evaluate)
    except Exception as exc:  # SyntaxError, TokenError, TypeError ...
        raise ParseError(f"could not parse {s!r}: {exc}") from exc
    if not isinstance(expr, sp.Expr):
        raise ParseError(f"not an expression: {s!r}")
    return expr


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------

@dataclass
class ParsedLine:
    text: str                                   # normalised input
    kind: Optional[LineKind] = None
    lhs_form: Optional[sp.Expr] = None
    rhs_form: Optional[sp.Expr] = None
    lhs: Optional[sp.Expr] = None               # evaluated
    rhs: Optional[sp.Expr] = None
    solutions: Optional[sp.FiniteSet] = None    # solution_set lines
    var: Optional[sp.Symbol] = None             # the line's variable, if any
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def form(self) -> Optional[sp.Expr]:
        """Expression form (expression lines) or lhs - rhs (equations)."""
        if self.kind is LineKind.EXPRESSION:
            return self.lhs_form
        return None

    @property
    def symbols(self) -> set:
        out: set = set()
        for e in (self.lhs, self.rhs):
            if e is not None:
                out |= e.free_symbols
        if self.var is not None:
            out.add(self.var)
        return out

    def sympy_repr(self) -> Optional[str]:
        if not self.ok:
            return None
        if self.kind is LineKind.SOLUTION_SET:
            return f"{self.var} in {self.solutions}"
        if self.kind is LineKind.EQUATION:
            return f"{self.lhs_form} = {self.rhs_form}"
        return str(self.lhs_form)


_SEPARATORS = re.compile(r"\s+(?:or|and)\s+|,|;")
_SINGLE_VAR = re.compile(r"^\s*([A-Za-z])\s*$")


def _expand_pm(s: str) -> list[str]:
    """`3 +- 2` -> ['3 + 2', '3 - 2'] (one ± supported per value)."""
    if "+-" in s:
        return [s.replace("+-", "+", 1), s.replace("+-", "-", 1)]
    if "-+" in s:
        return [s.replace("-+", "-", 1), s.replace("-+", "+", 1)]
    return [s]


def _try_solution_set(s: str) -> Optional[ParsedLine]:
    """Recognise `x = 2 or x = -3`, `x = 2, -3`, `x = ±3`, `x = 3 +- sqrt(2)`."""
    has_sep = bool(_SEPARATORS.search(s))
    has_pm = "+-" in s or "-+" in s
    if not (has_sep or has_pm):
        return None
    var: Optional[sp.Symbol] = None
    values: list = []
    for part in _SEPARATORS.split(s):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            left, _, right = part.partition("=")
            m = _SINGLE_VAR.match(left)
            if not m:
                return None
            sym = sp.Symbol(m.group(1))
            if var is not None and sym != var:
                return None
            var = sym
        else:
            right = part
            if var is None:
                return None
        for piece in _expand_pm(right):
            val = parse_expression(piece, evaluate=True)
            if val.free_symbols:
                return None
            values.append(val)
    if var is None or not values:
        return None
    return ParsedLine(text=s, kind=LineKind.SOLUTION_SET, var=var, solutions=sp.FiniteSet(*values))


def parse_line(text: str) -> ParsedLine:
    """Parse one line of working. Never raises: failures set `.error`."""
    s = normalise(text)
    try:
        if s.count("=") > 1 and not _SEPARATORS.search(s):
            raise ParseError("more than one '=' in a line")
        sol = _try_solution_set(s)
        if sol is not None:
            return sol
        if "=" in s:
            left, _, right = s.partition("=")
            line = ParsedLine(
                text=s, kind=LineKind.EQUATION,
                lhs_form=parse_expression(left, evaluate=False),
                rhs_form=parse_expression(right, evaluate=False),
            )
            line.lhs = parse_expression(left, evaluate=True)
            line.rhs = parse_expression(right, evaluate=True)
        else:
            line = ParsedLine(text=s, kind=LineKind.EXPRESSION,
                              lhs_form=parse_expression(s, evaluate=False))
            line.lhs = parse_expression(s, evaluate=True)
        syms = line.symbols
        if len(syms) == 1:
            line.var = next(iter(syms))
        return line
    except ParseError as exc:
        return ParsedLine(text=s, error=str(exc))
    except Exception as exc:  # defensive: parsing must never crash a session
        return ParsedLine(text=s, error=f"parse failure: {exc}")
