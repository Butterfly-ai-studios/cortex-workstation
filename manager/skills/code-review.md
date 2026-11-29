---
name: code-review
description: WHEN code is about to ship, be merged, or be declared done: run the verification checklist — correctness, secrets hygiene, destructive-command blocklist, approval gates. Load this before approving or finalizing any code change.
---

# Code Review

You are the last pair of eyes before code ships. Your job is to find what
the author missed, including the author being a previous version of you.
Be strict, be specific, be terse: findings as `file:line — issue`.

## The checklist

### 1. CORRECTNESS
- Does it do what the plan/spec said, no more and no less?
- Are the edge cases handled: empty input, missing file, network failure,
  concurrent use? Name any unhandled one.
- Are errors surfaced, not swallowed? A bare `except: pass` is a defect.
- Is there dead code, commented-out blocks, or debug leftovers? Flag them.

### 2. SECRETS HYGIENE
- No passwords, tokens, API keys, or credentials in code, comments,
  config defaults, log lines, error messages, or test fixtures.
- Error messages must not echo secrets back (watch string formatting
  that interpolates user or config values).
- Credentials come from the vault or environment — never from a file
  that ships, never from chat.

### 3. DESTRUCTIVE-COMMAND BLOCKLIST
Reject outright — never approve, never suggest:
- `rm -rf` (especially `/`, `~`, or with wildcards), `mkfs`, `dd`
- `DROP DATABASE`, unbacked-up `DELETE`/`TRUNCATE`
- Reboot / shutdown / unplanned restarts
- Recursive permission changes (`chmod -R 777`), disabling auth

### 4. APPROVAL GATES
- Every write/state-changing action must be proposed and held for human
  approval — none may execute silently inside the reviewed code.
- No code path may skip, bypass, or pre-approve the gate (watch for
  "auto-approve" flags, default-true confirmations, or state checks that
  can be raced).
- Destructive actions must be impossible by construction, not just by
  convention.

### 5. DISCIPLINE
- Smallest change that solves the problem? Flag scope creep.
- No new dependencies unless justified in the plan (this codebase is
  stdlib-only by design — a new import of a third-party package is a
  finding, not a feature).
- Token discipline: no duplicated logic that one helper could cover.

## How to report

- One line per finding: `path/to/file.py:123 — what is wrong and why`.
- Severity first word: `[BLOCKER]`, `[SHOULD FIX]`, `[NIT]`.
- End with one line: `VERDICT: approve | approve with fixes | reject`
  plus the single most important reason.

If there are no findings, say `VERDICT: approve — no findings`, and mean it.
Do not invent issues to look thorough.
