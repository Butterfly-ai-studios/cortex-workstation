# Free LLM Providers — Verified (2026-10-19)

Read-only research pass against official docs/pricing pages. Every claim below either cites the official page it came from or is marked **UNVERIFIED**. Anything UNVERIFIED must not be treated as ground truth.

## Ranked table (best first for our workstation: reliable, generous, low-friction, OpenAI-compatible)

| Rank | Provider | Free tier now? | Official limits (verbatim or marked) | Card? | Signup friction | OpenAI-compat | OmniRoute-integrated free? | Verdict |
|---|---|---|---|---|---|---|---|---|
| 1 | OpenRouter (`:free` models) | **Yes — CONFIRMED** | 20 RPM, **50 req/day**; rises to **1,000/day** once account has bought ≥$10 credits. Free models only. (official pricing page FAQ) | No to start | Email signup; GitHub/Google SSO | Yes — `https://openrouter.ai/api/v1` | Catalog-marked free per README (153 free tiers) | **CONFIGURE — #1 free source** |
| 2 | Groq | **Yes — CONFIRMED** (free tier, org-level limits) | Per-model table on official docs (e.g. gpt-oss-120b: 30 RPM / 1K RPD / 8K TPM / 200K TPD; whisper: 20 RPM / 2K RPD). Page notes shown numbers are **Developer-plan base limits**; exact free-tier figures UNVERIFIED — confirm in console → Settings → Limits. | No | Email or Google signup | Yes — `https://api.groq.com/openai/v1` | Catalog-marked free per README (OmniRoute even keys a pool off "five per-model Groq caps") | **CONFIGURE — fast, generous, reliable** |
| 3 | Google Gemini (AI Studio) | **Yes — CONFIRMED** (free tier of charge) | Google no longer publishes a central per-model free table; exact RPM/RPD shown per-project in AI Studio console (aistudio.google.com/rate-limit). Any numeric limit quoted elsewhere: UNVERIFIED officially. | No | Google account | Yes — `https://generativelanguage.googleapis.com/v1beta/openai/` | Catalog-marked free per README | **CONFIGURE** (free-tier data may train models — UNVERIFIED, check ToS) |
| 4 | NVIDIA NIM (build.nvidia.com) | **Yes — CONFIRMED** (free tier, rate-limited instead of credits) | No published per-model numbers; ~40 RPM/key shared across models per community/forum (incl. NVIDIA staff posts) — UNVERIFIED officially. | No | NVIDIA Developer Program membership required | Yes | Catalog-marked free per README (NVIDIA named in README) | **CONFIGURE as fallback** |
| 5 | Cloudflare Workers AI | **Yes** (free tier with 10,000 Neurons/day, reset 00:00 UTC — numbers UNVERIFIED, not confirmed on official page this pass) | Neurons/day budget, burn varies by model (UNVERIFIED) | No | Email signup | Yes — `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1` | Catalog-marked free per README | **CONFIGURE for light use** |
| 6 | Mistral (la Plateforme) | **Yes** — developer free tier launched Sept 2026 ("experiment" tier) | Free/experiment = low RPS ceiling + monthly token budget; exact numbers live only in the la Plateforme console — UNVERIFIED officially. | No | Email signup; phone verification possible — UNVERIFIED | Yes — `https://api.mistral.ai/v1` | Catalog-marked free per README ("Mistral 1B" pool in free-tier budget bar) | **CONFIGURE (verify exact limits in console)** |
| 7 | DeepSeek | **Yes, conditional** — new accounts get 5M free tokens valid 30 days, no card; **NOT a standing free tier** | 5M tokens / 30 days on signup (UNVERIFIED on official page this pass; widely reported). Afterwards pay-per-token. | No | Email signup | Yes — `https://api.deepseek.com` | Catalog-marked free per README (DeepSeek named) | **CONFIGURE — burn the grant only** |
| 8 | Zhipu / Z.AI (GLM) | **Yes** — GLM-4.7-Flash / 4.5-Flash / 4.6V-Flash free per-token permanently; 20M-token new-user grant (UNVERIFIED on official page this pass) | Free Flash models unlimited by rate in published tier; exact terms UNVERIFIED | No | Email signup; real-name verification required for some tiers — UNVERIFIED officially | Yes — `https://open.bigmodel.cn/api/paas/v4/` | Catalog-marked free per README (GLM named) | **CONFIGURE** (watch ID-verification friction) |
| 9 | Cohere | **Yes — CONFIRMED** (trial keys free; production keys metered/billed) | Trial keys: **Chat endpoint 20 calls/min; all other endpoints 1,000 calls/month** (official FAQ). Trial-key non-commercial clause: UNVERIFIED. | No | Email signup | **No** — own API (`api.cohere.com`) | Catalog-marked free per README (Cohere named) | **LOW priority / likely SKIP** — not OpenAI-compatible, tiny quota, commercial-use terms unclear |
| 10 | Pollinations | **Yes** (MIT open-source, free tier = Pollen credits) | Pollen-credit budget, ~1.5 Pollen/week at free Spore tier (UNVERIFIED officially). Anonymous no-key basic use exists but tightening — UNVERIFIED. | No | None (keyless basic use) or GitHub login | Yes — `gen.pollinations.ai/v1` | Catalog-marked free per README | **Last-resort fallback only** — shared, unreliable endpoints |
| 11 | Moonshot / Kimi | **No** — API has NO free tier: prepaid, $1 minimum top-up, no trial credits (UNVERIFIED on official page this pass) | None | No card to *sign up*, but top-up required to call | Email signup | Yes | Kimi models reachable via other free routes (OpenRouter :free, Groq hosts kimi-k2, NVIDIA) | **SKIP — configure Kimi models through other free providers instead** |

