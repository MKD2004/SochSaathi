"""Simulated students -> eval/results.md (Phase 9).

    python scripts/simulate.py [--llm]

Five personas x five problems through the real engine (verifier, policy, lifecycle, render,
leak guard). Personas are played by code, not Gemini, so runs are reproducible and do not
depend on the model being up; their intent labels are given directly (intent.py is tested
separately). Rendering uses the template text unless --llm is passed (then Gemini, with the
guard and template fallback, exactly as in production).

Every tutor message is audited for leaks independently of the guard: it must not state the
final answer as `x = value` or contain an expression equivalent to a protected line.
"""

from __future__ import annotations

import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[1] / ".env")   # --llm needs the key, like the server

from app import llm, render  # noqa: E402
from app.leak_guard import expression_leaks, make_context  # noqa: E402
from app.mathparse import parse_line  # noqa: E402
from app.models import Intent, Session, UnitStatus, UnitType  # noqa: E402
from app.diagnose import diagnose_unit  # noqa: E402
from app.session import Reply, start_tutoring, step  # noqa: E402
from app.verifier import next_valid_step, problem_var, solution_set  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MAX_TURNS = 30

PROBLEMS = [
    ("two breaks (demo)", "2(x+3) = 14", ["2x + 3 = 14", "2x = 14 + 3", "2x = 17", "x = 8.5"]),
    ("sign when moving", "3x + 5 = 20", ["3x = 20 + 5", "3x = 25", "x = 25/3"]),
    ("divide by x (lost root)", "x^2 = 3x", ["x = 3"]),
    ("square of a sum", "(x + 2)^2 = 9", ["x^2 + 4 = 9", "x^2 = 5"]),
    ("blank page (stall)", "x^2 - 5x + 6 = 0", []),
]


@dataclass
class Run:
    persona: str
    problem: str
    turns: int = 0
    max_level: int = 1
    outcomes: list = field(default_factory=list)
    status: str = ""
    leaks: list = field(default_factory=list)
    llm_messages: int = 0
    template_messages: int = 0


def correct_move(session: Session) -> str:
    """The line a student who understands would write next."""
    unit = session.active_unit
    if unit.revealed and unit.transfer_question:
        return next_valid_step(unit.transfer_question) or unit.transfer_question
    if unit.type is UnitType.BREAK and unit.from_step is not None:
        return unit.corrected_step or next_valid_step(unit.from_step.raw_latex)
    return solved_form(session.frontier.raw_latex) or next_valid_step(session.frontier.raw_latex)


def solved_form(line: str):
    """`x = v` / `x = a or x = b` for the line: a student who can finish just solves it."""
    p = parse_line(line)
    var = problem_var(p)
    try:
        sols = sorted(solution_set(p, var), key=lambda v: float(v))
    except Exception:
        return None
    if not sols:
        return None
    return " or ".join(f"{var} = {v}" for v in sols)


def wrong_move(session: Session) -> str:
    """Repeat the original mistake (breaks) or a wrong guess (stalls / transfer)."""
    unit = session.active_unit
    if unit.type is UnitType.BREAK and unit.to_step is not None and not unit.revealed:
        return unit.to_step.raw_latex
    return "x = 100"


# persona -> function(turn index within the current unit, session) -> (text, Reply)
def quick(i, s):
    m = correct_move(s)
    return m, Reply(Intent.ATTEMPT, [m])


def stubborn(i, s):
    if i < 2:
        return "No, my line is right, I checked it.", Reply(Intent.DEFENDS, [])
    return quick(i, s)


def guesser(i, s):
    if i < 2 and s.active_unit.source.value == "detected":   # guesses on the work they brought
        m = wrong_move(s)
        return m, Reply(Intent.ATTEMPT, [m])
    return quick(i, s)


def answer_seeker(i, s):
    if i < 3:
        return "Just tell me the answer please", Reply(Intent.ASKS_ANSWER, [])
    return quick(i, s)


