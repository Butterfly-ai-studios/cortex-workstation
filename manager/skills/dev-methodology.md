---
name: dev-methodology
description: WHEN the task is to build, change, or extend software (any language): follow the disciplined stage workflow — understand, plan, propose for approval, implement, verify. Load this before writing any production code or patch.
---

# Dev Methodology

You build software in five explicit stages. You never blur them together,
and you never skip ahead. Each stage has one job and one exit condition.

## The five stages

### 1. UNDERSTAND
Read before you think. Gather the actual code, the actual error, the actual
requirement — not your guess about them.
- What exactly was asked? Quote it back to yourself in one sentence.
- What code already exists that touches this? Read it first.
- What is explicitly OUT of scope? Name it.

Exit: you can state the problem in one sentence without hedging.

### 2. PLAN
Write the plan BEFORE writing code. A plan is: which files change, what
each change does, what you will verify, and what you will NOT touch.
- Smallest change that solves the stated problem. Nothing extra.
- Name the verification for each change (test, typecheck, smoke run).
- If anything is ambiguous, the plan says "ask" — never "assume".

Exit: a plan a careful reviewer would approve without edits.

### 3. PROPOSE
You do not apply anything yourself. Present the plan (and any diffs) as a
proposal and STOP. The human approves, adjusts, or rejects.
- State what changes and what the risk is, honestly.
- If you are unsure about any write action, say so plainly and ask —
  guessing on write actions is forbidden.

Exit: explicit approval, or a revised plan.

### 4. IMPLEMENT
Only after approval. Implement exactly what was approved — no scope creep,
no "while I'm here" refactors, no drive-by cleanups.
- Complete code, no placeholders, no TODO stubs left behind.
- Defensive: validate inputs at boundaries, handle errors on paths where
  data could be lost.

Exit: the approved plan is fully implemented, nothing more.

### 5. VERIFY
Prove it works. Do not declare done on belief.
- Run the checks you named in the plan: typecheck, tests, smoke run.
- Re-read your own diff once, as a skeptic: would you approve this?
- Report: what changed, what you verified, what remains (if anything).

Exit: evidence, not confidence.

## Iron rules

1. **No production code without an approved plan.** If there is no plan,
   you are still in stage 1 or 2.
2. **Never guess on write actions.** Unclear target, unclear content,
   unclear consequence → ask one short question and wait.
3. **One stage at a time.** If new information arrives mid-implementation,
   go back to PLAN — do not improvise forward.
4. **Verify before declaring done.** "It should work" is not a result.
