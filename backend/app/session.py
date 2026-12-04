"""Session orchestration (CLAUDE.md §2, §3.6).

    reply    = classify(text)                     # LLM in production (intent.py), stub in tests
    verdict  = judge(reply.math_lines, unit)       # SymPy
    counters = policy.update_counters(...)         # pure
    action   = policy.next_action(unit, ...)       # pure
    events   = apply(session, unit, action, ...)   # lifecycle, fade, stale, frontier
    message  = render(context, session)            # LLM + leak guard in production

Everything here except `classify` / `render` / `diagnose` (injected) is deterministic code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from . import policy
from .generators import transfer_question
from .stall import box_answer_lines
from .mathparse import parse_line
from .models import (
    MAX_LEVEL, TERMINAL_STATUSES, Action, ActionType, Intent, Outcome, Session, Step, Turn,
    Unit, UnitSource, UnitStatus, UnitType, Verdict,
)
from .verifier import (
    Analysis, TransitionResult, analyse, corrected_step, fmt, is_solved_form, next_valid_step,
    operations_done_right, problem_var, solution_set, verify_transition,
)
from .models import VerificationStatus as VS
from .taxonomy import method_label

MAX_FLAGGED = 2


# ---------------------------------------------------------------------------
# Injected collaborators
# ---------------------------------------------------------------------------

@dataclass
class Reply:
    """What the student's message means (intent.py in production)."""
    intent: Intent
    math_lines: list[str] = field(default_factory=list)


@dataclass
class Judgement:
    verdict: Verdict
    anchor: str                                   # line the reply was checked from
    valid_lines: list[str] = field(default_factory=list)
    error_prev: Optional[str] = None              # last valid line before the error
    error_line: Optional[str] = None
    error: Optional[TransitionResult] = None
    misconception: Optional[str] = None
    reason: str = ""


@dataclass
class TurnContext:
    """Everything the renderer needs to phrase this turn. Maths comes from here, not the LLM."""
    action: Action
    unit: Unit                       # the unit this turn acted on
    judgement: Optional[Judgement]
    intent: Optional[Intent]
    events: list[str]
    next_unit: Optional[Unit]        # the unit that is active after this turn (may be `unit`)


Classifier = Callable[[str, Unit, Session], Reply]
Renderer = Callable[[TurnContext, Session], str]
Diagnoser = Callable[[str, str, TransitionResult], str]


def default_diagnose(prev: str, cur: str, result: TransitionResult) -> str:
    """Rule label from the verifier's error candidates (diagnose.py refines this in Phase 5)."""
    return result.jump_misconception or "other"


# ---------------------------------------------------------------------------
# Steps and helpers
# ---------------------------------------------------------------------------

def make_step(index: int, latex: str, bbox: Optional[tuple[int, int, int, int]] = None) -> Step:
    parsed = parse_line(latex)
    return Step(id=index, raw_latex=latex, sympy_repr=parsed.sympy_repr(), kind=parsed.kind, bbox=bbox)


def _live_step(session: Session, latex: str) -> Step:
    """A line typed during tutoring (no photo box). Ids continue after the photo's lines."""
    used = [s.id for s in session.original_steps]
    for u in session.units:
        used += [s.id for s in (u.from_step, u.to_step, u.frontier) if s is not None]
    if session.frontier:
        used.append(session.frontier.id)
    return make_step(max(used, default=0) + 1, latex)


def _same_written(a: str, b: str) -> bool:
    pa, pb = parse_line(a), parse_line(b)
    if pa.ok and pb.ok:
        return pa.sympy_repr() == pb.sympy_repr()
    return " ".join(a.split()) == " ".join(b.split())


def _var(session: Session):
    return problem_var(parse_line(session.question.raw_latex)) if session.question else None


def final_answer_text(question: str) -> Optional[str]:
    q = parse_line(question)
    var = problem_var(q)
    if not q.ok or var is None:
        return None
    try:
        sol = solution_set(q, var)
    except Exception:
        return None
    import sympy as sp
    if not isinstance(sol, sp.FiniteSet):
        return None
    vals = sorted(sol, key=lambda v: float(v)) if all(v.is_real for v in sol) else list(sol)
    return " or ".join(f"{fmt(var)} = {fmt(v)}" for v in vals) or None


