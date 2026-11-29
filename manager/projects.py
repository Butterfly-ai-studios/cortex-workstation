#!/usr/bin/env python3
"""
Project registry + per-project memory for the Manager (stdlib only).

Every project lives in its own folder under <workdir>/projects/<slug>/:

    project.json  {slug, name, aliases[], type, repo_url, local_path,
                   client, notes, created}
    memory.md     append-only operational memory (auto-trimmed)
    state.json    {active_branch, current_version, last_job_id,
                   last_activity, open_items[], next_steps[]}
    history/      one markdown summary per completed job

The active project (Boss's current focus) is persisted in
<workdir>/state.json as {"active_project": slug}.

Boss's most-important rule: whenever he talks to the system, it must know
WHICH project he means. resolve_project() implements that: explicit
mention (name/alias) wins, otherwise the active project, otherwise None --
and the caller must ASK, never guess, when a project-scoped action has no
project.
"""

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone

PROJECT_TYPES = ("codecanyon", "shopify", "saas", "custom", "other")
MEMORY_MAX_LINES = 200
MEMORY_HEAD_KEEP = 20  # keep the header / key-facts block when trimming
CONTEXT_MEMORY_LINES = 40  # memory lines injected into worker prompts


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _slugify(name):
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return slug or ("project-" + uuid.uuid4().hex[:6])


