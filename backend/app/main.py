"""FastAPI entry point. Routes are added phase by phase (see CHECKPOINT.md)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

import threading  # noqa: E402

from . import diagnose, intent, ocr, render, store  # noqa: E402  (after load_dotenv)
from .mathparse import parse_line  # noqa: E402
from .models import Session  # noqa: E402
from .session import active_bbox, progress, start_tutoring, step  # noqa: E402

logging.basicConfig(level=logging.INFO)

log = logging.getLogger(__name__)
app = FastAPI(title="SochSaathi", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

UNREADABLE_MSG = "I couldn't read this one as maths, can you rewrite it?"


@app.get("/health")
def health() -> dict:
    return {"ok": True}


def _get_session(session_id: str) -> Session:
    session = store.load(session_id)
    if session is None:
        raise HTTPException(404, "Session not found.")
    return session


def _line_check(index: int, latex: str, bbox=None) -> dict:
    ok = parse_line(latex).ok
    return {"index": index, "latex": latex, "bbox": bbox, "readable": ok,
            "message": None if ok else UNREADABLE_MSG}


# ---------------------------------------------------------------------------
# Upload + read
# ---------------------------------------------------------------------------

@app.post("/api/sessions")
def create_session(image: Optional[UploadFile] = File(None), question: Optional[str] = Form(None)) -> dict:
    """With a photo: read it. Without one (typed working, or when the model is down): the
    student types every line on the confirm screen."""
    typed = (question or "").strip()
    session_id = uuid.uuid4().hex
    session = Session(id=session_id, status="confirming")
    steps, annotations, rotated, q_bbox, q_read = [], [], 0, None, ""

    if image is not None and image.filename:
        data = image.file.read(ocr.MAX_UPLOAD_BYTES + 1)
        try:
            img = ocr.prepare_image(data)
            key = hashlib.sha256(data).hexdigest()
            cached = ocr.cached_read(key)
            if cached is not None:
                log.info("OCR: cached read of this photo (originally by %s)", cached.model)
                read, upright = cached, img
            else:
                read, upright = ocr.read_photo(img)
                ocr.save_read(key, read)
        except ocr.OCRError as exc:
            raise HTTPException(exc.status, str(exc))
        image_path = store.uploads_dir() / f"{session_id}.jpg"
        image_path.write_bytes(ocr.to_jpeg(upright))
        session.image_path = str(image_path)
        steps = [_line_check(i, s.latex, s.bbox) for i, s in enumerate(read.steps, start=1)]
        annotations, rotated, q_bbox, q_read = read.annotations, read.rotated_by, read.question_bbox, read.question
    elif not typed:
        raise HTTPException(400, "Upload a photo of your working, or type the question.")

    store.save(session)
    q_text = typed or q_read
    return {
        "session_id": session_id,
        "question": _line_check(0, q_text, None if typed else q_bbox) if q_text else None,
        "question_missing": not q_text,
        "steps": steps,
        "annotations": annotations,
        "rotated_by": rotated,
        "image_url": f"/api/sessions/{session_id}/image" if session.image_path else None,
    }


@app.get("/api/sessions/{session_id}/image")
def session_image(session_id: str):
    session = _get_session(session_id)
    if not session.image_path or not Path(session.image_path).exists():
        raise HTTPException(404, "No photo for this session.")
    return FileResponse(session.image_path, media_type="image/jpeg")


# ---------------------------------------------------------------------------
# Confirm
# ---------------------------------------------------------------------------

class ConfirmLine(BaseModel):
    latex: str
    bbox: Optional[tuple[int, int, int, int]] = None


class ConfirmRequest(BaseModel):
    question: str
    question_bbox: Optional[tuple[int, int, int, int]] = None
    steps: list[ConfirmLine]
    force: bool = False   # proceed even if some lines are unreadable (they become UNVERIFIED)


@app.post("/api/sessions/{session_id}/confirm")
def confirm(session_id: str, req: ConfirmRequest) -> dict:
    session = _get_session(session_id)
    if session.status != "confirming":
        raise HTTPException(409, "This session has already been confirmed.")
    question = req.question.strip()
    if not question:
        raise HTTPException(400, "Please type the question you were solving.")
    steps = [(s.latex.strip(), s.bbox) for s in req.steps if s.latex.strip()]

    checks = [_line_check(0, question)] + [_line_check(i, l) for i, (l, _) in enumerate(steps, start=1)]
    unreadable = [c for c in checks if not c["readable"]]
    if unreadable and not req.force:
        return {"status": "needs_rewrite", "unreadable": unreadable}
    if not checks[0]["readable"]:
        raise HTTPException(400, "I couldn't read the question as maths. Please type it again.")

    analysis = start_tutoring(session, question, steps, req.question_bbox, diagnose=diagnose.diagnose_unit)
    first_message = render.opening(session)
    store.save(session)

    return {
        "status": session.status,
        "units": [
            {
                "id": u.id, "type": u.type.value, "status": u.status.value,
                "from_line": u.from_step.id if u.from_step else None,
                "to_line": u.to_step.id if u.to_step else None,
                "frontier_line": u.frontier.id if u.frontier else None,
                "misconception": u.misconception, "hidden_substep": u.hidden_substep,
                "lost": u.lost, "gained": u.gained,
            }
            for u in session.units
        ],
        "unverified_lines": [t.to_idx for t in analysis.unknown],
        "active_unit": session.active_idx,
        "bbox": active_bbox(session),
        "progress": progress(session),
        "message": first_message,
        "summary": session.summary,
    }


# ---------------------------------------------------------------------------
# Tutoring turns
# ---------------------------------------------------------------------------

_turn_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(session_id: str) -> threading.Lock:
    with _locks_guard:
        return _turn_locks.setdefault(session_id, threading.Lock())


class ReplyRequest(BaseModel):
    text: str


@app.post("/api/sessions/{session_id}/reply")
def reply(session_id: str, req: ReplyRequest) -> dict:
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "Type a reply first.")
    if len(text) > 2000:
        raise HTTPException(400, "That message is too long. Please keep it short.")
    with _lock_for(session_id):
        session = _get_session(session_id)
        if session.status == "confirming":
            raise HTTPException(409, "Please confirm your lines first.")
        if session.status == "done":
            raise HTTPException(409, "This problem is finished. Start a new one!")
        result = step(session, text, classify=intent.classify, render=render.message,
                      diagnose=diagnose.label)
        store.save(session)
    return {
        "message": result.message,
        "status": session.status,
        "active_unit": session.active_idx,
        "progress": progress(session),
        "bbox": active_bbox(session),
        "debug": result.debug,
        "summary": session.summary,
    }


class LanguageRequest(BaseModel):
    language: Literal["en", "hi", "hinglish"]


@app.post("/api/sessions/{session_id}/language")
def set_language(session_id: str, req: LanguageRequest) -> dict:
    with _lock_for(session_id):
        session = _get_session(session_id)
        session.language = req.language
        store.save(session)
    return {"language": session.language}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict:
    return _get_session(session_id).model_dump(mode="json")
