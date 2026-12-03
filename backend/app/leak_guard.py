"""Outgoing-message leak checks (CLAUDE.md §7). This is the enforcement boundary.

The LLM's text (with `{slot}` placeholders still in it, before code inserts any maths) must:
  1. use only known placeholders, and every required one;
  2. contain only allowed numbers: digits, fractions, decimals AND number words in English,
     Hindi (Devanagari) and Hinglish, each in the allowlist (question, student's lines, this
     action's slots, plus 0/1/2 unless they are part of the answer);
  3. contain no maths that gives away a protected value (final answer, corrected step).

Stated limitation: semantic leaks ("the number after three") are reduced, not eliminated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterable, Optional

import sympy as sp

from .mathparse import parse_line
from .models import LineKind
from .verifier import is_solved_form, problem_var, same_equation, solution_set

# ---------------------------------------------------------------------------
# Number words
# ---------------------------------------------------------------------------

EN_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "half": Fraction(1, 2),
    "quarter": Fraction(1, 4), "third": Fraction(1, 3),
}

HI_WORDS = {
    "शून्य": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5, "छह": 6, "छः": 6,
    "छे": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13,
    "चौदह": 14, "पंद्रह": 15, "पन्द्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18,
    "उन्नीस": 19, "बीस": 20, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70,
    "अस्सी": 80, "नब्बे": 90, "सौ": 100, "आधा": Fraction(1, 2), "डेढ़": Fraction(3, 2),
}

HINGLISH_WORDS = {
    "shunya": 0, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "chār": 4, "paanch": 5,
    "panch": 5, "chhe": 6, "chhah": 6, "che": 6, "chheh": 6, "saat": 7, "aath": 8, "aat": 8,
    "nau": 9, "das": 10, "gyarah": 11, "gyaarah": 11, "barah": 12, "baarah": 12, "terah": 13,
    "chaudah": 14, "chodah": 14, "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18,
    "unnis": 19, "bees": 20, "tees": 30, "chalis": 40, "pachas": 50, "sau": 100, "aadha": Fraction(1, 2),
}
# Hinglish words that are ordinary English words: only counted in Hinglish/Hindi messages.
_AMBIGUOUS_IN_ENGLISH = {"do", "teen", "char", "che", "das", "sau", "bees", "tees", "aat", "nau"}

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUM = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?")
_FRAC_TEX = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


@dataclass
class Found:
    token: str
    value: Fraction


def _fraction(s: str) -> Fraction:
    return Fraction(s)


def numbers_in(text: str, language: str = "en") -> list[Found]:
    """Every number in `text`: digits, a/b, decimals, \\frac, and number words."""
    out: list[Found] = []
    t = text.translate(_DEVANAGARI_DIGITS)
    t = _FRAC_TEX.sub(lambda m: f"{m.group(1)}/{m.group(2)}", t)
    for m in _NUM.finditer(t):
        a, b = m.group(1), m.group(2)
        out.append(Found(a, _fraction(a)))
        if b:
            out.append(Found(b, _fraction(b)))
            if _fraction(b) != 0:
                out.append(Found(m.group(0), _fraction(a) / _fraction(b)))
    lower = t.lower()
    for w in re.findall(r"[a-zāīū]+", lower):
        if w in EN_WORDS:
            out.append(Found(w, Fraction(EN_WORDS[w])))
        elif w in HINGLISH_WORDS and (language != "en" or w not in _AMBIGUOUS_IN_ENGLISH):
            out.append(Found(w, Fraction(HINGLISH_WORDS[w])))
    for w, v in HI_WORDS.items():
        if re.search(rf"(?<![\u0900-\u097F]){re.escape(w)}(?![\u0900-\u097F])", t):
            out.append(Found(w, Fraction(v)))
    return out


def digits_in(texts: Iterable[str]) -> set[Fraction]:
    """Numbers (as absolute values) appearing in trusted maths text: question, student lines, slots."""
    vals: set[Fraction] = set()
    for text in texts:
        if not text:
            continue
        for f in numbers_in(text.replace("−", "-"), language="en"):
            if not f.token.isalpha():
                vals.add(abs(f.value))
    return vals


# ---------------------------------------------------------------------------
# Context and checks
# ---------------------------------------------------------------------------

@dataclass
class GuardContext:
    allowed: set[Fraction]
    answer_values: set[Fraction]              # values in the final answer (never allowed in text)
    protected: list[str]                      # protected lines (final answer, corrected step)
    trusted_lines: list[str]                  # question + student's lines (their forms are fine to repeat)
    language: str = "en"
    known_slots: set[str] = field(default_factory=set)
    required_slots: set[str] = field(default_factory=set)


def make_context(question: str, student_lines: list[str], slot_values: dict[str, str],
                 protected: list[str], language: str = "en", required: Optional[set[str]] = None) -> GuardContext:
    answer_values: set[Fraction] = set()
    if protected:
        for f in numbers_in(protected[0]):
            if not f.token.isalpha():
                answer_values.add(abs(f.value))
    allowed = digits_in([question, *student_lines, *slot_values.values()])
    allowed |= {Fraction(0), Fraction(1), Fraction(2)} - answer_values
    return GuardContext(allowed=allowed, answer_values=answer_values, protected=list(protected),
                        trusted_lines=[question, *student_lines], language=language,
                        known_slots=set(slot_values), required_slots=set(required or slot_values))


def _math_segments(text: str) -> list[str]:
    segs = re.findall(r"\$([^$]+)\$", text)
    plain = re.sub(r"\$[^$]+\$", " ", text)
    run: list[str] = []
    for tok in [t.strip("?!.,:;\"'()") for t in plain.split()] + [""]:
        if tok and re.fullmatch(r"[0-9A-Za-z^().+\-*/=±√²−]+", tok) and not re.search(r"[A-Za-z]{2,}", tok):
            run.append(tok)
            continue
        seg = " ".join(run)
        run = []
        if re.search(r"[A-Za-z]", seg) and (re.search(r"[=+\-*/^]", seg) or re.search(r"\d[A-Za-z]", seg)):
            segs.append(seg)
    return segs


def _written(text: str) -> Optional[str]:
    line = parse_line(text)
    return line.sympy_repr() if line.ok else None


def expression_leaks(text: str, ctx: GuardContext) -> list[str]:
    """Layer 4: maths segments equivalent to a protected line, or stating an answer value."""
    problems = []
    protected = [parse_line(p.replace("±", "+-")) for p in ctx.protected]
    protected = [p for p in protected if p.ok]
    trusted_forms = set()
    for t in ctx.trusted_lines:
        line = parse_line(t)
        if line.ok and line.lhs_form is not None:
            trusted_forms |= {str(line.lhs_form)} | ({str(line.rhs_form)} if line.rhs_form is not None else set())
    for seg in _math_segments(text):
        line = parse_line(seg)
        if not line.ok:
            continue
        var = problem_var(line)
        if line.kind in (LineKind.EQUATION, LineKind.SOLUTION_SET):
            try:
                if is_solved_form(line, var, line) or line.kind is LineKind.SOLUTION_SET:
                    vals = solution_set(line, var) if var is not None else sp.EmptySet
                    if any(abs(Fraction(str(v))) in ctx.answer_values for v in vals if v.is_rational):
                        problems.append(f"states an answer value: {seg}")
                        continue
            except Exception:
                pass
            for p in protected:
                if p.kind is LineKind.EQUATION and same_equation(line, p.lhs, p.rhs) \
                        and _written(seg) not in {_written(t) for t in ctx.trusted_lines}:
                    problems.append(f"gives away a protected step: {seg}")
                    break
        elif line.kind is LineKind.EXPRESSION and var is not None and str(line.lhs_form) not in trusted_forms:
            for p in protected:
                sides = [s for s in (p.lhs, p.rhs) if s is not None and s.has(var)]
                if any(sp.simplify(line.lhs - s) == 0 for s in sides):
                    problems.append(f"gives away part of a protected step: {seg}")
                    break
    return problems


def check(text: str, ctx: GuardContext) -> list[str]:
    """All problems with an LLM draft (placeholders still in). Empty list = safe."""
    problems = []
    used = set(_PLACEHOLDER.findall(text))
    unknown = used - ctx.known_slots
    if unknown:
        problems.append(f"unknown placeholders: {sorted(unknown)}")
    missing = ctx.required_slots - used
    if missing:
        problems.append(f"missing placeholders: {sorted(missing)}")
    words = _PLACEHOLDER.sub(" ", text)
    for f in numbers_in(words, ctx.language):
        v = abs(f.value)
        if v in ctx.answer_values:
            problems.append(f"uses an answer value: {f.token!r}")
        elif v not in ctx.allowed:
            problems.append(f"uses a number that is not allowed: {f.token!r}")
    problems.extend(expression_leaks(words, ctx))
    return problems
