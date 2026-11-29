#!/usr/bin/env python3
"""
Version control for the Manager (stdlib only).

Git operations run via subprocess against a project directory; GitHub
repo creation goes through the REST API with urllib.

SECURITY: the GitHub token comes from the GITHUB_TOKEN environment
variable ONLY -- never from config.json, never from chat, never logged.
Structured dicts are returned; the token is never included in outputs.

Standing rule: local commits are made as part of a job (reversible, never
leave the machine). Pushes and repo creation always wait for Boss's
approval -- they create remote state.
"""

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request

GIT_TIMEOUT = 60
GITHUB_API = "https://api.github.com"


def _git_available():
    return shutil.which("git") is not None


def _run_git(path, *args):
    """Run git -C <path> <args>. Returns (ok, stdout, stderr)."""
    if not _git_available():
        return False, "", "git is not installed or not on PATH"
    if not os.path.isdir(os.path.join(path, ".git")):
        return False, "", "not a git repository: %s" % path
    try:
        proc = subprocess.run(
            ["git", "-C", path] + list(args),
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return False, "", "git timed out after %ds" % GIT_TIMEOUT
    except OSError as e:
        return False, "", "could not run git: %s" % e
    return (proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip())


def git_status(path):
    ok, out, err = _run_git(path, "status", "--short", "--branch")
    if not ok:
        return {"ok": False, "error": err}
    return {"ok": True, "status": out}


def ensure_branch(path, name):
    """Create-and-checkout (or just checkout) a branch."""
    name = (name or "").strip()
    if not name or any(c in name for c in " ~^:?*[\\"):
        return {"ok": False, "error": "invalid branch name %r" % name}
    ok, out, err = _run_git(path, "checkout", "-B", name)
    if not ok:
        return {"ok": False, "error": err or out}
    return {"ok": True, "branch": name}


def git_commit(path, message):
    """Stage all changes and commit. Local only -- reversible, never pushed."""
    message = (message or "").strip()
    if not message:
        return {"ok": False, "error": "commit message is required"}
    ok, out, err = _run_git(path, "add", "-A")
    if not ok:
        return {"ok": False, "error": err or out}
    ok, out, err = _run_git(path, "diff", "--cached", "--quiet")
    if ok:
        # diff --cached --quiet exits 0 when there is nothing staged
        return {"ok": False, "error": "nothing to commit (working tree clean)"}
    ok, out, err = _run_git(path, "commit", "-m", message)
    if not ok:
        return {"ok": False, "error": err or out}
    ok2, sha, _ = _run_git(path, "rev-parse", "--short", "HEAD")
    return {"ok": True, "commit": sha if ok2 else "", "message": message}


def git_push(path, remote="origin", branch=None):
    """Push to the remote. ALWAYS approval-gated by the caller."""
    args = ["push", remote]
    if branch:
        args.append(branch)
    ok, out, err = _run_git(path, *args)
    if not ok:
        return {"ok": False, "error": (err or out or "push failed")[:500]}
    return {"ok": True, "output": (out or err)[:500]}


def get_token():
    """GitHub token: vault first (Windows Credential Manager), env fallback.

    Vault target: agentworkstation:github:pat. Env var GITHUB_TOKEN still
    works. The token is never logged or returned in API responses.
    """
    try:
        import vault
        _, secret = vault.vault_get("agentworkstation:github:pat")
        if secret and secret.strip():
            return secret.strip()
    except Exception:
        pass  # no vault entry (or not Windows) -> fall through to env
    return os.environ.get("GITHUB_TOKEN", "").strip() or None


def _github_token():
    return get_token()


def whoami(token):
    """Validate a token via GET /user. Returns {ok, username} or clean error."""
    req = urllib.request.Request(
        GITHUB_API + "/user",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "User-Agent": "Manager-Agent",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {"ok": False,
                    "error": "GitHub rejected the token (401). Check the PAT."}
        return {"ok": False, "error": "GitHub API error (%s)" % e.code}
    except urllib.error.URLError as e:
        return {"ok": False, "error": "cannot reach api.github.com: %s" % e.reason}
    return {"ok": True, "username": body.get("login", "")}


def create_private_repo(name, description=""):
    """Create a private GitHub repo via the REST API.

    Token ONLY from the GITHUB_TOKEN environment variable. Never logged,
    never returned, never stored.
    """
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "repo name is required"}
    if not re_name_ok(name):
        return {"ok": False, "error": "invalid repo name %r" % name}
    token = _github_token()
    if token is None:
        return {
            "ok": False,
            "error": "GITHUB_TOKEN is not set. Create a fine-grained personal "
                     "access token (Contents + Administration: read/write) on "
                     "github.com and set it as the GITHUB_TOKEN environment "
                     "variable on this PC. Never paste it into chat.",
        }
    payload = json.dumps({
        "name": name,
        "description": (description or "")[:350],
        "private": True,
        "auto_init": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        GITHUB_API + "/user/repos",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "User-Agent": "Manager-Agent",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code == 401:
            return {"ok": False,
                    "error": "GitHub rejected the token (401). Check GITHUB_TOKEN."}
        if e.code == 422:
            return {"ok": False,
                    "error": "GitHub refused (422): repo may already exist or "
                             "the name is invalid. %s" % detail}
        return {"ok": False, "error": "GitHub API error (%s): %s" % (e.code, detail)}
    except urllib.error.URLError as e:
        return {"ok": False, "error": "cannot reach api.github.com: %s" % e.reason}
    return {
        "ok": True,
        "repo": body.get("full_name", ""),
        "url": body.get("html_url", ""),
        "clone_url": body.get("clone_url", ""),
    }


def re_name_ok(name):
    return bool(re.match(r"^[A-Za-z0-9_.-]+$", name))
