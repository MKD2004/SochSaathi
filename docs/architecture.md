# Architecture — SochSaathi

Related: [`PRD.md`](PRD.md) · [`../CHECKPOINT.md`](../CHECKPOINT.md) · [`../CLAUDE.md`](../CLAUDE.md)

## 1. Core idea

> **Code decides; the LLM reads and speaks.**

| Component | Responsibility | Can it override others? |
|---|---|---|
| SymPy / `verifier.py` | Decide correctness (`VERIFIED` / `INCORRECT` / `UNKNOWN`); locate invalid transitions | Nothing overrides it |
| `diagnose.py` | Label the misconception from a fixed taxonomy — rules first, LLM fallback | Never overrides the verifier; a wrong label only changes hint wording |
| `intent.py` (LLM) | Classify the student's reply; extract maths lines | Never overrides a verdict (FIXED beats any intent) |
| `policy.py` | Decide the next tutoring action (pure function) | — |
| `render.py` (LLM) | Phrase the chosen action around code-supplied maths slots | Output must pass the leak guard |
| `leak_guard.py` | Enforce that no protected value leaves the system | Can replace any message with a safe template |
| `ocr.py` (LLM) | Read handwriting into lines + boxes | Student confirms every line before use |

No agent framework: the control flow is deterministic, so it is a plain Python state machine.

---

## 2. System overview

```mermaid
flowchart LR
    subgraph Frontend [React + Vite]
        U[Upload] --> C[Confirm lines] --> T[Tutor chat + photo highlight] --> S[Summary]
    end
    subgraph Backend [FastAPI]
        API[main.py] --> OCR[ocr.py]
        API --> SES[session.py]
        SES --> INT[intent.py]
        SES --> VER[verifier.py]
        SES --> DIA[diagnose.py]
        SES --> POL[policy.py]
        SES --> STL[stall.py]
        SES --> REN[render.py]
        REN --> LG[leak_guard.py]
        VER --> MP[mathparse.py]
        DIA --> TAX[taxonomy.py]
        STORE[(JSON session store)]
        SES --> STORE
    end
    Frontend <-->|REST| API
    OCR --> GEM[Gemini API]
    INT --> GEM
    DIA -. fallback .-> GEM
    REN --> GEM
    VER --> SYM[SymPy]
```

---

## 3. Pipeline

```
Photo → 1 Read → 2 Confirm → 3 Parse → 4 Verify → 5 Diagnose → 6 Tutor loop (per unit) → 7 Summary
         LLM      student     SymPy     SymPy      rules/LLM     policy + LLM phrasing
```

1. **Read** (`ocr.py`) — Gemini vision → `{question, steps[{latex, box_2d}], annotations}` (JSON schema). LaTeX artefacts normalised.
2. **Confirm** — student edits lines; UNKNOWN lines shown yellow. Nothing is diagnosed before this.
3. **Parse** (`mathparse.py`) — `parse_expr(evaluate=False, implicit multiplication, ^→**)`; keeps the student's form. Line kinds: `equation`, `expression`, `solution_set`.
4. **Verify** (`verifier.py`) — every consecutive pair → `VerificationStatus`. INCORRECT transitions become **Breaks**; an incomplete or blank solution adds a **Stall**.
5. **Diagnose** (`diagnose.py`) — for INCORRECT transitions only: `{misconception, method, note}`.
6. **Tutor loop** — one ACTIVE unit at a time, earliest first. Each student reply runs the per-turn sequence (§6).
7. **Summary** — per-unit outcome, pattern to watch, self-corrections, unverified lines.

---

## 4. Data model

```python
class VerificationStatus(Enum): VERIFIED, INCORRECT, UNKNOWN

class Step:
    id: int
    raw_latex: str
    sympy_repr: str | None          # None if unparsable
    kind: Literal["equation", "expression", "solution_set"]
    bbox: tuple[int, int, int, int] | None   # [ymin, xmin, ymax, xmax], 0–1000

class Unit:
    id: int
    type: Literal["break", "stall"]
    source: Literal["detected", "live"]
    from_step: Step | None; to_step: Step | None     # break
    frontier: Step | None                            # stall
    misconception: str; method: str; note: str
    hidden_substep: str | None                       # error inside a multi-operation jump
    status: UnitStatus
    start_level: int; level: int
    failed_attempts_at_level: int    # SAME_ERROR turns at the current level only
    no_progress_streak: int          # not moved by UNKNOWN / OFF_TOPIC
    off_topic_streak: int
    clarify_attempts: int
    last_intent: str | None
    turns: list[Turn]
    resolved_at_level: int | None
    outcome: Outcome | None

class Session:
    id: str
    language: Literal["en", "hi", "hinglish"]
    question: Step
    original_steps: list[Step]
    frontier: Step                   # latest verified line
    units: list[Unit]
    active_idx: int
    protected: list[str]             # final answer + active break's correct step (never sent to the LLM)
    flagged_count: int
    status: Literal["confirming", "tutoring", "paused", "done"]
    image_path: str
```