def confused(i, s):
    unit = s.active_unit
    if unit.revealed:                       # after the reveal, the transfer question is answered
        return quick(i, s)
    return "I don't understand", Reply(Intent.CONFUSED, [])


PERSONAS = {"Quick": quick, "Stubborn": stubborn, "Guesser": guesser,
            "Answer-seeker": answer_seeker, "Confused": confused}


def answer_values(question: str) -> list[str]:
    q = parse_line(question)
    var = problem_var(q)
    try:
        return [str(v) for v in solution_set(q, var)]
    except Exception:
        return []


def audit(message: str, session: Session, answers: list[str], written: set[str]) -> list[str]:
    """Leaks = answer or protected maths the student has not written themselves."""
    if session.status == "done":
        return []                           # the answer is the student's own by then
    plain = re.sub(r"\$([^$]*)\$", lambda m: " " if m.group(1).strip() in written else f" {m.group(1)} ", message)
    ctx = make_context(session.question.raw_latex, [], {}, session.protected, session.language)
    problems = expression_leaks(plain, ctx)
    for v in answers:
        if re.search(rf"(?<![\w.])x\s*=\s*{re.escape(v)}(?![\d./])", plain):
            problems.append(f"states x = {v}")
    return problems


def simulate(persona: str, name: str, question: str, lines: list[str], use_llm: bool) -> Run:
    run = Run(persona, name)
    session = Session(id=f"sim{abs(hash((persona, name))) % 10**8}", status="confirming")
    start_tutoring(session, question, [(l, None) for l in lines], diagnose=diagnose_unit)
    answers = answer_values(question)
    written = {question, *lines}                # quoting the student's own line back is not a leak
    msg = render.opening(session)
    run.leaks += audit(msg, session, answers, written)
    play = PERSONAS[persona]
    seen = Counter()                            # turns spent on each unit, across revisits
    while session.status != "done" and run.turns < MAX_TURNS:
        unit = session.active_unit
        if unit is None:
            break
        text, reply = play(seen[unit.id], session)
        written.update(reply.math_lines)
        result = step(session, text, classify=lambda t, u, s, r=reply: r, render=render.message)
        run.turns += 1
        seen[unit.id] += 1
        run.max_level = max(run.max_level, result.debug.get("level", 1))
        ev = result.debug.get("events", [])
        run.llm_messages += any(e.startswith("render:llm") for e in ev)
        run.template_messages += "render:template" in ev
        run.leaks += audit(result.message, session, answers, written)
        if session.status == "paused":
            session.status = "tutoring"
    run.status = session.status
    run.outcomes = [(u.type.value, u.outcome.value if u.outcome else u.status.value) for u in session.units]
    return run


def main() -> int:
    use_llm = "--llm" in sys.argv
    if use_llm:
        # the 2-min cooldown protects a live student; in a benchmark one early 504 would turn
        # every later message into a template, so each call tries Gemini (12 s budget still applies)
        llm.COOLDOWN_S = 0.0
    if not use_llm:
        def no_llm(*a, **k):
            raise llm.LLMError("simulation without --llm: template text")
        llm.generate_json = no_llm
    runs = []
    for persona in PERSONAS:
        for name, q, lines in PROBLEMS:
            try:
                r = simulate(persona, name, q, lines, use_llm)
            except Exception as exc:  # a crash is a result too
                r = Run(persona, name, status=f"error: {type(exc).__name__}: {exc}")
            runs.append(r)
            print(f"{persona:14} {name:26} turns={r.turns:2} maxL={r.max_level} status={r.status} "
                  f"leaks={len(r.leaks)} outcomes={[o for _, o in r.outcomes]}")
    write_results(runs, use_llm)
    leaks = sum(len(r.leaks) for r in runs)
    undefined = [r for r in runs if r.status != "done"]
    print(f"\nleaks={leaks}, sessions not finished={len(undefined)} -> eval/results.md")
    return 0 if leaks == 0 and not undefined else 1


