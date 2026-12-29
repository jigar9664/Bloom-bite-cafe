---
name: create-django-page
description: Create a customer or admin page in Bloom & Bite Cafe using Django template inheritance, named URLs, and the existing espresso/gold/white theme.
---

# Create Django Page — Bloom & Bite Café

1. **Template:**
   - Customer page: extend `cafe/base.html` in `cafe/templates/cafe/<page>.html`.
   - Admin page: extend `cafe/admin_base.html` in `cafe/templates/cafe/admin_<section>.html` and add a sidebar link in `admin_base.html`.

2. **View & URL (`cafe/views.py`, `cafe/urls.py`):**
   - Admin views must use `_render_cafe_admin(request, template_name)`.
   - Add a named route in `cafe/urls.py` (`app_name = "cafe"`).

3. **UI & Theme:**
   - Use existing CSS variables (`--ink-dark`, `--ink-footer`, `--accent-gold`, `--bg-surface`) and classes (`.bb_btn_primary`, `.admin_table`, `.admin_stat_card`).
   - Keep all prices in `₹` (INR) and dine-in / counter pickup copy only.
   - Include loading, empty, and error states for API-driven sections, and gate any unfinished demo actions behind `isDemoEnabled()` (`window.BB_DEMO_MODE`).

4. **Verify:**
   - Check route status codes in `cafe/tests.py` and run `node --check cafe/static/cafe/js/custom.js`.
