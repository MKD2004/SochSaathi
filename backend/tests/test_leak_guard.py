"""Leak guard (CLAUDE.md §7, §11), render fallback, and intent grounding.
The LLM is stubbed here (tests only)."""

from types import SimpleNamespace

import pytest

from app import intent, leak_guard, llm, render
from app.leak_guard import check, make_context, numbers_in
from app.models import Intent, Session, Unit, UnitType
from app.session import start_tutoring

Q = "2(x+3) = 14"
STUDENT = ["2x + 3 = 14", "2x = 14 + 3", "2x = 17", "x = 8.5"]
PROTECTED = ["x = 4", "2x + 6 = 14"]


def ctx(slots=None, language="en", student=STUDENT):
    return make_context(Q, student, slots or {}, PROTECTED, language)


# --- the spec's leak phrases are all rejected ----------------------------------

@pytest.mark.parametrize("text, language", [
    ("x equals 4", "en"),
    ("The value is four.", "en"),
    ("Just divide 8 by 2.", "en"),
    ("So x = 8/2.", "en"),
    (r"So $x = \frac{8}{2}$", "en"),
    ("x = 4.0", "en"),
    ("उत्तर चार है", "hi"),
    ("x का मान ४ है", "hi"),
    ("answer chaar hai", "hinglish"),
    ("answer chaar hai", "en"),           # unambiguous Hinglish words count in English too
    ("Try $2x + 6 = 14$ instead.", "en"),  # the protected corrected step
    ("What is 2x + 6?", "en"),             # part of the protected step
])
def test_leaks_are_rejected(text, language):
    assert check(text, ctx(language=language)), text


# --- allowed content passes ----------------------------------------------------

@pytest.mark.parametrize("text", [
    "Look at the 2 outside the bracket. Does it multiply everything inside?",   # from the question
    "Your line has 14 and 3 in it. What happened to the 3?",                    # student's numbers
    "Is $2(x+3) = 14$ still true if you write it as you did?",                  # restating the question
    "You did two things at once. Can you write one step at a time?",
    "Let's check this one together.",
])
def test_allowed_numbers_and_restating_pass(text):
    assert check(text, ctx()) == []


def test_slots_must_be_used_and_be_known():
    c = ctx({"student_line": "2x + 3 = 14"})
    assert check("Look at {student_line} again.", c) == []
    assert any("missing" in p for p in check("Look at your line again.", c))
    assert any("unknown" in p for p in check("Look at {student_line} and {answer}.", c))


def test_parallel_example_numbers_are_allowed_via_slots():
    slots = {"example_question": "3(y + 5) = 27", "example_step": "3y + 15 = 27", "prev_line": Q}
    c = ctx(slots)
    text = "See how {example_question} becomes {example_step}: the 3 multiplies both the y and the 5. Now try {prev_line}."
    assert check(text, c) == []
    assert check(text.replace("the 5", "the 7"), c)        # 7 is in no slot / line


def test_generated_examples_never_reuse_the_answer_values():
    from app.generators import parallel_example, transfer_question
    for seed in range(20):
        q = transfer_question(Q, "partial_distribution", seed=seed, avoid=(4,))
        ex = parallel_example(Q, "partial_distribution", seed=seed, avoid=(4,))
        for text in [q, *(ex or {}).values()]:
            assert text and not any(f.value == 4 for f in numbers_in(text)), text


def test_answer_value_is_never_allowed_even_if_a_student_line_has_it():
    c = make_context(Q, ["x + 4 = 8"], {}, PROTECTED)
    assert any("answer value" in p for p in check("Look at the 4 on the left.", c))


def test_hinglish_ambiguous_words_only_count_in_hindi_and_hinglish():
    assert [f.value for f in numbers_in("What do you do next?", "en")] == []
    assert [f.value for f in numbers_in("ab do kaam karo", "hinglish")] == [2]


def test_number_extraction_forms():
    vals = sorted(float(f.value) for f in numbers_in("3.5 and 7/2 and twenty and बीस and १२", "hi"))
    assert vals == [2.0, 3.5, 3.5, 7.0, 12.0, 20.0, 20.0]


