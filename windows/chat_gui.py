#!/usr/bin/env python3
"""
Manager Chat - the on-computer AI interface for the Manager agent.

Stdlib only (tkinter). Talks to the local Manager server over its JSON API,
using the auth token from manager/config.json. Dark theme, non-blocking
network calls, and a friendly message when the server is down.
"""

import json
import os
import threading
import tkinter as tk
import urllib.error
import urllib.request
from tkinter import scrolledtext

APP_TITLE = "Manager"

# -- dark theme ---------------------------------------------------------------
BG      = "#1e1e1e"  # window
PANEL   = "#252526"  # history pane
INPUTBG = "#2d2d2d"  # input box
FG      = "#d4d4d4"  # main text
MUTED   = "#808080"  # system lines
ACCENT  = "#0e639c"  # send button
BOSS    = "#4da3ff"  # user's messages
MANAGER = "#7bd88a"  # manager's messages


def find_config():
    """Locate manager/config.json next to this script or in the default home."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "manager", "config.json"),
        os.path.join(os.path.expanduser("~"), "AgentWorkstation",
                     "manager", "config.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


class ManagerApi:
    """Tiny JSON client for the Manager server."""

    def __init__(self, base_url, token, timeout=90):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _request(self, method, path, payload=None):
        data = None
        headers = {
            "X-Manager-Token": self.token,
            "Content-Type": "application/json",
        }
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise RuntimeError("bad_token")
            raise RuntimeError("http_%d" % exc.code)
        except (urllib.error.URLError, OSError, TimeoutError):
            raise RuntimeError("unreachable")

    def status(self):
        return self._request("GET", "/status")

    def chat(self, message):
        return self._request("POST", "/chat", {"message": message})


class ChatApp:
    def __init__(self, root, api, manager_name):
        self.root = root
        self.api = api
        self.manager_name = manager_name
        self.busy = False

        root.title(APP_TITLE)
        root.geometry("640x520")
        root.minsize(420, 360)
        root.configure(bg=BG)

        # -- history pane --
        self.history = scrolledtext.ScrolledText(
            root, wrap=tk.WORD, state=tk.DISABLED, bg=PANEL, fg=FG,
            insertbackground=FG, relief=tk.FLAT, padx=10, pady=10,
            font=("Segoe UI", 10),
        )
        self.history.pack(fill=tk.BOTH, expand=True, padx=10, pady=(10, 6))
        self.history.tag_config("boss", foreground=BOSS, font=("Segoe UI", 10, "bold"))
        self.history.tag_config("manager", foreground=MANAGER, font=("Segoe UI", 10, "bold"))
        self.history.tag_config("system", foreground=MUTED, font=("Segoe UI", 9, "italic"))
        self.history.tag_config("body", foreground=FG)

        # -- status bar --
        self.status_var = tk.StringVar(value="Connecting...")
        tk.Label(root, textvariable=self.status_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 8), anchor="w").pack(fill=tk.X, padx=12)

        # -- input row --
        row = tk.Frame(root, bg=BG)
        row.pack(fill=tk.X, padx=10, pady=(4, 10))

        self.input = tk.Text(row, height=3, wrap=tk.WORD, bg=INPUTBG, fg=FG,
                             insertbackground=FG, relief=tk.FLAT,
                             font=("Segoe UI", 10), padx=8, pady=8)
        self.input.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.input.bind("<Return>", self._on_enter)
        self.input.focus_set()

        self.send_btn = tk.Button(row, text="Send", command=self.send,
                                 bg=ACCENT, fg="white", relief=tk.FLAT,
                                 font=("Segoe UI", 10, "bold"),
                                 padx=18, cursor="hand2",
                                 activebackground="#1177bb", activeforeground="white")
        self.send_btn.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))

        self._append("system",
                     "%s is ready. Ask me anything - I can inspect logs, "
                     "diagnose issues, and assign jobs to my worker agents.\n"
                     "Reminder: I only look around on my own. Anything that "
                     "changes your system waits for your approval first."
                     % manager_name)
        threading.Thread(target=self._check_server, daemon=True).start()

    # -- ui helpers -----------------------------------------------------------
    def _append(self, tag, who, text=None):
        self.history.configure(state=tk.NORMAL)
        if text is None:
            self.history.insert(tk.END, who + "\n", tag)
        else:
            self.history.insert(tk.END, who + "\n", tag)
            self.history.insert(tk.END, text + "\n\n", "body")
        self.history.configure(state=tk.DISABLED)
        self.history.see(tk.END)

    def _on_enter(self, event):
        if event.state & 0x1:  # Shift+Return = newline
            return None
        self.send()
        return "break"

    # -- networking (off the UI thread) ---------------------------------------
    def _check_server(self):
        try:
            info = self.api.status()
            name = info.get("manager", self.manager_name)
            self.root.after(0, self.status_var.set,
                            "%s online - %d worker(s) ready" % (
                                name, len(info.get("workers", []))))
        except RuntimeError as exc:
            msg = ("Offline - the Manager server is not answering. "
                   "It starts automatically at logon; if you just installed, "
                   "give it a minute, or re-run install.ps1.")
            if str(exc) == "bad_token":
                msg = ("Offline - the token in config.json does not match. "
                       "Re-run install.ps1 to fix it.")
            self.root.after(0, self.status_var.set, msg.split(" - ")[0])
            self.root.after(0, self._append, "system", msg)

    def send(self):
        if self.busy:
            return
        text = self.input.get("1.0", tk.END).strip()
        if not text:
            return
        self.input.delete("1.0", tk.END)
        self._append("boss", "Boss", text)
        self._set_busy(True)
        threading.Thread(target=self._do_chat, args=(text,), daemon=True).start()

    def _set_busy(self, busy):
        self.busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        self.root.after(0, self.send_btn.configure, {"state": state})
        if busy:
            self.root.after(0, self.status_var.set, "%s is thinking..." % self.manager_name)

    def _do_chat(self, text):
        try:
            resp = self.api.chat(text)
            reply = resp.get("reply", "(no reply)")
            note = resp.get("dispatched")
            if note:
                reply += "\n\n[Job %s assigned to %s]" % (
                    note.get("job_id"), note.get("worker"))
            self.root.after(0, self._append, "manager", self.manager_name, reply)
            self.root.after(0, self.status_var.set, "Online")
        except RuntimeError as exc:
            if str(exc) == "unreachable":
                friendly = ("I can't reach the Manager server right now. "
                            "It starts automatically at logon - if you just "
                            "installed, give it a minute, or re-run install.ps1.")
            elif str(exc) == "bad_token":
                friendly = ("My security token doesn't match the server's. "
                            "Re-run install.ps1 to fix it.")
            else:
                friendly = "Something went wrong talking to the server (%s)." % exc
            self.root.after(0, self._append, "system", friendly)
            self.root.after(0, self.status_var.set, "Offline")
        finally:
            self.root.after(0, self._set_busy, False)


def main():
    cfg_path = find_config()
    if not cfg_path:
        raise SystemExit(
            "config.json not found. Run install.ps1 first, then open this chat again."
        )
    with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    api_cfg = cfg.get("api", {})
    base_url = "http://%s:%s" % (api_cfg.get("bind_host", "127.0.0.1"),
                                 api_cfg.get("port", 24700))
    api = ManagerApi(base_url, cfg.get("auth_token", ""),
                     timeout=int(cfg.get("llm", {}).get("timeout_seconds", 90)) + 30)

    root = tk.Tk()
    try:
        root.iconbitmap("")  # default icon; never fail on it
    except Exception:
        pass
    ChatApp(root, api, cfg.get("manager_name", "Manager"))
    root.mainloop()


if __name__ == "__main__":
    main()
