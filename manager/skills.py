#!/usr/bin/env python3
"""
Agent skills with 3-tier progressive disclosure (stdlib only).

Skills are markdown files in manager/skills/<name>.md -- DATA, never
executed, only read. The disclosure tiers:

  Tier 1 (catalog):  name + description only, ~50 tokens per skill.
                     This is what every worker prompt carries.
  Tier 2 (body):     the full SKILL.md, loaded on demand when a worker
                     emits a LOAD_SKILL: marker.
  Tier 3 (n/a here): this Manager keeps skills to single files, so there
                     are no reference layers to load.

Why this matters: workers run on free-tier LLMs (e.g. 50 requests/day).
Eight skills at ~50 tokens each cost ~400 tokens of prompt overhead --
versus thousands if every instruction were always in context.
"""

import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.path.join(_HERE, "skills")

_NAME_RE = re.compile(r"^[a-z0-9-]{1,64}$")


class SkillError(Exception):
    """Unknown skill, bad name, or unreadable skill file."""


def estimate_tokens(text):
    """Rough token estimate (chars/4). Good enough for budgeting."""
    return max(1, len(text or "") // 4)


def _parse(text):
    """Split a SKILL.md into (meta dict, body). Meta comes from the
    leading --- frontmatter block; body is everything after it."""
    meta = {}
    body = text
    if text.startswith("---"):
        lines = text.splitlines()
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            for line in lines[1:end]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.strip()
            body = "\n".join(lines[end + 1 :])
    return meta, body.strip()


def _iter_skill_files():
    try:
        names = sorted(os.listdir(SKILLS_DIR))
    except OSError:
        return
    for fname in names:
        if fname.endswith(".md") and _NAME_RE.match(fname[:-3]):
            yield fname[:-3], os.path.join(SKILLS_DIR, fname)


def catalog():
    """Tier 1: [{name, description, tokens}] for every valid skill.

    Never raises for a broken skills dir -- an empty catalog just means
    no skills are advertised to workers.
    """
    items = []
    for name, path in _iter_skill_files():
        try:
            with open(path, "r", encoding="utf-8") as f:
                meta, _body = _parse(f.read())
        except OSError:
            continue
        desc = meta.get("description", "")
        if not desc:
            continue  # a skill without a trigger description is unroutable
        items.append(
            {
                "name": name,
                "description": desc,
                "tokens": estimate_tokens(name + ": " + desc),
            }
        )
    return items


def load_skill(name):
    """Tier 2: return the full SKILL.md text for a catalogued skill.

    The name is strictly validated ([a-z0-9-], max 64) and the resolved
    path is contained inside the skills dir -- traversal attempts like
    '../../etc/passwd' or absolute paths are rejected with SkillError,
    never an exception leak and never a file read.
    """
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise SkillError("unknown skill %r" % name[:64])
    path = os.path.join(SKILLS_DIR, name + ".md")
    # Belt and braces: containment check on the resolved absolute path.
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(SKILLS_DIR):
        raise SkillError("unknown skill %r" % name[:64])
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        raise SkillError("unknown skill %r" % name[:64])
    meta, _body = _parse(text)
    if meta.get("name", name) != name:
        raise SkillError("unknown skill %r" % name[:64])
    return text
