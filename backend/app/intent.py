"""Classify a student's reply and pull out the maths they wrote (CLAUDE.md §3.6, §4).

The intent label never overrides a verdict. The maths lines must be the student's own: a
reply that is pure maths is used as-is (no LLM call), and any line the LLM extracts must
appear in the student's text, so the LLM can never "fix" a student's working.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from . import llm
from .mathparse import normalise, parse_line
from .models import Intent, Session, Unit
from .session import Reply

log = logging.getLogger(__name__)

PROMPT = (Path(__file__).parent / "prompts" / "intent.md").read_text(encoding="utf-8")


class IntentOut(BaseModel):
    intent: Literal["ATTEMPT", "CONFUSED", "DEFENDS", "ASKS_ANSWER", "OFF_TOPIC"]
    math_lines: list[str] = Field(default_factory=list)


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", normalise(s)).lower()


def _split_lines(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"[\n;]+", text) if p.strip()]


def looks_like_math(line: str) -> bool:
    """Maths, not words: has '=' or a digit, no letter-runs of 2+ (except sqrt), and parses.
    ("yes" or "got it" would otherwise parse as implicit products.)"""
    s = normalise(line)
    if "=" not in s and not re.search(r"\d", s):
        return False
    if any(w != "sqrt" for w in re.findall(r"[A-Za-z]{2,}", s)):
        return False
    return parse_line(line).ok


def pure_math_lines(text: str) -> list[str] | None:
    """If every line of the reply is maths, return the lines; else None."""
    lines = _split_lines(text)
    if lines and all(looks_like_math(l) for l in lines):
        return lines
    return None


def _mathy_token(tok: str) -> bool:
    t = normalise(tok)
    return bool(t) and not any(w != "sqrt" for w in re.findall(r"[A-Za-z]{2,}", t))         and re.fullmatch(r"[0-9A-Za-z^().+\-*/=, ]+", t) is not None


def regex_math_lines(text: str) -> list[str]:
    """Fallback extractor: maximal runs of maths-only tokens that form a line with '='."""
    out = []
    for part in _split_lines(text):
        run: list[str] = []
        for tok in [t.strip("?!.,:") for t in part.split()] + [""]:
            if tok and _mathy_token(tok):
                run.append(tok)
                continue
            seg = " ".join(run).strip(" .,")
            run = []
            if "=" in seg and looks_like_math(seg):
                out.append(seg)
    return out


def grounded(line: str, text: str) -> bool:
    """The extracted line must appear in what the student wrote (ignoring spaces/notation)."""
    sq = _squash(line)
    return bool(sq) and sq in _squash(text)


def classify(text: str, unit: Unit, session: Session) -> Reply:
    lines = pure_math_lines(text)
    if lines is not None:
        return Reply(intent=Intent.ATTEMPT, math_lines=lines)

    last_tutor = next((t.tutor_message for t in reversed(unit.turns) if t.tutor_message), "")
    line_in_focus = unit.to_step.raw_latex if unit.to_step else (unit.frontier.raw_latex if unit.frontier else "")
    prompt = PROMPT.format(
        question=session.question.raw_latex if session.question else "",
        line=line_in_focus, tutor=last_tutor[:600], reply=text[:1000],
    )
    try:
        out, _ = llm.generate_json([prompt], IntentOut)
        maths = [l for l in out.math_lines if grounded(l, text)]
        if len(maths) < len(out.math_lines):
            log.info("dropped %d ungrounded math line(s)", len(out.math_lines) - len(maths))
        if not maths:
            maths = regex_math_lines(text)
        return Reply(intent=Intent(out.intent), math_lines=maths)
    except llm.LLMError as exc:
        log.warning("intent fallback: %s", exc)
        maths = regex_math_lines(text)
        # Safe default: ATTEMPT never escalates on its own.
        return Reply(intent=Intent.ATTEMPT, math_lines=maths)