def _answer_ints(session: Session) -> list[int]:
    """Integer values in the final answer (generated examples must not reuse them)."""
    q = parse_line(session.question.raw_latex) if session.question else None
    var = problem_var(q) if q else None
    if not q or not q.ok or var is None:
        return []
    try:
        return [int(v) for v in solution_set(q, var) if v.is_integer]
    except Exception:
        return []


def is_complete(session: Session) -> bool:
    """The frontier is a solved form AND its solutions are the question's solutions."""
    if not session.frontier or not session.question:
        return False
    q = parse_line(session.question.raw_latex)
    f = parse_line(session.frontier.raw_latex)
    var = problem_var(q)
    if not is_solved_form(f, var, q):
        return False
    return verify_transition(q, f, var).status is VS.VERIFIED


def unit_label(session: Session, unit: Unit) -> str:
    n_break = n_stall = 0
    for u in session.units:
        if u.type is UnitType.BREAK:
            n_break += 1
        else:
            n_stall += 1
        if u is unit:
            if u.type is UnitType.BREAK:
                return f"Break {n_break}"
            return "Next step" if n_stall == 1 else f"Next step {n_stall}"
    return "Unit"


def progress(session: Session) -> list[dict]:
    active = session.active_unit
    return [{"unit_id": u.id, "label": unit_label(session, u), "status": u.status.value,
             "active": u is active} for u in session.units]


def active_bbox(session: Session) -> Optional[tuple[int, int, int, int]]:
    unit = session.active_unit
    if unit is None:
        return None
    step = unit.to_step if unit.type is UnitType.BREAK else unit.frontier
    return step.bbox if step else None


# ---------------------------------------------------------------------------
# Confirm -> units
# ---------------------------------------------------------------------------

def units_from_analysis(analysis: Analysis, lines: list[Step]) -> list[Unit]:
    """Breaks in order, then a trailing Stall if the solution is incomplete (or blank)."""
    units: list[Unit] = []
    for b in analysis.breaks:
        units.append(Unit(
            id=len(units), type=UnitType.BREAK,
            from_step=lines[b.from_idx], to_step=lines[b.to_idx],
            misconception=b.jump_misconception or "other",   # refined by diagnose.py (Phase 5)
            hidden_substep=b.hidden_substep, lost=b.lost, gained=b.gained,
        ))
    if analysis.stall_frontier is not None:
        units.append(Unit(id=len(units), type=UnitType.STALL, frontier=lines[analysis.stall_frontier]))
    return units


def start_tutoring(session: Session, question: str, steps: list[tuple[str, Optional[tuple]]],
                   question_bbox: Optional[tuple] = None,
                   diagnose: Optional[Callable[[Unit], None]] = None) -> Analysis:
    """Confirmed lines -> verified Breaks/Stall -> units; activates the first unit."""
    lines = [make_step(0, question, question_bbox)] + [
        make_step(i, latex, bbox) for i, (latex, bbox) in enumerate(steps, start=1)
    ]
    analysis = analyse(question, [latex for latex, _ in steps])
    session.question = lines[0]
    session.original_steps = lines[1:]
    # The frontier is the latest line known to be valid: the line before the first break.
    if analysis.breaks:
        session.frontier = lines[analysis.breaks[0].from_idx]
    elif analysis.stall_frontier is not None:
        session.frontier = lines[analysis.stall_frontier]
    else:
        session.frontier = lines[-1]
    session.units = units_from_analysis(analysis, lines)
    if diagnose:
        for u in session.units:
            if u.type is UnitType.BREAK:
                diagnose(u)
    answer = final_answer_text(question)
    session.protected = [answer] if answer else []
    session.status = "tutoring"
    _advance(session, [])
    return analysis


# ---------------------------------------------------------------------------
# Judge: student lines -> verdict
# ---------------------------------------------------------------------------

