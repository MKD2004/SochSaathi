# PRD — SochSaathi: Adaptive AI Maths Tutor (Seekho)

| | |
|---|---|
| **Author** | Mahith |
| **Status** | Prototype (Stage 1 submission) |
| **Last updated** | 3 Dec 2026 |
| **Deadline** | Fri 4 Dec 2026, 6:00 PM IST (final commit by 5:15 PM) |
| **Related docs** | [`architecture.md`](architecture.md) · [`../CHECKPOINT.md`](../CHECKPOINT.md) · [`../CLAUDE.md`](../CLAUDE.md) |

---

## 1. Problem and Context

### 1.1 The problem
Seekho helps learners across India learn in their own languages and is building an AI maths tutor for Class 10.
When a student gets a question wrong, they rarely need the full answer. They need to see **where their own
thinking broke**, the way a good teacher points at one line in a notebook.

Most AI tools ignore the student's attempt and print a complete, correct solution. The student copies it and
forgets it. Three things go wrong with that approach:

1. **The student's own reasoning is never looked at.** The single misunderstanding that caused the error (for example,
   multiplying only the first term inside a bracket) is never named, so it happens again.
2. **Answer-first help removes the learning step.** Producing the correction is where learning happens; reading a
   finished solution skips it.
3. **LLMs are unreliable judges of step-level algebra.** A tutor that confidently marks a correct step as wrong (or
   the reverse) damages trust, especially for a struggling student.

### 1.2 Research basis
This product does not have proprietary usage data; its design is grounded in established learning-science findings:

| Finding | Design consequence |
|---|---|
| **Scaffolding and contingent tutoring** (Wood, Bruner & Ross, 1976; Wood & Middleton, 1975): effective tutors give more help after failure and less after success | A hint ladder that escalates on failure and fades on success |
| **The assistance dilemma** (Koedinger & Aleven, 2007): too little help causes unproductive struggle, too much prevents learning | Explicit limits: a struggling student gets a bounded number of hints before a one-step reveal |
| **Worked-example effect** (cognitive load theory, Sweller): novices learn well from studying worked examples | L4 parallel worked example; reveal followed by a transfer question |
| **"Gaming the system"** (Baker et al., 2004): some students click through hints to reach the answer | Reveal shows only one step and must be followed by a transfer question before the step counts as resolved |
| **Error-carried-forward marking** (standard exam practice) | Steps that are correct given an earlier error are credited, not tutored |

### 1.3 User personas

| Persona | Description | What they need |
|---|---|---|
| **Aarav — the quick fixer** | Usually understands the concept; makes slips under time pressure | A precise pointer to the wrong line, and nothing more. No lecture. |
| **Meera — stays confused** | Has a real gap (e.g. distributive law); may defend her wrong step or guess | Changing explanations, evidence she can check herself, a worked parallel example, and eventually one revealed step without being made to feel bad |
| **Kabir — the blank page** | Cannot start; the problem looks too big | Help getting the first line down, by breaking the problem into easier pieces he can already solve |
| **Answer-seeker** | Wants the answer quickly ("just tell me") | Bounded support that never gives up the answer cheaply |
| **Hindi / Hinglish learner** | More comfortable learning in Hindi or mixed Hindi-English | The same tutoring in their language, with maths in standard notation |
| **Teacher / parent (secondary)** | Wants to know what the student struggles with | A per-problem summary: which mistakes were found, how each was resolved, patterns to watch |

---

## 2. Objectives and Goals

### 2.1 Strategic alignment
| Seekho initiative | How this product supports it |
|---|---|
| Learning in one's own language | English, Hindi and Hinglish tutoring from day one |
| Building a Class 10 AI maths tutor | Works on the student's own handwritten work, not idealised typed input |
| Real learning, not answer delivery | The student produces every fix themselves; reveals are limited to one step and checked |

### 2.2 Goals
- **G1 — Find the break.** Identify the exact line where the student's working first goes wrong.
- **G2 — Guide, don't tell.** Help the student fix it themselves, adapting to how they respond.
- **G3 — Stay trustworthy.** Never mark a correct step as wrong; never leak the answer through the conversation.
- **G4 — Always end.** Every session ends in a known, finite way.

### 2.3 Success metrics (prototype targets, measured in `eval/`)

