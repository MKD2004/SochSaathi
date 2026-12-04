"""Hinglish templates and the language switch."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import leak_guard, llm, render, store
from app.main import app
from app.models import Session
from tests.test_session import Student

TEMPLATES = Path(render.__file__).parent / "templates"
EN = json.loads((TEMPLATES / "en.json").read_text(encoding="utf-8"))
HINGLISH = json.loads((TEMPLATES / "hinglish.json").read_text(encoding="utf-8"))


def _slots(text):
    return set(re.findall(r"\{([a-z_]+)\}", text))


def test_hinglish_covers_every_kind_with_the_same_slots():
    assert HINGLISH.keys() == EN.keys()
    for kind, text in HINGLISH.items():
        assert _slots(text) == _slots(EN[kind]), kind


@pytest.mark.parametrize("kind", sorted(HINGLISH))
def test_hinglish_templates_contain_no_numbers(kind):
    words = re.sub(r"\{[a-z_]+\}", "", HINGLISH[kind])
    assert leak_guard.numbers_in(words, language="hinglish") == []


def test_hinglish_session_uses_hinglish_template(monkeypatch):
    monkeypatch.setattr(render.llm, "generate_json", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("offline")))
    st = Student()
    st.s.language = "hinglish"
    msg = render.opening(st.s)
    assert msg.startswith("Chalo apne page ki is line ko dekhte hain: $2x + 3 = 14$")


def test_language_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    store._cache.clear()
    store.save(Session(id="b" * 32, status="tutoring"))
    client = TestClient(app)
    assert client.post(f"/api/sessions/{'b' * 32}/language", json={"language": "hinglish"}).json() == {"language": "hinglish"}
    assert store.load("b" * 32).language == "hinglish"
    assert client.post(f"/api/sessions/{'b' * 32}/language", json={"language": "fr"}).status_code == 422


# --- Hindi (Devanagari) -----------------------------------------------------------------
HINDI = json.loads((TEMPLATES / "hi.json").read_text(encoding="utf-8"))


def test_hindi_covers_every_kind_with_the_same_slots():
    assert HINDI.keys() == EN.keys()
    for kind, text in HINDI.items():
        assert _slots(text) == _slots(EN[kind]), kind
        assert re.search(r"[\u0900-\u097F]", text), kind          # written in Devanagari


@pytest.mark.parametrize("kind", sorted(HINDI))
def test_hindi_templates_contain_no_numbers(kind):
    words = re.sub(r"\{[a-z_]+\}", "", HINDI[kind])
    assert leak_guard.numbers_in(words, language="hi") == []


def test_hindi_session_uses_hindi_template_with_maths_unchanged(monkeypatch):
    monkeypatch.setattr(render.llm, "generate_json", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("offline")))
    st = Student()
    st.s.language = "hi"
    msg = render.opening(st.s)
    assert msg.startswith("चलो अपने पेज की इस लाइन को देखते हैं: $2x + 3 = 14$")


def test_switching_language_mid_session_changes_the_next_message(monkeypatch):
    monkeypatch.setattr(render.llm, "generate_json", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("offline")))
    st = Student()
    first = render.opening(st.s)
    st.s.language = "hi"
    second = render.opening(st.s)
    st.s.language = "hinglish"
    third = render.opening(st.s)
    assert first.startswith("Let's") and second.startswith("चलो") and third.startswith("Chalo")


def test_hindi_number_word_leak_is_caught():
    assert any(n.value == 4 for n in leak_guard.numbers_in("उत्तर चार है", language="hi"))
