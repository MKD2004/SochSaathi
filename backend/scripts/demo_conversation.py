"""Scripted conversation against the real API and real Gemini (Phase 5 verify).

    python scripts/demo_conversation.py [quick|confused] [path/to/photo.jpg]

Uploads the photo, confirms the lines OCR read, plays a scripted student, prints every tutor
message with the debug signals, and audits each message for answer leaks. Exits non-zero if
any message leaks or the session does not finish.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import store  # noqa: E402
from app.leak_guard import expression_leaks, make_context, numbers_in  # noqa: E402
from app.main import app  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = {
    "quick": ["2x + 6 = 14", "2x = 8", "x = 4"],
    "confused": [
        "but 2x + 3 = 14 is correct, I multiplied by 2",
        "2x + 5 = 14",
        "I don't get it",
        "2x + 3 = 14",
        "__TRANSFER__",
        "2x = 14 + 6",
        "2x = 8",
        "x = 4",
    ],
}


def audit(message: str, session_id: str) -> list[str]:
    """Independent of the guard: does the final message state the answer or protected step?"""
    s = store.load(session_id)
    if s.status == "done":
        return []
    plain = re.sub(r"\$([^$]*)\$", r" \1 ", message)
    ctx = make_context(s.question.raw_latex, [], {}, s.protected)
    problems = expression_leaks(plain, ctx)
    if re.search(r"(?<![\w.])x\s*=\s*4(?![\d.])", plain):
        problems.append("contains x = 4")
    words = re.sub(r"\$[^$]*\$", " ", message)   # the LLM's own words, outside code-made maths
    if any(f.value == 4 for f in numbers_in(words, s.language)):
        problems.append("says four in words")
    return problems


def main() -> int:
    who = sys.argv[1] if len(sys.argv) > 1 else "quick"
    photo = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "samples" / "demo_two_breaks.jpg"
    client = TestClient(app)

    with open(photo, "rb") as f:
        up = client.post("/api/sessions", files={"image": (photo.name, f, "image/jpeg")})
    up.raise_for_status()
    up = up.json()
    sid = up["session_id"]
    print(f"OCR: Q = {up['question']['latex']} | lines = {[s['latex'] for s in up['steps']]}")

    lang = os.environ.get("DEMO_LANGUAGE", "en")   # en | hi | hinglish
    client.post(f"/api/sessions/{sid}/language", json={"language": lang}).raise_for_status()
    conf = client.post(f"/api/sessions/{sid}/confirm", json={
        "question": up["question"]["latex"], "question_bbox": up["question"]["bbox"],
        "steps": [{"latex": s["latex"], "bbox": s["bbox"]} for s in up["steps"]]}).json()
    print("Units:", [(u["type"], u["from_line"], u["to_line"], u["misconception"]) for u in conf["units"]])
    print(f"\nTUTOR: {conf['message']}")
    leaks = audit(conf["message"], sid)

    for text in SCRIPTS[who]:
        if text == "__TRANSFER__":
            s = store.load(sid)
            unit = s.active_unit
            from app.verifier import next_valid_step
            text = next_valid_step(unit.transfer_question) if unit and unit.transfer_question else "2x + 6 = 14"
        r = client.post(f"/api/sessions/{sid}/reply", json={"text": text})
        r.raise_for_status()
        r = r.json()
        d = r["debug"]
        print(f"\nSTUDENT: {text}")
        print(f"  [verdict={d['verdict']} intent={d['intent']} action={d['action']} level={d['level']} "
              f"status={d['unit_status']} events={d['events']}]")
        print(f"TUTOR: {r['message']}")
        problems = audit(r["message"], sid)
        if problems:
            print(f"  !! LEAK: {problems}")
            leaks.extend(problems)
        if r["status"] == "done":
            print("\nSUMMARY:", r["summary"])
            break

    final = store.load(sid)
    print(f"\nResult: status={final.status}, leaks={len(leaks)}")
    return 0 if final.status == "done" and not leaks else 1


if __name__ == "__main__":
    raise SystemExit(main())