| Metric | Definition | Target |
|---|---|---|
| **Break localisation accuracy** | % of hand-written eval samples where the first detected break matches the known wrong line | ≥ 80% |
| **False-break rate** | % of valid transitions (including long routes) marked INCORRECT | 0% on the eval set |
| **Answer leak rate** | % of simulated sessions where a tutor message gives away a protected value outside REVEAL | 0% |
| **Resolved without reveal** | % of units resolved before REVEAL, per persona | Reported (expected: high for Quick, lower for Confused) |
| **Turns to resolve** | Median student turns per unit, per persona | Reported; Quick ≤ 3 |
| **OCR line accuracy** | % of lines read correctly before the student edits them | Reported |
| **Turn latency** | Time from student reply to tutor message | p50 < 6 s |
| **Termination** | % of simulated sessions that end in a defined outcome | 100% |

---

## 3. Scope

### 3.1 In scope (this release)
- Photo upload of a handwritten question + attempt; student confirms the transcribed lines before tutoring starts
- One-variable **linear and quadratic** equations and the expression manipulation inside them (expand, factor, simplify)
- Line-by-line symbolic verification; any valid route accepted
- **Breaks** (wrong transitions) and **Stalls** (missing transitions, including a blank page)
- Misconception diagnosis from a fixed taxonomy (rules first, LLM fallback)
- Deterministic tutoring policy with a 5-level hint ladder, fading, a reveal with a transfer question, and termination limits
- Highlight of the broken line on the student's own photo
- Layered answer-leak guard
- English, Hindi, Hinglish
- Per-problem summary of each unit's outcome
- Debug panel showing verdict / intent / action / level per turn
- Simulated-student evaluation and a hand-written eval set

### 3.2 Out of scope (non-goals)
- Geometry, constructions, proofs, trigonometry, statistics, probability, word-problem setup. If uploaded, the app says
  these aren't supported yet; it does not guess.
- Pairs of linear equations (two variables)
- Other languages (Kannada, Tamil, etc.) — the architecture supports adding them; not built in this release
- Voice input/output
- User accounts, login, a persistent history across devices, a teacher dashboard
- Production hosting, scaling, analytics
- Generating new practice sets beyond the single transfer question per reveal
- Grading or exam scoring

---

## 4. Requirements

### 4.1 Functional requirements (user stories)

**Input and reading**
| ID | User story | Acceptance |
|---|---|---|
| FR-1 | As a student, I can upload a photo of my question and working | JPEG/PNG up to 10 MB accepted; preview shown |
| FR-2 | As a student, I can type the question if it isn't in the photo | Question field optional on upload |
| FR-3 | As a student, I see what the app read from my notebook and can correct any line before tutoring starts | Every line editable; unreadable lines highlighted yellow; nothing is diagnosed before confirmation |

**Finding the break**
| ID | User story | Acceptance |
|---|---|---|
| FR-4 | As a student, I'm told exactly which line went wrong, shown on my own photo | Highlight box over the active Break's line |
| FR-5 | As a student, steps I did correctly after a mistake are credited | Carried-forward steps marked valid and mentioned positively |
| FR-6 | As a student with several mistakes, I fix them one at a time and see my progress | Progress strip "Break 1 ✓ · Break 2 …"; one active unit at a time, in order |
| FR-7 | As a student using a long or unusual route, I'm not told I'm wrong | Any VERIFIED transition is accepted |
| FR-8 | As a student who skipped steps, I'm asked to show the hidden step when the error is inside the jump | Jump decomposition triggers an "write the step in between" prompt |
| FR-9 | As a student, if the app can't understand a line, I'm asked to clarify instead of being told I'm wrong | UNKNOWN → clarification; never escalates the ladder |

**Tutoring**
| ID | User story | Acceptance |
|---|---|---|
| FR-10 | As a quick learner, I get the minimum help needed | Starts at L1 (or the faded level); resolves on a correct fix |
| FR-11 | As a confused student, the explanation changes when I don't understand | Escalation follows the policy precedence; representation changes per level |
| FR-12 | As a student who thinks my step is right, I'm shown how to check it myself | DEFENDS → L3 self-check with a code-chosen test value |
| FR-13 | As a stuck student, I eventually see one step and then try a similar question | REVEAL shows only that unit's step, followed by a transfer question |
| FR-14 | As a student with a blank page, I'm helped to start | Stall ladder S1–S5 with code-generated simpler sub-problems |
| FR-15 | As a student, I can switch between English, Hindi and Hinglish at any time | Language toggle; maths notation unchanged |
| FR-16 | As a student or parent, I see a summary at the end | Per-unit outcome, pattern to watch, self-corrections, any unverified lines |

