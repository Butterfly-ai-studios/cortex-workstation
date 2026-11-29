#!/usr/bin/env python3
"""
Per-client server profiles for the Manager (stdlib only).

Client hosting connections for diagnostics and (approval-gated) fixes.
Profiles live in <workdir>/servers.json::

    [{id, client, label, host, port, user,
      auth: {type: "key", key_path: "~/.ssh/client_key"},
      project_path, panel ("ssh"|"cpanel"|"directadmin"|"other"), notes}]

SECURITY DOCTRINE (Boss's rules):
- Key-based auth ONLY. No passwords anywhere -- not in profiles, not in
  chat, not in logs. key_path points at a private key file on this PC.
- SSH runs with BatchMode=yes (never prompts) and ConnectTimeout=10
  (never hangs). Host keys are accepted on first sight and pinned after.
- READ-ONLY commands run immediately through a strict allowlist.
- WRITES are NEVER executed here. The Manager proposes the exact command;
  it flows through the job approval system, and on approval run_approved()
  executes it and appends a line to workdir/audit.log.
"""

import json
import os
import shlex
import shutil
import subprocess
import threading
import uuid
from datetime import datetime, timezone

# Programs allowed for read-only diagnostics. systemctl/git are restricted
# to their read-only subcommands below. Everything else is rejected.
READONLY_PROGRAMS = (
    "tail", "cat", "grep", "ls", "ps", "df", "du", "free",
    "uptime", "uname", "whoami", "head", "wc",
)
# characters that allow shell escapes -- any command containing these is
# rejected outright, no exceptions.
SHELL_META = (";", "&&", "||", "|", "`", "$", "(", ")", ">", "<", "&", "\n")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


