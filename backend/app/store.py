"""Session store: in-memory dict + one JSON file per session under backend/data/ (gitignored)."""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Optional

from .models import Session

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_ID = re.compile(r"^[a-f0-9]{32}$")
_lock = threading.Lock()
_cache: dict[str, Session] = {}


def _sessions_dir() -> Path:
    d = DATA_DIR / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def uploads_dir() -> Path:
    d = DATA_DIR / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def valid_id(session_id: str) -> bool:
    """Session ids are uuid4 hex. Checked before any path is built from one."""
    return bool(_ID.match(session_id))


def save(session: Session) -> None:
    if not valid_id(session.id):
        raise ValueError("invalid session id")
    with _lock:
        _cache[session.id] = session
        path = _sessions_dir() / f"{session.id}.json"
        data = session.model_dump_json(indent=2)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        # Sync tools (OneDrive, Dropbox) briefly lock files on Windows: retry, then write in place.
        # The in-memory cache is the source of truth while the server runs, so this never fails a turn.
        for attempt in range(5):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        try:
            path.write_text(data, encoding="utf-8")
            tmp.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not persist session %s: %s", session.id, exc)


def load(session_id: str) -> Optional[Session]:
    if not valid_id(session_id):
        return None
    with _lock:
        if session_id in _cache:
            return _cache[session_id]
        path = _sessions_dir() / f"{session_id}.json"
        if not path.exists():
            return None
        session = Session.model_validate_json(path.read_text(encoding="utf-8"))
        _cache[session_id] = session
        return session