# --- render: one retry with feedback, then the safe template ------------------------

def _demo_session():
    s = Session(id="b" * 32)
    start_tutoring(s, Q, [(l, None) for l in STUDENT])
    return s


def test_double_failure_uses_the_safe_template(monkeypatch):
    calls = []

    def leaky(contents, schema, **kw):
        calls.append(contents[0])
        return render.RenderOut(message="Look at {student_line}. Hint: x = 4."), "stub"

    monkeypatch.setattr(llm, "generate_json", leaky)
    events = []
    msg = render.render_parts(render.opening_parts(_demo_session()), _demo_session(), events)
    assert len(calls) == 2 and "rejected" in calls[1]           # retried once, with feedback
    assert events == ["render:template"]
    assert "x = 4" not in msg and "$2x + 3 = 14$" in msg


def test_second_draft_accepted_after_feedback(monkeypatch):
    drafts = iter(["The answer is four. {student_line}", "Have another look at {student_line} on your page."])
    monkeypatch.setattr(llm, "generate_json",
                        lambda contents, schema, **kw: (render.RenderOut(message=next(drafts)), "stub"))
    events = []
    msg = render.render_parts(render.opening_parts(_demo_session()), _demo_session(), events)
    assert events == ["render:llm_retry"]
    assert msg == "Have another look at $2x + 3 = 14$ on your page."


def test_llm_outage_uses_template(monkeypatch):
    def down(*a, **kw):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "generate_json", down)
    events = []
    msg = render.render_parts(render.opening_parts(_demo_session()), _demo_session(), events)
    assert events == ["render:template"] and "$2x + 3 = 14$" in msg


def test_render_prompt_never_contains_the_answer_or_corrected_step():
    s = _demo_session()
    prompt = render._prompt(render.opening_parts(s), s)
    assert "x = 4" not in prompt and "2x + 6" not in prompt


def test_every_template_passes_the_guard():
    s = _demo_session()
    for kind in render.KINDS:
        slots = {name: "2x + 3 = 14" for name in render.SLOT_KINDS[kind]}
        text = render.template_text([render.Part(kind, slots)], "en")
        assert check(text, make_context(Q, STUDENT, slots, s.protected)) == [], kind


# --- intent: the LLM can never change the student's maths --------------------------

def _unit():
    return Unit(id=0, type=UnitType.BREAK)


def test_pure_maths_reply_skips_the_llm(monkeypatch):
    monkeypatch.setattr(llm, "generate_json", lambda *a, **k: pytest.fail("LLM called"))
    r = intent.classify("2x + 6 = 14\n2x = 8", _unit(), _demo_session())
    assert r.intent is Intent.ATTEMPT and r.math_lines == ["2x + 6 = 14", "2x = 8"]


def test_llm_extracted_lines_must_be_grounded(monkeypatch):
    out = intent.IntentOut(intent="DEFENDS", math_lines=["2x + 6 = 14"])   # "corrected" by the LLM
    monkeypatch.setattr(llm, "generate_json", lambda *a, **k: (out, "stub"))
    r = intent.classify("but 2x + 3 = 14 is right!", _unit(), _demo_session())
    assert r.intent is Intent.DEFENDS
    assert r.math_lines == ["2x + 3 = 14"]          # the student's own line, not the LLM's fix


def test_intent_llm_outage_falls_back_safely(monkeypatch):
    def down(*a, **kw):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "generate_json", down)
    r = intent.classify("i think it is 2x + 6 = 14", _unit(), _demo_session())
    assert r.intent is Intent.ATTEMPT and r.math_lines == ["2x + 6 = 14"]
    r = intent.classify("no idea", _unit(), _demo_session())
    assert r.intent is Intent.ATTEMPT and r.math_lines == []


@pytest.mark.parametrize("text", ["yes", "ok", "got it", "no idea", "hmm"])
def test_words_are_not_mistaken_for_maths(text):
    assert intent.pure_math_lines(text) is None
