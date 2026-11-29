---
name: web-audit
description: WHEN reviewing or finishing a web build (page, dashboard, storefront, web app): run the UI quality checklist — accessibility basics, mobile viewport, broken assets, loading states. Load this before declaring any web UI done.
---

# Web Audit

A web UI is done when it works for everyone, on a phone, with slow
internet — not when it looks right on your monitor.

## The checklist

### 1. ACCESSIBILITY BASICS
- Every image has an `alt` (or is explicitly decorative).
- Every input has a label. Buttons say what they do.
- Focus is visible when tabbing through the page.
- Color is never the ONLY signal (errors need text, not just red).
- Text contrast is readable — no light gray on white.

### 2. MOBILE VIEWPORT
- Check at 360px wide: no horizontal scroll, no overlapping elements.
- Touch targets are at least ~44px. Links close together are a defect.
- Text stays readable without pinch-zooming.

### 3. BROKEN ASSETS
- No 404s: images, fonts, scripts, stylesheets all load.
- No missing-file icons, no empty boxes where content should be.
- External URLs use https.

### 4. STATES
- Loading state: something visible while data fetches (not a blank page).
- Empty state: a friendly message when there is nothing to show
  (not a blank panel, not a raw "[]").
- Error state: a human sentence when something fails, not a stack trace
  and not silence.

### 5. HYGIENE
- No `console.log` / debug output left in shipped code.
- No lorem ipsum, no placeholder text visible to users.
- Page title is set and meaningful.

## How to report

One line per finding: `file:line — issue`. Group by the five sections.
End with: `AUDIT: pass | pass with fixes | fail` and the count of
findings per section. If you checked something and it was fine, do not
list it — only findings and the verdict.