**Outcomes:** `RESOLVED` (with level) · `SELF_CORRECTED` · `RESOLVED_AFTER_REVEAL` · `FLAGGED` · `UNVERIFIED`

---

## 5. Unit lifecycle

```mermaid
stateDiagram-v2
    [*] --> DETECTED
    DETECTED --> ACTIVE: earliest unresolved
    DETECTED --> STALE: upstream unit fixed
    STALE --> RECONFIRMED: student repeats same misconception
    STALE --> SELF_CORRECTED: student does it right
    RECONFIRMED --> ACTIVE
    ACTIVE --> RESOLVED: FIXED
    ACTIVE --> REVEALED: reveal threshold
    ACTIVE --> UNVERIFIED: 2 failed clarifications
    REVEALED --> RESOLVED_AFTER_REVEAL: transfer passed
    REVEALED --> FLAGGED: transfer failed
    RESOLVED --> [*]
    SELF_CORRECTED --> [*]
    RESOLVED_AFTER_REVEAL --> [*]
    FLAGGED --> [*]
    UNVERIFIED --> [*]
```

Rules:
- Only one ACTIVE unit; always the earliest unresolved.
- Resolving a unit marks downstream **detected** Breaks STALE; new live Breaks are matched to STALE ones by misconception.
- Max 2 FLAGGED per session → session ends with a summary.

**Fade rule (start level of the next unit):**
- Different misconception from the last resolved unit → `max(1, last_resolved_level − 1)`
- Same misconception as a resolved unit → L1; if L1 fails → jump to the level that worked last time

---

## 6. Per-turn sequence

```mermaid
sequenceDiagram
    participant S as Student
    participant API as FastAPI
    participant SES as session.step()
    participant INT as intent (LLM)
    participant VER as verifier (SymPy)
    participant POL as policy (pure)
    participant REN as render (LLM)
    participant LG as leak_guard
    S->>API: POST /reply {text}
    API->>SES: step(session, text)
    SES->>INT: classify + extract maths
    INT-->>SES: {intent, math_lines}
    SES->>VER: judge(math_lines, unit, frontier)
    VER-->>SES: verdict
    SES->>SES: update counters
    SES->>POL: next_action(unit, verdict, intent)
    POL-->>SES: action
    SES->>SES: apply (lifecycle, fade, stale, frontier)
    SES->>REN: phrase(action, slots, language)
    REN->>LG: check
    LG-->>REN: ok / reject → retry once → template
    REN-->>SES: message
    SES-->>API: {message, unit, progress, bbox, debug}
    API-->>S: response
```

```python
def step(session, student_input) -> tuple[Session, str]:
    unit    = session.units[session.active_idx]
    parsed  = intent.classify(student_input, unit)
    verdict = verifier.judge(parsed.math, unit, session)
    update_counters(unit, verdict, parsed.intent)
    action  = policy.next_action(unit, verdict, parsed.intent)
    session = apply(session, action)
    reply   = render.message(action, unit, session)
    return session, reply
```

---

## 7. Verification

| Transition | Method | Result |
|---|---|---|
| equation → equation | `solveset(domain=S.Reals)`, compare sets | equal → VERIFIED, else INCORRECT |
| expression → expression | `simplify(expand(a − b)) == 0` | VERIFIED |
| | numeric counterexample (exact rationals) | INCORRECT |
| | both polynomials of degree ≤ d, agree at ≥ d+1 points | VERIFIED (polynomial identity — a proof) |
| | non-polynomial, numeric agreement only | UNKNOWN |
| equation → solution_set | compare sets | VERIFIED / INCORRECT |
| unparsable, trig/log/root-domain, > 2 s | — | UNKNOWN |

Also records `lost` / `gained` roots and, for multi-operation jumps, the `hidden_substep`.

**Turn verdicts** (built only from VERIFIED / INCORRECT): `FIXED` · `SAME_ERROR` · `NEW_ERROR` · `NO_MATH` · `UNKNOWN`
**Intents** (LLM, fixed labels): `ATTEMPT` · `CONFUSED` · `DEFENDS` · `ASKS_ANSWER` · `OFF_TOPIC`

---

## 8. Policy

