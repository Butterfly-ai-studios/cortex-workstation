#!/usr/bin/env python3
"""
People + task tracking for the Manager (stdlib only).

The Manager can assign work to REAL PEOPLE on the team, not just AI
workers. Persistence under <workdir>:

  people.json -- [{id, name, role, whatsapp, email}]
                 All contact fields optional at creation -- Boss fills them in
                 later via the dashboard. The Manager never invents contacts.
  tasks.json  -- [{id, title, detail, assignee_type: "human" | "worker",
                   assignee (person id OR worker id), status,
                   created_at, updated_at, due ("YYYY-MM-DD" | None),
                   notify_on: ["assigned", ...], notes: [{at, text}],
                   job_id (worker tasks only)}]
  notifications.json -- [{id, task_id, person_id, kind,
                   channels: ["whatsapp", "email"], sent: [...],
                   message, status: "pending" | "sent", created}]

Task states: open -> doing -> done, with blocked as a side flag state.

LOAD-BEARING RULE: human tasks are TRACKED AND QUEUED ONLY. The Manager
drafts notification messages and queues them, but never sends anything
itself -- no WhatsApp, no email, no auto-messaging, ever. Delivery is
done by the supervisor (Boss's external assistant), who owns the Gmail + WhatsApp channels
and sends each queued notification with Boss's approval, then closes the
loop via POST /notifications/<id>/sent. This is Boss's trust boundary.
"""

import json
import os
import threading
import uuid
from datetime import datetime, timezone

import scheduler  # noqa: E402  (for DATE_RE reuse)

STATUSES = ("open", "doing", "done", "blocked")
ASSIGNEE_TYPES = ("human", "worker")
NOTIFY_EVENTS = ("assigned", "blocked", "done")
NOTIFY_CHANNELS = ("whatsapp", "email")
TASK_KINDS = ("task", "issue")
SEVERITIES = ("", "low", "medium", "high", "critical")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