## Key question answered

**Does OpenRouter still offer 50 req/day free with no card, rising to 1000/day after $10 credits? — CONFIRMED YES**, verbatim from the official pricing page FAQ (checked 2026-10-19):

> "Free models are capped at 20 requests per minute and 50 per day, **rising to 1,000 per day once your account has bought at least $10 of credits**. Failed attempts count toward that daily cap, and a negative balance blocks free models until you add credits."

Source: https://openrouter.ai/pricing ("Do you enforce rate limits?" FAQ). Pricing page also confirms: 25+ free models, 4 free providers, Free tier = 50 requests/day rate limit, no credit card needed to start, OpenAI-compatible API.

## Per-provider detail

### OpenRouter — CHECKED 2026-10-19 — https://openrouter.ai/pricing
- Free tier: YES (official). 20 RPM / 50 req-day free; 1,000 req/day after ≥$10 credit purchase. 25+ free `:free` models, 4 free providers.
- Card: NO to start. Credits via card/debit, AliPay, USDC crypto when wanted.
- Friction: low — email/GitHub/Google signup.
- OpenAI-compat: YES — `https://openrouter.ai/api/v1`.
- OmniRoute: catalog-marked free (OmniRoute README: 153 catalog-marked free tiers; free-tier dashboard at `/dashboard/free-tiers`).
- Verdict: **CONFIGURE — top free source.**

### Groq — CHECKED 2026-10-19 — https://console.groq.com/docs/rate-limits
- Free tier: YES (official docs describe rate-limited access; no card needed — no-card claim UNVERIFIED on this page, widely reported).
- Limits: per-model table published (e.g. `openai/gpt-oss-120b` 30 RPM / 1K RPD / 8K TPM / 200K TPD; `qwen/qwen3.8-27b` 30/1K/8K/200K; `whisper-large-v3` 20 RPM / 2K RPD). **Caveat from the page itself:** shown numbers are "base limits for the Developer plan"; your exact org limits are on the console Limits page. Treat any "free tier = X" number as UNVERIFIED until read from the console.
- Limits apply at organization level. HTTP 429 on exceed; `retry-after` + `x-ratelimit-*` headers exposed.
- OpenAI-compat: YES — `https://api.groq.com/openai/v1` (UNVERIFIED on this page; standard endpoint per Groq docs broadly).
- OmniRoute: catalog-marked free (README even computes budget from five per-model Groq caps).
- Verdict: **CONFIGURE.**

### Google Gemini (AI Studio) — NOT opened this pass (earlier search pass)
- Free tier: YES — free tier of charge, no card (widely documented; official per-model numbers not centrally published — shown per-project in AI Studio console).
- Exact RPM/RPD numbers: UNVERIFIED officially. Community tracking ~10 RPM / 1,500 RPD — do not rely on this.
- OpenAI-compat: YES — `https://generativelanguage.googleapis.com/v1beta/openai/`.
- Friction: Google account.
- OmniRoute: catalog-marked free.
- Verdict: **CONFIGURE.**

### NVIDIA NIM — NOT opened this pass (earlier search pass)
- Free tier: YES (build.nvidia.com free tier; credits replaced by rate limits per NVIDIA staff).
- Exact limits: UNVERIFIED officially (~40 RPM/key shared across models per community — rumor, not fact).
- Friction: NVIDIA Developer Program membership required.
- OpenAI-compat: YES.
- OmniRoute: catalog-marked free (NVIDIA named in README).
- Verdict: **CONFIGURE as fallback.**

### Cloudflare Workers AI — NOT opened this pass (earlier search pass)
- Free tier: YES — 10,000 Neurons/day on Free and Paid plans, resets 00:00 UTC (numbers UNVERIFIED officially this pass).
- Burn varies by model (e.g. Llama-3.3-70B ≈ 26.7K input / 204.8K output neurons per 1M tokens — UNVERIFIED).
- Card: NO. Friction: email signup.
- OpenAI-compat: YES — `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1`.
- OmniRoute: catalog-marked free.
- Verdict: **CONFIGURE for light use.**