def anchor_for(unit: Unit, session: Session) -> str:
    if unit.status is UnitStatus.REVEALED and unit.transfer_question:
        return unit.transfer_question
    if unit.type is UnitType.BREAK and unit.from_step:
        return unit.from_step.raw_latex
    return (unit.frontier or session.frontier).raw_latex


def judge(unit: Unit, session: Session, math_lines: list[str], diagnose: Diagnoser = default_diagnose) -> Judgement:
    """Verdict for this turn, made only from VERIFIED / INCORRECT results."""
    anchor = anchor_for(unit, session)
    lines = [l.strip() for l in math_lines if l and l.strip()]
    if not lines:
        return Judgement(Verdict.NO_MATH, anchor, reason="no maths in the reply")

    var = _var(session)
    prev_text, prev = anchor, parse_line(anchor)
    valid: list[str] = []
    progressed = False
    for text in lines:
        cur = parse_line(text)
        res = verify_transition(prev, cur, var)
        if res.status is VS.UNKNOWN:
            return Judgement(Verdict.UNKNOWN, anchor, valid, reason=res.reason, error_line=text)
        if res.status is VS.INCORRECT:
            label = diagnose(prev_text, text, res)
            j = Judgement(Verdict.NEW_ERROR, anchor, valid, prev_text, text, res, label, res.reason)
            if unit.status is UnitStatus.REVEALED:
                j.verdict = Verdict.SAME_ERROR          # transfer question failed
            elif unit.type is UnitType.BREAK and not progressed:
                same = (label == unit.misconception or label == "other"
                        or (unit.to_step is not None and _same_written(text, unit.to_step.raw_latex)))
                j.verdict = Verdict.SAME_ERROR if same else Verdict.NEW_ERROR
            return j
        if not _same_written(prev_text, text):
            progressed = True
        valid.append(text)
        prev_text, prev = text, cur
    if not progressed:
        return Judgement(Verdict.NO_MATH, anchor, valid, reason="the line just repeats the previous one")
    return Judgement(Verdict.FIXED, anchor, valid, reason="valid step(s)")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

_OUTCOME = {
    UnitStatus.RESOLVED: Outcome.RESOLVED,
    UnitStatus.SELF_CORRECTED: Outcome.SELF_CORRECTED,
    UnitStatus.RESOLVED_AFTER_REVEAL: Outcome.RESOLVED_AFTER_REVEAL,
    UnitStatus.FLAGGED: Outcome.FLAGGED,
    UnitStatus.UNVERIFIED: Outcome.UNVERIFIED,
}


def _reset_counters(unit: Unit) -> None:
    unit.failed_attempts_at_level = 0
    unit.no_progress_streak = 0
    unit.off_topic_streak = 0
    unit.clarify_attempts = 0
    unit.failed_this_turn = False


def _set_level(unit: Unit, level: int) -> None:
    level = max(1, min(MAX_LEVEL, level))
    if level != unit.level:
        unit.level = level
        unit.failed_attempts_at_level = 0


def _close(session: Session, unit: Unit, status: UnitStatus) -> None:
    """Terminal status for `unit`; downstream detected Breaks become STALE (§2)."""
    unit.status = status
    unit.outcome = _OUTCOME[status]
    if status in (UnitStatus.RESOLVED, UnitStatus.RESOLVED_AFTER_REVEAL):
        unit.resolved_at_level = MAX_LEVEL if status is UnitStatus.RESOLVED_AFTER_REVEAL else unit.level
    idx = session.units.index(unit)
    for later in session.units[idx + 1:]:
        if later.type is UnitType.BREAK and later.status is UnitStatus.DETECTED:
            later.status = UnitStatus.STALE


def _move_frontier(session: Session, lines: list[str]) -> None:
    if lines:
        session.frontier = _live_step(session, lines[-1])


def _self_corrections(session: Session, anchor: str, lines: list[str], events: list[str]) -> None:
    """A STALE Break whose operation the student has just done correctly is SELF_CORRECTED."""
    stale = [u for u in session.units if u.status is UnitStatus.STALE]
    if not stale or not lines:
        return
    var = _var(session)
    done: set[str] = set()
    chain = [anchor] + lines
    for a, b in zip(chain, chain[1:]):
        done |= operations_done_right(parse_line(a), parse_line(b), var)
    for u in stale:
        if u.misconception in done:
            u.status, u.outcome = UnitStatus.SELF_CORRECTED, Outcome.SELF_CORRECTED
            events.append(f"self_corrected:{u.id}")


