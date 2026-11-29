#!/usr/bin/env python3
"""
Staged software builds for the Manager (stdlib only).

"Build me X" becomes a gated pipeline:

    spec -> scaffold -> implement -> test -> package -> done

Each stage dispatches the `builder` worker with the spec, the project's
memory/state, and all previous stage summaries. When the worker's job
completes, the stage moves to `awaiting_approval` -- NOTHING advances
until Boss approves (or denies with a note, which is fed back and the
stage can be re-run). Two consecutive denials on one stage mark the
build `needs_alex` (the supervisor picks it up in chat; the Manager stops).

Builds belong to projects (project_id required). A build can auto-create
its project folder.

Persistence: <workdir>/builds/<id>.json
"""

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone

STAGES = ("spec", "scaffold", "implement", "test", "package")
BUILD_STATES = ("active", "needs_alex", "done")
STAGE_STATUSES = ("pending", "running", "awaiting_approval", "done", "failed")

STAGE_BRIEFS = {
    "spec": (
        "STAGE: spec. Turn the Boss's request into a tight technical "
        "specification: scope IN and OUT, deliverables, proposed file list, "
        "acceptance criteria, and open questions. If the spec is ambiguous, "
        "say exactly what is unclear in your SUMMARY instead of inventing "
        "requirements."
    ),
    "scaffold": (
        "STAGE: scaffold. Produce the project skeleton: directory layout and "
        "every file's purpose. Output each file's full initial content "
        "where it is boilerplate (configs, entry points, READMEs). Keep it "
        "minimal but runnable in shape."
    ),
    "implement": (
        "STAGE: implement. Write the real code for every file in the "
        "scaffold, following the approved spec. Clean, commented, "
        "defensive code. Output each file in full."
    ),
    "test": (
        "STAGE: test. Review the implementation for bugs, edge cases, and "
        "security issues (injection, secret leaks, path traversal). Propose "
        "a concrete test plan and fix anything you find wrong -- show the "
        "corrected code."
    ),
    "package": (
        "STAGE: package. Assemble the distributable: final file list, "
        "version number, changelog entry, install/run instructions, and any "
        "packaging notes (zips, env vars, store assets). This output feeds "
        "publish preparation."
    ),
}

# Worker output conventions (kept token-disciplined):
#   SUMMARY: <2-3 sentences>
#   FILES: <comma-separated relative paths, or "none">
#   ```  (fenced block whose FIRST line is "// FILE: <relative path>")
#   <file content>
#   ```
#   PROPOSES_WRITE: <one-line summary>   (standard marker if writes proposed)


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _parse_summary(text):
    for line in (text or "").splitlines():
        if line.strip().upper().startswith("SUMMARY:"):
            return line.split(":", 1)[1].strip()[:600]
    # fallback: first non-empty line
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:600]
    return ""


def _parse_files(text):
    for line in (text or "").splitlines():
        if line.strip().upper().startswith("FILES:"):
            raw = line.split(":", 1)[1]
            return [p.strip() for p in raw.split(",") if p.strip()][:50]
    return []


def _parse_artifacts(text):
    """Extract // FILE: fenced blocks -> [{path, content}]."""
    artifacts = []
    pattern = re.compile(
        r"```[^\n]*\n// FILE:\s*([^\n]+)\n(.*?)```", re.DOTALL
    )
    for m in pattern.finditer(text or ""):
        path = os.path.basename(m.group(1).strip())  # no directory tricks
        # keep one safe subdirectory level out -- flat is fine for v1
        path = re.sub(r"[^A-Za-z0-9_.\-]", "_", path)[:120] or "artifact.txt"
        content = m.group(2)
        if len(content) > 200000:  # sanity cap per file
            content = content[:200000]
        artifacts.append({"path": path, "content": content})
    return artifacts[:50]