class TeamStore:
    """People roster + task board. Thread-safe, JSON-file backed."""

    def __init__(self, workdir, dispatch_fn=None):
        self.workdir = workdir
        self.people_path = os.path.join(workdir, "people.json")
        self.tasks_path = os.path.join(workdir, "tasks.json")
        self.notifications_path = os.path.join(workdir, "notifications.json")
        # dispatch_fn(worker, task) -> job_id; wired by server.py to the
        # WorkerRunner. Origin is tagged in the task text ([task:<id>]
        # prefix) because workers.py is frozen.
        self._dispatch_fn = dispatch_fn
        self._lock = threading.Lock()

    # -- persistence ------------------------------------------------------
    def _load_list(self, path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _save_list(self, path, items):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2)
        os.replace(tmp, path)

    # -- people -----------------------------------------------------------
    def add_person(self, name, role="", whatsapp="", email=""):
        name = (name or "").strip()
        if not name:
            raise ValueError("name is required")
        person = {
            "id": "p_" + uuid.uuid4().hex[:6],
            "name": name,
            "role": (role or "").strip(),
            "whatsapp": (whatsapp or "").strip(),
            "email": (email or "").strip(),
        }
        with self._lock:
            people = self._load_list(self.people_path)
            people.append(person)
            self._save_list(self.people_path, people)
        return dict(person)

    def list_people(self):
        with self._lock:
            return list(self._load_list(self.people_path))

    def get_person(self, pid):
        pid = os.path.basename(pid or "")
        with self._lock:
            for p in self._load_list(self.people_path):
                if p.get("id") == pid:
                    return dict(p)
        return None

    def person_name(self, pid):
        p = self.get_person(pid)
        return p["name"] if p else pid

    # -- tasks ------------------------------------------------------------
    def create_task(self, title, detail="", assignee_type="human", assignee="",
                    due=None, notify_on=None, kind="task", project_id=None,
                    client="", severity=""):
        title = (title or "").strip()
        if not title:
            raise ValueError("title is required")
        if assignee_type not in ASSIGNEE_TYPES:
            raise ValueError("assignee_type must be 'human' or 'worker'")
        if kind not in TASK_KINDS:
            raise ValueError("kind must be one of: %s" % ", ".join(TASK_KINDS))
        if severity not in SEVERITIES:
            raise ValueError("severity must be one of: %s"
                             % ", ".join(s or "(none)" for s in SEVERITIES))
        assignee = (assignee or "").strip()
        if not assignee:
            raise ValueError("assignee is required")
        if due:
            due = due.strip()
            if not scheduler.DATE_RE.match(due):
                raise ValueError("due must be YYYY-MM-DD")
        if notify_on is None:
            notify_on = ["assigned"]
        notify_on = list(notify_on)
        if not notify_on or any(n not in NOTIFY_EVENTS for n in notify_on):
            raise ValueError(
                "notify_on must be a non-empty subset of: %s" % ", ".join(NOTIFY_EVENTS)
            )
        task = {
            "id": "t_" + uuid.uuid4().hex[:6],
            "kind": kind,
            "project_id": (project_id or "").strip() or None,
            "client": (client or "").strip(),
            "severity": severity,
            "title": title,
            "detail": (detail or "").strip(),
            "assignee_type": assignee_type,
            "assignee": assignee,
            "status": "open",
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "due": due or None,
            "notify_on": notify_on,
            "notes": [],
            "job_id": None,
        }
        with self._lock:
            if assignee_type == "human":
                people = self._load_list(self.people_path)
                person = next((p for p in people if p.get("id") == assignee), None)
                if person is None:
                    raise ValueError("unknown person id %r" % assignee)
                # No auto-messaging. Ever. Draft + queue only.
            else:
                person = None
                if self._dispatch_fn is None:
                    raise ValueError("worker dispatch is not wired up")
                body = title if not task["detail"] else title + "\n\n" + task["detail"]
                try:
                    task["job_id"] = self._dispatch_fn(
                        assignee, "[task:%s] %s" % (task["id"], body)
                    )
                except ValueError as e:
                    raise ValueError(str(e))
            tasks = self._load_list(self.tasks_path)
            tasks.append(task)
            self._save_list(self.tasks_path, tasks)
            if person is not None and "assigned" in task["notify_on"]:
                self._queue_notification_locked(task, person, "assigned")
        return dict(task)

    def list_tasks(self, status=None):
        with self._lock:
            tasks = self._load_list(self.tasks_path)
        if status:
            tasks = [t for t in tasks if t.get("status") == status]
        tasks.sort(key=lambda t: t.get("created_at", ""), reverse=True)
        return [dict(t) for t in tasks]

    def get_task(self, tid):
        tid = os.path.basename(tid or "")
        with self._lock:
            for t in self._load_list(self.tasks_path):
                if t.get("id") == tid:
                    return dict(t)
        return None

    def update_task_status(self, tid, status):
        if status not in STATUSES:
            raise ValueError("status must be one of: %s" % ", ".join(STATUSES))
        tid = os.path.basename(tid or "")
        with self._lock:
            tasks = self._load_list(self.tasks_path)
            for t in tasks:
                if t.get("id") == tid:
                    t["status"] = status
                    t["updated_at"] = _now_iso()
                    self._save_list(self.tasks_path, tasks)
                    if (
                        t.get("assignee_type") == "human"
                        and status in ("blocked", "done")
                        and status in t.get("notify_on", ["assigned"])
                    ):
                        people = self._load_list(self.people_path)
                        person = next(
                            (p for p in people if p.get("id") == t.get("assignee")),
                            None,
                        )
                        if person is not None:
                            self._queue_notification_locked(t, person, status)
                    return dict(t)
        return None

    def add_task_note(self, tid, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("note text is required")
        tid = os.path.basename(tid or "")
        with self._lock:
            tasks = self._load_list(self.tasks_path)
            for t in tasks:
                if t.get("id") == tid:
                    t["notes"].append({"at": _now_iso(), "text": text[:1000]})
                    t["updated_at"] = _now_iso()
                    self._save_list(self.tasks_path, tasks)
                    return dict(t)
        return None

    def set_task_due(self, tid, due):
        if due:
            due = due.strip()
            if not scheduler.DATE_RE.match(due):
                raise ValueError("due must be YYYY-MM-DD")
        tid = os.path.basename(tid or "")
        with self._lock:
            tasks = self._load_list(self.tasks_path)
            for t in tasks:
                if t.get("id") == tid:
                    t["due"] = due or None
                    t["updated_at"] = _now_iso()
                    self._save_list(self.tasks_path, tasks)
                    return dict(t)
        return None

    # -- notifications (draft + queue only; the Manager never sends) -------
    def _draft_message(self, kind, person, task):
        name = person.get("name", "there")
        title = task.get("title", "")
        due = task.get("due")
        detail = task.get("detail", "")
        if kind == "assigned":
            msg = "Hi %s, new task assigned: %s" % (name, title)
            if due:
                msg += " \u2014 due %s" % due
            if detail:
                msg += ". %s" % detail
            return msg
        if kind == "blocked":
            notes = task.get("notes") or []
            extra = notes[-1]["text"] if notes else detail
            msg = "Hi %s, task '%s' is now BLOCKED." % (name, title)
            if extra:
                msg += " Note: %s" % extra
            return msg
        if kind == "done":
            return "Hi %s, task '%s' is marked DONE. Nice work." % (name, title)
        return "Hi %s, update on task '%s'." % (name, title)

    def _queue_notification_locked(self, task, person, kind):
        """Lock must be held. Drafts + queues; never sends."""
        channels = [c for c in NOTIFY_CHANNELS if (person.get(c) or "").strip()]
        notif = {
            "id": "n_" + uuid.uuid4().hex[:6],
            "task_id": task["id"],
            "person_id": person["id"],
            "kind": kind,
            "channels": channels,
            "sent": [],
            "message": self._draft_message(kind, person, task)[:1000],
            "status": "pending",
            "created": _now_iso(),
        }
        notifs = self._load_list(self.notifications_path)
        notifs.append(notif)
        self._save_list(self.notifications_path, notifs)
        return dict(notif)

    def list_notifications(self, pending_first=True):
        with self._lock:
            notifs = self._load_list(self.notifications_path)
        if pending_first:
            notifs.sort(
                key=lambda n: (n.get("status") != "pending", n.get("created", "")),
                reverse=False,
            )
        else:
            notifs.sort(key=lambda n: n.get("created", ""), reverse=True)
        return [dict(n) for n in notifs]

    def get_notification(self, nid):
        nid = os.path.basename(nid or "")
        with self._lock:
            for n in self._load_list(self.notifications_path):
                if n.get("id") == nid:
                    return dict(n)
        return None

    def mark_channel_sent(self, nid, channel):
        """The supervisor's close-the-loop call after actually delivering a message.

        When a notification was queued with no channels (the person had no
        contact info yet), the supervisor relays it manually and closes it with
        {"channel": "manual"}.
        """
        nid = os.path.basename(nid or "")
        with self._lock:
            notifs = self._load_list(self.notifications_path)
            for n in notifs:
                if n.get("id") == nid:
                    queued = n.get("channels", [])
                    if not queued:
                        if channel != "manual":
                            raise ValueError(
                                "no channels were queued for this notification; "
                                'close it with {"channel": "manual"} after relaying'
                            )
                    elif channel not in NOTIFY_CHANNELS or channel not in queued:
                        raise ValueError(
                            "channel %r was not queued for this notification; "
                            "queued: %s" % (channel, ", ".join(queued) or "none")
                        )
                    if channel not in n["sent"]:
                        n["sent"].append(channel)
                    if set(n["sent"]) >= set(queued):
                        n["status"] = "sent"
                    self._save_list(self.notifications_path, notifs)
                    return dict(n)
        return None

    def pending_notification_count(self):
        with self._lock:
            return sum(
                1
                for n in self._load_list(self.notifications_path)
                if n.get("status") == "pending"
            )

    # -- briefing surface -------------------------------------------------
    def assignee_label(self, task):
        if task.get("assignee_type") == "human":
            return self.person_name(task.get("assignee"))
        return task.get("assignee", "")

    def summary(self):
        """Compact digest for /updates and /supervision."""
        with self._lock:
            tasks = self._load_list(self.tasks_path)
            people = self._load_list(self.people_path)
        by_status = {}
        open_human = []
        for t in tasks:
            by_status[t.get("status", "open")] = by_status.get(t.get("status", "open"), 0) + 1
            if t.get("status") in ("open", "doing", "blocked") and t.get(
                "assignee_type"
            ) == "human":
                open_human.append(
                    {
                        "id": t["id"],
                        "title": t["title"],
                        "assignee": self.person_name(t.get("assignee")),
                        "status": t["status"],
                        "due": t.get("due"),
                    }
                )
        return {
            "people": len(people),
            "tasks_by_status": by_status,
            "open_human_tasks": open_human,
            "pending_notifications": sum(
                1
                for n in self._load_list(self.notifications_path)
                if n.get("status") == "pending"
            ),
        }