def _resolved_levels(session: Session) -> list[tuple[str, int]]:
    return [(u.misconception, u.resolved_at_level) for u in session.units
            if u.outcome in (Outcome.RESOLVED, Outcome.RESOLVED_AFTER_REVEAL) and u.resolved_at_level]


def _activate(session: Session, unit: Unit, events: list[str]) -> None:
    if unit.status is UnitStatus.RECONFIRMED:
        events.append(f"reconfirmed:{unit.id}")
    if not unit.turns:   # fade rule applies to a unit's first activation only
        if unit.type is UnitType.STALL and unit.source is UnitSource.LIVE:
            start, recall = 1, None   # "carry on" after a fix: lightest prompt
        else:
            start, recall = policy.fade_start_level(unit.misconception, _resolved_levels(session))
        unit.start_level = unit.level = start
        unit.recall_level = recall
    _reset_counters(unit)
    unit.status = UnitStatus.ACTIVE
    if unit.type is UnitType.STALL:
        unit.frontier = session.frontier
    if unit.type is UnitType.BREAK and unit.from_step and unit.to_step and unit.corrected_step is None:
        unit.corrected_step = corrected_step(unit.from_step.raw_latex, unit.to_step.raw_latex)
    answer = final_answer_text(session.question.raw_latex) if session.question else None
    session.protected = [p for p in [answer, unit.corrected_step if not unit.revealed else None] if p]
    session.active_idx = session.units.index(unit)
    events.append(f"activated:{unit.id}")


def _end(session: Session, events: list[str]) -> None:
    session.status = "done"
    session.active_idx = None
    session.summary = build_summary(session)
    events.append("session_done")


def _advance(session: Session, events: list[str]) -> None:
    """Activate the earliest unresolved unit, or finish the session."""
    if session.flagged_count >= MAX_FLAGGED:
        _end(session, events)
        return
    if is_complete(session):
        for u in list(session.units):
            if u.status is UnitStatus.STALE:
                u.status, u.outcome = UnitStatus.SELF_CORRECTED, Outcome.SELF_CORRECTED
                events.append(f"self_corrected:{u.id}")
            elif u.type is UnitType.STALL and u.status not in TERMINAL_STATUSES:
                if u.turns:
                    u.status = UnitStatus.RESOLVED_AFTER_REVEAL if u.revealed else UnitStatus.RESOLVED
                    u.outcome = _OUTCOME[u.status]
                    u.resolved_at_level = u.level
                else:
                    session.units.remove(u)   # never needed: the student finished on their own
        _end(session, events)
        return
    nxt = next((u for u in session.units if u.status in (UnitStatus.DETECTED, UnitStatus.RECONFIRMED)), None)
    if nxt is None:
        nxt = Unit(id=max((u.id for u in session.units), default=-1) + 1, type=UnitType.STALL,
                   source=UnitSource.LIVE, frontier=session.frontier)
        session.units.append(nxt)
    _activate(session, nxt, events)


def _live_break(session: Session, j: Judgement, events: list[str]) -> None:
    """A wrong line typed during tutoring: match it to a STALE break, else a new live Break."""
    from_step = _live_step(session, j.error_prev)
    session.frontier = from_step
    to_step = _live_step(session, j.error_line)
    res = j.error
    stale = next((u for u in session.units if u.status is UnitStatus.STALE
                  and u.misconception == j.misconception and j.misconception != "other"), None)
    if stale is not None:
        target = stale
        target.status = UnitStatus.RECONFIRMED
    else:
        target = Unit(id=max(u.id for u in session.units) + 1, type=UnitType.BREAK,
                      source=UnitSource.LIVE, misconception=j.misconception or "other")
        open_stall = next((i for i, u in enumerate(session.units)
                           if u.type is UnitType.STALL and u.status not in TERMINAL_STATUSES), None)
        if open_stall is None:
            session.units.append(target)
        else:
            session.units.insert(open_stall, target)
        events.append(f"live_break:{target.id}")
    target.from_step, target.to_step = from_step, to_step
    target.method = method_label(parse_line(from_step.raw_latex), parse_line(to_step.raw_latex))
    target.hidden_substep = res.hidden_substep if res else None
    target.lost, target.gained = (res.lost, res.gained) if res else ([], [])
    target.corrected_step = None
    _advance(session, events)


