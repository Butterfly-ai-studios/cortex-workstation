#!/usr/bin/env python3
"""
Morning briefing CLI for the Manager agent.

Fetches /updates from the local Manager server and prints a warm briefing
for Boss. Always exits 0: if the server is unreachable it prints a graceful
fallback message instead of an error.

Hook this into the OS login sequence (see README: OS-specific setup).
"""

import json
import os
import sys
import urllib.error
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(_HERE, "config.json")


def _fetch_updates():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    api = cfg.get("api", {})
    url = "http://%s:%s/updates" % (
        api.get("bind_host", "127.0.0.1"),
        api.get("port", 24700),
    )
    req = urllib.request.Request(
        url, headers={"X-Manager-Token": cfg.get("auth_token", "")}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp.read().decode("utf-8"))


def _print_briefing(data):
    print(data.get("greeting", "Good morning, Boss."))
    print("Manager briefing -- %s" % data.get("generated_at", ""))
    print()

    approvals = data.get("pending_approvals", [])
    print("Approvals waiting: %d" % len(approvals))
    for a in approvals:
        print(
            "  [%s] %s -- %s"
            % (a.get("job_id"), a.get("worker"), a.get("reason"))
        )
    if not approvals:
        print("  (none -- all clear)")
    print()

    print("Recent jobs:")
    recent = data.get("recent_jobs", [])
    if not recent:
        print("  (no jobs yet)")
    for j in recent:
        print(
            "  [%s] %s -- %s -- %s"
            % (j.get("job_id"), j.get("worker"), j.get("state"), j.get("summary"))
        )
    print()

    servers = data.get("servers", [])
    print("Servers watched: %d" % len(servers))
    for s in servers:
        print("  %s (%s) -- %s" % (s.get("name"), s.get("target"), s.get("status")))
    if not servers:
        print("  (none configured yet)")


def main():
    try:
        _print_briefing(_fetch_updates())
    except Exception:  # noqa: BLE001 - any failure degrades to the fallback
        print("Good morning, Boss.")
        print(
            "The Manager is still waking up (server unreachable) -- "
            "I'll brief you as soon as it's online."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
