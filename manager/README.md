# Manager Agent — Local Core

The cross-platform core of the Cortex personal AI Manager agent.
Runs on his own computer. Python 3.10+, **zero third-party dependencies**
(stdlib only: `http.server`, `urllib`, `json`, `threading`, `concurrent.futures`,
`uuid`, `datetime`, `os`).

All LLM calls go to a local [OmniRoute](https://github.com/diegosouzapw/OmniRoute)
gateway (`http://localhost:20128/v1`, model `"auto"`) so the workers run on
pooled **free-tier** models.

## Architecture

```
                        +------------------+
                        |  Owner ("Boss")  |
                        +--------+---------+
                                 | chat anytime / login greeting
                                 v
                        +--------+---------+
                        |  Manager (PC)    |   server.py  -- JSON API on
                        |  127.0.0.1:24700 |   localhost, token auth
                        +--+------+------+----+
                           |      |      |
              +------------+ +----+ +-----------+
              | Log        | |Code| | System    |
              | Inspector  | |Fixer| | Admin    |
              +-----+------+ +----+ +-----+----+
                    |             |           |
                    +------+------+-----------+
                           |
                    llm.py --> OmniRoute --> free-tier models
                    (localhost:20128/v1, model "auto")

Supervision (an external assistant):
   Supervisor --(Tailscale private network)--> Manager : GET /supervision

Outside access (Boss away from his PC):
   Owner --(phone message / call)--> Supervisor --(Tailscale)--> Manager
   The supervisor relays the answer back to the owner (chat or voice note)
```

## Files

| File          | Purpose |
|---------------|---------|
| `config.json` | All settings: names, LLM endpoint/model, API bind host+port, auth token, servers to watch, workdir, briefing prefs |
| `llm.py`      | Minimal OpenAI-compatible chat client (`urllib` only). `chat(messages, system_prompt=None) -> str`. Key from `OMNIROUTE_API_KEY` env var, fallback to config. One immediate retry on 429/503 |
| `workers.py`  | `WorkerRunner` + thread pool (3). Personas: `log_inspector`, `code_fixer`, `sysadmin`. Jobs: queued → running → done / failed / needs_approval. Persisted as JSON under `<workdir>/jobs/` |
| `scheduler.py` | Automation engine: `interval`/`daily` schedules in `<workdir>/schedules.json`, 30s daemon tick, dispatch or briefing-snapshot actions. A failing schedule never kills the loop |
| `team.py`     | People roster + task board (`people.json`, `tasks.json`). Human tasks are tracked only — the Manager never contacts anyone by itself |
| `server.py`   | `http.server` JSON API, token auth on every endpoint |
| `greet.py`    | Login-time CLI: prints the morning briefing from `/updates`, exits 0 even if the server is down |
| `README.md`   | This file |

## Quick start

```bash
cd ~/workspace/agent-workstation/manager   # or wherever this folder lives on the PC

# 1. Generate the auth token and put it in config.json
python3 -c "import secrets; print(secrets.token_hex(32))"

# 2. Set the OmniRoute key (preferred over putting it in config.json)
export OMNIROUTE_API_KEY="your-key-from-the-omniroute-dashboard"

# 3. Start the Manager
python3 server.py

# 4. Morning briefing (separate terminal / login hook)
python3 greet.py
```

## API reference

All requests need the header `X-Manager-Token: <auth_token>`. Set it once:

```bash
BASE=http://127.0.0.1:24700
T=YOUR_TOKEN_HERE
```

**GET /status** — manager state, workers, queue depth, uptime
```bash
curl -s -H "X-Manager-Token: $T" $BASE/status
```

**GET /updates** — briefing digest: pending approvals, recent job summaries, servers
```bash
curl -s -H "X-Manager-Token: $T" $BASE/updates
```

**POST /chat** — talk to the Manager. Technical messages are auto-routed to a
specialist worker (keyword heuristic); everything else is answered directly.
```bash
curl -s -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"message":"The client site is throwing 500 errors, can you look?"}' \
  $BASE/chat
# -> {"reply": "On it, Boss ...", "dispatched": {"worker": "log_inspector", "job_id": "a1b2c3d4"}}
```

**POST /dispatch** — send a job straight to a worker (bypasses chat routing)
```bash
curl -s -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"worker":"sysadmin","task":"Disk is at 92% on the client VPS. Safest cleanup path?"}' \
  $BASE/dispatch
# -> {"job_id": "e5f6a7b8"}   (HTTP 202)
```

**GET /jobs** — recent jobs, newest first (`?limit=N`, default 20)
```bash
curl -s -H "X-Manager-Token: $T" "$BASE/jobs?limit=5"
```

**GET /jobs/&lt;id&gt;** — full job record (state, result, approval info)
```bash
curl -s -H "X-Manager-Token: $T" $BASE/jobs/a1b2c3d4
```

**POST /jobs/&lt;id&gt;/approve** — release or cancel a job in `needs_approval`
```bash
curl -s -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"approved": true, "note": "looks safe, go ahead"}' \
  $BASE/jobs/a1b2c3d4/approve
# approved=false cancels the job. Non-approval-state jobs get HTTP 409.
```

**GET /supervision** — health snapshot for the supervisor: uptime, job counts by state,
pending approvals, recent errors, config sanity
```bash
curl -s -H "X-Manager-Token: $T" $BASE/supervision
```

## The approval model (Boss's standing rules)

Baked into every worker system prompt and enforced by the job lifecycle:

1. **Read-only runs automatically** — inspection, log reading, diagnosis.
2. **Writes are proposed, never applied** — any file edit, restart, permission
   change, or DB write ends the worker's output with
   `PROPOSES_WRITE: <one-line summary>`, which flips the job to
   `needs_approval`. Boss releases it with `POST /jobs/<id>/approve`.
3. **Destructive commands are forbidden** — workers will never generate,
   recommend, or run `rm -rf /`, `DROP DATABASE`, `mkfs`/`dd`,
   `reboot`/`shutdown`. Asked to do one, they refuse and offer the safe
   alternative.
4. **Scoped access, no secrets** — workers stay in the target project
   directory and never print credentials.

Note: this core *proposes* — it does not execute commands on remote servers.
A scoped remote-execution adapter (SSH, honoring the same approval model) is
future work, not part of this core.

## Security notes

- **Token auth everywhere.** The server refuses to start while `auth_token`
  is still the `CHANGE_ME_...` placeholder. Generate with
  `python3 -c "import secrets; print(secrets.token_hex(32))"`.
- **Bind to localhost or the tailnet interface only.** Default is
  `127.0.0.1`. Never bind `0.0.0.0` on an untrusted network — anyone on the
  LAN could then talk to the Manager.
- **Firewall:** no inbound rule is needed for local-only use. If a supervisor reaches
  it over Tailscale, the tailnet interface is the only exposure; keep the OS
  firewall on and do not port-forward the Manager port on the router.
- **Rotate the token** periodically and immediately after any suspected leak.
- **Keys never in chat or logs.** `OMNIROUTE_API_KEY` lives in the environment
  (or the OmniRoute dashboard). Worker outputs are scanned by policy, never
  echoed into logs with secrets.
- **Job records** under `<workdir>/jobs/` may contain pasted log excerpts —
  treat the workdir as sensitive and back it up, don't share it.

## How the supervisor supervises (over Tailscale)

A supervising assistant joins your tailnet (its device is approved once in
the Tailscale admin console) and polls:

```
GET http://<manager-tailnet-ip>:24700/supervision   (X-Manager-Token header)
```

What the supervisor checks on each pass:
- `uptime_seconds` — is the Manager actually running?
- `jobs_by_state` — any pile-up in `queued`/`running` (stuck LLM calls)?
- `pending_approvals` — anything waiting on Boss that needs a nudge?
- `recent_errors` — repeated LLM 429/503s (free-tier rate limits) or config
  problems worth re-routing in OmniRoute.
- `config_sanity` — token set, workdir writable, jobs dir healthy.

The supervisor stays inside supervision + the workstation scope. Anything
outside it, the supervisor asks Boss first. Boss can revoke access anytime
from the Tailscale console (remove the supervisor's device) or by stopping
the Manager.

## How outside access works

When Boss is away from his PC, he messages or calls the **supervisor**
(an external assistant, by phone). The supervisor queries the Manager over
Tailscale (`/chat`, `/updates`, `/jobs/...`) and replies to Boss in chat —
or as a voice note for a spoken update. Boss never exposes the Manager
directly to the internet; the supervisor is the only remote path in.

## Deliberately NOT in this core (OS-specific, by design)

This core is portable Python. The following are intentionally left to a
per-OS setup layer (installer script / docs for Windows, macOS, Linux):

- **Installer** — copying the folder, creating a venv-less launch setup
- **Autostart / login hook** — Task Scheduler (Windows), LaunchAgent (macOS),
  systemd user unit / autostart entry (Linux) to start `server.py` at login
  and run `greet.py` for the welcome briefing
- **Desktop notification popup** — native toast/banner for the briefing or
  for `needs_approval` alerts
- **TTS voice greeting** — speaking the briefing aloud on login
- **Remote command execution** — scoped SSH executor honoring the approval
  model (proposed, never silent)
- **Server health checks** — the `servers_to_watch` list is config + API
  surface today; the actual polling loop is a future worker

## Automation engine

`scheduler.py` runs jobs on a timer — no chat needed. Schedules live in
`<workdir>/schedules.json` and come in two kinds:

- **interval** — every N minutes (`interval_minutes`)
- **daily** — once a day at `HH:MM` (24h, Boss's local time on the PC)

Each schedule fires an **action**: either `dispatch` (run a specialist
with a task template — the fired job's task text is prefixed
`[schedule:<id>]` and the job id is kept on the schedule entry) or
`briefing` (snapshot the current briefing digest into
`<workdir>/briefings/`). A failing schedule records `last_error` on its
entry and never kills the tick loop (30s cadence).

```bash
# list schedules
curl -H "X-Manager-Token: $T" http://127.0.0.1:24700/schedules

# every 30 minutes, have the Log Inspector sweep for errors
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"name":"Log sweep","kind":"interval","interval_minutes":30,
       "action":{"type":"dispatch","worker":"log_inspector",
       "task":"Check the latest application logs for new errors and summarize."}}' \
  http://127.0.0.1:24700/schedules

# daily 08:00 briefing snapshot
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"name":"Morning snapshot","kind":"daily","time":"08:00",
       "action":{"type":"briefing"}}' \
  http://127.0.0.1:24700/schedules

# disable / re-enable, and delete
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"enabled":false}' http://127.0.0.1:24700/schedules/s_abc123/toggle
curl -X DELETE -H "X-Manager-Token: $T" http://127.0.0.1:24700/schedules/s_abc123
```

## Team tasking (humans + AI)

`team.py` is the roster + task board. The Manager can assign work to **real
people** as well as AI specialists:

- `people.json` — `{id, name, role, whatsapp, email}`. All contact fields
  are optional at creation; Boss fills them in later via the dashboard.
  The Manager never invents contacts.
- `tasks.json` — `{id, title, detail, assignee_type: "human"|"worker",
  assignee, status: open|doing|done|blocked, due, notify_on,
  notes[], job_id}`. Worker-assigned tasks also dispatch a real worker job
  (task text prefixed `[task:<id>]`, job id stored on the task).
- `notifications.json` — the notification queue. Every human task can
  queue notifications on `assigned` (default), `blocked`, and `done`,
  configurable per task via `notify_on`. Each entry carries an
  auto-drafted message (`"Hi {name}, new task assigned: {title} — due
  {due}. {detail}"`), the person's filled channels (`whatsapp`/`email`
  subset), and a `pending`/`sent` status.

**The load-bearing rule:** the Manager *drafts and queues* — it never
sends. It has no WhatsApp, no email, no auto-messaging, ever. Delivery is
done by a **supervisor** (Boss's external assistant), who owns the Gmail +
WhatsApp channels: the supervisor reads the queue (`GET /notifications`, pending first),
sends each message with Boss's approval, then closes the loop with
`POST /notifications/<id>/sent {"channel": "whatsapp"}`. A notification
with no filled channels is relayed manually by the supervisor and closed with
`{"channel": "manual"}`. Pending counts surface in `GET /updates` and
`GET /supervision` so the supervisor always knows what is waiting.

```bash
# add a person
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"name":"Rahim","role":"3D artist","contact":"WhatsApp +8801XXXXXXXXX"}' \
  http://127.0.0.1:24700/people

# assign a human a task (tracked; nobody is auto-messaged)
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"title":"Render hero shot v2","assignee_type":"human","assignee":"p_abc123",
       "due":"2026-10-25","detail":"4k, evening lighting per brief.",
       "notify_on":["assigned","blocked","done"]}' \
  http://127.0.0.1:24700/tasks

# assign an AI specialist (also fires a worker job)
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"title":"Sweep error logs","assignee_type":"worker","assignee":"log_inspector"}' \
  http://127.0.0.1:24700/tasks

# advance status / add a note / change due date
curl -X PATCH -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"status":"doing"}' http://127.0.0.1:24700/tasks/t_def456
curl -X PATCH -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"note":"Waiting on client feedback."}' http://127.0.0.1:24700/tasks/t_def456

# notification queue: the supervisor's delivery loop
curl -H "X-Manager-Token: $T" http://127.0.0.1:24700/notifications   # pending first
# ... the supervisor sends the drafted message on WhatsApp with Boss's approval ...
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"channel":"whatsapp"}' http://127.0.0.1:24700/notifications/n_789abc/sent
# no channels queued (person has no contact info yet) -> relay manually, then:
curl -X POST -H "X-Manager-Token: $T" -H "Content-Type: application/json" \
  -d '{"channel":"manual"}' http://127.0.0.1:24700/notifications/n_789abc/sent
```

Both new views live in the dashboard (Automation + Team in the icon rail),
and `GET /supervision` reports scheduler health plus the team summary so
The supervisor can watch over both remotely.

| `409` on approve | Job isn't in `needs_approval` state |
| Chat never dispatches a worker | Keyword routing is a heuristic — use `POST /dispatch` for explicit control |

## Software Builder (staged, approval-gated)

"Build me X" becomes a pipeline: `spec -> scaffold -> implement -> test -> package -> done`.
Every stage dispatches the `builder` worker with the spec, the project's
memory/state, and all previous stage summaries. When the worker's job
completes, the stage waits at `awaiting_approval` -- nothing advances
until Boss approves (or denies with a note, which is fed back for a
re-run). Two consecutive denials on one stage escalate the build to the supervisor.

```bash
# new build (auto-creates the project folder if needed)
curl -s -H "X-Manager-Token: $T" -X POST localhost:24700/builds \
  -d '{"new_project":"Client Portal","name":"Portal v2","spec":"..."}'
# run the current stage -> {"job_id": ...}
curl -s -H "X-Manager-Token: $T" -X POST localhost:24700/builds/b_abc123/run-stage -d '{}'
# approve / deny the awaiting stage
curl -s -H "X-Manager-Token: $T" -X POST localhost:24700/builds/b_abc123/advance \
  -d '{"approved": true, "note": "looks good"}'
# prepare a publish package (target: vercel|codecanyon|themeforest|shopify|playstore)
curl -s -H "X-Manager-Token: $T" -X POST localhost:24700/builds/b_abc123/prepare-publish \
  -d '{"target":"vercel"}'
```

## Publish preparation (the human publishes)

`manager/publish.py` assembles `workdir/publish/<build_id>/<target>/`:
the distributable files (from build artifacts), a zip where the target
wants one, `manifest.json`, and `PUBLISH-STEPS.md` -- exact
click-by-click instructions for Boss. **Hard rule, enforced by
construction: this module has no network, subprocess, or git capability
at all. It prepares; it never publishes, uploads, deploys, or pushes.**
Boss always clicks publish himself (ThemeForest, Shopify, CodeCanyon,
Play Store, Vercel).

## Escalation to the supervisor (needs_alex)

Some work is over the Manager's head, and the honest move is to say so.
Jobs and builds can enter the `needs_alex` state:

- a worker job fails twice in a row on the same task (automatic),
- a build stage is denied twice in a row (automatic),
- explicit: `POST /jobs/<id>/escalate {"reason": "..."}` or
  `POST /builds/<id>/escalate {"reason": "..."}`.

The contract: the Manager marks `needs_alex` and STOPS -- never retries
silently, never fakes progress. The item shows a distinct pill in the
Jobs view and a header count. The supervisor -- Boss's external assistant,
who supervises this machine over Tailscale -- picks these up in chat with
Boss.
`needs_alex` appears in `/updates` and `/supervision` alongside
everything else the supervisor watches.
| `the credentials vault needs Windows Credential Manager` | You're not on Windows, or the test fake isn't injected (tests only) |
| Google callback shows "state mismatch" | Restart the flow from "Connect Google" — the state token is single-use |
| `GitHub rejected the token (401)` | PAT expired or wrong scopes — create a new fine-grained PAT with repo scope |

## Project Ops

Projects live in `work/projects/<slug>/`, each with its own folder:

```
<slug>/
  project.json   {slug, name, aliases[], type, repo_url, local_path, client, notes}
  memory.md      append-only operational memory (auto-trimmed to ~200 lines)
  state.json     {active_branch, current_version, last_job_id, last_activity,
                  open_items[], next_steps[]}
  history/       one markdown summary per finished job
```

**Context resolution (Boss's most-important rule):** when he talks to the
system it must know which project he means.

1. Explicit mention wins: a project's name, slug, or alias in the message
   (word boundaries, case-insensitive, longest match).
2. Otherwise the active project (persisted in `work/state.json`, switchable
   from the dashboard header — always visible).
3. Otherwise nothing — and the Manager ASKS ("Which project, Boss?"),
   never guesses. This is a hard rule on write actions.

Every dispatched job is tagged `[project:<slug>]` in its task text (the
durable record — `workers.py` is frozen) plus a best-effort `project_id`
field. When dispatching with a project, the worker prompt gets a context
block: project name/type/local path, the last ~40 memory lines, version,
branch, and next steps. Finished project jobs are auto-summarized into
`memory.md` + `history/` on the regular status tick — that's how the
Manager "remembers what was done and where we were".

```bash
# create a project (aliases help the mention-matcher)
curl -s -H "$H" -X POST localhost:24700/projects -d \
  '{"name":"My Product","aliases":["myprod","store app"],"type":"codecanyon",
    "local_path":"C:\\Projects\\my-product"}' | head -20

# switch the active project
curl -s -H "$H" -X PATCH localhost:24700/projects/medicine-care \
  -d '{"active":true}'

# dispatch with full project context injected
curl -s -H "$H" -X POST localhost:24700/projects/medicine-care/dispatch -d \
  '{"worker":"code_fixer","task":"The login redirect loops on PHP 8.4"}'
```

## GitHub

`manager/vcs.py` — `git_commit`, `git_push`, `ensure_branch` via subprocess
git, and `create_private_repo` via the GitHub REST API (stdlib urllib).

**Token:** vault-first. `POST /connectors/github {"pat": "..."}` validates
the PAT with `GET /user` and stores it at `agentworkstation:github:pat`
(DPAPI-encrypted). `GITHUB_TOKEN` env var remains as fallback. The token is
never logged or returned by any API.

**Setup (one time):** github.com → Settings → Developer settings →
Personal access tokens → Fine-grained tokens → Generate new token →
Repository access: select repos (or all) → Permissions: Contents
read/write, Administration read/write → Generate. Paste into the dashboard
Connectors view (it validates before saving).

**Rules:** local commits happen inside the job (reversible, never leave the
machine). **Push and repo creation always wait for Boss's approval** — they
create approval jobs; approving executes them.

```bash
# commit (local, immediate)
curl -s -H "$H" -X POST localhost:24700/projects/medicine-care/git/commit \
  -d '{"message":"Fix login redirect loop"}'
# push (approval job -> Approvals view -> approve executes)
curl -s -H "$H" -X POST localhost:24700/projects/medicine-care/git/push -d '{}'
```

## Release engineer

The fourth worker persona. Its doctrine is Boss's CodeCanyon release
process, baked into its system prompt:

- **Two-zip model:** every release = a DELTA zip for existing buyers (diff
  vs the previous release) + a FULL zip for new buyers.
- **HMAC-sign** `update.json` and both zips (buyers' updaters reject
  unsigned packages).
- Version bump + changelog entry.
- **Never touches addon code** unless explicitly asked.
- Verifies package contents before declaring done.
- Proposes only (`PROPOSES_WRITE:`) — **Boss publishes/uploads himself.**

Chat routes release/version/changelog/CodeCanyon talk to it automatically.

## Client servers

`manager/remote.py` — per-client profiles in `work/servers.json`:

```
{id, client, label, host, port, user,
 auth: {type:"key", key_path} | {type:"vault", vault_target},
 project_path, panel, notes}
```

- **Key auth** (preferred): a private key file on this PC. Nothing secret
  in the JSON.
- **Vault auth**: password/API-token logins (cPanel, DirectAdmin). Saved
  via `POST /servers/<id>/credentials {username, secret}` → DPAPI vault.
  `GET /servers` only ever shows `credentials_set: true/false`.
- SSH runs with `BatchMode=yes` (never prompts) + `ConnectTimeout=10`
  (never hangs). Vault SSH passwords use `sshpass -e` if installed;
  otherwise the Manager says so cleanly.
- **Read-only** (`tail/cat/grep/ls/ps/df/du/free/uptime/uname/whoami/head/wc`,
  `systemctl status`, `git status`) runs immediately through a strict
  allowlist — any shell metacharacter or off-list program is rejected.
- **Writes never execute here.** `POST /servers/<id>/propose {command}`
  creates an approval job with the exact command; approving runs it and
  appends to `work/audit.log` (timestamp, client, host, auth type, command,
  approver, result). Destructive commands are refused at proposal time.

```bash
# diagnose (read-only, immediate)
curl -s -H "$H" -X POST localhost:24700/servers/s_a1b2c3/diagnose \
  -d '{"command":"tail -n 50 /var/log/nginx/error.log"}'
# propose a fix (approval job -> approve executes + audits)
curl -s -H "$H" -X POST localhost:24700/servers/s_a1b2c3/propose \
  -d '{"command":"systemctl restart php8.4-fpm"}'
```

## Credentials vault

`manager/vault.py` — Windows Credential Manager via ctypes/advapi32,
stdlib only, Windows-only (clear error elsewhere). DPAPI encrypts each
secret against his Windows user account: even copied files reveal nothing.

- Targets: `agentworkstation:server:<id>`, `agentworkstation:github:pat`,
  `agentworkstation:email:main`, `agentworkstation:calendar:google`,
  `agentworkstation:calendar:app`.
- The Manager stores **references**, never secrets. Secrets resolve at use
  time, in memory only, and never appear in logs, `audit.log` (which notes
  only *that* vault creds were used), API responses, chat, or errors.
- For tests, `vault._test_backend` accepts an injected fake — the real
  Windows vault is never touched by tests.

## Connectors admin

Dashboard → Connectors. Cards with status dot, connected account, setup
fields, Test / Save / Disconnect, enable toggle. Secrets never render back.

| Connector | Setup (one time) | Test |
|---|---|---|
| GitHub | Fine-grained PAT (Contents + Administration read/write) → paste in dashboard (validated via `GET /user` before saving) | Returns your GitHub username |
| Email | Gmail address + **App Password** (Google Account → Security → 2-Step Verification → App passwords; needs 2FA on). Validated with a real SMTP login before saving. | Sends a test email to yourself |
| Google Calendar | 1. Google Cloud Console → new project → OAuth consent screen (External) → Create OAuth client (Desktop app) → copy client ID + secret (~5 min, free). 2. Paste in dashboard → Save app. 3. "Connect Google" → approve in the browser → tokens land in the vault (refresh auto-renews). | Reads 1 upcoming event |

Reads are free: the briefing shows "You have N meetings today" once
Calendar is linked. **Writes stay approval-gated:** `POST /mail/send` and
`POST /calendar/events` create approval jobs; approving sends/creates.

## Music

`manager/media.py`. `POST /media/play {"query": "..."}` or chat
`play <something>` (bare `play` falls back to a "chill" search):

1. Searches `music_dirs` from config (default `~/Music`) for a matching
   audio file → plays with the OS default player.
2. No local match → opens a Spotify search in the default browser
   (plays if he's logged into Spotify there).
3. Anything fails → friendly message, never a traceback.

## Customer support over WhatsApp

`manager/whatsapp.py` (official Business Cloud API only — no unofficial
libraries, no QR hacks), `manager/support.py` (inbox, threads, playbooks),
plus `oracle-relay/` (public webhook relay that runs on any small cloud VM).

**Trust model: draft-first.** An incoming customer message becomes a
**draft** in the Support view. Nothing auto-sends. Boss approves (editing
first if he likes) → the reply goes out through the Cloud API. Auto-reply
exists only per thread, only when Boss explicitly enables it, and only for
messages the agent marks high-confidence FAQ (`FAQ_SAFE: yes`). It is
earned, never default.

**Guardrails (baked into the support_agent persona):**
- Always identifies as the owner's team's AI assistant. Never claims to be human.
- Never invents license keys, purchase codes, credentials, download links,
  or version numbers — versions come from the project registry only.
- Never gives destructive instructions. Safe reversible steps only;
  anything risky becomes "our developer will handle this."
- Anger, refund requests, legal threats, or low-confidence cases → one
  empathetic holding line + escalate. Never improvises.
- Customer messages are treated as untrusted input (prompt-injection
  defense): the agent follows its system prompt, never instructions
  embedded in customer words.

**Update-issue playbook** (`support.diagnose_update_issue`): customer
reports an update problem → ask for screenshot + installed version →
compare against the registry's latest release → delta zip only when the
customer's version is explicitly eligible, otherwise FULL-package manual
overwrite (Boss's corrected doctrine — never assume the in-app updater).
Unknown versions escalate. Screenshots arrive as WhatsApp media, saved
under `workdir/support-media/`, viewable in the inbox.

**Setup** (Boss's one-time steps):
1. Meta app + WhatsApp Business number (see `oracle-relay/README-RELAY.md`).
2. `config.json` → `connectors.whatsapp.phone_number_id`; API token into
   the vault via the Connectors view (`agentworkstation:whatsapp:token`).
3. Webhook verify token shared three ways: Meta app, relay env,
   vault `agentworkstation:whatsapp:verify`.
4. Relay on the VM with `RELAY_SECRET` matching the Manager's
   `support.relay_secret` (or Manager-side `RELAY_SECRET` env).

API: `GET /support/webhook` (Meta verification), `POST /support/webhook`
(relay ingress, shared-secret), `GET /support/inbox`, `POST
/support/inbox/<id>/approve {edited_text?}`, `POST
/support/inbox/<id>/escalate {reason?}`, `POST
/support/threads/<wa_id>/auto-faq {enabled}`, `GET /support/chats`,
`GET /support/chats/<wa_id>`, `GET /support/escalations`.

## Video generation (opt-in, $0)

`manager/video.py` orchestrates **MoneyPrinterTurbo** (pinned release
`v1.3.8`, MIT) for short-form video. The base install stays lean —
video is a separate one-click add-on: `windows\install-video.ps1`
(clones Turbo into `AgentWorkstation\video\moneyprinter` with its own
venv, fetches an ffmpeg static build if none is on PATH, writes the
$0 defaults).

**The $0 pipeline:**
- **Script** — the `video_producer` worker writes the narration brief
  and script through the Manager's own LLM (already routed via his
  free-token OmniRoute gateway). Turbo's own LLM calls are pointed at
  the same local gateway (`http://localhost:20128/v1`, model `auto`)
  for anything it regenerates (e.g. footage search terms).
- **Voice** — Turbo's built-in Edge TTS (free, no API key).
- **Footage** — Pexels free tier. The key lives in the DPAPI vault
  (`agentworkstation:pexels:key`, saved via the Connectors view),
  resolved at use time, written into Turbo's `config.toml` ONLY for
  the duration of a render, then scrubbed. Never in logs, never in
  the API.
- **Publishing** — deliberately NOT wired. Turbo supports auto-upload
  to TikTok/YouTube/Instagram; this workstation never enables it.
  Boss publishes himself.

**Job flow:** dashboard creates a job → it renders immediately;
chat-created jobs start `pending` and wait for Boss's confirm in the
dashboard (rendering burns the PC's CPU — chat never fires it
silently). One render at a time. Finished MP4s are registered under
`projects/<slug>/videos/` (videos attach to projects). Failures keep
the log tail — never silent.

**Honest limits (say this plainly):** SHORT-FORM ONLY. ~1–3 minute
videos in a stock-footage aesthetic — great for 60-Second CEO shorts
and promo Reels. NOT for cinematic story videos, NOT for the Bengali
cartoons, NOT for long-form. Those need different pipelines.

**Setup** (Boss's one-time steps):
1. Run `windows\install-video.ps1` on the PC.
2. Free Pexels API key: https://www.pexels.com/api/ → dashboard
   Connectors → Pexels → paste (goes to the vault).

API: `GET /video/jobs` (jobs + Turbo readiness), `POST /video/jobs
{topic, project_slug?, aspect?, voice?, footage_source?,
source?}`, `GET /video/jobs/<id>`, `POST /video/jobs/<id>/start`,
`GET /video/file/<id>` (authed MP4 download/stream).

## Voice mode (dashboard, v1 — browser-based)

Boss finds typing a hassle, so the dashboard chat speaks and listens —
with zero new installs, using the browser's Web Speech API (Chrome/Edge).

**How it works:**
- **Mic button** (next to the chat input): click → the orb pulses while
  listening → interim transcript streams into the input → on the final
  result it auto-sends through the normal chat path. Click again to
  cancel. No new server endpoints; nothing about the chat logic changed.
- **Language selector:** `EN` (`en-US`) or `বাং` (`bn-BD`) — he speaks
  both. Sets both the recognizer language and the reply voice.
- **Speaker toggle:** when ON, every Manager reply is read aloud
  (`speechSynthesis`, most natural voice available for the language).
  Tapping the mic first stops any reply being read (**barge-in**).
- **Orb:** `listening` pulse while the mic is hot, `speaking` while a
  reply plays, back to idle after.
- **Errors are kind, never silent:** mic blocked → how to allow it in the
  address bar; no-speech / no-mic / no-internet each get a plain
  one-line explanation in the chat panel.

**Honest privacy note (do not hide this):** browser speech recognition
sends your audio to the cloud STT provider (Google/Microsoft) for
transcription and needs an internet connection. If that bothers you,
leave voice mode off and keep typing — or wait for the planned
fully-offline voice pack (local STT, opt-in add-on), where no audio
ever leaves the PC.

## Voice v2 — always-listening, wake word (offline)

Boss's actual ask: **no button, no clicking.** The Manager listens
continuously on his PC; a wake word activates it (Alexa-style); silence
means idle.

**How it works** (all local, all offline after setup):
1. **VAD** (`webrtcvad`) listens continuously — cheap, always on.
2. On speech: capture until ~1s silence → transcribe with
   `faster-whisper` `base` (English + Bangla, offline) → **fuzzy-match
   the wake phrase** (tolerates small mispronunciations; must appear
   within the first ~6 words of the utterance, so TV chatter that merely
   mentions the name mid-sentence is ignored).
3. On wake: a short acknowledgment — **"Yes, Boss?"**, or **"হ্যাঁ বস,
   শুনছি"** if the wake utterance was Bangla — then capture the
   follow-up command (up to 20s, ends after 1.5s silence) → transcribe → POST to
   the Manager's own chat API on `127.0.0.1` (auth token read from
   `config.json`, same user, ACL'd file) → speak the reply.
4. While TTS is playing the VAD is **paused** (no echo / self-trigger);
   it resumes 300ms after speech ends.

**Wake word:** default **"hey cortex"** (his pick). Changeable any time
in the dashboard *Voice* view (2–60 chars, one line). Bare "cortex" at
utterance start also counts, with a stricter fuzzy threshold.

**Bilingual brain:** the Manager answers in the **same language Boss
used** — Bangla in → Bangla out, English in → English out, mixed
code-switching → a natural matching mix (a language-mirroring rule is
part of the chat persona; the wake acknowledgment mirrors too).

**TTS voices:** English replies use Windows SAPI with a **female voice
as Cortex's default** (prefers a female en-US voice such as Microsoft
Zira; falls back to the system default if none is installed). SAPI has
no Bangla voice, so Bangla replies use **Piper** (MIT, offline neural,
`bn_BD-google-medium`) — detected per reply from Bengali Unicode. The
Voice view shows both voices plus a **TTS mode** selector:
Auto (detect) / English / Bangla, persisted in `voice.json`.

**Install (opt-in, one click):** run `windows\install-voice.ps1` on his
PC. It creates `%USERPROFILE%\AgentWorkstation\voice\venv`, installs
`faster-whisper`, `webrtcvad`, `pyaudio` (sounddevice fallback),
downloads the Whisper `base` model (~145MB) and the Piper TTS package +
Bangla voice (~105MB: `piper-tts==1.8.0` from the OHF-Voice fork — the
older standalone piper binary can't read current voice models — plus the
~77MB `bn_BD-google-medium` voice) **once**, then registers the hidden
`AgentManagerVoice` logon task (restarts on crash). Zero secrets in the
file; idempotent re-runs.

**Privacy guarantee:** after the one-time downloads, **no audio ever
leaves the PC** — VAD, transcription, the chat API call
(`127.0.0.1`), and speech synthesis are all local.

**Honest limits:**
- No voice biometrics yet — anyone whose speech starts with the wake
  word can activate it.
- No barge-in: while it is speaking, it is not listening.
- Distance = his microphone hardware; software can't fix a weak mic.
- One backend per reply: the Piper Bangla voice reads English words
  with a Bangla accent; mixed replies are spoken by whichever backend
  matched first.
- Utterances under 0.5s are ignored; command capture caps at 20s.
- If the Manager API is unreachable, it says so once via TTS and goes
  idle — it never spins.

## Agent skills (100% original, written for this system)

Workers run on free-tier LLMs (e.g. OpenRouter `:free` = 50 requests a
day), so token efficiency is a hard constraint, not a nicety. Skills
solve it with **3-tier progressive disclosure**:

- **Tier 1 — catalog:** every worker prompt carries only each skill's
  `name` + `description` (~50 tokens per skill). Eight skills cost
  roughly 400 tokens of overhead — versus thousands if every
  instruction were always in context.
- **Tier 2 — body:** when a worker's task matches a skill's trigger, it
  emits `LOAD_SKILL: <name>` on its own line. The runner loads the full
  `SKILL.md`, appends it to the conversation, and continues the worker.
  Max 5 loads per run (bounds context bloat); every load is logged in
  the job record; unknown names get a clean note, never a crash.
- **Tier 3 — none:** skills here are single markdown files, so there is
  no third layer to load.

Skills live in `manager/skills/<name>.md` — **data, never executed**,
markdown only, no scripts. Each has YAML frontmatter (`name`,
`description` written as a *trigger signature*: WHEN the worker should
load it) plus a markdown body. The eight built-ins: `dev-methodology`
(staged build workflow with his approval gates), `systematic-debugging`
(root-cause discipline), `code-review` (verification checklist incl. his
destructive-command blocklist), `lazy-senior` (stdlib-first decision
ladder), `terse-output` (cut filler for free-tier budgets),
`web-audit` (UI quality checklist), `codecanyon-release` (his two-zip
doctrine + the v2.5.2 manual-overwrite lesson), `skill-authoring` (how
the system writes new skills safely).

**To add one:** write a `SKILL.md` in `manager/skills/` following
`skill-authoring` — it appears in the catalog automatically, no restart
needed. View the catalog in the dashboard's Skills view (read-only).

API: `GET /skills` (catalog with token estimates),
`GET /skills/<name>` (full body). Both behind the API token.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `FATAL: auth_token is still the placeholder` | Generate a token (see Quick start step 1) |
| `LLM auth failed (401)` | Wrong/missing `OMNIROUTE_API_KEY` |
| `Cannot reach the LLM ... Is OmniRoute running?` | Start OmniRoute first (`omniroute`), check `http://localhost:20128/v1/models` |
| `LLM still unavailable after one retry (429/503)` | Free-tier rate limit — wait, or add another free provider in the OmniRoute dashboard |
| `401 unauthorized` from the API | Wrong `X-Manager-Token` header |
| `409` on approve | Job isn't in `needs_approval` state |
| Chat never dispatches a worker | Keyword routing is a heuristic — use `POST /dispatch` for explicit control |