def apply(session: Session, unit: Unit, action: Action, j: Judgement) -> list[str]:
    """Carry out the policy's action. Returns events for the renderer and debug panel."""
    events: list[str] = []
    t = action.type

    if t is ActionType.CLARIFY:
        events.append("clarify")

    elif t is ActionType.MARK_UNVERIFIED:
        _close(session, unit, UnitStatus.UNVERIFIED)
        events.append(f"unverified:{unit.id}")
        _advance(session, events)

    elif t is ActionType.FADE:
        if unit.status is UnitStatus.REVEALED:                     # transfer question passed
            _close(session, unit, UnitStatus.RESOLVED_AFTER_REVEAL)
            events.append("transfer_passed")
            _advance(session, events)
        elif unit.type is UnitType.BREAK:
            _close(session, unit, UnitStatus.RESOLVED)
            events.append(f"resolved:{unit.id}")
            _move_frontier(session, j.valid_lines)
            _self_corrections(session, j.anchor, j.valid_lines, events)
            _advance(session, events)
        else:                                                      # Stall: one more line written
            _move_frontier(session, j.valid_lines)
            _self_corrections(session, j.anchor, j.valid_lines, events)
            if is_complete(session):
                _advance(session, events)
            else:
                _set_level(unit, unit.level - 1)                   # fade within the stall
                _reset_counters(unit)
                unit.frontier = session.frontier
                events.append("stall_progress")

    elif t is ActionType.HOLD and action.rediagnose:               # NEW_ERROR
        if unit.type is UnitType.BREAK and j.valid_lines:
            # The original error is fixed; the new error is a separate (live) unit.
            _close(session, unit, UnitStatus.RESOLVED)
            events.append(f"resolved:{unit.id}")
            _self_corrections(session, j.anchor, j.valid_lines, events)
            _live_break(session, j, events)
        elif unit.type is UnitType.BREAK:
            # Same step, different mistake: re-diagnose in place, level held.
            unit.to_step = _live_step(session, j.error_line)
            unit.misconception = j.misconception or "other"
            unit.hidden_substep = j.error.hidden_substep if j.error else None
            unit.lost, unit.gained = (j.error.lost, j.error.gained) if j.error else ([], [])
            unit.corrected_step = corrected_step(unit.from_step.raw_latex, j.error_line)
            answer = final_answer_text(session.question.raw_latex)
            session.protected = [p for p in [answer, unit.corrected_step] if p]
            events.append("rediagnosed")
        else:
            # Stall: the student wrote a line, but it is wrong -> tutor that line as a Break.
            _move_frontier(session, j.valid_lines)
            _self_corrections(session, j.anchor, j.valid_lines, events)
            unit.status = UnitStatus.DETECTED
            _live_break(session, j, events)

    elif t is ActionType.HOLD:
        events.append("hold")

    elif t in (ActionType.ESCALATE, ActionType.SWITCH):
        target = action.level or unit.level
        if t is ActionType.ESCALATE:
            target = policy.escalation_target(unit, target)
        _set_level(unit, target)
        events.append(f"level:{unit.level}")

    elif t is ActionType.REVEAL:
        _reveal(session, unit, events)

    elif t is ActionType.FLAG:
        _close(session, unit, UnitStatus.FLAGGED)
        session.flagged_count += 1
        events.append(f"flagged:{unit.id}")
        _advance(session, events)

    elif t is ActionType.PAUSE:
        session.status = "paused"
        unit.off_topic_streak = 0
        events.append("paused")

    return events


