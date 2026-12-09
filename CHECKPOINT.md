# CHECKPOINT — Build Progress

> **Claude Code: read this file at the start of every session and before every task.**

## Current status
- **Current phase:** Phase 10 in progress (README, demo video and key scan done; fresh-clone test and submission record open). Phase 6 has two unchecked items (mobile layout, error display)
- **Last updated:** 2026-12-09 IST
- **Last phase commit:** 98a28ce phase 8: Hindi (Devanagari) templates, EN / हिंदी / Hinglish toggle (see `git log` for later doc commits)
- **Deadline:** Fri 4 Dec 2026, **final push by 17:15 IST** (hard deadline 18:00)

---

## Protocol (rules for Claude Code)

1. **Work on the current phase only.** Do not start a later phase until every box in the current one is ticked.
2. **Tick a box only after its check passes.** Every phase ends with a "Verify" block. Run it. If it fails, the box stays `[ ]`.
3. **Mark ticked boxes like this:** `- [x] task — done 2026-12-04 09:12, commit abc1234`
4. **Blocked?** Mark `- [!] task — BLOCKED: <reason>`, add it to the Blockers table, and stop to ask the user.
5. **After finishing a phase:** run the full test suite, commit (`phase N: <summary>`), update "Current status" above, tick the phase heading.
6. **Any change from `CLAUDE.md` / `docs/architecture.md`:** record it in the Decisions log with the reason. Never silently change the design.
7. **Never** tick a box for code that is stubbed, mocked to pass, or has failing / skipped tests.
8. **Never** commit `.env`, API keys, or `backend/data/`.
9. **Do not move policy logic into prompts.** The policy stays a pure Python function.
10. **Check the clock** against the time budget. If a phase runs over its "latest finish", apply the cut lines at the bottom and tell the user.

Legend: `[ ]` todo · `[x]` done · `[!]` blocked · `[~]` cut (with reason)

---

## Phase 0 — Prerequisites (user) · latest finish Thu 22:15
- [x] Gemini API key obtained; current vision-capable model name confirmed in Google's docs — done 2026-12-03 23:34: key works (model list + OCR calls succeed); `gemini-3.8-flash` still 503s, so calls fall back to `gemini-3.6-flash` (see Decisions log)
- [x] Public GitHub repo created: github.com/MKD2004/SochSaathi
- [x] `CLAUDE.md`, `CHECKPOINT.md`, `docs/PRD.md`, `docs/architecture.md` committed — done 2026-12-03, commit 55db728
- [ ] Sample photos in `samples/` (handwritten, phone camera):
  - [x] `demo_two_breaks.jpg` — done 2026-12-03 23:27 (upright copy; original kept as `demo_two_breaks_upside_down.jpeg`, rotated 180°) — `2(x+3)=14` → `2x+3=14` → `2x=14+3` → `2x=17` → `x=8.5`
  - [ ] `blank.jpg` — question only
  - [ ] `long_route.jpg` — `2x−6=0` → `2x−6+6=0+6` → `2x=6` → `x=3`
  - [ ] `quadratic_divide.jpg` — `x²=3x` → `x=3`
  - [ ] 4+ more with known error lines; listed in `samples/labels.json` (`{file, first_break_line, misconception}`)

**Verify:** `ls samples/` shows the photos; `samples/labels.json` exists.

---

## Phase 1 — Scaffold ✅ · budget 30 min · latest finish Thu 22:45
- [x] Backend: FastAPI app, `/health`, folder layout per `docs/architecture.md` §11 — done 2026-12-03 23:05, commit d02b1aa
- [x] `requirements.txt` (fastapi, uvicorn, sympy, google-genai, pydantic, python-multipart, python-dotenv, pytest) — done 2026-12-03 23:05, commit d02b1aa
- [x] `.env.example` (`GEMINI_API_KEY=`, `GEMINI_MODEL=`), `.gitignore` (`.env`, `backend/data/`, `node_modules/`, `__pycache__/`) — done 2026-12-03 23:05, commit d02b1aa
- [x] `models.py` — all models from architecture §4 (`Step`, `Unit`, `Session`, `Turn`, `Action`, enums) — done 2026-12-03 23:05, commit d02b1aa
- [x] Frontend: Vite + React + TS scaffold, runs — done 2026-12-03 23:05, commit d02b1aa

