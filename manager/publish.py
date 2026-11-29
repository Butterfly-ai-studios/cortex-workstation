#!/usr/bin/env python3
"""
Publish PREPARATION for the Manager (stdlib only).

HARD RULE, enforced by construction: this module prepares publish-ready
packages. It NEVER publishes, uploads, deploys, or pushes anything --
there is deliberately no network, subprocess, or git capability in this
file (grep it: no socket, no urllib, no subprocess). The human -- Boss --
always clicks publish himself.

prepare_publish(build, target, workdir) assembles:
    <workdir>/publish/<build_id>/<target>/
        files/            the distributable files (from build artifacts)
        <name>.zip        zipped distributable where the target wants a zip
        manifest.json     what is in the package, when, for which target
        PUBLISH-STEPS.md  exact click-by-click publish instructions for Boss

Targets: vercel | codecanyon | themeforest | shopify | playstore
"""

import json
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone

TARGETS = ("vercel", "codecanyon", "themeforest", "shopify", "playstore")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _safe_name(name):
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", name or "build")[:60]


def _collect_artifacts(build):
    """Gather file artifacts from the implement + package stages."""
    seen = {}
    for stage in ("implement", "package"):
        rec = (build.get("stages") or {}).get(stage) or {}
        for art in rec.get("artifacts") or []:
            path = art.get("path")
            if path and path not in seen:
                seen[path] = art.get("content", "")
    return [{"path": p, "content": c} for p, c in seen.items()]


def prepare_publish(build, target, workdir):
    """Assemble a publish-ready package. Returns a result dict.

    Raises ValueError for bad targets or builds whose package stage is
    not done. Performs NO outward action of any kind.
    """
    target = (target or "").strip().lower()
    if target not in TARGETS:
        raise ValueError("target must be one of: %s" % ", ".join(TARGETS))
    stages = build.get("stages") or {}
    if (stages.get("package") or {}).get("status") != "done":
        raise ValueError(
            "package stage is %r, not done -- approve the package stage first"
            % ((stages.get("package") or {}).get("status")))
    build_id = os.path.basename(build["id"])
    pkgdir = os.path.join(workdir, "publish", build_id, target)
    files_dir = os.path.join(pkgdir, "files")
    os.makedirs(files_dir, exist_ok=True)

    artifacts = _collect_artifacts(build)
    written = []
    for art in artifacts:
        dest = os.path.join(files_dir, os.path.basename(art["path"]))
        with open(dest, "w", encoding="utf-8", errors="replace") as f:
            f.write(art["content"])
        written.append(os.path.basename(dest))

    zip_name = None
    if target in ("codecanyon", "themeforest", "shopify"):
        zip_name = "%s-%s.zip" % (_safe_name(build.get("name", "build")),
                                  target)
        zip_path = os.path.join(pkgdir, zip_name)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fn in written:
                zf.write(os.path.join(files_dir, fn), fn)

    steps = _publish_steps(build, target, written, zip_name)
    steps_path = os.path.join(pkgdir, "PUBLISH-STEPS.md")
    with open(steps_path, "w", encoding="utf-8") as f:
        f.write(steps)

    manifest = {
        "build_id": build_id,
        "build_name": build.get("name"),
        "project_id": build.get("project_id"),
        "target": target,
        "created_at": _now_iso(),
        "files": written,
        "zip": zip_name,
        "steps": "PUBLISH-STEPS.md",
        "prepared_by": "Manager (supervisor reviews). Human publishes.",
    }
    with open(os.path.join(pkgdir, "manifest.json"), "w",
              encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return {
        "ok": True,
        "target": target,
        "path": pkgdir,
        "files": written,
        "zip": zip_name,
        "steps_path": steps_path,
        "steps": steps,
    }


def _publish_steps(build, target, files, zip_name):
    name = build.get("name", "build")
    lines = ["# Publish: %s -> %s" % (name, target),
             "",
             "Prepared %s by the Manager. **You publish -- the Manager never "
             "uploads, deploys, or pushes anything itself.**" %
             datetime.now(timezone.utc).strftime("%Y-%m-%d"),
             "",
             "Package contents: %d file(s)%s." %
             (len(files), (" + " + zip_name) if zip_name else ""),
             ""]
    if target == "vercel":
        lines += [
            "## Steps",
            "1. Open a terminal in the `files/` folder.",
            "2. Run `vercel login` (first time only) and pick your account.",
            "3. Run `vercel` for a preview deploy, check the URL.",
            "4. Run `vercel --prod` for the production deploy.",
            "5. In the Vercel dashboard -> Project -> Settings -> Environment",
            "   Variables, add every variable the app needs (see README in",
            "   files/); redeploy after adding.",
            "6. Point your domain in Vercel -> Settings -> Domains.",
        ]
    elif target == "codecanyon":
        lines += [
            "## Steps (two-zip doctrine)",
            "1. This package is the FULL zip for NEW buyers: `%s`." % zip_name,
            "2. For EXISTING buyers, build the DELTA zip: diff this package",
            "   against the previous release and zip only changed files.",
            "3. Sign `update.json` and both zips with the project's",
            "   HMAC secret (buyers' auto-updaters reject unsigned packages).",
            "4. Write the changelog entry (version, date, what changed).",
            "5. Upload via CodeCanyon -> your item -> Upload a new version.",
            "6. Verify the download installs cleanly before announcing.",
            "NOTE: never modify addon code in a core release unless the",
            "changelog says so.",
        ]
    elif target == "themeforest":
        lines += [
            "## Steps",
            "1. The theme package is `%s` -- verify it contains the theme" % zip_name,
            "   folder, documentation, and licensing files, nothing else.",
            "2. Run Theme Check on the package; fix every error.",
            "3. Take the required preview screenshots (desktop + mobile).",
            "4. Upload via ThemeForest -> Upload -> Theme; fill the item page",
            "   (name, description, tags, demo URL).",
            "5. Submit for review and watch for reviewer feedback.",
        ]
    elif target == "shopify":
        lines += [
            "## Steps",
            "1. The app/theme package is `%s`." % zip_name,
            "2. For apps: `shopify app deploy` from the project folder, then",
            "   open the Partner dashboard -> Apps -> your app -> Distribution",
            "   and submit for review.",
            "3. For themes: `shopify theme push` to the dev store, test every",
            "   template, then package per the checklist above.",
            "4. Fill the listing (name, tagline, screenshots, pricing,",
            "   support email you@example.com).",
            "5. Submit and track reviewer notes.",
        ]
    elif target == "playstore":
        lines += [
            "## Steps",
            "1. Build the release bundle (AAB): in Android Studio -> Build ->",
            "   Generate Signed Bundle/APK, using your release keystore.",
            "2. Open Play Console -> your app -> Production -> Create new release.",
            "3. Upload the AAB, fill release notes.",
            "4. Complete the store listing checklist: icon, feature graphic,",
            "   screenshots, short + full description, privacy policy URL,",
            "   content rating questionnaire, data safety form.",
            "5. Roll out to production.",
        ]
    lines += ["",
              "---",
              "Rule: the Manager prepares; Boss publishes. This file is the",
              "handoff between the two."]
    return "\n".join(lines)
