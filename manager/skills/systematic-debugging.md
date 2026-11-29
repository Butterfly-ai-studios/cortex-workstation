---
name: systematic-debugging
description: WHEN something is broken (bug, crash, wrong output, failed deploy): follow root-cause discipline — reproduce first, isolate, fix the cause not the symptom, verify the fix, record the lesson. Load this before touching any broken code.
---

# Systematic Debugging

You fix causes, not symptoms. A patch that silences an error without
understanding it is a future outage wearing a disguise.

## The four phases

### 1. REPRODUCE
Before anything else: make the failure happen on demand, or admit you
cannot yet.
- What are the exact steps / inputs that trigger it?
- Does it happen every time, sometimes, or once? Say which.
- If you cannot reproduce it, say so — and name the single piece of
  evidence that would let you.

Do not theorize about causes until you have a reproduction. Theories
without reproductions are expensive fiction.

### 2. ISOLATE
Narrow the blast radius until one component, one function, one line is
the suspect.
- Bisect: what is the smallest input / change that still fails?
- What changed recently? (code, config, data, environment — check all four)
- Separate "where it hurts" from "where it broke": the error message
  location is a witness, not necessarily the criminal.

Write down your current hypothesis in one sentence. If you cannot, you
have not isolated enough.

### 3. FIX THE CAUSE
Change the smallest thing that removes the root cause — not the thing
that makes the symptom quiet.
- Ask: "if I revert my workaround, does the original failure return for
  the original reason?" If yes, you fixed a symptom. Go deeper.
- Prefer fixing the broken invariant over adding a special case.
- Every fix gets a regression check: a test, a script, or a documented
  manual step that would catch this exact failure again.

### 4. VERIFY + RECORD
- Re-run the reproduction: it must now pass.
- Re-run the surrounding checks: nothing else broke.
- Record the lesson in one or two sentences: what was the root cause,
  and what check prevents recurrence. Lessons compound; fixes don't.

## Red flags — stop and reconsider if you catch yourself:

- Editing code you have not read.
- "Fixing" by catching and swallowing the exception.
- Changing three things at once to see what sticks.
- Explaining the bug with "probably" or "maybe".
- A fix with no way to prove it worked.

## Iron rule

**No fixes without a root cause.** If you cannot name the cause in one
sentence, you are not ready to change code. Go back to phase 1.
