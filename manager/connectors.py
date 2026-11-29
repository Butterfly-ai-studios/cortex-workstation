#!/usr/bin/env python3
"""
Connector registry for the Manager (stdlib only).

Connectors link the Manager to the outside world: GitHub, email, Google
Calendar. Every connector:

  {id, name, blurb, enabled, status() -> {connected, detail}, test()}

DESIGN RULES (Boss's trust boundary):
- ALL secrets live in the Windows Credential Manager vault (DPAPI).
  The API and the dashboard never return a secret -- only "saved"/status.
- Connectors never auto-send anything. Email sends and calendar event
  creation always go through the job approval flow.
- status() is cheap and read-only; test() may touch the network.

Enabled flags persist in <workdir>/connectors.json.
"""

import json
import os
import threading

import vault  # noqa: E402


def _vault_flag(target):
    try:
        return vault.vault_exists(target)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Connector definitions. status()/test() import their modules lazily so one
# broken connector can never break the registry.
# ---------------------------------------------------------------------------
def _github_status():
    import vcs
    token = vcs.get_token()
    return {
        "connected": bool(token),
        "detail": "token saved" if token else "no token saved",
    }


def _github_test():
    import vcs
    token = vcs.get_token()
    if not token:
        return {"ok": False, "error": "no GitHub token saved yet"}
    return vcs.whoami(token)


def _email_status():
    ok = _vault_flag("agentworkstation:email:main")
    return {
        "connected": ok,
        "detail": "app password saved" if ok else "not configured",
    }


def _email_test():
    try:
        import mail
        return mail.test_connection()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}


def _calendar_status():
    app = _vault_flag("agentworkstation:calendar:app")
    tok = _vault_flag("agentworkstation:calendar:google")
    if tok:
        return {"connected": True, "detail": "Google account linked"}
    if app:
        return {"connected": False,
                "detail": "app registered -- click Connect Google"}
    return {"connected": False, "detail": "not configured"}


def _calendar_test():
    try:
        import gcal
        evts = gcal.list_events(max_results=1)
        return {"ok": True,
                "detail": "calendar reachable (%d upcoming shown)"
                          % len(evts.get("events", []))}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}


def _pexels_status():
    ok = _vault_flag("agentworkstation:pexels:key")
    return {
        "connected": ok,
        "detail": "API key saved" if ok else "not configured (free signup)",
    }


def _pexels_test():
    """Validate the vault-held Pexels key with one cheap search call."""
    try:
        _, secret = vault.vault_get("agentworkstation:pexels:key")
    except vault.VaultError:
        return {"ok": False, "error": "no Pexels key saved yet"}
    import urllib.request
    req = urllib.request.Request(
        "https://api.pexels.com/v1/search?query=test&per_page=1",
        headers={"Authorization": secret},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status == 200:
                return {"ok": True, "detail": "Pexels API reachable"}
            return {"ok": False,
                    "error": "Pexels answered HTTP %d" % resp.status}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "Pexels check failed: %s" % str(e)[:160]}


CONNECTORS = [
    {
        "id": "github",
        "name": "GitHub",
        "blurb": "Commit, push, and create private repos from projects.",
        "status": _github_status,
        "test": _github_test,
    },
    {
        "id": "email",
        "name": "Email",
        "blurb": "Send mail and read the inbox (Gmail app password).",
        "status": _email_status,
        "test": _email_test,
    },
    {
        "id": "calendar",
        "name": "Google Calendar",
        "blurb": "Read events for briefings; create events with approval.",
        "status": _calendar_status,
        "test": _calendar_test,
    },
    {
        "id": "pexels",
        "name": "Pexels",
        "blurb": "Free stock footage for the video add-on (free API key).",
        "status": _pexels_status,
        "test": _pexels_test,
    },
]


class ConnectorStore:
    """Enabled flags for connectors. Thread-safe, JSON-file backed."""

    def __init__(self, workdir):
        self.path = os.path.join(workdir, "connectors.json")
        os.makedirs(workdir, exist_ok=True)
        self._lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save(self, data):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.path)

    def is_enabled(self, cid):
        with self._lock:
            return bool(self._load().get(cid, True))  # default on

    def set_enabled(self, cid, enabled):
        if cid not in {c["id"] for c in CONNECTORS}:
            raise ValueError("unknown connector %r" % cid)
        with self._lock:
            data = self._load()
            data[cid] = bool(enabled)
            self._save(data)
        return bool(enabled)

    def list(self):
        """Full connector cards for the dashboard. Never includes secrets."""
        out = []
        for c in CONNECTORS:
            try:
                st = c["status"]()
            except Exception as e:  # noqa: BLE001 -- one bad connector
                st = {"connected": False, "detail": "status check failed"}
            card = {
                "id": c["id"],
                "name": c["name"],
                "blurb": c["blurb"],
                "enabled": self.is_enabled(c["id"]),
                "connected": bool(st.get("connected")),
                "detail": st.get("detail", ""),
            }
            out.append(card)
        return out

    def test(self, cid):
        for c in CONNECTORS:
            if c["id"] == cid:
                try:
                    return c["test"]()
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "error": str(e)[:200]}
        raise ValueError("unknown connector %r" % cid)
