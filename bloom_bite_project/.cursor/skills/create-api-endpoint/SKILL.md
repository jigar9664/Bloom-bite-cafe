---
name: create-api-endpoint
description: Create a secure, MySQL-backed DRF endpoint under /api/v1/ for Bloom & Bite Cafe with serializers, role permissions, CSRF, and tests.
---

# Create API Endpoint — Bloom & Bite Café

1. **Serializer (`cafe/api/serializers.py`):**
   - Use `DecimalField(max_digits=10, decimal_places=2)` for money; never floats.
   - Normalize user input (`strip()`, `.lower()` for emails) and validate foreign keys, ranges, and ownership.

2. **Permissions & CSRF (`cafe/api/permissions.py` & `cafe/api/*_views.py`):**
   - Customer endpoints: `permission_classes = [IsCustomer]`, scope all queries to `request.user.customer_profile`.
   - Admin endpoints: `permission_classes = [IsCafeAdmin]`.
   - Public `AllowAny` POST endpoints: decorate with `@method_decorator(csrf_protect, name="dispatch")`.

3. **Atomic Writes (`cafe/models.py`):**
   - Wrap multi-row writes in `transaction.atomic()` and lock tables with `select_for_update()` in deterministic `id` order where needed.
   - Never bypass model validation with `QuerySet.update()`, `bulk_create()`, `bulk_update()`, or raw SQL.

4. **Routing & Tests:**
   - Register the route in `cafe/api/urls.py` under `app_name = "api_v1"`.
   - Add tests in `cafe/tests.py` covering auth/role separation, CSRF, validation errors (`400`), conflicts (`409`), and happy path (`200`/`201`).
   - Run `/Users/nikeshprajapati/Desktop/project/.venv/bin/python manage.py test cafe -v 2`.
