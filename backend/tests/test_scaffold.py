import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.models import (
    Action, ActionType, Session, Step, Unit, UnitStatus, UnitType,
)


def test_health():
    assert TestClient(app).get("/health").json() == {"ok": True}


def test_session_json_round_trip():
    q = Step(id=0, raw_latex="2(x+3) = 14")
    s1 = Step(id=1, raw_latex="2x + 3 = 14", bbox=(100, 50, 160, 600))
    unit = Unit(id=0, type=UnitType.BREAK, from_step=q, to_step=s1,
                misconception="partial_distribution")
    session = Session(id="abc", question=q, original_steps=[s1], units=[unit], active_idx=0)

    restored = Session.model_validate_json(session.model_dump_json())
    assert restored == session
    assert restored.active_unit.status is UnitStatus.DETECTED
    assert not restored.active_unit.is_terminal


def test_bbox_validation():
    with pytest.raises(ValidationError):
        Step(id=1, raw_latex="x", bbox=(0, 0, 1200, 10))
    with pytest.raises(ValidationError):
        Step(id=1, raw_latex="x", bbox=(500, 0, 100, 10))  # ymin > ymax


def test_action_level_bounds():
    assert Action(type=ActionType.ESCALATE, level=5).level == 5
    with pytest.raises(ValidationError):
        Action(type=ActionType.ESCALATE, level=6)
