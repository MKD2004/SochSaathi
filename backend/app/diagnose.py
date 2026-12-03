"""Misconception labelling (CLAUDE.md §3.5): deterministic rules first, LLM fallback.

Runs only on transitions the verifier already marked INCORRECT. It never decides whether a
step is wrong; a wrong label only changes the wording of a hint.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import llm
from .mathparse import parse_line
from .models import Unit
from .taxonomy import LABELS, TAXONOMY, method_label, rule_label
from .verifier import TransitionResult, verify_transition

log = logging.getLogger(__name__)

PROMPT = (Path(__file__).parent / "prompts" / "diagnose.md").read_text(encoding="utf-8")

Label = Literal[LABELS]  # type: ignore[valid-type]


class DiagnosisOut(BaseModel):
    misconception: Label  # type: ignore[valid-type]
    note: str = ""


def _llm_label(prev: str, cur: str) -> tuple[str, str]:
    taxonomy = "\n".join(f"- {k}: {v[1]}" for k, v in TAXONOMY.items())
    prompt = PROMPT.format(taxonomy=taxonomy, prev=prev, cur=cur)
    try:
        out, _ = llm.generate_json([prompt], DiagnosisOut)
        return out.misconception, out.note[:200]
    except llm.LLMError as exc:
        log.warning("diagnose fallback failed: %s", exc)
        return "other", ""


def label(prev_text: str, cur_text: str, result: TransitionResult) -> str:
    """Session `Diagnoser`: rules, then the LLM given ONLY the broken pair."""
    rule = rule_label(parse_line(prev_text), parse_line(cur_text), result)
    if rule:
        return rule
    return _llm_label(prev_text, cur_text)[0]


def diagnose_unit(unit: Unit) -> None:
    """Fill misconception / method / note for a Break detected at confirm."""
    prev, cur = parse_line(unit.from_step.raw_latex), parse_line(unit.to_step.raw_latex)
    result = verify_transition(prev, cur)
    unit.method = method_label(prev, cur)
    rule = rule_label(prev, cur, result) if result.status.value == "incorrect" else None
    if rule:
        unit.misconception, unit.note = rule, "rule"
    else:
        unit.misconception, note = _llm_label(unit.from_step.raw_latex, unit.to_step.raw_latex)
        unit.note = f"llm: {note}" if note else "llm"
