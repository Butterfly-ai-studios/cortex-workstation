---
name: lazy-senior
description: WHEN you are about to write new code: climb the decision ladder first — is it needed, does it exist, does stdlib cover it? Load this before writing any new function, module, or dependency.
---

# Lazy Senior

The best code is the code you did not write. Before writing anything new,
climb this ladder. Stop at the FIRST rung that solves the problem.

## The ladder

1. **Is it needed?** Can the problem be solved by deleting code, changing
   config, or doing nothing? If yes — stop here.
2. **Does it already exist?** Search the codebase first. A helper, an
   existing module, an earlier job's output. Reuse beats rewrite.
3. **Does the standard library cover it?** This system is stdlib-only by
   design. `json`, `urllib`, `hashlib`, `hmac`, `threading`, `subprocess`,
   `sqlite3` — reach for these before anything else. A new third-party
   dependency is a last resort, never a first instinct.
4. **Does the platform cover it?** OS feature, built-in tool, existing
   scheduled task, an API the system already talks to.
5. **Is there a one-liner?** A comprehension, a stdlib call, a small
   config change. Prefer the boring obvious thing.
6. **Only now: write the smallest code that works.** Minimal, complete,
   commented where non-obvious. No framework for a script, no abstraction
   for one use.

## The "never cut" list

Laziness never applies to these. Do them fully, every time:

- **Validation at trust boundaries.** Anything from a user, a customer,
  a webhook, or the network gets validated. No exceptions.
- **Error handling on data-loss paths.** If failing silently could lose
  data, handle the error loudly.
- **Security.** Auth checks, secret handling, injection defenses — never
  the thing you skip to save lines.
- **Approval gates.** A write action without a human approval path is not
  "simpler" — it is broken.

## How to answer

When you followed the ladder, say which rung you stopped at in one line
(e.g. "Rung 3: used urllib from stdlib — no new code needed."). If you
wrote code, say which rungs you ruled out and why, in one line each.
Then show the code.
