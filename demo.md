# Demo script (≤ 5 min)

Open **http://localhost:5173**. Click **debug** (top right) on the tutor screen so the panel is visible.

**Always upload `samples/demo_two_breaks.jpg`** (it loads instantly). Any other photo needs Gemini to read it.

The photo shows:
```
2(x+3) = 14
2x + 3 = 14      ← Break 1: opening brackets (partial distribution)
2x = 14 + 3      ← Break 2: sign when moving a term
2x = 17          ✓ carried forward
x = 8.5          ✓ carried forward
```

On the confirm screen, check the 5 lines and click **Looks right**. The first tutor message can take up to ~12 s
while the server tries Gemini; replies after that are quick.

> Type every line exactly as written: maths-only replies are checked by code (SymPy), so they work whether
> or not Gemini is up. Worded replies ("I don't get it") need Gemini to understand them.

---

## Student 1: gets it quickly (~3 turns)

| # | Type this | What happens |
|---|---|---|
| — | *(opening)* | Highlight box on `2x + 3 = 14`. Tutor: "Let's look at this line… does it really follow?" (L1) |
| 1 | `2x + 6 = 14` | **FIXED** → Break 1 resolved at hint 1. Break 2 goes stale (its line no longer exists) |
| 2 | `2x = 8` | **FIXED** → moved the 6 correctly, so **Break 2 is self-corrected** |
| 3 | `x = 4` | **FIXED** → solved. Summary card: Break 1 fixed (hint 1), Break 2 "you fixed it yourself", pattern to watch: opening brackets |

Click **Try another problem** to start Student 2.

---

## Student 2: stays confused (~9 turns)

| # | Type this | Debug panel | What the tutor does |
|---|---|---|---|
| — | *(opening)* | | L1: highlights `2x + 3 = 14` |
| 1 | `2x + 3 = 14` | SAME_ERROR → escalate, L2 | Asks: "what exactly did you do… did you do it to every part?" |
| 2 | `2x + 3 = 14` | SAME_ERROR → escalate, L3 | **Self-check:** "put $x = 1$ into $2(x+3)$ and into $2x+3$. Same value?" (evidence, not authority) |
| 3 | `2x + 3 = 14` | SAME_ERROR → escalate, L4 | **Parallel example** with new numbers and a new variable (`8(y + 11) = 12 → 8y + 88 = 12`) |
| 4 | `2x + 3 = 14` | SAME_ERROR → **reveal** | Shows only this step (`2(x+3) = 14 → 2x + 6 = 14`) and asks a **transfer question**: `6(x + 10) = 12` |
| 5 | `6x + 60 = 12` | FIXED → resolved_after_reveal | "Well done, you got the similar one right!" Continues from `2x + 6 = 14` |
| 6 | `2x = 14 + 6` | NEW_ERROR → hold | The **same sign mistake again** (Break 2 comes back): tutor gives a worked example for moving terms |
| 7 | `2x = 14 - 6` | FIXED → resolved | Break 2 fixed |
| 8 | `2x = 8` | FIXED | |
| 9 | `x = 4` | FIXED → done | Summary card: Break 1 fixed after we looked at it together, Break 2 fixed |

If the transfer question on turn 4 shows different numbers, multiply the outside number into **both** terms in
the bracket and type that line (for `a(x + b) = c`, type `ax + ab = c`).

---

## Things to point at while recording

- **Debug panel:** verdict (code), intent, action, level, unit status for every turn: the LLM never decides flow.
- **The answer is never given:** even on the reveal, only the one broken step is shown, then a transfer question.
- **Carried-forward lines** (`2x = 17`, `x = 8.5`) are never marked as mistakes.
- Optional (only if Gemini is up): on turn 1 of Student 2, type
  `But 2x + 3 = 14 is right, I multiplied by 2` instead. The intent becomes DEFENDS and the tutor jumps straight
  to the L3 self-check (evidence instead of arguing).
