#!/usr/bin/env python3
"""
Google Calendar connector for the Manager (stdlib urllib only).

Full OAuth2 flow against a free Google Cloud OAuth client that Boss
creates once (~5 minutes, README has the steps):

  1. POST /connectors/calendar/app {client_id, client_secret} -> vault
     (agentworkstation:calendar:app; username=client_id, secret=client_secret)
  2. GET /connectors/calendar/auth-url -> Google consent URL. The redirect
     goes to http://localhost:<port>/connectors/calendar/callback on his PC.
  3. Google redirects back with ?code=... -> exchanged for tokens; the
     refresh_token is stored in the vault (agentworkstation:calendar:google).
     Access tokens auto-refresh on expiry.

RULE: reads are free; event creation always goes through the job approval
flow. Secrets never leave the vault.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import vault  # noqa: E402

APP_TARGET = "agentworkstation:calendar:app"
TOK_TARGET = "agentworkstation:calendar:google"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CAL_API = "https://www.googleapis.com/calendar/v3"
SCOPES = "https://www.googleapis.com/auth/calendar"


class CalError(Exception):
    pass


def _state_path(workdir):
    # workdir arrives already resolved to an absolute path (llm.resolve_workdir),
    # so project data - including this OAuth state file - can live on any drive.
    return os.path.join(workdir, ".gcal_oauth_state")


def save_app_creds(client_id, client_secret):
    client_id = (client_id or "").strip()
    client_secret = (client_secret or "").strip()
    if not client_id or not client_secret:
        raise CalError("client_id and client_secret are required")
    vault.vault_set(APP_TARGET, client_id, client_secret)
    return {"ok": True}


def _app_creds():
    try:
        client_id, client_secret = vault.vault_get(APP_TARGET)
    except Exception:
        raise CalError("no Google OAuth app saved yet")
    if not client_id or not client_secret:
        raise CalError("saved Google OAuth app is incomplete")
    return client_id, client_secret


def redirect_uri(port):
    return "http://localhost:%d/connectors/calendar/callback" % int(port)


def auth_url(port, workdir):
    """Build the Google consent URL. Stores a CSRF state token locally."""
    client_id, _ = _app_creds()
    import secrets
    state = secrets.token_hex(16)
    try:
        with open(_state_path(workdir), "w", encoding="utf-8") as f:
            f.write(state)
    except OSError as e:
        raise CalError("cannot store oauth state: %s" % e)
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(port),
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",  # <-- refresh_token
        "prompt": "consent",       # <-- force refresh_token every time
        "state": state,
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def _post_form(url, fields):
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise CalError("Google token error (%s): %s" % (e.code, detail))
    except urllib.error.URLError as e:
        raise CalError("cannot reach Google: %s" % e.reason)


def handle_callback(code, state, port, workdir):
    """Exchange the callback code for tokens; store refresh_token in vault."""
    code = (code or "").strip()
    state = (state or "").strip()
    if not code:
        raise CalError("missing code in callback")
    try:
        with open(_state_path(workdir), "r", encoding="utf-8") as f:
            expected = f.read().strip()
    except OSError:
        expected = ""
    if not expected or state != expected:
        raise CalError("state mismatch -- possible CSRF, aborting")
    try:
        os.remove(_state_path(workdir))
    except OSError:
        pass
    client_id, client_secret = _app_creds()
    body = _post_form(TOKEN_URL, {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri(port),
        "grant_type": "authorization_code",
    })
    if "refresh_token" not in body:
        raise CalError("Google did not return a refresh token "
                       "(revoke access and reconnect)")
    vault.vault_set(TOK_TARGET, "oauth", json.dumps({
        "refresh_token": body["refresh_token"],
        "access_token": body.get("access_token", ""),
        "expiry": time.time() + int(body.get("expires_in", 3600)) - 60,
    }))
    return {"ok": True}


def _tokens():
    try:
        _, secret = vault.vault_get(TOK_TARGET)
        toks = json.loads(secret)
    except Exception:
        raise CalError("Google Calendar is not connected yet")
    return toks


def _save_tokens(toks):
    vault.vault_set(TOK_TARGET, "oauth", json.dumps(toks))


def _access_token():
    toks = _tokens()
    if toks.get("access_token") and toks.get("expiry", 0) > time.time():
        return toks["access_token"]
    # refresh
    client_id, client_secret = _app_creds()
    body = _post_form(TOKEN_URL, {
        "refresh_token": toks["refresh_token"],
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
    })
    toks["access_token"] = body.get("access_token", "")
    toks["expiry"] = time.time() + int(body.get("expires_in", 3600)) - 60
    _save_tokens(toks)
    return toks["access_token"]


def _api(method, path, token, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        CAL_API + path, data=data, method=method,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise CalError("Calendar API error (%s): %s" % (e.code, detail))
    except urllib.error.URLError as e:
        raise CalError("cannot reach Google Calendar: %s" % e.reason)


def list_events(time_min=None, time_max=None, max_results=10):
    token = _access_token()
    params = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": str(max(1, min(int(max_results or 10), 50))),
    }
    if time_min:
        params["timeMin"] = time_min
    if time_max:
        params["timeMax"] = time_max
    body = _api("GET", "/calendars/primary/events?" + urllib.parse.urlencode(params),
                token)
    events = []
    for e in body.get("items", []):
        start = (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date", "")
        events.append({
            "id": e.get("id", ""),
            "summary": e.get("summary", "(no title)"),
            "start": start,
            "link": e.get("htmlLink", ""),
        })
    return {"ok": True, "events": events}


def create_event(summary, start, end, description=""):
    """Create a calendar event. Only called from an approved job action."""
    summary = (summary or "").strip()
    if not summary or not start or not end:
        raise CalError("summary, start, and end are required "
                       "(RFC3339, e.g. 2026-10-20T09:00:00-06:00)")
    token = _access_token()
    body = _api("POST", "/calendars/primary/events", token, {
        "summary": summary,
        "description": description or "",
        "start": {"dateTime": start},
        "end": {"dateTime": end},
    })
    return {"ok": True, "id": body.get("id", ""), "link": body.get("htmlLink", "")}


def disconnect():
    vault.vault_delete(TOK_TARGET)
    return {"ok": True}
