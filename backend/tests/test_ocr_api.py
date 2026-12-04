"""OCR + confirm flow. Gemini is stubbed here (tests only); real-photo runs are in the
Phase 3 verify step."""

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai import errors
from PIL import Image

from app import llm, ocr, store
from app.main import app

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
DEMO = SAMPLES / "demo_two_breaks.jpg"

DEMO_OCR = ocr.OCRResult(
    rotation_degrees=0,
    question="2(x+3) = 14",
    question_box_2d=[326, 226, 423, 718],
    steps=[
        ocr.OCRStep(latex="2x + 3 = 14", box_2d=[446, 259, 508, 718]),
        ocr.OCRStep(latex="2x = 14 + 3", box_2d=[531, 286, 595, 831]),
        ocr.OCRStep(latex="2x = 17", box_2d=[631, 283, 693, 642]),
        ocr.OCRStep(latex="x = 8.5", box_2d=[717, 319, 779, 689]),
    ],
)


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    store._cache.clear()
    llm._cooldown_until.clear()
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def _jpeg(size=(40, 60), color=(255, 255, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# llm.generate_json: retries and schema validation
# ---------------------------------------------------------------------------

class FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.models = SimpleNamespace(generate_content=self._gen)

    def _gen(self, model, contents, config):
        self.calls.append(model)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(text=item)


def _server_error():
    return errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})


@pytest.fixture
def models_env(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "main")
    monkeypatch.setenv("GEMINI_OCR_MODEL", "main")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "backup")


def test_schema_invalid_output_is_retried_once(models_env, monkeypatch):
    good = DEMO_OCR.model_dump_json()
    fake = FakeClient(['{"steps": "not a list"}', good])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    result, model = llm.generate_json(["x"], ocr.OCRResult)
    assert result.question == "2(x+3) = 14" and len(fake.calls) == 2


def test_schema_invalid_twice_raises(models_env, monkeypatch):
    fake = FakeClient(["nonsense", "{bad json"])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    with pytest.raises(llm.LLMError):
        llm.generate_json(["x"], ocr.OCRResult)


def test_overloaded_model_falls_back_and_cools_down(models_env, monkeypatch):
    good = DEMO_OCR.model_dump_json()
    fake = FakeClient([_server_error(), _server_error(), good, good])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    _, model = llm.generate_json(["x"], ocr.OCRResult)
    assert model == "backup" and fake.calls == ["main", "main", "backup"]
    _, model = llm.generate_json(["x"], ocr.OCRResult)       # main is cooling down: skipped
    assert model == "backup" and fake.calls[-1] == "backup" and len(fake.calls) == 4


def test_api_key_never_in_error(models_env, monkeypatch):
    err = errors.ClientError(400, {"error": {"code": 400, "message": "bad key test-key", "status": "INVALID"}})
    fake = FakeClient([err])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    with pytest.raises(llm.LLMError) as exc:
        llm.generate_json(["x"], ocr.OCRResult)
    assert "test-key" not in str(exc.value)


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------

def test_rotated_photo_is_rotated_and_read_again(monkeypatch):
    seen_sizes = []

    def fake_generate(contents, schema, model_env):
        img = Image.open(io.BytesIO(contents[0].inline_data.data))
        seen_sizes.append(img.size)
        rotation = 90 if len(seen_sizes) == 1 else 0
        return DEMO_OCR.model_copy(update={"rotation_degrees": rotation}), "m"

    monkeypatch.setattr(llm, "generate_json", fake_generate)
    result, upright = ocr.read_photo(ocr.prepare_image(_jpeg(size=(40, 60))))
    assert result.rotated_by == 90
    assert seen_sizes == [(40, 60), (60, 40)]       # second read sees the rotated image
    assert upright.size == (60, 40)
    assert len(result.steps) == 4


