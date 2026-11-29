---
name: codecanyon-release
description: WHEN preparing a release of a CodeCanyon product (your products and their addons): follow the two-zip release doctrine — delta for existing buyers, full for new, HMAC-signed, manual-overwrite lesson. Load this before touching any release package.
---

# CodeCanyon Release Doctrine

This is how the products ship. Follow it exactly — buyers' auto-updaters
and his reputation depend on it.

## The two-zip model

Every release ships as TWO packages:

1. **DELTA zip — for EXISTING buyers.** Contains ONLY the files changed
   since the previous release. Small, fast to apply.
2. **FULL zip — for NEW buyers.** The complete package, everything.

Both zips plus `update.json` are **HMAC-signed** with the project's HMAC
secret. Unsigned packages are rejected by buyers' auto-updaters. Never
ship an unsigned package. Never ship with a placeholder secret.

## The v2.5.2 lesson (manual overwrite is the real update path)

A buyer once tried to apply a signed delta the wrong way and hit
signature errors. The lesson, now doctrine: **when in doubt, ship the
FULL package and give exact manual-overwrite steps** (download full zip
→ back up → overwrite files → done). A delta is offered ONLY when the
buyer's installed version is confirmed eligible for it. Never assume the
in-app updater path works for a given buyer — ask for their installed
version first.

## Rules

1. **Version + changelog first.** Bump the version in the project's
   version file and write a concise changelog entry before packaging.
2. **Delta contains only changed files.** Verify by listing both zips'
   contents: every file in the delta must differ from the previous
   release; the full zip must be complete and installable alone.
3. **Sign everything.** `update.json`, delta zip, full zip — all three
   HMAC-signed, and signatures re-validated before you declare done.
4. **NEVER modify addon code unless explicitly asked.** Packaging and
   signing only. If something in the code looks wrong, report it —
   do not fix it silently inside a release.
5. **Boss publishes himself.** You prepare the packages and the
   PROPOSES_WRITE summary (version, both zips, signatures, changelog).
   Uploading to CodeCanyon is his click, never yours.

## Verification before declaring done

- [ ] Both zips list correctly; delta has only changed files
- [ ] All three signatures validate with the project HMAC secret
- [ ] `update.json` points at the correct signed URLs/versions
- [ ] Changelog entry is accurate and concise