**Safety and termination**
| ID | User story | Acceptance |
|---|---|---|
| FR-17 | As Seekho, the final answer is never given away by the tutor | Leak guard passes all tests; 0 leaks in simulation |
| FR-18 | As Seekho, every session ends | Reveal threshold, L5 limit, max 2 FLAGGED units, off-topic pause |

### 4.2 Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Performance | Per-turn latency p50 < 6 s, p95 < 12 s; OCR < 15 s |
| NFR-2 | Correctness | SymPy calls time out at 2 s → UNKNOWN; numeric agreement accepted as proof only for polynomials (d+1 exact-rational points) |
| NFR-3 | Determinism | Same verdict + intent + unit state → same action (policy is a pure function) |
| NFR-4 | Security | No API keys in the repo; `.env.example` only; uploads stored locally and gitignored; no personal data collected |
| NFR-5 | Privacy | No accounts; session data stays on the server running the prototype; photos are not sent anywhere except the model API |
| NFR-6 | Robustness | Any LLM output failing JSON schema validation is retried once, then a safe fallback is used |
| NFR-7 | Accessibility | Mobile-friendly layout (students use phones); readable font sizes; KaTeX-rendered maths |
| NFR-8 | Testability | Unit tests for verifier, policy (all verdict × intent combinations + precedence conflicts), leak guard, stall decomposition |
| NFR-9 | Maintainability | Prompts stored as files under `prompts/`; taxonomy in one module; no agent framework |

### 4.3 Technical specification
See [`architecture.md`](architecture.md) for components, data model, per-turn sequence, state machine, policy
precedence, verification rules, leak guard and API. Summary:

- **Backend:** Python 3.11, FastAPI, SymPy, `google-genai`, Pydantic, pytest
- **Frontend:** React + Vite + TypeScript, KaTeX
- **Model:** Gemini (vision + text), name set by `GEMINI_MODEL`
- **State:** in-memory + JSON file per session

---

## 5. User Experience

### 5.1 User flow
```
Upload photo ──► Confirm lines ──► Tutor loop ───────────────────────────────► Summary
                 (edit / fix       (one unit at a time: Break or Stall;
                  yellow lines)     highlight on photo; chat; progress strip)
```

### 5.2 Wireframes (low fidelity)

**Upload**
```
┌──────────────────────────────────────┐
│  Seekho Maths Tutor        [EN|हिं|Hi]│
│                                      │
│   ┌──────────────────────────────┐   │
│   │   📷  Upload your working     │   │
│   └──────────────────────────────┘   │
│   Question (optional): [__________]  │
│                    [ Start ]         │
└──────────────────────────────────────┘
```

**Confirm**
```
┌───────────────────┬──────────────────┐
│  [ student photo ] │ Here's what I    │
│                    │ read:            │
│                    │ Q: 2(x+3) = 14   │
│                    │ 1: [2x + 3 = 14] │
│                    │ 2: [2x = 14 + 3] │
│                    │ 3: [2x = 17    ]⚠│ ← yellow if unreadable
│                    │ [ Looks right ]  │
└───────────────────┴──────────────────┘
```

**Tutor**
```
┌──────────────────────────────────────────────┐
│ Break 1 ●  ·  Break 2 ○                [debug]│
├───────────────────┬──────────────────────────┤
│  [ photo ]        │ 🤖 Your last two steps    │
│  ┌─────────────┐  │ are done right. Look at   │
│  │ 2x + 3 = 14 │◄─│ this line: does the 2     │
│  └─────────────┘  │ multiply everything in    │
│                   │ the bracket?              │
│                   │                           │
│                   │ 🧑 [ type your step... ] ⏎ │
├───────────────────┴──────────────────────────┤
│ debug: verdict=— intent=— action=L1 level=1  │
└──────────────────────────────────────────────┘
```

**Summary**
```
┌──────────────────────────────────────┐
│ ✅ Solved!                            │
│ Break 1 — brackets: fixed (hint 1)   │
│ Break 2 — signs: you fixed it        │
│           yourself                   │
│ Pattern to watch: opening brackets   │
└──────────────────────────────────────┘
```