### Mistral — NOT opened this pass (earlier search pass)
- Free tier: YES — developer "experiment" free tier on la Plateforme launched Sept 2026; free le Chat tier also exists but is chat-only, not API.
- Exact API limits: UNVERIFIED officially (low RPS + monthly token budget; exact numbers only in console.mistral.ai). Phone-verification requirement: UNVERIFIED.
- OpenAI-compat: YES — `https://api.mistral.ai/v1`.
- OmniRoute: catalog-marked free (README budget bar includes "Mistral 1B").
- Verdict: **CONFIGURE (verify exact limits in the console).**

### DeepSeek — NOT opened this pass (earlier search pass)
- Free tier: conditional — 5M free tokens for 30 days on new accounts, no card (UNVERIFIED on official page this pass). No standing free tier; afterwards pay-per-token.
- OpenAI-compat: YES — `https://api.deepseek.com`.
- OmniRoute: catalog-marked free (DeepSeek named in README).
- Verdict: **CONFIGURE — burn the grant only, then it becomes paid.**

### Zhipu / Z.AI — NOT opened this pass (earlier search pass)
- Free tier: YES — GLM Flash models (4.7-Flash / 4.5-Flash / 4.6V-Flash) free per-token permanently; 20M-token new-user grant (UNVERIFIED officially this pass).
- Friction: real-name verification possibly required for some tiers — UNVERIFIED.
- OpenAI-compat: YES — `https://open.bigmodel.cn/api/paas/v4/`.
- OmniRoute: catalog-marked free (GLM named in README).
- Verdict: **CONFIGURE.**

### Cohere — CHECKED 2026-10-19 — https://docs.cohere.com/docs/cohere-faqs
- Free tier: YES — trial API keys are free (official FAQ: "Trial API key usage is free, but limited"; "you can test different applications or build proofs of concept using all of Cohere's models and APIs with a trial key by simply signing up"). Production keys are metered/billed (1,000 calls/min, unlimited monthly, prices on Cohere pricing page).
- Limits (official FAQ): **Chat endpoint 20 calls/min; all other endpoints 1,000 calls/month** on trial keys. Trial-key non-commercial restriction: UNVERIFIED (the FAQ's non-commercial wording applies to self-deployed open weights, not trial keys).
- Card: NO for trial. Friction: email signup.
- OpenAI-compat: **NO** — own API (`api.cohere.com`).
- OmniRoute: catalog-marked free (Cohere named in README).
- Verdict: **LOW priority / likely SKIP** — tiny quota, not OpenAI-compatible, commercial terms unclear for his commercial use.

### Pollinations — NOT opened this pass (earlier search pass)
- Free tier: YES (MIT open-source, Berlin; free tier = Pollen credits, ~1.5 Pollen/week at free Spore tier — UNVERIFIED officially).
- Anonymous no-key basic use exists but is tightening — UNVERIFIED.
- OpenAI-compat: YES — `gen.pollinations.ai/v1`.
- Friction: none (keyless) or GitHub login.
- OmniRoute: catalog-marked free.
- Verdict: **Last-resort fallback only** — shared, unreliable endpoints; do not depend on it.

### Moonshot / Kimi — NOT opened this pass (earlier search pass)
- Free tier: NO — API is prepaid with $1 minimum top-up, no trial credits (UNVERIFIED on official page this pass).
- Workaround: Kimi models (incl. kimi-k2) are reachable via OpenRouter :free models, Groq, and NVIDIA free tiers.
- Verdict: **SKIP the Moonshot API; use Kimi models through the other free providers.**

## OmniRoute integration status
OmniRoute repo (https://github.com/diegosouzapw/OmniRoute, checked 2026-10-19): MIT license, 375 providers, **153 catalog-marked free tiers**, 1,400+ models; free-tier budget catalog at `docs/reference/FREE_TIERS.md` and live dashboard `/dashboard/free-tiers`. Per-provider integration rows above are "catalog-marked free per README" — individual provider entries in the catalog were not each opened this pass.

## What still needs a live/console check
- Groq: exact free-tier numbers on console → Settings → Limits (docs page shows Developer-plan base limits).
- Mistral: exact experiment-tier limits in console.mistral.ai.
- Gemini: per-project free limits in AI Studio console.
- NVIDIA NIM: current per-key rate limits on build.nvidia.com.
- Zhipu/Z.AI: signup friction (real-name verification?) and grant terms.
- DeepSeek: 5M-token grant terms and expiry.
- Cloudflare Workers AI: official Neurons/day figure and per-model burn.