class ServerStore:
    """Client server profiles. Thread-safe, JSON-file backed."""

    def __init__(self, workdir):
        self.workdir = workdir
        self.path = os.path.join(workdir, "servers.json")
        self.audit_path = os.path.join(workdir, "audit.log")
        os.makedirs(workdir, exist_ok=True)
        self._lock = threading.Lock()

    # -- CRUD -----------------------------------------------------------
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _save(self, servers):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(servers, f, indent=2)
        os.replace(tmp, self.path)

    def add(self, client, host, user, label="", port=22, key_path="",
            project_path="", panel="ssh", notes="", auth_type="key",
            vault_target=""):
        client = (client or "").strip()
        host = (host or "").strip()
        user = (user or "").strip()
        if not client or not host or not user:
            raise ValueError("client, host, and user are required")
        try:
            port = int(port)
        except (TypeError, ValueError):
            raise ValueError("port must be a number")
        auth_type = (auth_type or "key").strip().lower()
        if auth_type not in ("key", "vault"):
            raise ValueError("auth_type must be 'key' or 'vault'")
        sid = "s_" + uuid.uuid4().hex[:6]
        if auth_type == "vault":
            # default target is tied to the server id: predictable, unique
            vault_target = (vault_target or "").strip() or \
                "agentworkstation:server:" + sid
            auth = {"type": "vault", "vault_target": vault_target}
        else:
            auth = {"type": "key",
                    "key_path": os.path.expanduser((key_path or "").strip())}
        srv = {
            "id": sid,
            "client": client,
            "label": (label or "").strip() or host,
            "host": host,
            "port": port,
            "user": user,
            "auth": auth,
            "project_path": (project_path or "").strip(),
            "panel": (panel or "ssh").strip().lower(),
            "notes": (notes or "").strip(),
            "created": _now_iso(),
        }
        with self._lock:
            servers = self._load()
            servers.append(srv)
            self._save(servers)
        return dict(srv)

    def list(self):
        with self._lock:
            return [dict(s) for s in self._load()]

    def get(self, sid):
        sid = os.path.basename(sid or "")
        with self._lock:
            for s in self._load():
                if s.get("id") == sid:
                    return dict(s)
        return None

    def remove(self, sid):
        sid = os.path.basename(sid or "")
        with self._lock:
            servers = self._load()
            kept = [s for s in servers if s.get("id") != sid]
            if len(kept) == len(servers):
                return False
            self._save(kept)
            return True

    def set_auth_vault(self, sid, vault_target):
        """Switch a profile to vault auth (after credentials are saved)."""
        sid = os.path.basename(sid or "")
        with self._lock:
            servers = self._load()
            for s in servers:
                if s.get("id") == sid:
                    s["auth"] = {"type": "vault", "vault_target": vault_target}
                    self._save(servers)
                    return dict(s)
        return None

    # -- ssh plumbing -----------------------------------------------------
    @staticmethod
    def _resolve_vault_creds(profile):
        """Resolve (username, secret) from the vault, in memory only.

        Raises RuntimeError with a secret-free message on any problem.
        """
        import vault
        target = (profile.get("auth") or {}).get("vault_target", "")
        if not target:
            raise RuntimeError("server profile has no vault target configured")
        try:
            username, secret = vault.vault_get(target)
        except Exception:
            raise RuntimeError(
                "no login stored in the vault for this server "
                "(save it in the Servers view first)")
        if not secret:
            raise RuntimeError("vault entry is empty for this server")
        return (username or profile.get("user", "")), secret

    @classmethod
    def _ssh_base(cls, profile):
        if shutil.which("ssh") is None:
            raise RuntimeError("the ssh client is not installed on this machine")
        auth = profile.get("auth") or {"type": "key"}
        user = profile["user"]
        extra_env = None
        prefix = []
        if auth.get("type") == "vault":
            # Password/API-token login: resolve at use time, never stored.
            # Needs sshpass; key auth stays the preferred path.
            if shutil.which("sshpass") is None:
                raise RuntimeError(
                    "vault login needs the 'sshpass' tool for SSH password "
                    "auth (or switch this server to key auth)")
            username, secret = cls._resolve_vault_creds(profile)
            user = username or user
            prefix = ["sshpass", "-e"]
            extra_env = {"SSHPASS": secret}
        cmd = prefix + [
            "ssh",
            "-o", "BatchMode=yes",        # never prompt for a password
            "-o", "ConnectTimeout=10",    # never hang
            "-o", "StrictHostKeyChecking=accept-new",
            "-p", str(profile.get("port", 22)),
        ]
        key_path = (auth.get("key_path") or "") if auth.get("type") == "key" else ""
        if key_path:
            key_path = os.path.expanduser(key_path)
            if not os.path.isfile(key_path):
                raise RuntimeError("key file not found: %s" % key_path)
            cmd += ["-i", key_path]
        cmd.append("%s@%s" % (user, profile["host"]))
        return cmd, extra_env

    def _exec(self, profile, remote_cmd):
        """Run one command over SSH. Returns (ok, stdout, stderr)."""
        try:
            base, extra_env = self._ssh_base(profile)
        except RuntimeError as e:
            return False, "", str(e)
        env = None
        if extra_env:
            env = dict(os.environ)
            env.update(extra_env)
        try:
            proc = subprocess.run(
                base + [remote_cmd],
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return False, "", "ssh timed out after 30s"
        except OSError as e:
            return False, "", "could not run ssh: %s" % e
        return (proc.returncode == 0, proc.stdout, proc.stderr)

    def credentials_set(self, profile):
        """True if this server has usable login credentials configured."""
        auth = profile.get("auth") or {"type": "key"}
        if auth.get("type") == "vault":
            import vault
            return vault.vault_exists(auth.get("vault_target", ""))
        return True  # key auth: keys live on disk (empty path = default keys)

    def test_connection(self, profile):
        """Clean True/False + reason. No password prompts, no hangs."""
        ok, out, err = self._exec(profile, "true")
        if ok:
            return {"ok": True, "reason": "connected"}
        reason = (err or out or "connection failed").strip().splitlines()
        return {"ok": False, "reason": reason[0][:200] if reason else "failed"}

    # -- read-only diagnostics --------------------------------------------
    @staticmethod
    def _readonly_check(command):
        """Validate a command against the read-only allowlist."""
        cmd = (command or "").strip()
        if not cmd:
            return "empty command"
        for meta in SHELL_META:
            if meta in cmd:
                return ("rejected: shell metacharacter %r -- read-only commands "
                        "must be a single simple invocation" % meta)
        try:
            parts = shlex.split(cmd)
        except ValueError as e:
            return "rejected: cannot parse command (%s)" % e
        if not parts:
            return "empty command"
        prog = os.path.basename(parts[0])
        args = parts[1:]
        if prog == "systemctl":
            if args[:1] == ["status"]:
                return None
            return "rejected: systemctl is read-only here (only 'status')"
        if prog == "git":
            if args[:1] == ["status"]:
                return None
            return "rejected: git is read-only here (only 'status')"
        if prog in READONLY_PROGRAMS:
            return None
        return ("rejected: %r is not on the read-only allowlist "
                "(tail/cat/grep/ls/ps/df/du/free/uptime/uname/whoami/head/wc, "
                "systemctl status, git status)" % prog)

    def run_readonly(self, profile, command):
        """Run an allowlisted read-only command. Rejects everything else."""
        problem = self._readonly_check(command)
        if problem:
            return {"ok": False, "error": problem}
        ok, out, err = self._exec(profile, command.strip())
        if not ok:
            return {"ok": False, "error": (err or out or "remote failed")[:800]}
        return {"ok": True, "output": out[-4000:]}

    # -- approval-gated writes ----------------------------------------------
    def propose_write(self, profile, command):
        """Validate a proposed write command (never executes).

        Returns the exact command text for the approval job. Destructive
        commands are refused at proposal time.
        """
        cmd = (command or "").strip()
        if not cmd:
            raise ValueError("command is required")
        lowered = cmd.lower()
        destructive = ("rm -rf", "drop database", "mkfs", "dd if=", "reboot",
                       "shutdown", ":(){", "mkswap")
        for d in destructive:
            if d in lowered:
                raise ValueError(
                    "refused: destructive commands are never proposed (%r)" % d)
        return cmd

    def run_approved(self, profile, command, approved_by="Boss"):
        """Execute a previously-approved write. Appends to audit.log."""
        ok, out, err = self._exec(profile, command.strip())
        entry = {
            "at": _now_iso(),
            "client": profile.get("client"),
            "host": profile.get("host"),
            # never log secrets: only record THAT vault creds were used
            "auth": ("vault" if (profile.get("auth") or {}).get("type") == "vault"
                     else "key"),
            "command": command.strip()[:500],
            "approved_by": approved_by,
            "ok": bool(ok),
            "summary": ((out or err or "").strip().splitlines() or [""])[0][:300],
        }
        with self._lock:
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        if not ok:
            return {"ok": False, "error": (err or out or "remote failed")[:800],
                    "audited": True}
        return {"ok": True, "output": out[-4000:], "audited": True}

    def audit_tail(self, limit=50):
        try:
            with open(self.audit_path, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            return []
        out = []
        for line in lines[-max(1, limit):]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