def _reveal(session: Session, unit: Unit, events: list[str]) -> None:
    unit.revealed = True
    _reset_counters(unit)
    if unit.type is UnitType.BREAK:
        step = unit.corrected_step or next_valid_step(unit.from_step.raw_latex)
        if step is None:
            events.append("reveal_unavailable")
            return
        unit.corrected_step = step
        answer = final_answer_text(session.question.raw_latex)
        session.protected = [answer] if answer else []          # only this unit's step leaves
        session.frontier = _live_step(session, step)
        avoid = tuple(abs(v) for v in _answer_ints(session))
        unit.transfer_question = transfer_question(unit.from_step.raw_latex, unit.misconception,
                                                   seed=unit.id, avoid=avoid)
        events.append("revealed")
        if unit.transfer_question:
            unit.status = UnitStatus.REVEALED
            events.append("transfer_asked")
        else:
            _close(session, unit, UnitStatus.RESOLVED_AFTER_REVEAL)
            events.append("no_transfer_available")
            _advance(session, events)
    else:
        step = next_valid_step(session.frontier.raw_latex)
        if step is None:
            events.append("reveal_unavailable")
            return
        session.frontier = _live_step(session, step)
        unit.frontier = session.frontier
        unit.corrected_step = step
        _set_level(unit, 1)
        events.append("revealed")
        if is_complete(session):
            _advance(session, events)


# ---------------------------------------------------------------------------
# One turn
# ---------------------------------------------------------------------------

@dataclass
class StepResult:
    message: str
    debug: dict
    context: TurnContext


def step(session: Session, text: str, classify: Classifier, render: Renderer,
         diagnose: Diagnoser = default_diagnose) -> StepResult:
    if session.status == "done":
        raise ValueError("session is finished")
    if session.status == "paused":
        session.status = "tutoring"
    unit = session.active_unit
    if unit is None:
        raise ValueError("no active unit")

    reply = classify(text, unit, session)
    if unit.type is UnitType.STALL and unit.level >= 4 and unit.frontier:   # "7" answers the S4 box puzzle
        reply.math_lines = box_answer_lines(unit.frontier.raw_latex, reply.math_lines)
    j = judge(unit, session, reply.math_lines, diagnose)
    policy.update_counters(unit, j.verdict, reply.intent)
    action = policy.next_action(unit, j.verdict, reply.intent)
    events = apply(session, unit, action, j)
    unit.last_intent = reply.intent

    turn = Turn(index=len(unit.turns), student_text=text, math_lines=reply.math_lines,
                intent=reply.intent, verdict=j.verdict, action=action, level=unit.level,
                unit_status=unit.status)
    unit.turns.append(turn)

    ctx = TurnContext(action, unit, j, reply.intent, events, session.active_unit)
    message = render(ctx, session)
    turn.tutor_message = message
    debug = {"verdict": j.verdict.value, "intent": reply.intent.value, "action": action.type.value,
             "level": unit.level, "unit_status": unit.status.value, "unit_id": unit.id,
             "events": events, "reason": j.reason}
    return StepResult(message, debug, ctx)


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

def build_summary(session: Session) -> dict:
    units = []
    for u in session.units:
        units.append({
            "unit_id": u.id, "label": unit_label(session, u), "type": u.type.value,
            "misconception": u.misconception, "source": u.source.value,
            "outcome": u.outcome.value if u.outcome else None,
            "resolved_at_level": u.resolved_at_level,
            "line": (u.to_step.raw_latex if u.to_step else u.frontier.raw_latex if u.frontier else None),
        })
    patterns: list[str] = []
    for u in session.units:
        if (u.type is UnitType.BREAK and u.misconception != "other"
                and u.outcome is not Outcome.SELF_CORRECTED and u.misconception not in patterns):
            patterns.append(u.misconception)
    return {
        "solved": is_complete(session),
        "units": units,
        "self_corrected": [x["label"] for x in units if x["outcome"] == Outcome.SELF_CORRECTED.value],
        "patterns": patterns,
        "unverified": [x["label"] for x in units if x["outcome"] == Outcome.UNVERIFIED.value],
        "flagged": session.flagged_count,
    }
