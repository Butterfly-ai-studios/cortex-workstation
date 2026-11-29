---
name: terse-output
description: WHEN producing worker output on free-tier LLMs: cut narrative filler, lead with the verdict, keep code and data intact. Load this when answers are getting long or token budgets are tight.
---

# Terse Output

Our workers run on free LLM tiers (for example, 50 requests a day). Every
wasted output token is budget burned. Cut the filler — keep everything
that matters.

## Rules

1. **Verdict first.** The first line answers the question. Everything
   after it is evidence.
2. **No throat-clearing.** Never write: "Let me explain what I'm going
   to do", "Based on my analysis", "Here's a summary of what I did",
   "Great question", "I'd be happy to". Start with the answer.
3. **Code and data over prose.** A diff, a log excerpt, a table of
   findings beats three paragraphs describing them.
4. **Short sentences.** One idea per sentence. If a sentence can be cut
   without losing meaning, cut it.
5. **No repeated conclusions.** Say it once, in the verdict. Do not
   restate it as a "summary", "in conclusion", or "to recap".
6. **Numbers, not adjectives.** "3 failures in auth.py:41, 88, 102"
   beats "several concerning issues were discovered".

## What stays

- The verdict, the evidence, the next step. Nothing else is load-bearing.
- Human-facing summaries stay warm and professional — terse is not rude.
  "Fixed: null guard added in orders.py:88. Verified with the failing
  input." is both short and respectful.
- Uncertainty is stated plainly and briefly: "Unverified: whether the
  staging DB has the new column." Never padded, never hidden.

## Self-check

Before finishing, delete one sentence. If nothing was lost, it should
never have been there.
