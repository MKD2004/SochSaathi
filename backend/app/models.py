"""Core data models for SochSaathi (CLAUDE.md §2, docs/architecture.md §4).

These are plain Pydantic models so sessions can be saved to and loaded from JSON.
No logic lives here beyond field validation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class VerificationStatus(str, Enum):
    """Result of a single SymPy check. Only code produces these."""
    VERIFIED = "verified"      # equivalence established
    INCORRECT = "incorrect"    # non-equivalence established
    UNKNOWN = "unknown"        # parse failure, out of scope, ambiguity, timeout


class LineKind(str, Enum):
    EQUATION = "equation"
    EXPRESSION = "expression"
    SOLUTION_SET = "solution_set"


class UnitType(str, Enum):
    BREAK = "break"   # a wrong transition (solution set changed)
    STALL = "stall"   # a missing transition (student can't write the next line)


class UnitSource(str, Enum):
    DETECTED = "detected"  # found in the confirmed photo
    LIVE = "live"          # created from a line typed during tutoring


class UnitStatus(str, Enum):
    DETECTED = "detected"
    ACTIVE = "active"
    STALE = "stale"
    RECONFIRMED = "reconfirmed"
    RESOLVED = "resolved"
    SELF_CORRECTED = "self_corrected"
    REVEALED = "revealed"
    RESOLVED_AFTER_REVEAL = "resolved_after_reveal"
    FLAGGED = "flagged"
    UNVERIFIED = "unverified"


TERMINAL_STATUSES = frozenset({
    UnitStatus.RESOLVED,
    UnitStatus.SELF_CORRECTED,
    UnitStatus.RESOLVED_AFTER_REVEAL,
    UnitStatus.FLAGGED,
    UnitStatus.UNVERIFIED,
})


class Outcome(str, Enum):
    """Final outcome of a unit, shown in the summary."""
    RESOLVED = "resolved"
    SELF_CORRECTED = "self_corrected"
    RESOLVED_AFTER_REVEAL = "resolved_after_reveal"
    FLAGGED = "flagged"
    UNVERIFIED = "unverified"


class Verdict(str, Enum):
    """Per-turn maths verdict (code). FIXED/SAME_ERROR/NEW_ERROR come only from
    VERIFIED or INCORRECT results."""
    FIXED = "FIXED"
    SAME_ERROR = "SAME_ERROR"
    NEW_ERROR = "NEW_ERROR"
    NO_MATH = "NO_MATH"
    UNKNOWN = "UNKNOWN"


class Intent(str, Enum):
    """Per-turn intent of the student's reply (LLM, fixed labels)."""
    ATTEMPT = "ATTEMPT"
    CONFUSED = "CONFUSED"
    DEFENDS = "DEFENDS"
    ASKS_ANSWER = "ASKS_ANSWER"
    OFF_TOPIC = "OFF_TOPIC"


class ActionType(str, Enum):
    """Moves the policy can choose (CLAUDE.md §5)."""
    CLARIFY = "clarify"
    FADE = "fade"
    REVEAL = "reveal"
    SWITCH = "switch"
    ESCALATE = "escalate"
    HOLD = "hold"
    PAUSE = "pause"
    FLAG = "flag"                       # transfer question failed after a REVEAL
    MARK_UNVERIFIED = "mark_unverified" # 2 failed clarifications: stop tutoring this unit


Language = Literal["en", "hi", "hinglish"]
SessionStatus = Literal["confirming", "tutoring", "paused", "done"]

MAX_LEVEL = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class Step(BaseModel):
    """One line of the student's working (or the question)."""
    id: int
    raw_latex: str
    sympy_repr: Optional[str] = None          # None if unparsable
    kind: Optional[LineKind] = None           # None until parsed
    bbox: Optional[tuple[int, int, int, int]] = None  # [ymin, xmin, ymax, xmax], 0–1000

    @field_validator("bbox")
    @classmethod
    def _bbox_in_range(cls, v):
        if v is None:
            return v
        if any(not 0 <= c <= 1000 for c in v):
            raise ValueError("bbox coordinates must be in 0–1000")
        ymin, xmin, ymax, xmax = v
        if ymin > ymax or xmin > xmax:
            raise ValueError("bbox must be [ymin, xmin, ymax, xmax] with min <= max")
        return v


class Action(BaseModel):
    """Output of policy.next_action — a pure description of the next move."""
    type: ActionType
    level: Optional[int] = Field(default=None, ge=1, le=MAX_LEVEL)
    strategy: Optional[str] = None            # e.g. "self_check"
    rediagnose: bool = False


class Turn(BaseModel):
    """One student reply and the tutor's response, with the debug signals."""
    index: int
    student_text: str
    math_lines: list[str] = Field(default_factory=list)
    intent: Optional[Intent] = None
    verdict: Optional[Verdict] = None
    action: Optional[Action] = None
    level: Optional[int] = None
    unit_status: Optional[UnitStatus] = None
    tutor_message: str = ""
    created_at: datetime = Field(default_factory=_now)


class Unit(BaseModel):
    """A tutoring unit: one Break or one Stall, with its own lifecycle and ladder."""
    id: int
    type: UnitType
    source: UnitSource = UnitSource.DETECTED

    # Break: the wrong transition. Stall: the line the student is stuck at.
    from_step: Optional[Step] = None
    to_step: Optional[Step] = None
    frontier: Optional[Step] = None

    # Diagnosis (labels only; never decides correctness)
    misconception: str = "other"
    method: str = "unknown"
    note: str = ""
    hidden_substep: Optional[str] = None      # error inside a multi-operation jump
    lost: list[str] = Field(default_factory=list)    # roots lost by the break
    gained: list[str] = Field(default_factory=list)  # roots gained by the break

    # Lifecycle and ladder
    status: UnitStatus = UnitStatus.DETECTED
    start_level: int = Field(default=1, ge=1, le=MAX_LEVEL)
    level: int = Field(default=1, ge=1, le=MAX_LEVEL)

    # Counters (exact definitions in CLAUDE.md §5)
    failed_attempts_at_level: int = 0   # SAME_ERROR turns at the current level only
    no_progress_streak: int = 0         # not moved by UNKNOWN / OFF_TOPIC
    off_topic_streak: int = 0
    clarify_attempts: int = 0
    failed_this_turn: bool = False      # a no-progress turn (counts toward the L5 reveal)
    last_intent: Optional[Intent] = None

    # Fade / reveal bookkeeping
    recall_level: Optional[int] = None  # same misconception resolved before at this level: jump here if L1 fails
    corrected_step: Optional[str] = None   # code-computed correct version of the broken step (protected)
    revealed: bool = False
    transfer_question: Optional[str] = None

    turns: list[Turn] = Field(default_factory=list)
    resolved_at_level: Optional[int] = None
    outcome: Optional[Outcome] = None

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


class Session(BaseModel):
    id: str
    language: Language = "en"
    question: Optional[Step] = None
    original_steps: list[Step] = Field(default_factory=list)
    frontier: Optional[Step] = None           # latest verified line
    units: list[Unit] = Field(default_factory=list)
    active_idx: Optional[int] = None
    protected: list[str] = Field(default_factory=list)  # never sent to the LLM
    flagged_count: int = 0
    status: SessionStatus = "confirming"
    image_path: Optional[str] = None
    summary: Optional[dict] = None
    created_at: datetime = Field(default_factory=_now)

    @property
    def active_unit(self) -> Optional[Unit]:
        if self.active_idx is None or not 0 <= self.active_idx < len(self.units):
            return None
        return self.units[self.active_idx]