class ProjectStore:
    """Registry + per-project folders. Thread-safe, JSON-file backed."""

    def __init__(self, workdir):
        self.workdir = workdir
        self.root = os.path.join(workdir, "projects")
        self.state_path = os.path.join(workdir, "state.json")
        self._summarized_path = os.path.join(workdir, ".summarized.json")
        os.makedirs(self.root, exist_ok=True)
        self._lock = threading.Lock()

    # -- paths ----------------------------------------------------------
    def _dir(self, slug):
        return os.path.join(self.root, os.path.basename(slug or ""))

    # -- registry -------------------------------------------------------
    def create(self, name, aliases=None, type="other", repo_url="",
               local_path="", client="", notes=""):
        name = (name or "").strip()
        if not name:
            raise ValueError("name is required")
        type = (type or "other").strip().lower()
        if type not in PROJECT_TYPES:
            raise ValueError("type must be one of: %s" % ", ".join(PROJECT_TYPES))
        slug = _slugify(name)
        with self._lock:
            if os.path.isdir(self._dir(slug)):
                raise ValueError("project %r already exists" % slug)
            os.makedirs(os.path.join(self._dir(slug), "history"))
            proj = {
                "slug": slug,
                "name": name,
                "aliases": [a.strip() for a in (aliases or []) if a and a.strip()],
                "type": type,
                "repo_url": (repo_url or "").strip(),
                "local_path": (local_path or "").strip(),
                "client": (client or "").strip(),
                "notes": (notes or "").strip(),
                "created": _now_iso(),
            }
            self._write_json(os.path.join(self._dir(slug), "project.json"), proj)
            with open(os.path.join(self._dir(slug), "memory.md"), "w",
                      encoding="utf-8") as f:
                f.write("# Project memory: %s\n\n" % name)
                f.write("## Key facts\n\n")
                f.write("- Created %s. Type: %s.\n" % (proj["created"][:10], type))
                if proj["client"]:
                    f.write("- Client: %s.\n" % proj["client"])
                if proj["repo_url"]:
                    f.write("- Repo: %s.\n" % proj["repo_url"])
                f.write("\n## Log\n\n")
            self._write_json(os.path.join(self._dir(slug), "state.json"), {
                "active_branch": "",
                "current_version": "",
                "last_job_id": None,
                "last_activity": None,
                "open_items": [],
                "next_steps": [],
            })
            return dict(proj)

    def list(self):
        out = []
        try:
            names = sorted(os.listdir(self.root))
        except FileNotFoundError:
            return []
        for n in names:
            p = self.get(n)
            if p:
                out.append(p)
        return out

    def get(self, slug):
        slug = os.path.basename(slug or "")
        path = os.path.join(self._dir(slug), "project.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def update(self, slug, **fields):
        """Update notes/aliases/local_path/repo_url/client/type only."""
        allowed = ("notes", "aliases", "local_path", "repo_url", "client",
                   "type", "name")
        with self._lock:
            proj = self.get(slug)
            if proj is None:
                return None
            for k, v in fields.items():
                if k in allowed and v is not None:
                    if k == "aliases":
                        v = [a.strip() for a in (v or []) if a and a.strip()]
                    elif k == "type":
                        v = (v or "other").strip().lower()
                        if v not in PROJECT_TYPES:
                            raise ValueError(
                                "type must be one of: %s" % ", ".join(PROJECT_TYPES))
                    else:
                        v = (v or "").strip() if isinstance(v, str) else v
                    proj[k] = v
            self._write_json(os.path.join(self._dir(slug), "project.json"), proj)
            return dict(proj)

    # -- active project ---------------------------------------------------
    def active_slug(self):
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        slug = data.get("active_project")
        return slug if self.get(slug) else None

    def set_active(self, slug):
        slug = os.path.basename(slug or "")
        if self.get(slug) is None:
            raise ValueError("unknown project %r" % slug)
        with self._lock:
            try:
                with open(self.state_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                data = {}
            data["active_project"] = slug
            self._write_json(self.state_path, data)
        return slug

    # -- memory -----------------------------------------------------------
    def _write_json(self, path, obj):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2)
        os.replace(tmp, path)

    def memory_text(self, slug, last_n=None):
        path = os.path.join(self._dir(slug), "memory.md")
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            return ""
        if last_n:
            lines = text.splitlines()
            text = "\n".join(lines[-last_n:])
        return text

    def append_memory(self, slug, entry):
        """Append a dated entry; trim to ~MEMORY_MAX_LINES keeping the header."""
        entry = (entry or "").strip()
        if not entry:
            return
        path = os.path.join(self._dir(slug), "memory.md")
        with self._lock:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except FileNotFoundError:
                lines = []
            lines.append("")
            lines.append("### %s" % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
            lines.extend(entry.splitlines())
            if len(lines) > MEMORY_MAX_LINES + 20:
                head = lines[:MEMORY_HEAD_KEEP]
                tail = lines[-(MEMORY_MAX_LINES - MEMORY_HEAD_KEEP - 1):]
                lines = head + ["", "...(older entries trimmed)...", ""] + tail
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")

    def get_state(self, slug):
        path = os.path.join(self._dir(slug), "state.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def update_state(self, slug, **fields):
        with self._lock:
            st = self.get_state(slug)
            st.update(fields)
            self._write_json(os.path.join(self._dir(slug), "state.json"), st)
            return st

    def touch(self, slug, job_id=None):
        """Mark activity on a project (called on every dispatch)."""
        fields = {"last_activity": _now_iso()}
        if job_id:
            fields["last_job_id"] = job_id
        return self.update_state(slug, **fields)

    # -- job summaries: the "remember what we did" loop -------------------
    def _summarized_ids(self):
        try:
            with open(self._summarized_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return set(data) if isinstance(data, list) else set()
        except (FileNotFoundError, json.JSONDecodeError):
            return set()

    def _mark_summarized(self, job_id):
        ids = self._summarized_ids()
        ids.add(job_id)
        # keep the set bounded
        ids = set(sorted(ids)[-2000:])
        with open(self._summarized_path, "w", encoding="utf-8") as f:
            json.dump(sorted(ids), f)

    @staticmethod
    def _job_project_slug(job):
        """Durable source of truth: the [project:slug] marker in task text."""
        if job.get("project_id"):
            return os.path.basename(str(job["project_id"]))
        m = re.search(r"\[project:([a-z0-9][a-z0-9-]*)\]", job.get("task", ""))
        return m.group(1) if m else None

    def record_pending_job_summaries(self, list_jobs_fn):
        """Append memory entries for finished project jobs not yet recorded.

        Idempotent. Called regularly (e.g. from the status endpoint); scans
        recent jobs, writes one concise summary per finished project job.
        """
        try:
            jobs = list_jobs_fn(limit=200)
        except Exception:
            return 0
        done = 0
        summarized = self._summarized_ids()
        for job in jobs:
            if job.get("state") not in ("done", "failed", "approved",
                                        "cancelled", "needs_alex"):
                continue
            slug = self._job_project_slug(job)
            if not slug or self.get(slug) is None:
                continue
            if job["job_id"] in summarized:
                continue
            summary = self._summarize_job(job)
            self.append_memory(slug, summary)
            hist_path = os.path.join(self._dir(slug), "history",
                                     job["job_id"] + ".md")
            try:
                with open(hist_path, "w", encoding="utf-8") as f:
                    f.write("# Job %s (%s)\n\n" % (job["job_id"], job.get("worker", "?")))
                    f.write(summary + "\n")
            except OSError:
                pass
            self.update_state(slug, last_activity=job.get("updated_at") or _now_iso(),
                              last_job_id=job["job_id"])
            self._mark_summarized(job["job_id"])
            summarized.add(job["job_id"])
            done += 1
        return done

    @staticmethod
    def _summarize_job(job):
        task = job.get("task", "")
        # strip the durable [project:slug] marker ...
        task = re.sub(r"\[project:[a-z0-9-]+\]\s*", "", task, count=1)
        # ... and the injected [PROJECT CONTEXT: ...] block (up to the --- line)
        task = re.sub(r"\[PROJECT CONTEXT:[\s\S]*?\n---\s*\n", "", task,
                      count=1).strip()
        lines = [
            "Job %s (%s) -> %s" % (job["job_id"], job.get("worker", "?"),
                                   job.get("state", "?")),
            "Asked: %s" % (task[:220] + ("..." if len(task) > 220 else "")),
        ]
        result = (job.get("result") or "").strip()
        if result:
            first = result.splitlines()[0][:220] if result.splitlines() else ""
            lines.append("Outcome: %s" % first)
        if job.get("error"):
            lines.append("Error: %s" % job["error"][:220])
        appr = (job.get("approval") or {}).get("reason")
        if appr:
            lines.append("Held for approval: %s" % appr[:220])
        return "\n".join(lines)

    # -- context injection ------------------------------------------------
    def context_block(self, slug):
        """Short project brief injected into worker prompts (token-disciplined)."""
        proj = self.get(slug)
        if proj is None:
            return ""
        st = self.get_state(slug)
        parts = ["[PROJECT CONTEXT: %s (%s)]" % (proj["name"], proj["type"])]
        if proj.get("local_path"):
            parts.append("Local path: %s" % proj["local_path"])
        if st.get("current_version"):
            parts.append("Version: %s" % st["current_version"])
        if st.get("active_branch"):
            parts.append("Branch: %s" % st["active_branch"])
        mem = self.memory_text(slug, last_n=CONTEXT_MEMORY_LINES)
        # drop the header block from the injected excerpt to save tokens
        mem_lines = [l for l in mem.splitlines()
                     if not l.startswith("#") or l.startswith("###")]
        mem_excerpt = "\n".join(mem_lines).strip()
        if mem_excerpt:
            parts.append("Recent project memory:\n%s" % mem_excerpt)
        nxt = st.get("next_steps") or []
        if nxt:
            parts.append("Next steps:\n- " + "\n- ".join(str(x)[:160] for x in nxt[:5]))
        parts.append("---")
        return "\n".join(parts)


def resolve_project(message, projects, active_slug):
    """Which project does this message mean?

    (a) explicit mention: a project's name, slug, or alias appears with
        word boundaries (case-insensitive) -- longest match wins;
    (b) otherwise the active project;
    (c) otherwise None (caller must ASK, never guess).
    """
    text = message or ""
    best = None
    best_len = 0
    for proj in projects or []:
        terms = [proj.get("name", ""), proj.get("slug", "")]
        terms.extend(proj.get("aliases") or [])
        for term in terms:
            term = (term or "").strip()
            if len(term) < 2:
                continue
            try:
                pattern = r"\b" + re.escape(term) + r"\b"
            except re.error:
                continue
            if re.search(pattern, text, re.IGNORECASE) and len(term) > best_len:
                best = proj.get("slug")
                best_len = len(term)
    if best:
        return best
    if active_slug and any(p.get("slug") == active_slug for p in (projects or [])):
        return active_slug
    return None