class BuildStore:
    """Staged builds. Thread-safe, JSON-file backed."""

    def __init__(self, workdir, dispatch_fn=None, get_job_fn=None,
                 projects=None):
        self.workdir = workdir
        self.root = os.path.join(workdir, "builds")
        os.makedirs(self.root, exist_ok=True)
        self._dispatch_fn = dispatch_fn
        self._get_job_fn = get_job_fn
        self._projects = projects
        self._lock = threading.Lock()

    # -- persistence --------------------------------------------------
    def _path(self, build_id):
        return os.path.join(self.root, os.path.basename(build_id) + ".json")

    def _save(self, build):
        build["updated_at"] = _now_iso()
        tmp = self._path(build["id"]) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(build, f, indent=2)
        os.replace(tmp, self._path(build["id"]))

    def _load(self, build_id):
        try:
            with open(self._path(build_id), "r", encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    # -- lifecycle ----------------------------------------------------
    def start_build(self, project_id, name, spec, created_by="Boss"):
        name = (name or "").strip()
        spec = (spec or "").strip()
        if not name:
            raise ValueError("name is required")
        if not spec:
            raise ValueError("spec is required")
        if self._projects is not None and self._projects.get(project_id) is None:
            raise ValueError("unknown project %r" % project_id)
        build_id = "b_" + uuid.uuid4().hex[:6]
        build = {
            "id": build_id,
            "project_id": project_id,
            "name": name,
            "spec": spec,
            "state": "active",
            "stage": STAGES[0],
            "stages": {
                s: {"status": "pending", "summary": "", "artifacts": [],
                    "files": [], "job_id": None, "deny_count": 0,
                    "feedback": "", "proposal": ""}
                for s in STAGES
            },
            "created_by": created_by,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "history": ["Build created: %s" % name],
            "escalation": None,
        }
        with self._lock:
            self._save(build)
        return build_id

    def get(self, build_id):
        with self._lock:
            return self._load(build_id)

    def list(self):
        out = []
        try:
            names = sorted(os.listdir(self.root))
        except FileNotFoundError:
            return []
        for n in names:
            if n.endswith(".json"):
                b = self._load(n[:-5])
                if b:
                    out.append(b)
        out.sort(key=lambda b: b.get("created_at", ""), reverse=True)
        return out

    def run_stage(self, build_id):
        """Dispatch the builder worker for the current stage."""
        if self._dispatch_fn is None:
            raise RuntimeError("no dispatch function wired")
        with self._lock:
            build = self._load(build_id)
            if build is None:
                raise KeyError(build_id)
            if build["state"] != "active":
                raise ValueError("build is %r, not active" % build["state"])
            stage = build["stage"]
            rec = build["stages"][stage]
            if rec["status"] not in ("pending", "failed"):
                raise ValueError("stage %r is %r, not runnable"
                                 % (stage, rec["status"]))
            prompt = self._stage_prompt(build, stage)
            job_id = self._dispatch_fn("builder", prompt)
            rec["status"] = "running"
            rec["job_id"] = job_id
            build["history"].append("Stage %s dispatched as job %s"
                                    % (stage, job_id))
            self._save(build)
        return job_id

    def _stage_prompt(self, build, stage):
        parts = ["[BUILD %s -- stage: %s]" % (build["id"], stage)]
        parts.append("REQUEST (Boss's spec):\n%s" % build["spec"])
        if self._projects is not None:
            try:
                parts.append(self._projects.context_block(build["project_id"]))
            except Exception:
                pass
        prev = []
        for s in STAGES:
            if s == stage:
                break
            sm = build["stages"][s].get("summary", "")
            if sm:
                prev.append("- %s: %s" % (s, sm))
        if prev:
            parts.append("APPROVED PREVIOUS STAGES:\n" + "\n".join(prev))
        fb = build["stages"][stage].get("feedback", "")
        if fb:
            parts.append("FEEDBACK FROM LAST DENIAL (address this):\n%s" % fb)
        parts.append(STAGE_BRIEFS[stage])
        parts.append(
            "End your response with:\n"
            "SUMMARY: <2-3 sentences>\n"
            "FILES: <comma-separated relative paths, or none>\n"
            "For each file, a fenced block whose first line is "
            "`// FILE: <relative path>` followed by the full content.\n"
            "If you propose any file writes or changes, also end with the "
            "PROPOSES_WRITE: <one-line summary> marker."
        )
        return "\n\n".join(parts)

    def sync(self, build_id):
        """Check the running stage's worker job; advance to awaiting_approval
        when it completes. Returns the build (or None)."""
        if self._get_job_fn is None:
            return self.get(build_id)
        with self._lock:
            build = self._load(build_id)
            if build is None or build["state"] != "active":
                return build
            stage = build["stage"]
            rec = build["stages"].get(stage)
            if rec is None or rec["status"] != "running" or not rec["job_id"]:
                return build
            try:
                job = self._get_job_fn(rec["job_id"])
            except Exception:
                return build
            if job is None or job.get("state") not in ("done", "needs_approval",
                                                       "failed"):
                return build
            if job.get("state") == "failed":
                rec["status"] = "failed"
                build["history"].append(
                    "Stage %s job %s failed: %s"
                    % (stage, rec["job_id"], (job.get("error") or "")[:160]))
            else:
                result = job.get("result", "")
                rec["status"] = "awaiting_approval"
                rec["summary"] = _parse_summary(result)
                rec["files"] = _parse_files(result)
                rec["artifacts"] = _parse_artifacts(result)
                reason = ""
                for line in result.splitlines():
                    if line.strip().startswith("PROPOSES_WRITE:"):
                        reason = line.strip()[len("PROPOSES_WRITE:"):].strip()
                        break
                rec["proposal"] = reason
                build["history"].append(
                    "Stage %s job %s completed -> awaiting approval"
                    % (stage, rec["job_id"]))
            self._save(build)
            return build

    def sync_all(self):
        for b in self.list():
            if b["state"] == "active":
                try:
                    self.sync(b["id"])
                except Exception:
                    pass

    def advance(self, build_id, approved, note=""):
        """Approve or deny the stage awaiting approval."""
        note = (note or "").strip()
        with self._lock:
            build = self._load(build_id)
            if build is None:
                raise KeyError(build_id)
            if build["state"] != "active":
                raise ValueError("build is %r, not active" % build["state"])
            stage = build["stage"]
            rec = build["stages"][stage]
            if rec["status"] != "awaiting_approval":
                raise ValueError("stage %r is %r, not awaiting approval"
                                 % (stage, rec["status"]))
            if approved:
                rec["status"] = "done"
                rec["deny_count"] = 0
                build["history"].append("Stage %s approved%s"
                                        % (stage, ": " + note if note else ""))
                idx = STAGES.index(stage)
                if idx + 1 < len(STAGES):
                    build["stage"] = STAGES[idx + 1]
                else:
                    build["stage"] = "done"
                    build["state"] = "done"
                    build["history"].append("Build complete -- package ready.")
            else:
                rec["deny_count"] = rec.get("deny_count", 0) + 1
                rec["feedback"] = note or "rework requested"
                rec["status"] = "pending"
                build["history"].append(
                    "Stage %s denied (attempt %d)%s"
                    % (stage, rec["deny_count"], ": " + note if note else ""))
                if rec["deny_count"] >= 2:
                    build["state"] = "needs_alex"
                    build["escalation"] = {
                        "reason": ("stage %r denied twice in a row%s"
                                   % (stage, ": " + note if note else "")),
                        "at": _now_iso(),
                        "by": "auto",
                    }
                    build["history"].append(
                        "Escalated to the supervisor: " + build["escalation"]["reason"])
            self._save(build)
            return build

    def escalate(self, build_id, reason, by="Boss"):
        reason = (reason or "").strip() or "escalated for supervisor review"
        with self._lock:
            build = self._load(build_id)
            if build is None:
                raise KeyError(build_id)
            build["state"] = "needs_alex"
            build["escalation"] = {"reason": reason, "at": _now_iso(),
                                   "by": by}
            build["history"].append("Escalated to the supervisor (%s): %s" % (by, reason))
            self._save(build)
            return build

    def summary_list(self):
        """Compact list for /status, /supervision, dashboard."""
        out = []
        for b in self.list():
            out.append({
                "id": b["id"],
                "name": b["name"],
                "project_id": b.get("project_id"),
                "state": b["state"],
                "stage": b["stage"],
                "stages": {s: r["status"] for s, r in b["stages"].items()},
                "updated_at": b.get("updated_at"),
            })
        return out