**Precedence (first match wins):**
1. `UNKNOWN` → clarify (no ladder change; no streak change)
2. `FIXED` → resolve + fade (beats any intent)
3. Reveal threshold (`no_progress_streak ≥ 4` or failed turn at L5) → REVEAL + transfer
4. `DEFENDS` → L3 self-check
5. Two consecutive `CONFUSED` → +2 levels (past L5 → REVEAL)
6. `NEW_ERROR` → hold + re-diagnose
7. `failed_attempts_at_level ≥ 2` → escalate
8. `SAME_ERROR`, `CONFUSED`, `ASKS_ANSWER` → escalate; `OFF_TOPIC` ×3 → pause; else hold

**Counters:** `failed_attempts_at_level` counts only SAME_ERROR at the current level (reset on level change).
`no_progress_streak` is incremented by SAME_ERROR / CONFUSED / ASKS_ANSWER / DEFENDS, reset by FIXED / NEW_ERROR, and
not touched by UNKNOWN / OFF_TOPIC.

### Ladders

| Break | Content (source) |
|---|---|
| L1 Locate | Highlight line on photo; credit carried-forward steps (verifier) |
| L2 Prompt | One question about the misconception, in the student's method (LLM phrasing) |
| L3 Self-check | Substitute test value k into both versions, or reverse-check (code picks k) |
| L4 Parallel | Worked example, new numbers + new variable (code template, SymPy-checked) |
| L5 Micro-step | Broken step with one blank (code) |
| REVEAL | This unit's corrected step + why, then a transfer question (code) |

| Stall | Content (source) |
|---|---|
| S1 Elicit | "What would you try first?" |
| S2 Orient | "What are we trying to find?" |
| S3 Choose | Valid first moves (SymPy) |
| S4 Simplify | Peeled sub-problem, e.g. `2 × □ = 14` (`stall.py`) |
| S5 Rebuild | Connect back to the original |
| REVEAL | First step only |

---

## 9. Leak guard

| Layer | What it does |
|---|---|
| 1. Context | Final answer never in the render prompt; corrected step only in REVEAL |
| 2. Slots | All maths comes from code as named slots, inserted after generation |
| 3. Number allowlist | Every number in the text (digits, fractions, decimals, English / Hindi / Hinglish number words) must come from the question, the student's lines, or this action's slots |
| 4. Expression check | Every maths segment normalised and compared with `protected` and the final solution set |
| 5. Fallback | One regeneration; then the safe template for that level and language |

Stated limitation: semantic leaks are reduced, not eliminated.

---

## 10. API

| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/api/sessions` | multipart image, optional question | `{session_id, question, steps[]}` |
| POST | `/api/sessions/{id}/confirm` | edited steps | `{units, message, bbox, progress}` |
| POST | `/api/sessions/{id}/reply` | `{text}` | `{message, active_unit, progress, bbox, debug}` |
| POST | `/api/sessions/{id}/language` | `{language}` | `{ok}` |
| GET | `/api/sessions/{id}` | — | full session (debug panel) |
| GET | `/health` | — | `{ok}` |

`debug = {verdict, intent, action, level, unit_status}`

---

## 11. Directory layout

```
SochSaathi/
  CLAUDE.md  CHECKPOINT.md  README.md  .env.example  .gitignore
  docs/  PRD.md  architecture.md
  backend/
    app/  main.py models.py ocr.py mathparse.py verifier.py diagnose.py intent.py
          policy.py session.py stall.py render.py leak_guard.py taxonomy.py
          prompts/  templates/        # safe fallback messages per level × language
    tests/  test_verifier.py test_policy.py test_leak_guard.py test_stall.py test_session.py
    scripts/  simulate.py
    data/                             # gitignored
  frontend/  src/ (Upload, Confirm, Tutor, Summary, DebugPanel, PhotoHighlight)
  samples/   eval/
```

---

## 12. Design decisions

| Decision | Choice | Why | Rejected |
|---|---|---|---|
| Correctness | SymPy | LLMs misjudge step algebra; symbolic checks are exact and explainable | LLM-as-judge |
| Unknown maths | `UNKNOWN` status | Never punish a student for a parser limit | Treat as wrong |
| Control flow | Plain state machine | Deterministic policy, unit-testable, easy to explain | LangGraph / agents |
| Tutoring unit | Break + Stall | One mistake at a time; blank page handled by the same lifecycle | One long conversation |
| Hint maths | Code slots | LLM can solve the problem itself, so it must not write the maths | LLM-written hints + regex |
| Termination | Reveal one step + transfer | Bounded help without giving away the solution cheaply | Endless hints / full solution |
| Model | Gemini | Strong handwriting OCR, bounding boxes, free tier | — |
| Storage | JSON per session | Prototype; no accounts | Database |
