#!/usr/bin/env python3
"""
$0 short-video generation via MoneyPrinterTurbo (stdlib only).

The Manager ORCHESTRATES MoneyPrinterTurbo; Turbo is never a Manager
dependency. Turbo lives in its own folder with its own venv:

    %USERPROFILE%\\AgentWorkstation\\video\\moneyprinter      (pinned release v1.3.8)
    %USERPROFILE%\\AgentWorkstation\\video\\ffmpeg             (static build, if needed)

installed by windows\\install-video.ps1 (opt-in; the base workstation
stays lean without it).

The $0 pipeline (Boss's philosophy):
  script   -> video_producer worker writes it via the Manager's own LLM
              (already routed through his free-token OmniRoute gateway);
              Turbo's own LLM calls are pointed at the same local
              OmniRoute endpoint (http://localhost:20128/v1, model "auto")
              for any regeneration inside Turbo (e.g. footage search terms).
  voice    -> Turbo's built-in Edge TTS (free, no API key).
  footage  -> Pexels free tier. The key lives in the DPAPI vault
              (agentworkstation:pexels:key), is resolved at use time, and
              is written into Turbo's config.toml only for the duration of
              a run, then scrubbed. It is never logged or returned by the API.
  publish  -> NEVER wired. Turbo supports auto-upload to TikTok/YouTube/
              Instagram; we deliberately do not enable it. Boss publishes
              himself -- the finished MP4 just lands in the project folder.

Job lifecycle: pending -> working -> done | failed.
Jobs created from CHAT start `pending` and need Boss's dashboard confirm
(rendering burns his PC's CPU -- chat never fires it silently). Jobs
created FROM the dashboard start immediately. Only ONE render runs at a
time (Turbo's own agent guidance); extra starts are rejected while one
is working.

Finished videos are registered under <workdir>/projects/<slug>/videos/
(so they ATTACH to projects, per his requirement), or under
<workdir>/videos/ when no project is given.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import llm  # noqa: E402
import vault  # noqa: E402
import workers  # noqa: E402

TURBO_TAG = "v1.3.8"  # pinned release (harry0703/MoneyPrinterTurbo)
PEXELS_VAULT_TARGET = "agentworkstation:pexels:key"
PEXELS_SIGNUP_URL = "https://www.pexels.com/api/"
ASPECTS = ("9:16", "16:9", "1:1")
FOOTAGE_SOURCES = ("pexels", "pixabay", "coverr")
TERMINAL_STATES = ("done", "failed")
LOG_KEEP_CHARS = 8000
RUN_TIMEOUT_SECONDS = 2700  # 45 min: CPU rendering of a 1-3 min video


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def find_turbo_root():
    """Locate the MoneyPrinterTurbo install. Env TURBO_ROOT wins (tests);
    otherwise the install-video.ps1 location on Windows."""
    env = os.environ.get("TURBO_ROOT", "").strip()
    if env and os.path.isdir(env):
        return env
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    cand = os.path.join(home, "AgentWorkstation", "video", "moneyprinter")
    if os.path.isfile(os.path.join(cand, "cli.py")):
        return cand
    return None


def find_turbo_python(turbo_root):
    """The venv python created by install-video.ps1."""
    if os.name == "nt":
        cand = os.path.join(turbo_root, "venv", "Scripts", "python.exe")
    else:
        cand = os.path.join(turbo_root, "venv", "bin", "python")
    return cand if os.path.isfile(cand) else None


def _turbo_status():
    """Cheap readiness check for the dashboard. Never touches secrets."""
    root = find_turbo_root()
    if not root:
        return {"installed": False,
                "detail": "video add-on not installed (run install-video.ps1)"}
    if not os.path.isfile(os.path.join(root, "cli.py")):
        return {"installed": False, "detail": "moneyprinter folder is incomplete"}
    if not find_turbo_python(root):
        return {"installed": False,
                "detail": "python venv missing -- re-run install-video.ps1"}
    return {"installed": True, "detail": "Turbo %s ready" % TURBO_TAG}


class VideoError(Exception):
    """Actionable failure (missing install, missing key, bad params)."""


class VideoStore:
    """Video job records + Turbo orchestration. Thread-safe, JSON backed."""

    def __init__(self, workdir, projects=None):
        self.workdir = workdir
        self.projects = projects
        self.jobs_path = os.path.join(workdir, "video_jobs.json")
        self.logs_dir = os.path.join(workdir, "video_logs")
        os.makedirs(self.logs_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()  # one render at a time

    # -- persistence ------------------------------------------------------
    def _load_all(self):
        try:
            with open(self.jobs_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save_all(self, jobs):
        tmp = self.jobs_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(jobs, f, indent=2)
        os.replace(tmp, self.jobs_path)

    def _get(self, jobs, job_id):
        return jobs.get(os.path.basename(job_id or ""))

    def get_job(self, job_id):
        with self._lock:
            jobs = self._load_all()
            job = self._get(jobs, job_id)
            return dict(job) if job else None

    def list_jobs(self, limit=20):
        with self._lock:
            jobs = self._load_all()
        out = sorted(jobs.values(), key=lambda j: j.get("created_at", ""),
                     reverse=True)
        return [dict(j) for j in out[: max(1, limit)]]

    def _update(self, job_id, **fields):
        with self._lock:
            jobs = self._load_all()
            job = self._get(jobs, job_id)
            if job is None:
                return None
            job.update(fields)
            job["updated_at"] = _now_iso()
            self._save_all(jobs)
            return dict(job)

    # -- job creation -----------------------------------------------------
    def create_job(self, topic, project_slug="", aspect="9:16", voice="",
                   footage_source="pexels", source="dashboard"):
        topic = (topic or "").strip()
        if not topic:
            raise VideoError("topic is required")
        if aspect not in ASPECTS:
            raise VideoError("aspect must be one of: %s" % ", ".join(ASPECTS))
        if footage_source not in FOOTAGE_SOURCES:
            raise VideoError("footage_source must be one of: %s"
                             % ", ".join(FOOTAGE_SOURCES))
        slug = os.path.basename((project_slug or "").strip())
        if slug and self.projects is not None and self.projects.get(slug) is None:
            raise VideoError("unknown project %r" % slug)
        if source not in ("chat", "dashboard"):
            source = "dashboard"
        job_id = uuid.uuid4().hex[:8]
        job = {
            "id": job_id,
            "project_slug": slug,
            "topic": topic,
            "aspect": aspect,
            "voice": (voice or "").strip(),
            "footage_source": footage_source,
            "source": source,
            "status": "pending",
            "script": "",
            "output_path": "",   # relative to workdir
            "turbo_task_id": "",
            "log": "",
            "error": "",
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
        with self._lock:
            jobs = self._load_all()
            jobs[job_id] = job
            self._save_all(jobs)
        return dict(job)

    # -- planning (video_producer worker, free tokens via llm.py) ---------
    def plan_video(self, job_id):
        """Ask the video_producer worker for a tight brief + script."""
        job = self.get_job(job_id)
        if job is None:
            raise VideoError("video job not found")
        persona = workers.WORKERS["video_producer"]["system_prompt"]
        task = ("TOPIC: %s\nAspect ratio: %s. Voice: %s.\n"
                % (job["topic"], job["aspect"],
                   job["voice"] or "default Edge voice"))
        if job["project_slug"]:
            task += "Project context: %s.\n" % job["project_slug"]
        try:
            brief = llm.chat([{"role": "user", "content": task}],
                             system_prompt=persona)
        except llm.LLMError as e:
            raise VideoError("video planning failed: %s" % e)
        brief = (brief or "").strip()
        if not brief:
            raise VideoError("video planning returned nothing -- try again")
        script = self._extract_script(brief)
        return self._update(job_id, script=script) or job

    @staticmethod
    def _extract_script(brief):
        """Pull the SCRIPT: block out of the worker brief."""
        m = re.search(r"(?ms)^SCRIPT:\s*(.*?)\s*$", brief)
        return m.group(1).strip() if m else ""

    # -- start ------------------------------------------------------------
    def start_job(self, job_id):
        """pending -> working. Raises VideoError on any precondition failure."""
        job = self.get_job(job_id)
        if job is None:
            raise VideoError("video job not found")
        if job["status"] != "pending":
            raise VideoError("job is %r, not pending" % job["status"])
        st = _turbo_status()
        if not st["installed"]:
            raise VideoError(st["detail"])
        if not self._run_lock.acquire(blocking=False):
            raise VideoError("a video render is already running -- "
                             "one at a time; wait for it to finish")
        try:
            self._update(job_id, status="working", error="")
        except Exception:
            self._run_lock.release()
            raise
        t = threading.Thread(target=self._run, args=(job_id,), daemon=True)
        t.start()
        return self.get_job(job_id)

    # -- the render -------------------------------------------------------
    def _run(self, job_id):
        try:
            self._render(job_id)
        except Exception as e:  # noqa: BLE001 -- a job must never die silent
            self._fail(job_id, "render crashed: %s" % str(e)[:500])
        finally:
            self._run_lock.release()

    def _append_log(self, job_id, chunk):
        log_path = os.path.join(self.logs_dir, job_id + ".log")
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(chunk)
        except OSError:
            pass
        job = self.get_job(job_id)
        if job is None:
            return
        tail = (job.get("log") or "") + chunk
        if len(tail) > LOG_KEEP_CHARS:
            tail = tail[-LOG_KEEP_CHARS:]
        self._update(job_id, log=tail)

    def _fail(self, job_id, error):
        self._update(job_id, status="failed", error=error[:500])

    def _render(self, job_id):
        job = self.get_job(job_id)
        if job is None:
            return
        turbo_root = find_turbo_root()
        turbo_python = find_turbo_python(turbo_root) if turbo_root else None
        if not turbo_root or not turbo_python:
            self._fail(job_id, "Turbo install missing -- run install-video.ps1")
            return
        if not job.get("script"):
            try:
                job = self.plan_video(job_id) or job
            except VideoError as e:
                self._fail(job_id, str(e))
                return
        try:
            pexels_key = self._pexels_key()
        except vault.VaultError:
            self._fail(
                job_id,
                "no Pexels API key saved -- add it in the dashboard "
                "Connectors view (free signup: %s)" % PEXELS_SIGNUP_URL,
            )
            return
        try:
            omni_key = self._omni_key()
        except VideoError as e:
            self._fail(job_id, str(e))
            return

        config_path = os.path.join(turbo_root, "config.toml")
        secrets_scrubbed = False
        try:
            self._write_turbo_config(config_path, omni_key, pexels_key)
            secrets_scrubbed = False
            cmd = [
                turbo_python, "cli.py",
                "--video-subject", job["topic"],
                "--video-source", job["footage_source"],
                "--video-aspect", job["aspect"],
            ]
            if job["voice"]:
                cmd += ["--voice-name", job["voice"]]
            if job.get("script"):
                cmd += ["--video-script", job["script"]]
            self._append_log(job_id, "[video] running: %s\n"
                             % " ".join(cmd[:2] + ["..."]))
            proc = subprocess.Popen(
                cmd, cwd=turbo_root,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace",
            )
            try:
                out, _ = proc.communicate(timeout=RUN_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, _ = proc.communicate()
                self._fail(job_id, "render timed out after %d seconds; "
                           "partial log kept" % RUN_TIMEOUT_SECONDS)
                self._append_log(job_id, out or "")
                return
            self._append_log(job_id, out or "")
            if proc.returncode != 0:
                self._fail(job_id, "Turbo exited with code %d -- "
                           "see the log tail" % proc.returncode)
                return
            task_id = self._parse_task_id(out or "")
            mp4 = self._find_output(turbo_root, task_id)
            if not mp4:
                self._fail(job_id, "Turbo finished but no MP4 was found "
                           "in its task folder -- see the log tail")
                return
            rel = self._register_output(job, mp4)
            if job.get("project_slug") and self.projects is not None:
                try:
                    self.projects.append_memory(
                        job["project_slug"],
                        "Video rendered for %r (%s): %s"
                        % (job["topic"], job["aspect"], rel))
                    self.projects.touch(job["project_slug"])
                except Exception:
                    pass
            self._update(job_id, status="done", output_path=rel,
                         turbo_task_id=task_id or "")
        finally:
            # Secrets exist in Turbo's config.toml ONLY during the run.
            try:
                self._scrub_turbo_config(config_path)
                secrets_scrubbed = True
            except Exception:
                pass
            if not secrets_scrubbed:
                self._append_log(job_id, "[video] WARNING: could not scrub "
                                 "Turbo config.toml -- check it manually\n")

    # -- secrets (resolved at use time, never logged, never in the API) --
    def _pexels_key(self):
        _, secret = vault.vault_get(PEXELS_VAULT_TARGET)
        if not secret:
            raise vault.VaultError("empty pexels key")
        return secret

    def _omni_key(self):
        """Same resolution as llm.py: env first, config fallback."""
        key = os.environ.get("OMNIROUTE_API_KEY", "").strip()
        if not key:
            try:
                cfg = llm.load_config()
                key = (cfg.get("llm", {}).get("api_key") or "").strip()
            except llm.LLMError:
                key = ""
        if not key:
            raise VideoError("no OmniRoute key: set OMNIROUTE_API_KEY "
                             "(preferred) or llm.api_key in config.json")
        return key

    # -- Turbo config.toml: inject for the run, scrub after ----------------
    @staticmethod
    def _toml_set(text, key, value):
        """Set one top-level TOML key, appending it if absent. value is a
        Python value rendered as TOML."""
        if isinstance(value, list):
            rendered = "[" + ", ".join(json.dumps(v) for v in value) + "]"
        else:
            rendered = json.dumps(value)
        pattern = re.compile(r"(?m)^(%s\s*=\s*).*$" % re.escape(key))
        if pattern.search(text):
            return pattern.sub(lambda m: m.group(1) + rendered, text, count=1)
        anchor = re.search(r"(?m)^\[app\]\s*$", text)
        if anchor:
            pos = anchor.end()
            return text[:pos] + "\n%s = %s\n" % (key, rendered) + text[pos:]
        return text + "\n%s = %s\n" % (key, rendered)

    def _write_turbo_config(self, config_path, omni_key, pexels_key):
        """Bake the $0 pipeline into Turbo's config for this run only:
        LLM -> local OmniRoute (OpenAI-compatible), footage -> Pexels.
        TTS stays Edge (the Turbo default, free, no key). Publishing
        stays disabled -- we never wire auto-upload."""
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            raise VideoError("Turbo config.toml missing -- "
                             "re-run install-video.ps1")
        text = self._toml_set(text, "llm_provider", "openai")
        text = self._toml_set(text, "openai_base_url",
                              "http://localhost:20128/v1")
        text = self._toml_set(text, "openai_model_name", "auto")
        text = self._toml_set(text, "openai_api_key", omni_key)
        text = self._toml_set(text, "pexels_api_keys", [pexels_key])
        text = self._toml_set(text, "upload_post_enabled", False)
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(text)

    def _scrub_turbo_config(self, config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            return
        text = self._toml_set(text, "openai_api_key", "")
        text = self._toml_set(text, "pexels_api_keys", [])
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(text)

    # -- output handling ----------------------------------------------------
    @staticmethod
    def _parse_task_id(stdout_text):
        """cli.py prints one JSON object to stdout on success. We only need
        the task id; be lenient about the rest of the schema."""
        for line in reversed(stdout_text.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            for key in ("task_id", "taskId", "id"):
                if obj.get(key):
                    return str(obj[key])
            # nested result envelope
            res = obj.get("result")
            if isinstance(res, dict):
                for key in ("task_id", "taskId", "id"):
                    if res.get(key):
                        return str(res[key])
        return ""

    @staticmethod
    def _find_output(turbo_root, task_id):
        """Locate the finished MP4 under storage/tasks/<task_id>/. Prefer
        files with 'final' in the name, else the newest .mp4."""
        roots = []
        if task_id:
            roots.append(os.path.join(turbo_root, "storage", "tasks", task_id))
        roots.append(os.path.join(turbo_root, "storage", "tasks"))
        cands = []
        for root in roots:
            if not os.path.isdir(root):
                continue
            for mp4 in glob.glob(os.path.join(root, "**", "*.mp4"),
                                 recursive=True):
                try:
                    st = os.stat(mp4)
                except OSError:
                    continue
                if st.st_size == 0:
                    continue
                cands.append((mp4, st.st_mtime))
            if cands and roots[0] == root:
                break  # found candidates in the task folder; stop
        if not cands:
            return None
        finals = [c for c in cands if "final" in os.path.basename(c[0]).lower()]
        pool = finals or cands
        return max(pool, key=lambda c: c[1])[0]

    def _register_output(self, job, mp4_path):
        """Copy the MP4 next to the project (videos ATTACH to projects).
        Returns the path relative to the workdir."""
        slug = job.get("project_slug")
        if slug and self.projects is not None and self.projects.get(slug):
            dest_dir = os.path.join(self.workdir, "projects",
                                    os.path.basename(slug), "videos")
        else:
            dest_dir = os.path.join(self.workdir, "videos")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, job["id"] + ".mp4")
        shutil.copyfile(mp4_path, dest)
        return os.path.relpath(dest, self.workdir)

    # -- file serving (authed route; traversal-safe) ------------------------
    def resolve_file(self, job_id):
        """Return the absolute MP4 path for a finished job, or None.
        The path is validated to stay inside the workdir."""
        job = self.get_job(job_id)
        if job is None or job.get("status") != "done" or not job.get("output_path"):
            return None
        abs_path = os.path.realpath(
            os.path.join(self.workdir, job["output_path"]))
        root = os.path.realpath(self.workdir)
        if abs_path != root and not abs_path.startswith(root + os.sep):
            return None
        if not os.path.isfile(abs_path):
            return None
        return abs_path

    def turbo_status(self):
        st = _turbo_status()
        st["pexels_configured"] = vault.vault_exists(PEXELS_VAULT_TARGET)
        return st