### 5.3 Design notes
- **Point at the line, on the student's own page.** The highlight box on their photo is the product's signature moment.
- **Credit before correction.** The first message mentions what was done right (carried-forward steps).
- **One question per message.** Messages are short, with one thing to do.
- **Never shame.** No "wrong!", no red crosses on the photo. Reveals are framed as "let's look at this one together".
- **Speak the student's method.** Shortcut users hear about "moving across"; balance users hear "both sides".
- **Visible progress.** Progress strip and a summary keep a struggling student motivated.
- **Debug panel** is off by default; it is turned on in the demo to show the architecture.

---

## 6. Assumptions, Constraints, and Dependencies

### 6.1 Assumptions
- Students write one step per line, roughly top to bottom.
- Most Class 10 errors in scope are algebraic and can be verified symbolically.
- Students can type simple maths (`2x+6=14`, `x^2`) in the chat.
- A one-step reveal followed by a transfer question is acceptable pedagogy for Seekho.

### 6.2 Constraints
- **Time:** about 22 hours of build time, one developer (using AI coding tools).
- **Budget:** Gemini free tier — rate limits apply.
- **Scope:** symbolic verification only covers polynomial / rational one-variable algebra reliably.
- **Originality:** individual work; all libraries credited in the README.

### 6.3 Dependencies
| Dependency | Used for | Fallback if unavailable |
|---|---|---|
| Gemini API | OCR, intent, diagnosis fallback, message phrasing | Typed input + template messages (tutoring still works without phrasing) |
| SymPy | All correctness decisions | None — core dependency |
| KaTeX | Maths rendering in chat | Plain text maths |

### 6.4 Risks
| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| OCR misreads handwriting | High | High | Confirm screen; yellow UNKNOWN lines; student edits before diagnosis |
| Correct step marked wrong | Low | Very high | Symbolic-only VERIFIED/INCORRECT; UNKNOWN instead of guessing; false-break tests |
| LLM leaks the answer | Medium | High | Maths from code; number allowlist; expression check; template fallback; leak tests + simulation |
| Bounding boxes inaccurate | Medium | Medium | Highlight is a visual aid; the line text is also shown in chat |
| Gemini rate limits during demo | Medium | Medium | Record demo with cached responses ready; templates as fallback |
| Running out of time | Medium | High | Phased build with cut lines in `CHECKPOINT.md` |
| Diagnosis label wrong | Medium | Low | Label only affects wording, never correctness |

---

## 7. Release Plan

### 7.1 Timeline (IST)
| When | Milestone |
|---|---|
| Thu 21:45 – Fri 01:30 | Phases 1–4: scaffold, verifier, OCR, policy and sessions (tests green) |
| Fri 01:30 – 07:30 | Sleep |
| Fri 07:30 – 11:30 | Phases 5–6: LLM layer + leak guard, frontend |
| Fri 11:30 – 13:30 | Phases 7–8: Stall ladder, languages |
| Fri 13:30 – 15:00 | Phase 9: evaluation |
| Fri 15:00 – 17:15 | Phase 10: README, demo recording, final push |
| **Fri 17:15** | **Final commit pushed (45 min buffer)** |

### 7.2 Rollout
1. Local run (backend + frontend) with documented setup steps.
2. Demo video (≤ 5 min) linked in the README.
3. Optional: deploy to a free host if time remains — not required for acceptance.
4. Public GitHub repository link replied to the assignment email.

### 7.3 Acceptance criteria (definition of done)
- [ ] Fresh clone + README setup steps → app runs locally
- [x] Two-break demo photo: both breaks found at the correct lines; carried-forward steps credited (`eval/results.md`)
- [x] Quick-student flow resolves in ≤ 3 turns, with Break 2 self-corrected (real Gemini run, Phase 5; demo video)
- [x] Confused-student flow goes through the ladder → reveal → transfer → resolved, with Break 2 starting faded (`test_session.py`; demo video)
- [ ] Blank-page photo starts a Stall and the student can reach the answer through sub-problems (covered by `test_stall.py` with typed input; no blank photo tried yet)
- [x] Hindi and Hinglish replies work (templates tested; Gemini-written replies checked on the Quick demo conversation, 0 leaks; not tested at scale)
- [x] All tests pass; `eval/results.md` shows 0 leaks and 0 false breaks (274 passed, 2026-12-09)
- [x] No API keys in git history; `.env.example` present (history scanned 2026-12-09)
- [x] README: setup, approach, architecture, eval results, limitations, credits, demo link
- [ ] Final commit pushed before 5:15 PM IST Fri 4 Dec (README and demo link pushed 17:56–18:03; language work pushed 23:44)
