"""Session orchestration (CLAUDE.md §3.6).

Phase 3: building units from the confirmed lines. The per-turn `step()`, lifecycle,
fade and stale handling are added in Phase 4.
"""

from __future__ import annotations

from typing import Optional

from .mathparse import parse_line
from .models import Session, Step, Unit, UnitStatus, UnitType
from .verifier import Analysis, analyse


def make_step(index: int, latex: str, bbox: Optional[tuple[int, int, int, int]] = None) -> Step:
    parsed = parse_line(latex)
    return Step(id=index, raw_latex=latex, sympy_repr=parsed.sympy_repr(), kind=parsed.kind, bbox=bbox)


def units_from_analysis(analysis: Analysis, lines: list[Step]) -> list[Unit]:
    """Breaks in order, then a trailing Stall if the solution is incomplete (or blank)."""
    units: list[Unit] = []
    for b in analysis.breaks:
        units.append(Unit(
            id=len(units),
            type=UnitType.BREAK,
            from_step=lines[b.from_idx],
            to_step=lines[b.to_idx],
            misconception=b.jump_misconception or "other",   # refined by diagnose.py (Phase 5)
            hidden_substep=b.hidden_substep,
            lost=b.lost,
            gained=b.gained,
        ))
    if analysis.stall_frontier is not None:
        units.append(Unit(id=len(units), type=UnitType.STALL, frontier=lines[analysis.stall_frontier]))
    return units


def start_tutoring(session: Session, question: str, steps: list[tuple[str, Optional[tuple]]],
                   question_bbox: Optional[tuple] = None) -> Analysis:
    """Confirmed lines -> verified Breaks/Stall -> units. Mutates and returns the analysis."""
    lines = [make_step(0, question, question_bbox)] + [
        make_step(i, latex, bbox) for i, (latex, bbox) in enumerate(steps, start=1)
    ]
    analysis = analyse(question, [latex for latex, _ in steps])
    session.question = lines[0]
    session.original_steps = lines[1:]
    session.frontier = lines[analysis.stall_frontier] if analysis.stall_frontier is not None else lines[-1]
    session.units = units_from_analysis(analysis, lines)
    if session.units:
        session.active_idx = 0
        session.units[0].status = UnitStatus.ACTIVE
        session.status = "tutoring"
    else:
        session.active_idx = None
        session.status = "done"
    return analysis


def active_bbox(session: Session) -> Optional[tuple[int, int, int, int]]:
    unit = session.active_unit
    if unit is None:
        return None
    step = unit.to_step if unit.type is UnitType.BREAK else unit.frontier
    return step.bbox if step else None


def progress(session: Session) -> list[dict]:
    out, n_break, n_stall = [], 0, 0
    for u in session.units:
        if u.type is UnitType.BREAK:
            n_break += 1
            label = f"Break {n_break}"
        else:
            n_stall += 1
            label = "Next step" if n_stall == 1 else f"Next step {n_stall}"
        out.append({"unit_id": u.id, "label": label, "status": u.status.value,
                    "active": u.id == (session.active_unit.id if session.active_unit else None)})
    return out