@pytest.mark.parametrize("box, expected", [
    ([446, 259, 508, 718], (446, 259, 508, 718)),
    ([508, 718, 446, 259], (446, 259, 508, 718)),     # corners swapped
    ([-5, 0, 1200, 500], (0, 0, 1000, 500)),          # clamped
    ([1, 2, 3], None),
    (None, None),
    ([10, 10, 10, 10], None),                         # empty box
])
def test_clean_box(box, expected):
    assert ocr.clean_box(box) == expected


def test_bad_uploads_are_rejected_kindly():
    with pytest.raises(ocr.OCRError):
        ocr.prepare_image(b"not an image")
    with pytest.raises(ocr.OCRError):
        ocr.prepare_image(b"0" * (ocr.MAX_UPLOAD_BYTES + 1))


# ---------------------------------------------------------------------------
# API: upload -> confirm
# ---------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    def fake(contents, schema, **kw):
        if schema is ocr.OCRResult:
            return DEMO_OCR, "stub"
        raise llm.LLMError("stubbed: no LLM in tests")   # render -> safe templates
    monkeypatch.setattr(llm, "generate_json", fake)
    return TestClient(app)


def _upload(client, **form):
    with open(DEMO, "rb") as f:
        return client.post("/api/sessions", files={"image": ("demo.jpg", f, "image/jpeg")}, data=form)


def test_upload_returns_lines_and_boxes(client):
    r = _upload(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["question"]["latex"] == "2(x+3) = 14"
    assert [s["latex"] for s in body["steps"]] == ["2x + 3 = 14", "2x = 14 + 3", "2x = 17", "x = 8.5"]
    assert all(s["readable"] and s["bbox"] for s in body["steps"])
    assert client.get(body["image_url"]).status_code == 200


def test_typed_question_overrides_ocr(client):
    body = _upload(client, question="2(x + 3) = 14").json()
    assert body["question"]["latex"] == "2(x + 3) = 14" and body["question"]["bbox"] is None


def _confirm(client, sid, steps, **extra):
    payload = {"question": "2(x+3) = 14", "steps": steps, **extra}
    return client.post(f"/api/sessions/{sid}/confirm", json=payload)


def test_confirm_demo_finds_two_breaks_at_lines_1_and_2(client):
    up = _upload(client).json()
    steps = [{"latex": s["latex"], "bbox": s["bbox"]} for s in up["steps"]]
    r = _confirm(client, up["session_id"], steps)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(u["type"], u["from_line"], u["to_line"]) for u in body["units"]] == [("break", 0, 1), ("break", 1, 2)]
    assert body["units"][0]["status"] == "active" and body["units"][1]["status"] == "detected"
    assert body["bbox"] == [446, 259, 508, 718]           # highlight the first broken line
    assert [p["label"] for p in body["progress"]] == ["Break 1", "Break 2"]
    assert "$2x + 3 = 14$" in body["message"]              # first message points at the line
    assert "4" not in body["message"].replace("14", "")    # and never contains the answer
    # confirming twice is refused
    assert _confirm(client, up["session_id"], steps).status_code == 409


def test_unreadable_line_is_flagged_before_tutoring(client):
    sid = _upload(client).json()["session_id"]
    steps = [{"latex": "2x + 3 = 14"}, {"latex": "2x = 14 + ?"}, {"latex": "x = 8.5"}]
    body = _confirm(client, sid, steps).json()
    assert body["status"] == "needs_rewrite"
    assert [u["index"] for u in body["unreadable"]] == [2]
    assert "rewrite" in body["unreadable"][0]["message"]
    # the student can go ahead anyway; the line is listed as unverified, not as a mistake
    body = _confirm(client, sid, steps, force=True).json()
    assert body["unverified_lines"] == [2]
    assert all(u["to_line"] != 2 for u in body["units"] if u["type"] == "break")


def test_blank_page_becomes_a_stall(client):
    sid = _upload(client).json()["session_id"]
    body = _confirm(client, sid, []).json()
    assert [(u["type"], u["frontier_line"]) for u in body["units"]] == [("stall", 0)]


