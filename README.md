# Cortex — Local AI Workstation Manager

Cortex is a local AI agent workstation for Windows: a personal AI manager that lives on your own PC, runs on free LLM tiers through OmniRoute, and works as a voice assistant and automation dashboard in one. You talk or type, it does the legwork — and it never writes, sends, or publishes anything without your approval.

![Cortex](docs/cortex-face.jpg)

**The command deck** — the real dashboard, running locally: briefing, specialists, jobs and approvals at a glance.

![Cortex dashboard](docs/dashboard.png)

## Why this exists

Cloud AI assistants charge you every month, keep your data on someone else's servers, and — the dangerous part — act on your accounts without asking first. Cortex takes the opposite position on all three:

- **Your machine, your data.** Everything runs on your own Windows PC. Project files, job history, customer messages, and logs stay in a local folder you control.
- **Free models, no subscription.** The brain is whatever free LLM tiers you connect through OmniRoute (OpenRouter's free models, Groq, Gemini, and others). When a free tier is slow or rate-limited, the gateway falls back to the next one.
- **Nothing happens without your yes.** Read-only checks run on their own. Every write — a file change, a message, a release package — waits in an Approvals queue for you to approve or deny it.

## Who this is for

- Solo founders and freelancers juggling several projects at once, who want one place that remembers each project's context.
- Small agency owners who assign work to a mix of AI workers and real people.
- CodeCanyon and marketplace sellers who answer the same customer questions every week and want draft-first support instead of a blank inbox.
- Developers who want an always-on local helper for log checks, small fixes, and release preparation.
- Anyone who wants an AI assistant without adding another monthly subscription.

It is **not** for you if you need a hosted team SaaS with shared cloud workspaces, or a mobile app — Cortex is deliberately a single-PC, local-first tool.

## What it does

One dashboard, fourteen views:

| View | What it's for |
| --- | --- |
| Overview | Morning briefing, system health, the Cortex face and live status |
| Chat | Talk to the Manager in text (or by voice) |
| Jobs | Every worker job and its state, start to finish |
| Approvals | The queue where every proposed write waits for your decision |
| Automation | Schedules that dispatch routine checks and briefings on their own |
| Team | A people roster and task board for the humans you work with |
| Projects | Per-project folders, each with its own memory and context |
| Servers | Client or production servers the Manager may inspect (read-only first) |
| Connectors | GitHub, email, calendar, WhatsApp, and media keys — stored in the OS vault |
| Builder | A stage-gated software builder: spec → scaffold → implement → test → package |
| Support | WhatsApp customer inbox; every reply is drafted for your approval first |
| Video | Optional short-video production (script, voice, stock footage) |
| Skills | The built-in skills library that teaches workers how to do specific jobs well |
| Voice | Wake word, voice, and language settings |

Behind the views sit specialist workers — a log inspector, a code fixer, a system admin, a release engineer, a builder, a support agent, and a video producer. The Manager routes each request to the right worker, and knows which project you mean from the dashboard switcher, the name you mention, or your last active project. When it isn't sure, it asks — it never guesses on a write action.

## How it works

- The Manager itself is **Python, standard library only** — nothing to pip-install for the core. It serves a localhost API on port **24700**, bound to `127.0.0.1` only, protected by a token that is generated at install time.
- All model calls go to **OmniRoute** at `http://localhost:20128/v1` with model `"auto"`, so OmniRoute picks a working free model for each request.
- API keys live in the OmniRoute dashboard or the Windows Credential Manager vault (DPAPI) — never in project files, never in chat, never in logs.
- Optional voice is fully local on the listening side: a wake word ("hey cortex" by default), Whisper speech-to-text on your machine, and text-to-speech in English and Bangla.
- Optional WhatsApp support uses the official Business Cloud API. A tiny relay (`oracle-relay/`) on any small public VM forwards Meta's webhooks to your PC over a private tunnel; the Manager drafts every reply and sends only after you approve it.

## Quick start

You need: Windows 10/11, Python 3.10+, Node 18+.

1. Download or clone this repository onto your PC.
2. Right-click `windows\INSTALL.bat` → **Run as administrator**. The installer sets up the Manager, installs OmniRoute, generates your private auth token, and registers logon tasks so everything starts when you sign in. It asks once where your data should live (see "Make it yours" below).
3. Open the **Manager Chat** shortcut on your desktop — that's the dashboard.
4. Open `http://localhost:20128` (the OmniRoute dashboard) and add a free OpenRouter key. In OpenRouter, create the key with **"Import only free models"** enabled, so paid models can never be used by accident.
5. Talk to the Manager in the Chat view. You're running.

> **If Windows blocks the installer:** files downloaded from the internet carry a security mark, and Smart App Control or SmartScreen may refuse to run `INSTALL.bat`. That's the download mark, not a problem with the files. Right-click the downloaded ZIP → **Properties** → tick **Unblock** → **Apply**, then extract and install. Already extracted? Open PowerShell in the extracted folder, run `Get-ChildItem -Recurse | Unblock-File`, then try again. If Smart App Control still refuses, run the same steps manually from an admin PowerShell — see `windows/README-WINDOWS.md`.

Optional add-ons:

- **Voice:** run `windows\install-voice.ps1`, then enable the voice loop in the dashboard's Voice view.
- **Video:** run `windows\install-video.ps1`, then add a free Pexels key in the dashboard's Connectors view.

## Using it day to day

1. **Log on.** The Manager starts automatically and greets you with a briefing: overnight job results, anything waiting for approval, and the state of your projects.
2. **Open the dashboard** with the Manager Chat shortcut.
3. **Give a command** — type it in Chat, or just say the wake word and speak. Name the project ("check the logs on the store project") or don't; the Manager tracks your active project.
4. **Watch Jobs** to see the worker pick the task up and report back.
5. **Approve or deny in Approvals.** If a worker proposes a change, it sits here with the full diff or draft. Nothing applies itself.
6. **Set schedules in Automation** for the boring repeats — a morning health check, a weekly report — and they dispatch themselves.
7. **Add your projects in Projects**, each with its own folder and memory, so context never bleeds between clients.
8. **Connect accounts in Connectors** when you're ready — GitHub, email, calendar, WhatsApp — one guided setup each, keys in the vault.

## Make it yours

Open `manager/config.json` and find the `identity` section:

```json
"identity": {
  "assistant_name": "Cortex",
  "wake_word": "hey cortex",
  "owner_name": "Boss",
  "_note": "Make it yours: rename the assistant, the wake word, and how it addresses you."
}
```

Rename the assistant, pick your own wake word, and set how it addresses you. You can also choose the speaking voice and language in the Voice view, and set `workdir` in the same config file to keep all data (projects, videos, jobs, logs) on a second drive — the app itself always stays on C:, the data can live anywhere.

## Safety model

- Localhost only: the API binds `127.0.0.1` and requires a token on every call.
- Read-only actions (status, logs, health checks) run automatically.
- Every write waits for a human approval in the Approvals view. Two denials on a build stage escalate the work to a human supervisor instead of retrying silently.
- Destructive commands are blocked outright — they are never generated or run.
- Publishing is always a human click. The Manager prepares release packages, posts, and uploads; you press the final button yourself.
- Remote supervision (optional, via `windows/setup-remote.ps1`) is Tailscale + key-only SSH. No passwords, and you can revoke access by removing the device or the key line at any time.

## Project structure

- `manager/` — the Manager core (Python stdlib only): server, workers, dashboard, scheduler, team board, project ops, builder, support inbox, voice loop, and the skills engine.
- `manager/skills/` — the built-in skills library: short, loadable playbooks (debugging method, code review, release doctrine, and more) that workers pull in only when a job needs them.
- `windows/` — the Windows layer: one-click installer, logon task registration, greeting, desktop chat window, and the optional voice and video installers.
- `oracle-relay/` — the small public webhook relay for WhatsApp, for any always-on VM you control.

## Reference reading

- [FREE_PROVIDERS_VERIFIED.md](FREE_PROVIDERS_VERIFIED.md) — free LLM tiers checked against official pricing pages, ranked, with the ones to skip.
- [SKILLS_RESEARCH.md](SKILLS_RESEARCH.md) — research notes on public agent-skills repositories, including the security flags worth knowing before borrowing anyone's skills.
- `manager/README.md` — the full technical manual for the core: every API route, worker, and subsystem.

## License

MIT — see [LICENSE](LICENSE).

Created by **Masud Hossen**.

If Cortex saves you a subscription or two, a star helps other people find it — and forks are welcome. Make it yours.
