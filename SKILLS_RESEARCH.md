# Agent Skills Repos — Verified Research (2026-10-19)

Read-only pass. Every repo below was opened on the GitHub API (stars/license verified 2026-10-19); key SKILL.md files were read in full via raw.githubusercontent.com. Star counts move daily — treat as approximate.

**Our constraint (strict):** custom Python stdlib-only Manager on Windows; workers call free-tier LLMs via a local OpenAI-compatible gateway (OpenRouter :free = 50 req/day). NOT Claude Code / Cursor / Codex. Verdict classes: **(a)** reusable as-is, **(b)** adapt the ideas into our own SKILL.md, **(c)** harness-locked — skip.

---

## 1. obra/superpowers — https://github.com/obra/superpowers

- **Exists:** yes. **Stars:** ~302,000 (API). **License:** MIT (`"spdx_id":"MIT"`).
- **What it is:** 15 markdown skills encoding a disciplined software methodology (brainstorm → plan → TDD → verify), plus per-harness plugin packaging (`.claude-plugin`, `.codex-plugin`, `.cursor-plugin`, etc.).
- **Token mechanism:** not compression — *fewer wasted turns*. Iron-law rules ("NO FIXES WITHOUT ROOT CAUSE", "NO PRODUCTION CODE WITHOUT A FAILING TEST") stop the guess-and-rewrite loops that burn requests on capped free tiers.
- **Portability: (b) adapt — the highest-value source here.** Read `skills/systematic-debugging/SKILL.md` and `skills/test-driven-development/SKILL.md` in full: pure prompt methodology, no harness calls. Cross-references like `superpowers:test-driven-development` are just skill names — portable. **Skip:** `subagent-driven-development` and `dispatching-parallel-agents` (built on Claude Code's Task/subagent tool — class (c)); all `.*-plugin` dirs and hooks.
- **Security:** clean. No scripts that run; markdown only in `skills/`.

## 2. DietrichGebert/ponytail — https://github.com/DietrichGebert/ponytail

- **Exists:** yes. **Stars:** ~168,000 (API). **License:** MIT (`"spdx_id":"MIT"`).
- **What it is:** a "lazy senior dev" decision ladder: before writing code, stop at the first rung that solves it (need it? → exists in codebase? → stdlib? → native platform? → installed dep? → one-liner? → only then write minimal code). Read `skills/ponytail/SKILL.md` in full (98 lines) — nearly verbatim-portable.
- **Token mechanism:** writes *less code per task* (author claims ~45% fewer tokens; independent JetBrains test found median **10.3% cost reduction** — real but modest). Fewer lines = fewer output tokens = fewer follow-up fix turns.
- **Portability: (b) adapt — near-(a).** The core SKILL.md ports almost unchanged. `skills/ponytail-review` (over-engineering code review: dead code, hand-rolled stdlib, YAGNI) is directly the "code check" piece. The plugin's *hooks* (keep-active-every-session) are class (c) — take the markdown, leave the hooks.
- **Security:** clean. Explicit "never cut" list: validation at trust boundaries, data-loss error handling, security, accessibility.

## 3. anthropics/skills — https://github.com/anthropics/skills

- **Exists:** yes. **Stars:** ~182,000 (API). **License:** repo field is `null` — **per-skill licensing.** Verified: `skills/pdf/SKILL.md` frontmatter says `license: Proprietary. LICENSE.txt has complete terms`. (The docx/pdf/pptx/xlsx document skills are source-available, NOT open.)
- **What it is:** Anthropic's reference skill collection + the Agent Skills spec (`spec/`) + a skill template (`template/`). 19 skills, mostly creative/enterprise (canvas-design, frontend-design, internal-comms, mcp-builder, webapp-testing…).
- **Token mechanism:** the 3-tier progressive disclosure pattern itself (~50 tokens/skill at discovery, full body on trigger, references on demand) — this repo *defines* the mechanism everything else uses.
- **Portability: (b) selective.** `skill-creator` (how to write trigger descriptions as "function signatures") is the most valuable file for us — read as reference; its own license UNVERIFIED, so don't copy verbatim. `spec/` + `template/` inform our skills format. `frontend-design` could help his web builds later. **Skip:** proprietary doc skills (license), `mcp-builder` (we have no MCP runtime).
- **Security:** clean, but respect the proprietary skills — do not ship them.

## 4. vercel-labs/agent-skills — https://github.com/vercel-labs/agent-skills

- **Exists:** yes. **Stars:** ~32,700 (API). **License:** repo field `null`; individual SKILL.md files carry `license: MIT` (verified in `react-best-practices/SKILL.md` frontmatter).
- **What it is:** Vercel's skill collection: `react-best-practices` (70 rules across 8 priority tiers, detail in `rules/*.md` — textbook progressive disclosure), `web-design-guidelines` (UI/a11y audit), `webapp-testing`, `deploy-to-vercel`, `vercel-optimize`, `writing-guidelines`.
- **Token mechanism:** the `react-best-practices` structure is the exemplar: a ~270-line index of rule *names* loads cheap; each `rules/<name>.md` loads only when relevant.
- **Portability: (b) adapt the pattern more than the content.** The React rules are React/Next.js-specific; his stack is Laravel/PHP + Shopify/Remix — take the *structure* (prioritized rule index + per-rule reference files) and the `web-design-guidelines` audit pattern (terse `file:line` findings). Note: `web-design-guidelines` fetches live guidelines via "WebFetch" — our Manager would fetch via urllib and cache; adapt, don't copy the fetch instruction literally.
- **Security:** clean.

## 5. JuliusBrussee/caveman — https://github.com/JuliusBrussee/caveman

- **Exists:** yes. **Stars:** ~113,700 (API). **License:** Apache-2.0 (API; repo also carries LICENSE-MIT — dual).
- **What it is:** started as a terse-output style skill ("talk like a caveman": short sentences, zero filler — author claims ~65% output-token cut); has since grown into a Go proxy + 20+ skills + docs site.
- **Token mechanism:** cuts *output* tokens by banning narrative filler. Real effect, but readability cost for human-facing text.
- **Portability: (b) idea only.** A 20-line `terse-output` instruction in our worker prompts captures ~all the value. **Skip:** the Go proxy (it MITMs LLM traffic — it would see his API keys; class (c) and a trust problem), the skill-pack sprawl.
- **Security:** flag — do NOT run the proxy. The skill markdown itself is harmless.

## 6. mattpocock/skills — https://github.com/mattpocock/skills

- **Exists:** yes. **Stars:** ~297,400 (API). **License:** MIT.
- **What it is:** ~22 small composable engineering skills from a TypeScript educator's own config: `tdd`, `diagnosing-bugs`, `code-review`, `grill-with-docs` (interrogate the plan before building), `to-spec`, `implement`, `retro`, …
- **Token mechanism:** small focused skills beat one big framework — less irrelevant instruction per task; `grill-with-docs` prevents building the wrong thing (the most expensive token waste).
- **Portability: (b) — largely overlaps superpowers.** The model-invoked skills (`tdd`, `diagnosing-bugs`, `code-review`) are portable markdown; user-invoked slash skills (`/grill-me`) assume interactive sessions — our workers are non-interactive, so adapt as "plan-review checklists" instead. Given the overlap with superpowers, treat as a second opinion / supplement, not a second framework.
- **Security:** clean.

## 7. multica-ai/andrej-karpathy-skills — https://github.com/multica-ai/andrej-karpathy-skills

- **Exists:** yes. **Stars:** ~221,200 (API). **License:** `null` — no license file (repo is ~20KB, a single file). **Correction:** NOT written by Karpathy — distilled by Jiayuan Chang from Karpathy's Jan 2026 X thread on LLM coding pitfalls (verified via mcp.directory FAQ).
- **What it is:** a 60-line CLAUDE.md with 4 principles: Think Before Coding, Simplicity First, Surgical Changes, Goal-Driven Execution.
- **Token mechanism:** guardrails against the three classic wastes: silent wrong assumptions, over-engineered bloat, collateral edits.
- **Portability: (b) — rewrite, don't copy.** No license = default all-rights-reserved; and 60 lines is trivially rewritable in our own words as an `engineering-principles` skill. The ideas are sound and battle-tested.
- **Security:** clean (it's 60 lines of prose).

## 8. affaan-m/ECC — https://github.com/affaan-m/ECC

- **Exists:** yes. **Stars:** ~284,000 (API). **License:** MIT.
- **What it is:** a full agent *harness*: 71 subagents, 311 skills, 97 commands, hooks, MCP configs, session memory, AgentShield scanner — for Claude Code/Codex/Cursor/OpenCode.
- **Token mechanism:** subagent delegation (fresh contexts per subtask) + persistent memory (stop wasting tokens re-learning project conventions).
- **Portability: (c) skip as a system.** The subagents need Claude Code's Task tool, the memory needs its hook system, the commands need slash-command UX. Mining 311 skills for the few portable checklists is poor ROI while superpowers/ponytail cover the same ground in 15 skills.
- **Security:** flag — ships npm packages (`ecc-universal`, `ecc-agentshield`) and hook scripts; the repo itself warns that unofficial mirrors "may contain malware." Verdict for us: take nothing executable, ever.

---

## His half-memory — answered

He recalls *"something verified, very fast, understands everything with very few tokens, and can check code."* Best match: **obra/superpowers** — the ~300K-star repo, famous for making agents build properly; its `systematic-debugging` skill is the "check code" piece. The "very few tokens" part is the SKILL.md progressive-disclosure pattern all of these share (catalog ≈ 50 tokens/skill; full body only on trigger). If he instead remembers literal token *compression*, that's **caveman**.

## Ranking — by FIT FOR OUR SYSTEM (not stars)

| Fit | Repo | Why |
|---|---|---|
| 1 | superpowers | Pure-markdown methodology (debug, TDD, verify, plan), MIT, directly fixes wasted-turn burn on 50 req/day |
| 2 | ponytail | 98-line portable ladder + over-engineering review; writes less code per task; MIT |
| 3 | anthropics/skills (skill-creator + spec) | Reference for *writing* good skills; read-only, license UNVERIFIED for skill-creator |
| 4 | vercel-labs/agent-skills | Progressive-disclosure structure exemplar + UI audit pattern; per-skill MIT; content partly React-only |
| 5 | karpathy 4 principles | Rewrite as our own `engineering-principles`; no license — don't copy |
| 6 | caveman (idea) | 20-line terse-output instruction; skip the proxy |
| 7 | mattpocock/skills | Good but overlaps superpowers; supplement only |
| 8 | ECC | Harness-locked; skip |

## Recommended starter pack (7 skills, all our own SKILL.md files)

1. **`dev-methodology`** ← superpowers (brainstorming → writing-plans → test-driven-development → verification-before-completion). *Take:* the phase gates and iron laws. *Adapt:* strip `superpowers:` cross-references → our skill names; map "human partner" → his approval gate.
2. **`systematic-debugging`** ← superpowers systematic-debugging. *Take:* the 4 phases + red-flags list, near-verbatim (MIT). *Adapt:* drop the Claude-Code-isms; point evidence-gathering at our Manager's logs/job records.
3. **`code-review`** ← ponytail-review + mattpocock code-review. *Take:* over-engineering checklist (dead code, hand-rolled stdlib, YAGNI, shrink). *Adapt:* output as our approval-queue findings format.
4. **`lazy-senior`** ← ponytail core. *Take:* the 7-rung ladder + "never cut" safety list, near-verbatim (MIT). *Adapt:* "stdlib" → Python stdlib-first (fits our stdlib-only Manager).
5. **`terse-output`** ← caveman idea. *Take:* the concept only. *Adapt:* our own 20-line style rule (short sentences, code first, no filler) — NOT caveman-speak; worker output must stay professional for his dashboard.
6. **`web-audit`** ← vercel-labs web-design-guidelines. *Take:* the audit pattern (fetch checklist once, cache, terse `file:line` findings). *Adapt:* fetch via our urllib; checklist stored locally, not fetched live each run.
7. **`skill-authoring`** ← anthropics skill-creator (reference only). *Take:* how to write trigger descriptions ("description is a router, not a tagline"). *Adapt:* read it, write our own; license UNVERIFIED — do not copy text.

**The mechanism matters more than any repo:** implement 3-tier progressive disclosure in the Manager — worker prompts carry only the skill catalog (~50 tokens/skill ≈ 350 tokens for 7 skills); full SKILL.md bodies load on demand. That is the actual token saver on a 50 req/day free tier. No repo's runtime, hooks, proxies, or npm packages come with us — markdown only, always.