def test_session_is_persisted_as_json(client, tmp_path):
    up = _upload(client).json()
    _confirm(client, up["session_id"], [{"latex": "x = 4"}])
    store._cache.clear()                                     # force a load from disk
    s = client.get(f"/api/sessions/{up['session_id']}").json()
    assert s["status"] == "done" and s["question"]["raw_latex"] == "2(x+3) = 14"
    assert (tmp_path / "sessions" / f"{up['session_id']}.json").exists()


@pytest.mark.parametrize("bad_id", ["nope", "../../etc/passwd", "a" * 32])
def test_unknown_or_malformed_session_ids_are_404(client, bad_id):
    assert client.get(f"/api/sessions/{bad_id}").status_code == 404


def test_reply_turn_end_to_end_with_template_rendering(client):
    up = _upload(client).json()
    sid = up["session_id"]
    _confirm(client, sid, [{"latex": s["latex"], "bbox": s["bbox"]} for s in up["steps"]])
    r = client.post(f"/api/sessions/{sid}/reply", json={"text": "2x + 6 = 14"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["debug"]["verdict"] == "FIXED" and body["debug"]["intent"] == "ATTEMPT"
    assert "render:template" in body["debug"]["events"]
    assert "$2x + 6 = 14$" in body["message"]
    r = client.post(f"/api/sessions/{sid}/reply", json={"text": "2x = 8"}).json()
    r = client.post(f"/api/sessions/{sid}/reply", json={"text": "x = 4"}).json()
    assert r["status"] == "done" and r["summary"]["self_corrected"] == ["Break 2"]
    assert client.post(f"/api/sessions/{sid}/reply", json={"text": "x = 4"}).status_code == 409


def test_reply_before_confirm_is_refused(client):
    sid = _upload(client).json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/reply", json={"text": "x = 4"}).status_code == 409


def test_hung_request_fails_over_to_the_backup_model(models_env, monkeypatch):
    good = DEMO_OCR.model_dump_json()
    fake = FakeClient([TimeoutError("read timed out"), TimeoutError("read timed out"), good])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    _, model = llm.generate_json(["x"], ocr.OCRResult)
    assert model == "backup" and fake.calls == ["main", "main", "backup"]
    assert llm._cooldown_until.get("main", 0) > 0          # the hung model cools down too


def test_typed_working_without_a_photo(client):
    r = client.post("/api/sessions", data={"question": "2(x+3) = 14"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["image_url"] is None and body["steps"] == [] and body["question"]["latex"] == "2(x+3) = 14"
    conf = _confirm(client, body["session_id"], [{"latex": "2x + 3 = 14"}]).json()
    assert [(u["type"], u["to_line"]) for u in conf["units"]] == [("break", 1), ("stall", None)]
    assert conf["bbox"] is None


def test_no_photo_and_no_question_is_refused(client):
    assert client.post("/api/sessions", data={}).status_code == 400


def test_text_calls_fail_fast_when_every_model_is_cooling_down(models_env, monkeypatch):
    fake = FakeClient([])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    llm._cooldown_until.update({"main": llm.time.monotonic() + 60, "backup": llm.time.monotonic() + 60})
    with pytest.raises(llm.LLMError):
        llm.generate_json(["x"], ocr.OCRResult)
    assert fake.calls == []                               # the template answers at once


def test_ocr_still_tries_cooling_models(models_env, monkeypatch):
    fake = FakeClient([DEMO_OCR.model_dump_json()])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    llm._cooldown_until.update({"main": llm.time.monotonic() + 60, "backup": llm.time.monotonic() + 60})
    _, model = llm.generate_json(["x"], ocr.OCRResult, model_env="GEMINI_OCR_MODEL")
    assert model == "main"


def test_text_calls_stop_at_the_time_budget(models_env, monkeypatch):
    clock = iter([0.0, 0.0, 5.0, 13.0, 20.0, 30.0])
    monkeypatch.setattr(llm.time, "monotonic", lambda: next(clock))
    fake = FakeClient([_server_error(), _server_error(), _server_error(), _server_error()])
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    with pytest.raises(llm.LLMError, match="budget"):
        llm.generate_json(["x"], ocr.OCRResult)
    assert len(fake.calls) < 4
