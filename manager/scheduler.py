#!/usr/bin/env python3
"""
Automation engine for the Manager: schedules + triggers (stdlib only).

Schedules live in <workdir>/schedules.json, each one::

    {id, name, kind: "interval" | "daily",
     interval_minutes (int, for kind="interval") |
     time ("HH:MM" 24h, for kind="daily"),
     action: {type: "dispatch", worker: <worker id>, task: "..."}
           | {type: "briefing"},
     enabled: bool, last_run: iso-string | None, last_error: str,
     recent_job_ids: [last few job ids fired by this schedule]}

``Scheduler.start(runner, briefing_fn)`` launches a daemon thread ticking
every 30 seconds. Due schedules either dispatch a job through the
WorkerRunner (the task text is prefixed ``[schedule:<id>]`` for
traceability -- workers.py is frozen, so tagging lives here) or snapshot
a briefing (whatever ``briefing_fn()`` returns) into ``<workdir>/briefings/``.

Standing rules: a failing schedule is recorded on its entry and never
kills the tick loop. Times are evaluated in the machine's local timezone
(the Manager runs on Boss's PC, so "08:00 daily" means his 08:00).
"""

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime

TICK_SECONDS = 30
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _now():
    return datetime.now()  # local time, naive -- consistent for schedule math


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse_iso(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except (ValueError, TypeError):
        return None


class Scheduler:
    """Owns schedules.json and the tick loop. Thread-safe."""

    def __init__(self, workdir):
        self.workdir = workdir
        self.path = os.path.join(workdir, "schedules.json")
        self.briefings_dir = os.path.join(workdir, "briefings")
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._runner = None
        self._briefing_fn = None
        self.last_tick = None

    # -- persistence ------------------------------------------------------
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _save(self, schedules):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(schedules, f, indent=2)
        os.replace(tmp, self.path)

    # -- CRUD -------------------------------------------------------------
    def list(self):
        with self._lock:
            return list(self._load())

    def get(self, sid):
        sid = os.path.basename(sid or "")
        with self._lock:
            for s in self._load():
                if s.get("id") == sid:
                    return dict(s)
        return None

    def create(self, data):
        """Validate and add a schedule. Raises ValueError on bad input."""
        name = (data.get("name") or "").strip()
        if not name:
            raise ValueError("name is required")
        kind = data.get("kind")
        if kind not in ("interval", "daily"):
            raise ValueError("kind must be 'interval' or 'daily'")
        sched = {
            "id": "s_" + uuid.uuid4().hex[:6],
            "name": name,
            "kind": kind,
            "enabled": bool(data.get("enabled", True)),
            "last_run": None,
            "last_error": "",
        }
        if kind == "interval":
            try:
                minutes = int(data.get("interval_minutes") or 0)
            except (TypeError, ValueError):
                raise ValueError("interval_minutes must be a positive integer")
            if minutes <= 0:
                raise ValueError("interval_minutes must be a positive integer")
            sched["interval_minutes"] = minutes
        else:
            t = (data.get("time") or "").strip()
            if not TIME_RE.match(t):
                raise ValueError("time must be HH:MM in 24h format")
            sched["time"] = t
        action = data.get("action") or {}
        atype = action.get("type")
        if atype == "dispatch":
            worker = (action.get("worker") or "").strip()
            task = (action.get("task") or "").strip()
            if not worker or not task:
                raise ValueError("dispatch action needs worker and task")
            sched["action"] = {"type": "dispatch", "worker": worker, "task": task}
        elif atype == "briefing":
            sched["action"] = {"type": "briefing"}
        else:
            raise ValueError("action.type must be 'dispatch' or 'briefing'")
        with self._lock:
            schedules = self._load()
            schedules.append(sched)
            self._save(schedules)
        return dict(sched)

    def delete(self, sid):
        sid = os.path.basename(sid or "")
        with self._lock:
            schedules = self._load()
            kept = [s for s in schedules if s.get("id") != sid]
            if len(kept) == len(schedules):
                return False
            self._save(kept)
            return True

    def toggle(self, sid, enabled):
        sid = os.path.basename(sid or "")
        with self._lock:
            schedules = self._load()
            for s in schedules:
                if s.get("id") == sid:
                    s["enabled"] = bool(enabled)
                    self._save(schedules)
                    return dict(s)
        return None

    # -- the tick loop ----------------------------------------------------
    def start(self, runner, briefing_fn):
        """Begin the daemon tick thread. briefing_fn() -> dict snapshot."""
        if self._thread and self._thread.is_alive():
            return
        self._runner = runner
        self._briefing_fn = briefing_fn
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._tick_loop, name="scheduler", daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stop.set()

    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def _tick_loop(self):
        while not self._stop.wait(TICK_SECONDS):
            try:
                self._tick()
            except Exception:  # noqa: BLE001 -- the loop must never die
                pass

    def _tick(self):
        # Three phases, and the lock is NEVER held during _fire.
        # _fire may call back into locked APIs (WorkerRunner.dispatch,
        # compute_updates -> SCHED.list()/TEAM.summary()); holding the
        # lock across it would deadlock the tick thread against itself
        # (threading.Lock is not reentrant) and wedge every API call.
        now = _now()
        self.last_tick = _iso(now)
        # Phase 1 (locked): find due schedules, stamp last_run
        # optimistically so a slow fire can't double-fire.
        with self._lock:
            schedules = self._load()
            due = []
            for s in schedules:
                if not s.get("enabled"):
                    continue
                try:
                    is_due = self._is_due(s, now)
                except Exception:  # noqa: BLE001 -- a bad entry never kills the tick
                    is_due = False
                if is_due:
                    s["last_run"] = _iso(now)
                    due.append(dict(s))
            if due:
                self._save(schedules)
        # Phase 2 (unlocked): fire each due schedule.
        outcomes = []  # (fired schedule copy, error string)
        for s in due:
            try:
                self._fire(s, now)
                outcomes.append((s, ""))
            except Exception as e:  # noqa: BLE001 -- record, never crash
                outcomes.append((s, str(e)[:200]))
        # Phase 3 (locked): record errors + sidecars (recent_job_ids).
        if outcomes:
            with self._lock:
                schedules = self._load()
                by_id = {x.get("id"): x for x in schedules}
                for s, err in outcomes:
                    tgt = by_id.get(s["id"])
                    if tgt is None:
                        continue  # deleted mid-fire; nothing to record
                    tgt["last_error"] = err
                    if "recent_job_ids" in s:
                        tgt["recent_job_ids"] = s["recent_job_ids"]
                self._save(schedules)

    def _is_due(self, s, now):
        last = _parse_iso(s.get("last_run"))
        if s["kind"] == "interval":
            if last is None:
                return True  # run once at startup, then on cadence
            elapsed = (now - last).total_seconds()
            return elapsed >= int(s["interval_minutes"]) * 60
        # daily: fire once per day once the clock reaches HH:MM
        m = TIME_RE.match(s.get("time") or "")
        if not m:
            return False
        hh, mm = int(m.group(1)), int(m.group(2))
        if last is not None and last.date() >= now.date():
            return False  # already ran today
        return (now.hour, now.minute) >= (hh, mm)

    def _fire(self, s, now):
        action = s.get("action") or {}
        if action.get("type") == "dispatch":
            # Unknown worker raises ValueError -> recorded as last_error.
            # Origin tagging lives here (workers.py is frozen): the task
            # text carries a [schedule:<id>] prefix, and the fired job id
            # is kept on the schedule entry as a sidecar.
            job_id = self._runner.dispatch(
                action["worker"],
                "[schedule:%s] %s" % (s["id"], action["task"]),
            )
            recent = [job_id] + [j for j in (s.get("recent_job_ids") or []) if j != job_id]
            s["recent_job_ids"] = recent[:5]
        elif action.get("type") == "briefing":
            os.makedirs(self.briefings_dir, exist_ok=True)
            snapshot = self._briefing_fn() if self._briefing_fn else {}
            fname = "briefing-%s-%s.json" % (s["id"], now.strftime("%Y%m%d-%H%M"))
            with open(os.path.join(self.briefings_dir, fname), "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2)
