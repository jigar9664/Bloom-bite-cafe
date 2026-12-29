---
name: ui-qa-audit
description: Run UI, responsiveness, security, and regression QA checks on Bloom & Bite Cafe before committing.
---

# UI & QA Audit — Bloom & Bite Café

1. **Static & Backend Checks:**
   - `node --check cafe/static/cafe/js/custom.js`
   - `/Users/nikeshprajapati/Desktop/project/.venv/bin/python manage.py check`
   - `/Users/nikeshprajapati/Desktop/project/.venv/bin/python manage.py test cafe -v 2`

2. **UI & Responsive Checks:**
   - Verify fixed navbar (`header_section fixed-top`) stays pinned on scroll across all customer pages.
   - Verify 2-column mobile menu cards (`col-6`) and 2-column offer cards (`col-6 offer_card_wrap`) at `375px`.
   - Verify admin sidebar drawer opens/closes cleanly below `992px` and with `Escape`.
   - Verify loading, empty, and error states on dynamic menu and admin menu pages.
   - Verify `BB_DEMO_MODE = false` (`DEBUG=False`) disables demo seeding and blocks unfinished demo actions.