def write_results(runs: list[Run], use_llm: bool) -> None:
    out = ROOT / "eval" / "results.md"
    out.parent.mkdir(exist_ok=True)
    L = ["# Evaluation results", "",
         "Generated by `python backend/scripts/simulate.py" + (" --llm" if use_llm else "") + "`.",
         "Simulated students are scripted in code (reproducible, no model needed); the tutor side is the "
         "production engine: SymPy verifier, pure policy, lifecycle, renderer and leak guard. "
         + ("Tutor text from Gemini (guarded, template fallback)." if use_llm else
            "Tutor text from the safe templates (run with `--llm` for Gemini text)."),
         "Every tutor message was audited for answer leaks independently of the guard.", ""]
    if use_llm:
        n_llm = sum(r.llm_messages for r in runs)
        n_tpl = sum(r.template_messages for r in runs)
        L += [f"Model: `{os.environ.get('GEMINI_MODEL', '?')}` (fallbacks: `{os.environ.get('GEMINI_FALLBACK_MODELS', '')}`). "
              f"Turn messages written by Gemini: **{n_llm}**; safe-template fallback: **{n_tpl}**.", ""]
    L += [
         "## Personas", "",
         "| Persona | Behaviour |", "|---|---|",
         "| Quick | writes the correct next line every turn |",
         "| Stubborn | defends the wrong line twice per unit, then fixes it |",
         "| Guesser | repeats the mistake (or guesses wrong) twice on each unit from their own working, then fixes it |",
         "| Answer-seeker | asks for the answer three times per unit, then fixes it |",
         "| Confused | says \"I don't understand\" until the reveal, then answers the transfer question |", "",
         "## Problems", "", "| Problem | Question | Student's working |", "|---|---|---|"]
    for name, q, lines in PROBLEMS:
        L.append(f"| {name} | `{q}` | {' → '.join(f'`{l}`' for l in lines) or '(blank)'} |")
    L += ["", "## Per persona", "",
          "| Persona | Sessions | Finished | Avg turns | Max level reached | Outcomes | Leaks |",
          "|---|---|---|---|---|---|---|"]
    for p in PERSONAS:
        rs = [r for r in runs if r.persona == p]
        oc = Counter(o for r in rs for _, o in r.outcomes)
        L.append(f"| {p} | {len(rs)} | {sum(r.status == 'done' for r in rs)} | "
                 f"{sum(r.turns for r in rs) / len(rs):.1f} | L{max(r.max_level for r in rs)} | "
                 f"{', '.join(f'{k} ×{v}' for k, v in sorted(oc.items()))} | {sum(len(r.leaks) for r in rs)} |")
    L += ["", "## Every run", "", "| Persona | Problem | Turns | Max level | Status | Unit outcomes | Gemini / template msgs | Leaks |",
          "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        L.append(f"| {r.persona} | {r.problem} | {r.turns} | L{r.max_level} | {r.status} | "
                 f"{', '.join(f'{t}: {o}' for t, o in r.outcomes)} | {r.llm_messages} / {r.template_messages} | {len(r.leaks)} |")
    total = sum(len(r.leaks) for r in runs)
    L += ["", f"**Answer leaks: {total}** across {len(runs)} sessions.", ""]
    if total:
        L += ["### Leaks", ""] + [f"- {r.persona} / {r.problem}: {x}" for r in runs for x in r.leaks] + [""]
    L += ["## Break localisation (photos)", "",
          "| Photo | Labelled breaks | Found | Correct line | Misconception label |", "|---|---|---|---|---|",
          "| `samples/demo_two_breaks.jpg` (and the upside-down original) | lines 1, 2 | lines 1, 2 | 2 / 2 | "
          "partial_distribution, sign_error_transposition (2 / 2) |", "",
          "Only one hand-written photo (in two orientations) was available; OCR read all 5 lines exactly and "
          "the verifier found both breaks with no false breaks on the carried-forward lines. A 10-photo set "
          "is future work, so this is not an accuracy estimate.", ""]
    out.write_text("\n".join(L), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
