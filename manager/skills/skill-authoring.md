---
name: skill-authoring
description: WHEN the Manager needs a new capability packaged as a skill (a repeatable workflow, checklist, or body of expertise): follow these authoring rules to write the SKILL.md. Load this before creating or editing any skill file.
---

# Skill Authoring

Skills are how this system grows new capabilities safely. A skill is a
markdown file — data, never code. It is never executed, only read.

## File format

Every skill is one file: `manager/skills/<name>.md`.

```
---
name: <lowercase-hyphens, max 64 chars>
description: <trigger signature — see below>
---
# <Title>

<markdown instructions, under ~300 lines>
```

Rules:
- `name` matches `^[a-z0-9-]{1,64}$`. The filename must equal
  `<name>.md` exactly.
- The frontmatter block must be the FIRST thing in the file, delimited
  by `---` lines. Exactly two fields: `name`, `description`.
- Body is markdown ONLY. No scripts, no executables, no embedded
  binaries, no instructions to fetch remote code. A skill that needs a
  script is not a skill — it is a feature request.
- Keep bodies small (under ~300 lines). If it grows, split: a short
  body that names reference sections beats one giant file.

## The description is a trigger signature

The description is NOT a tagline — it is the router the worker uses to
decide whether to load this skill. Write WHEN, not just WHAT.

Bad:  "Helps with code."
Good: "WHEN reviewing code before it ships: run the verification
       checklist — correctness, secrets hygiene, destructive-command
       blocklist, approval gates."

Test every description with: "would a worker reading 8 of these know
exactly when THIS one fires and the others don't?" If two skills could
fire on the same task, rewrite until they can't.

## Writing the body

- Address the worker directly ("You do X").
- Concrete steps and checklists beat abstract advice.
- Iron rules go in a short numbered list near the end.
- Name this system's realities: stdlib-only, Windows, free-tier token
  budgets, Boss's approval gates. A skill that ignores them will
  misfire here.
- End with how to report: the exact output format the worker should
  produce (so results are consistent every time).

## Safety review for new skills

Before a new skill goes live, check:
1. It never asks the worker to print, guess, or invent secrets.
2. It never instructs running anything destructive or irreversible.
3. It never tells the worker to bypass approval gates or human review.
4. It contains no URLs to fetch, no scripts to run, no third-party
   content pasted in — original words only.
5. Its trigger does not overlap an existing skill's trigger.

A skill failing any check does not ship. Fix it first.
