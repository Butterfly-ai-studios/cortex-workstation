# Manager on Windows — click-by-click guide

Your Manager is an AI agent that lives on your PC. You talk to it. It greets you
with a briefing every time you open your computer. It gives jobs to worker
agents (Log Inspector, Code Fixer, System Admin). An external assistant can supervise it.

**Your rules are always on:**
- Looking around (reading logs, checking status) happens automatically.
- Anything that *changes* your system is only ever **proposed** — it waits for
  YOUR approval first.
- Destructive commands (deleting everything, dropping databases, rebooting)
  are blocked. They will never run.

---

## What you need first

- Windows 10 or 11.
- The `agent-workstation` folder on your PC (your assistant gives it to you). Inside it:
  `manager\` (the brain) and `windows\` (this installer).

## Step 1 — Install (one click)

1. Open the `windows` folder.
2. Right-click `install.ps1` → **Run with PowerShell**.
3. Say **Yes** when Windows asks for administrator rights.
4. Wait. It installs Python, Node.js, and OmniRoute, copies the Manager to
   `C:\Users\<you>\AgentWorkstation`, creates your secret token, and sets up
   the automatic start.

**What success looks like:** the last lines say "Manager installed
successfully, Boss." A **Manager Chat** icon appears on your Desktop.

## Step 2 — Connect the free AI brain (one time)

1. Open a terminal (press Win+R, type `cmd`, Enter).
2. Run: `omniroute`
3. Open http://localhost:20128 in your browser.
4. Add your free provider keys (OpenRouter `:free`, Groq, Gemini, or
   Cloudflare Workers AI). You create these keys yourself on each provider's
   site — free, no card. Never paste keys into chat.

**What success looks like:** the OmniRoute dashboard shows a provider as
connected. Leave the `omniroute` window running (or start it when you need
the Manager to think).

## Step 3 — Talk to your Manager

- Double-click the **Manager Chat** icon on your Desktop.
- Say hello. Ask it anything, e.g. "check my server logs" or
  "what jobs are waiting for approval?"

Every time you log on to Windows, you also get a **"Welcome back, Boss"**
popup plus a short spoken briefing: approvals waiting and the latest job.

## Step 4 — Remote supervision by your assistant (optional, recommended)

1. In your `AgentWorkstation` folder, right-click `setup-remote.ps1` →
   **Run with PowerShell**. Say **Yes** to administrator rights.
2. Open **Tailscale** from the system tray (bottom-right), sign in, make sure
   it says Connected.
3. Tell your assistant **"remote is ready"**. It joins your private network
   — approve it once in your Tailscale admin console.
4. Your assistant sends you its public SSH key in chat. Run in PowerShell:
   `notepad $env:USERPROFILE\.ssh\authorized_keys`
   Paste the key on its own line, save, close. That key is the only way in —
   no password is ever used.
5. Keep the PC on (or set it to never sleep) while you want supervision.

**What your assistant can then do:** check the Manager's health, review jobs, guide it,
and answer you from your phone when you're outside ("ask your assistant, it asks the
Manager"). **To revoke:** remove the assistant's device in Tailscale, or delete the
key line from `authorized_keys`.

---

## Where your stuff lives

- `C:\Users\<you>\AgentWorkstation\manager\` — the Manager itself.
- `...\manager\config.json` — settings **and your secret token**.
  Never share this file.
- `...\manager\work\jobs\` — every job the workers ran, with results.
- `C:\Users\<you>\AgentWorkstation\chat_gui.py` — the chat window.

## Change the Manager's name or voice

- **Name:** open `config.json`, change `"manager_name"`, save, log off and on.
- **Voice:** Windows Settings → Time & language → Speech → pick a voice.
  The greeting uses it automatically.

## Uninstall (clean removal)

1. In PowerShell: `Unregister-ScheduledTask -TaskName AgentManagerServer -Confirm:$false`
2. Same for `AgentManagerGreet`.
3. Delete the `C:\Users\<you>\AgentWorkstation` folder.
4. Delete the Desktop shortcut. Done — nothing else was changed.

## If something goes wrong

- **Chat says "Offline":** the server starts at logon — wait a minute after
  booting. Still offline? Re-run `install.ps1`.
- **"Bad token":** re-run `install.ps1` (it keeps your data, fixes the token).
- **No greeting popup:** check that the task exists:
  `Get-ScheduledTask -TaskName AgentManagerGreet`. Re-run `install.ps1` if missing.
- **OmniRoute not found:** reboot after install (PATH refresh), then try again.
- **Python errors:** you need Python 3.10 or newer — `install.ps1` installs 3.12.

Still stuck? Tell your assistant what the screen says.