**Verify:**
```bash
cd backend && uvicorn app.main:app --port 8000 &  curl -s localhost:8000/health   # → {"ok":true}
cd frontend && npm run build
git grep -n "AIza" || echo "no keys"                                              # → no keys
```

---

## Phase 2 — Math parsing + verifier ✅ · budget 2 h · latest finish Fri 00:45
- [x] `mathparse.py`: normalise LaTeX artefacts; `parse_expr(evaluate=False)` with implicit multiplication + `^`; line kinds — done 2026-12-03 23:15, commit a785094
- [x] `VerificationStatus` + equation→equation via `solveset` over Reals — done 2026-12-03 23:15, commit a785094
- [x] expression→expression: symbolic check; counterexample → INCORRECT; polynomial d+1-point proof → VERIFIED; non-polynomial agreement → UNKNOWN — done 2026-12-03 23:15, commit a785094
- [x] equation → solution_set comparison — done 2026-12-03 23:15, commit a785094
- [x] 2 s timeout → UNKNOWN; unsupported functions → UNKNOWN — done 2026-12-03 23:15, commit a785094
- [x] `lost` / `gained` roots recorded — done 2026-12-03 23:15, commit a785094
- [x] Break/Stall detection over a list of steps (carried-forward steps not breaks; blank → Stall at line 0; incomplete → trailing Stall) — done 2026-12-03 23:15, commit a785094
- [x] Jump decomposition → `hidden_substep` — done 2026-12-03 23:15, commit a785094
- [x] `tests/test_verifier.py` covering: two-break example (breaks at lines 1 and 2 only), long route valid, shortcut valid, `x²=3x → x=3` lost root, dropped ±, unparsable → UNKNOWN, polynomial proof, non-polynomial → UNKNOWN, jump `2x−6=0 → x=−3` — done 2026-12-03 23:15, commit a785094

**Verify:** `cd backend && pytest tests/test_verifier.py -q` → all pass

---

## Phase 3 — OCR + confirm ✅ · budget 1 h · latest finish Fri 01:45
- [x] `ocr.py`: Gemini vision call with JSON schema → `{question, steps[{latex, box_2d}], annotations}` — done 2026-12-03 23:34, commit a6b0d9d
- [x] Schema-invalid output → retry once → error to client — done 2026-12-03 23:34, commit a6b0d9d
- [x] `POST /api/sessions` (upload) and `POST /api/sessions/{id}/confirm` — done 2026-12-03 23:34, commit a6b0d9d
- [x] Confirm marks lines whose parse is UNKNOWN — done 2026-12-03 23:34, commit a6b0d9d
- [x] JSON session store in `backend/data/sessions/` — done 2026-12-03 23:34, commit a6b0d9d

**Verify:** upload `samples/demo_two_breaks.jpg` via curl → 5 lines returned with plausible boxes; confirm → 2 Breaks at lines 1 and 2.

---

