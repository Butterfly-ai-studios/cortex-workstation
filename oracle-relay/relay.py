#!/usr/bin/env python3
"""
WhatsApp webhook relay for the Manager (stdlib only).

Runs on a PUBLIC host (e.g. a small cloud VM). Meta's WhatsApp Business Cloud
API cannot reach his Windows PC directly, so:

    Meta Cloud API --(public HTTPS)--> this relay --(Tailscale)--> Manager

This relay holds NO customer data and NO WhatsApp secrets beyond:
  WHATSAPP_VERIFY_TOKEN  -- answers Meta's webhook verification handshake
  WHATSAPP_APP_SECRET    -- (optional) verifies X-Hub-Signature-256
  RELAY_SECRET           -- shared secret, forwarded as X-Relay-Secret so the
                            Manager knows the payload came from this relay
  MANAGER_URL            -- e.g. http://100.x.y.z:24700/support/webhook
                            (the Manager's Tailscale address)

Every request is forwarded and forgotten. Nothing is logged except
timestamps and HTTP statuses -- never message text, never phone numbers.

SECURITY: WHATSAPP_APP_SECRET is REQUIRED (fail-closed). Without
X-Hub-Signature-256 verification, anyone who discovers this relay's URL
could post forged "customer" webhooks into the Manager.
"""

import hashlib
import hmac
import json
import os
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc).isoformat()


def _env(name, default=""):
    return os.environ.get(name, default)


class RelayHandler(BaseHTTPRequestHandler):
    server_version = "ManagerRelay/1.0"

    def log_message(self, fmt, *args):  # compact, data-free access log
        sys.stderr.write("[relay] %s %s\n" % (_now(), fmt % args))

    def _send(self, code, body=b"", ctype="text/plain"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # Meta's webhook verification handshake.
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        mode = query.get("hub.mode", [""])[0]
        token = query.get("hub.verify_token", [""])[0]
        challenge = query.get("hub.challenge", [""])[0]
        expected = _env("WHATSAPP_VERIFY_TOKEN")
        if (mode == "subscribe" and challenge and expected
                and hmac.compare_digest(token, expected)):
            sys.stderr.write("[relay] %s webhook verified\n" % _now())
            return self._send(200, challenge)
        return self._send(403, "verification failed")

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0 or length > 2 * 1024 * 1024:
            return self._send(400, "bad body")
        raw = self.rfile.read(length)

        # REQUIRED: verify Meta's signature so only Meta can post here.
        # Fail-closed: the relay refuses to start without
        # WHATSAPP_APP_SECRET (see main()).
        app_secret = _env("WHATSAPP_APP_SECRET")
        sig = self.headers.get("X-Hub-Signature-256", "")
        expect = "sha256=" + hmac.new(
            app_secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expect):
            return self._send(403, "bad signature")
        try:
            json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._send(400, "bad json")

        manager_url = _env("MANAGER_URL")
        relay_secret = _env("RELAY_SECRET")
        if not manager_url or not relay_secret:
            sys.stderr.write("[relay] %s MANAGER_URL/RELAY_SECRET not set\n"
                             % _now())
            return self._send(500, "relay not configured")
        req = urllib.request.Request(
            manager_url, data=raw,
            headers={"Content-Type": "application/json",
                     "X-Relay-Secret": relay_secret},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                code = resp.status
        except Exception as e:  # noqa: BLE001 -- relay must never crash
            sys.stderr.write("[relay] %s forward failed: %s\n"
                             % (_now(), str(e)[:120]))
            return self._send(502, "manager unreachable")
        # Meta only needs a fast 200; the Manager's own response is internal.
        sys.stderr.write("[relay] %s forwarded -> %s\n" % (_now(), code))
        return self._send(200, "ok")


def main():
    port = int(_env("PORT", "24701"))
    missing = [v for v in ("WHATSAPP_VERIFY_TOKEN", "WHATSAPP_APP_SECRET",
                           "RELAY_SECRET", "MANAGER_URL")
               if not _env(v)]
    if missing:
        sys.stderr.write(
            "FATAL: missing env vars: %s\n"
            "See README-RELAY.md for setup.\n" % ", ".join(missing))
        return 1
    srv = ThreadingHTTPServer(("0.0.0.0", port), RelayHandler)
    print("Relay listening on :%s -- forwarding to the Manager" % port,
          flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
