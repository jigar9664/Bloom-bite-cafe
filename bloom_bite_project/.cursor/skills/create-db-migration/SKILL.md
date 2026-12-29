---
name: create-db-migration
description: Safely update cafe/models.py and generate, inspect, and apply MySQL 8 migrations on bloom_bite without resetting data.
---

# Create Database Migration — Bloom & Bite Café

1. **Model Constraints (MySQL 8.0.16+):**
   - Use `models.CheckConstraint(condition=..., name=...)`.
   - Use `on_delete=models.PROTECT` for historical records (`Order`, `Payment`, `Reservation`, `EventBooking`, `Feedback`).
   - Keep `TIME_ZONE = "Asia/Kolkata"` and `DecimalField(max_digits=10, decimal_places=2)`.

2. **Generate & Inspect:**
   - Run `python manage.py makemigrations cafe`.
   - Inspect generated DDL with `python manage.py sqlmigrate cafe <migration_name>`.
   - Never reset `bloom_bite` or modify `db.sqlite3`.

3. **Apply & Test:**
   - Apply with `python manage.py migrate`.
   - Run `python manage.py check` and `python manage.py test cafe -v 2` (runs against isolated `test_bloom_bite`).