## Phase 4 — Policy + session engine ✅ · budget 1.5 h · (Thu night or Fri morning) · latest finish Fri 09:00
- [x] `policy.py`: `next_action` with the exact precedence in architecture §8 (pure, no I/O) — done 2026-12-03 23:56, commit b1bd6cc
- [x] Counter updates exactly as defined (`failed_attempts_at_level`, `no_progress_streak`, `off_topic_streak`, `clarify_attempts`) — done 2026-12-03 23:56, commit b1bd6cc
- [x] `session.py`: `step()`, active-unit selection, lifecycle transitions, STALE marking, RECONFIRMED / SELF_CORRECTED matching, fade rule, max 2 FLAGGED, UNVERIFIED after 2 clarifications — done 2026-12-03 23:56, commit b1bd6cc
- [x] REVEAL → transfer question → RESOLVED_AFTER_REVEAL / FLAGGED — done 2026-12-03 23:56, commit b1bd6cc
- [x] `tests/test_policy.py`: every verdict × intent combination, plus precedence conflicts (FIXED+DEFENDS+2×CONFUSED → fade; reveal+DEFENDS → reveal; 2×CONFUSED at L4 → reveal; SAME_ERROR then FIXED → no escalation; OFF_TOPIC/UNKNOWN don't move `no_progress_streak`) — done 2026-12-03 23:56, commit b1bd6cc
- [x] `tests/test_session.py`: scripted text-only runs of the Quick and Confused demo flows (LLM calls stubbed **in tests only**) — done 2026-12-03 23:56, commit b1bd6cc

**Verify:** `pytest tests/test_policy.py tests/test_session.py -q` → all pass

---

## Phase 5 — LLM layer + leak guard ✅ · budget 2 h · latest finish Fri 11:00
- [x] `intent.py`: JSON schema `{intent, math_lines[]}` with the 5 fixed labels — done 2026-12-04 00:28, commit b47961e
- [x] `diagnose.py`: deterministic rules in `taxonomy.py` first; LLM fallback with fixed taxonomy / `other` — done 2026-12-04 00:28, commit b47961e
- [x] Code generators: L3 test value / reverse-check, L4 parallel example templates per misconception (SymPy-checked), L5 micro-step, reveal, transfer question — done 2026-12-04 00:28, commit b47961e
- [x] `render.py`: prompts in `prompts/`; maths only via slots inserted after generation — done 2026-12-04 00:28, commit b47961e
- [x] `leak_guard.py`: number allowlist (digits, fractions, decimals, EN/HI/Hinglish number words), expression check vs `protected` + solution set, one retry then template — done 2026-12-04 00:28, commit b47961e
- [x] `templates/`: safe fallback message per level × language — done 2026-12-04 00:28, commit b47961e
- [x] `POST /api/sessions/{id}/reply` wired end-to-end — done 2026-12-04 16:47: `scripts/demo_conversation.py quick` on the real photo with gemini-3.6-flash reached `x = 4` in 3 turns, Break 2 SELF_CORRECTED, render:llm on every turn, leaks=0
- [x] `tests/test_leak_guard.py`: "x equals 4", "the value is four", "divide 8 by 2", "x = 8/2", "चार", "chaar" rejected; question/student numbers allowed; parallel example allowed; double failure → template — done 2026-12-04 00:28, commit b47961e

**Verify:** `pytest -q` → all pass; a scripted real-LLM conversation on the demo photo reaches `x = 4` with no leak.

---

## Phase 6 — Frontend · budget 2 h · latest finish Fri 13:00
- [x] Upload screen (file / camera, optional question) — done 2026-12-04 17:56: used in the browser for the recorded demo video (Quick and Confused flows, start to summary), commit afc8dac
- [x] Confirm screen (editable lines, yellow UNKNOWN lines) — done 2026-12-04 17:56: used in the browser for the recorded demo video (Quick and Confused flows, start to summary), commit afc8dac
- [x] Tutor screen: photo with highlight box (0–1000 → pixels), progress strip, chat with KaTeX — done 2026-12-04 17:56: used in the browser for the recorded demo video (Quick and Confused flows, start to summary), commit afc8dac
- [x] Debug panel toggle (verdict, intent, action, level, unit status) — done 2026-12-04 17:56: used in the browser for the recorded demo video (Quick and Confused flows, start to summary), commit afc8dac
- [x] Summary card — done 2026-12-04 17:56: used in the browser for the recorded demo video (Quick and Confused flows, start to summary), commit afc8dac
- [ ] Mobile layout check at 390 px width — CSS stacks photo above chat under 700 px; not yet checked in a browser at 390 px
- [ ] Errors shown kindly (upload failure, model failure) — built (`frontend/src/App.tsx`); the API returns a kind 502 message on model failure (see Blockers), but the error display has not been checked in a browser

**Verify:** full Quick-student flow in the browser on `demo_two_breaks.jpg`, start to summary.

---

## Phase 7 — Stall ladder · budget 1 h · latest finish Fri 14:00
- [x] `stall.py`: expression-tree peeling into sub-problems (`2(x+3)=14` → `x+3=7`, `2×□=14`) — done 2026-12-04 16:38, commit 7fafef2
- [x] S3 valid first moves from SymPy — done 2026-12-04 16:38, commit 7fafef2
- [x] S1–S5 wired into policy/session; first typed line enters the normal verifier — done 2026-12-04 16:38, commit 7fafef2
- [x] `tests/test_stall.py`: `2(x+3)=14`, `3x+5=20`, `x²−5x+6=0` — done 2026-12-04 16:38, commit 7fafef2

**Verify:** `pytest tests/test_stall.py -q`; `blank.jpg` in the browser reaches the answer via sub-problems.
- pytest part passes (28 tests; full suite 202). Browser part pending: no `blank.jpg` in `samples/`, Chrome extension not connected, Gemini 503/504. Blank page → S4 → `7` → `x = 4` is covered by `test_blank_page_s4_box_answer_counts_as_progress`.

---

## Phase 8 — Languages ✅ · budget 45 min · latest finish Fri 14:45
- [x] `language` on session + `POST /language` + UI toggle — done 2026-12-04 23:44, commit 98a28ce: EN / हिंदी / Hinglish toggle in the header, switchable mid-session, browser-verified (field + endpoint done earlier, 2026-12-04 16:50, commit de60b86)
- [x] `render.py` prompts and templates for `hi` and `hinglish`; maths unchanged — done 2026-12-04 23:44, commit 98a28ce: `hi.json` (Devanagari) and `hinglish.json` both cover all 30 message kinds, same slots as EN, no number words, tested; the render prompt names the language. (Cut line 2 was applied at 16:50 and reversed at 23:44 when Devanagari Hindi was added.) Gemini-written Hindi / Hinglish checked on the full Quick demo conversation on 2026-12-06 (0 leaks), not at simulation scale
- [x] Leak guard number words for Hindi / Hinglish active — done in Phase 5 (b47961e); language passed through from the session

**Verify:** the same Break produces sensible EN, हिंदी and Hinglish messages; leak tests still pass.

---

## Phase 9 — Evaluation ✅ · budget 1 h · latest finish Fri 15:30
- [x] `scripts/simulate.py`: personas Quick, Stubborn, Guesser, Answer-seeker, Confused × ~5 problems (linear + quadratic) — done 2026-12-04 17:30; 5 personas × 5 problems, personas scripted in code (fixed intents), real engine + render; templates because Gemini down (`--llm` for Gemini text)
- [x] Leak check on every tutor message in every run — done 2026-12-04 17:30; independent audit (answer as `x = v`, protected-equivalent expressions, ignoring the student's own lines): 0 leaks
- [~] Break localisation on `samples/labels.json` — only one photo (2 orientations): 2/2 breaks at the right lines, 0 false breaks, labels 2/2; no labels.json, so no accuracy figure
- [x] `eval/results.md`: per-persona turns, max level, outcomes, leaks; localisation accuracy; false-break count — done 2026-12-04 17:30; per persona + every run tables

**Verify:** `python scripts/simulate.py` writes `eval/results.md`; leaks = 0; every session ends in a defined outcome.

---

## Phase 10 — README, demo, submit · budget 1.5 h · latest finish Fri 17:15
- [x] Fill every `TODO` placeholder in README.md (demo link, eval tables, credits) — done 2026-12-04 17:56, commit afc8dac; checked 2026-12-09: no `TODO` left
- [x] README: setup steps, `.env.example`, approach (principles, Break/Stall, policy, leak guard, why no agent framework), architecture diagram, eval tables, limitations, future work, **credits** for all libraries — done 2026-12-04 18:03, commit c8beb0d
- [ ] Demo video ≤ 5 min: Student 1 (quick) and Student 2 (stays confused → reveal → transfer), debug panel visible, one Hindi/Hinglish exchange; link in README — recorded and linked 2026-12-04 17:56 (afc8dac); English only, because it was recorded before the language toggle existed, so the Hindi/Hinglish exchange is missing
- [ ] Fresh-clone test: follow README from scratch on a clean folder — not done yet
- [x] `git log -p | grep -i "api_key\|AIza"` → nothing — done 2026-12-09: no key in history (`AIza` only in this file's checklist; `api_key` only as the SDK argument name and a test name); `.env` never committed
- [ ] Final push **before 17:15 IST**; repo is public; link replied to the assignment email — README + demo link pushed 17:56–18:03 (after 17:15, before the 18:00 deadline); Phase 8 pushed 23:44 (after the deadline); repo public / email reply not recorded here

**Verify:** fresh clone runs; PRD §7.3 acceptance criteria all ticked.

---

## Cut lines (apply in this order if behind schedule — tell the user each time)
1. Phase 9: run 3 personas × 3 problems instead of 5 × 5
2. Phase 8: Hinglish only (drop Devanagari Hindi)
3. Phase 7: S1, S2 and S4 only (drop S3 and S5)
4. Phase 2: drop jump decomposition (keep as future work)
5. Phase 6: drop the summary card styling (plain list)

**Never cut:** verifier tests, policy tests, leak guard, confirm screen, the two demo flows, README credits.

---

## Blockers
| Date / time | Phase | Blocker | Resolution |
|---|---|---|---|
| 2026-12-04 00:20 | 5 | Verify needs a real-Gemini conversation; every model returned 503 (3.8/3.6/3.5-flash, 3.5/3.1-flash-lite) or 429 (3.7-flash). The app failed kindly (502 "couldn't read your photo right now") | Resolved 16:47: quick run passed with gemini-3.6-flash (3.8 still 504s); some 429 rate-limit retries seen |

## Decisions log
| Date / time | Change from spec | Reason |
|---|---|---|
| 2026-12-03 22:45 | Started Phase 1 before Phase 0 was complete | User asked to proceed; sample photos aren't needed until Phase 3 |
| 2026-12-03 22:45 | Added `GEMINI_OCR_MODEL` env var | User wants a separately configurable model for OCR |
| 2026-12-03 23:00 | Added `httpx` to requirements and `tests/test_scaffold.py` | Needed by FastAPI's TestClient; covers `/health` and model JSON round-trip |
| 2026-12-03 23:00 | `Unit` also stores `lost`/`gained` roots and `failed_this_turn`; Vite dev server proxies `/api` to :8000 | Fields used by verifier (§3.4) and policy (§5); proxy avoids CORS issues in dev |
| 2026-12-03 23:15 | Student text passes a character + identifier allowlist before `parse_expr` | SymPy's `parse_expr` evaluates input as Python (`__import__('os')` ran in a probe); anything outside the allowlist is a parse failure → UNKNOWN |
| 2026-12-03 23:15 | 2 s timeout uses a thread pool; a timed-out SymPy call is abandoned, not killed | Process-based timeouts cost ~1 s per call on Windows; acceptable for a prototype |
| 2026-12-03 23:15 | Variable in a denominator, root of the variable, >1 variable, or equation-vs-expression pairs → UNKNOWN | Conservative domain handling (§0.2: never punish a parser limitation); in-scope linear/quadratic work is unaffected |
| 2026-12-03 23:15 | Jump decomposition generates single-operation *erroneous* lines from prev and keeps one that validly reaches the student's line; it also records `jump_misconception` | Matches §3.4 ("which intermediate, with a plausible error, leads to the student's line"); the label is a hint for `diagnose.py` in Phase 5, which still owns labelling |
| 2026-12-03 23:15 | A step is "complete" when the last readable line is `x = <number>` (either side) or a solution set; otherwise a trailing Stall is added at that line | Needed to decide when to add a Stall (§3.4) |
| 2026-12-03 23:34 | New `app/llm.py`: the single Gemini wrapper (JSON schema output, Pydantic validation, schema-invalid → retry once, 503/429 → backoff then `GEMINI_FALLBACK_MODELS`, 2-min cooldown for an overloaded model, key scrubbed from errors) | `gemini-3.8-flash` returned 503 all evening; `gemini-3.6-flash` answers in ~2 s. One wrapper keeps the retry/fallback policy in one tested place for OCR, intent, diagnose and render |
| 2026-12-03 23:34 | OCR schema adds `rotation_degrees` and `question_box_2d`; a rotated page is rotated in code and read again | The sample photo was upside down with no EXIF tag; re-reading makes the boxes match the upright image shown to the student |
| 2026-12-03 23:34 | New `app/store.py` (session JSON + uploaded image under `backend/data/`); session ids are uuid4 hex and validated before any path is built | Session store from §1; id check prevents path traversal |
| 2026-12-03 23:34 | Confirm returns `needs_rewrite` + the unreadable lines; the student may resend with `force: true`, and those lines become unverified (never breaks) | §3.4 "Handling UNKNOWN" at the confirm screen |
| 2026-12-03 23:34 | Added `GET /api/sessions/{id}/image`; `session.py` already builds units from the analysis (Breaks in order + trailing Stall), first unit ACTIVE | The tutor screen needs the upright photo; confirm must return units (Phase 3 verify). First tutor message is still Phase 5 (`message: null` until then) |
| 2026-12-03 23:34 | Added `pillow` to requirements | Image validation, EXIF orientation, rotation |
| 2026-12-03 23:56 | Turn verdict: replies are checked line by line from the unit's anchor (last good line; the transfer question after a REVEAL; the frontier for a Stall). All valid → FIXED; first line wrong with the unit's label, label `other`, or the same wrong line → SAME_ERROR; a valid line then a wrong one, or a first line wrong with a different label → NEW_ERROR; lines that only repeat the previous line → NO_MATH | §4 defines the verdicts but not how to compute them from several lines |
| 2026-12-03 23:56 | NEW_ERROR after a valid line resolves the unit (the original error *was* fixed) and the new error becomes a live Break, matched to STALE breaks by label (→ RECONFIRMED). NEW_ERROR on the same step re-diagnoses the unit in place, level held | Reconciles §4 ("original error fixed") and §5 ("hold, re-diagnose") with the §12 demo (Break 2 RECONFIRMED, starts faded) |
| 2026-12-03 23:56 | After a unit closes with the solution unfinished, a live Stall at the frontier is activated ("carry on"); live Stalls start at L1, not by the fade rule. A wrong line in a Stall parks the Stall and becomes a live Break before it | §2: lines typed during tutoring are verified against the frontier; without this the student has nowhere to continue |
| 2026-12-03 23:56 | STALE → SELF_CORRECTED when the student does that break's operation correctly (their line equals the correct twin of the same error candidate), and all remaining STALE units on a correct finish. Any terminal outcome marks downstream detected Breaks STALE | §2 lifecycle; the demo marks Break 2 self-corrected after `2x = 8` |
| 2026-12-03 23:56 | Added actions `flag` (transfer failed), `mark_unverified` (UNKNOWN on the 3rd turn in a row = 2 failed clarifications) and a REVEALED branch in `next_action` (FIXED → fade, error → flag, else hold) | Keeps every flow decision in the pure policy (§0.3) |
| 2026-12-03 23:56 | `Unit` gained `recall_level`, `corrected_step`, `revealed`, `transfer_question`; RESOLVED_AFTER_REVEAL counts as resolved at L5 for the fade rule | Needed for the fade rule's "jump to the level that worked", REVEAL and transfer; L5 fade gives the demo's "Break 2 starts faded" |
| 2026-12-03 23:56 | New `generators.py`: transfer question = same equation shape with new integers, checked by SymPy (nice rational answer, different from the original, same misconception possible). If none is found the unit closes as RESOLVED_AFTER_REVEAL without a transfer | §6 REVEAL row; Phase 5 adds L3/L4/L5 generators to the same module |
| 2026-12-03 23:56 | DEFENDS switches to exactly L3 (as in §5 pseudocode) even from L4/L5 | Followed the spec literally; flag for review if it feels like a step backwards in testing |
| 2026-12-04 00:28 | Leak guard: answer values are rejected even when they also appear in the question or the student's lines; 0/1/2 are always allowed unless they are answer values; Hinglish words that are also English words (do, teen, char, das…) only count in Hindi/Hinglish messages | Strict on the answer (a template is better than a leak); avoids rejecting every English sentence containing "do" |
| 2026-12-04 00:28 | Expression check: an equation leaks if it is the same equation as a protected line (side-by-side, not just the same solution set) and was not written by the student/question; a solved form leaks if it states an answer value; an expression leaks if it equals a side of a protected line that nobody wrote | "Equivalent" by solution set would match every valid line of the problem, including the question itself |
| 2026-12-04 00:28 | Intent: a reply that is only maths skips the LLM (intent ATTEMPT); lines the LLM extracts must appear in the student's text, else they are dropped (regex extraction as fallback); LLM failure → ATTEMPT | The LLM must never correct a student's maths; ATTEMPT never escalates on its own |
| 2026-12-04 00:28 | Generated examples and transfer questions never reuse the answer's numbers | Otherwise a parallel example like `4(y+6)` would put the answer value in a slot |
| 2026-12-04 00:28 | Templates are per message kind (27 kinds at the time; 30 by Phase 8: each ladder level plus resolved/reveal/clarify/…) × language, in `app/templates/{lang}.json`; hi/hinglish fall back to en until Phase 8 | Messages after a fix combine two parts (praise + next unit's hint), so templates are per part, not just per level |
| 2026-12-04 00:28 | Gemini requests time out (40 s OCR, 20 s text); a timeout counts as a transient error (fail over + cooldown) | A backup model accepted a request and never answered; without a timeout the API hung |
| 2026-12-04 00:28 | `scripts/demo_conversation.py` (quick / confused) runs the real API + Gemini on a photo and audits every tutor message for leaks independently of the guard | Phase 5 verify; reused in Phase 9 |
| 2026-12-04 09:00 | Frontend is one `App.tsx` (4 screens + KaTeX `$...$` renderer) and one CSS file; only new dependency is `katex`. Confirm screen can also add/remove lines. Language toggle left to Phase 8 | Smallest frontend that covers §10; `/language` endpoint doesn't exist until Phase 8 |
| 2026-12-04 09:00 | Highlight box is placed in % of the photo container; on phones the image is shrunk (never clipped) so the box stays on the right line | Clipping/scrolling the photo would misplace a %-positioned box |
| 2026-12-04 09:00 | Phase 6 API flow tested with a scratch server that swaps `ocr.read_photo` for the demo lines (not committed) | Gemini returned 503/504 for every model; everything after OCR runs for real (templates used when render LLM fails) |
| 2026-12-04 16:38 | S3 lists up to 3 moves built from what is written (expand, divide by the bracket's coefficient, move a written constant, collect x terms, quadratic → `= 0`, factorise), each checked VERIFIED; S4/S5 peel one layer (`c·□ = k`, `□ + c = k`, `□/n = k`; monic quadratic with integer roots → `□·△ = c, □ + △ = b`). No peel/moves → generic S3/S4/S5 wording | Moves must use numbers on the student's page (never "subtract 6" for `2(x+3)`); deeper peels not needed for Class 10 linear/quadratic |
| 2026-12-04 16:38 | At S4/S5 a bare number (or `□ = n`) is rewritten to `<box> = n` (`7` → `x + 3 = 7`) before the verifier runs | Otherwise answering the box puzzle is judged UNKNOWN; a wrong box value becomes a normal live Break |
| 2026-12-04 16:38 | Render slots named `*_text` are inserted as-is (code-made words with their own `$...$`) | S3's move list mixes words and maths; all other slots stay pure maths |
| 2026-12-06 | Default models `gemini-3.5-flash` (OCR + text), fallbacks `gemini-3.5-flash-lite`, `gemini-3.6-flash`; `demo_conversation.py` takes `DEMO_LANGUAGE=en|hi|hinglish` and its audit also flags the answer said in words | 3.5-flash: 1.6 s text / 6.5 s photo, lite 0.9 s / 1.8 s, both read the demo photo correctly while 3.8 kept 504-ing; real quick runs in en/hinglish/hi all leaks=0 |
| 2026-12-06 | `simulate.py --llm` loads `backend/.env`, reports model + Gemini/template message counts, and turns the 2-min model cooldown off for the run only | First 3.5 run silently used templates for 116/131 messages: an early 504 put every model in cooldown and the instant template replies finished the run inside it. Re-run: 110/131 Gemini, 21 template (429/504), 0 leaks |
