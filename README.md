# Bloom & Bite Café — Django & DRF Application

Web application for **Bloom & Bite Café** (Ahmedabad) built with **Django 6.1.4**, **Django REST Framework 3.18.3**, **MySQL (`utf8mb4` / `InnoDB`)**, and responsive frontend templates.

## Project Structure

- `bloom_bite_project/config/` — Django project settings, URLs, WSGI/ASGI
- `bloom_bite_project/cafe/` — Main application (`views.py`, `urls.py`, `templates/cafe/`, `static/cafe/`, `api/`)
- `bloom_bite_project/cafe/api/` — Versioned REST API (`/api/v1/`) with `SessionAuthentication`, CSRF, and `/api/v1/health/`
- `bloom_bite_project/requirements.txt` — Pinned Python dependencies (`Django`, `djangorestframework`, `mysqlclient`, etc.)
- `bloom_bite_project/.env.example` — Environment variable template

## Setup Instructions

1. **Activate the virtual environment** (at repository root):
   ```bash
   source /Users/nikeshprajapati/Desktop/project/.venv/bin/activate
   ```

2. **Install dependencies** (if setting up fresh):
   ```bash
   cd /Users/nikeshprajapati/Desktop/project/bloom_bite_project
   pip install -r requirements.txt
   ```
   *(On macOS with Homebrew MySQL and without `pkg-config`, build `mysqlclient` with `MYSQLCLIENT_CFLAGS="$(mysql_config --cflags)" MYSQLCLIENT_LDFLAGS="-L/opt/homebrew/lib $(mysql_config --libs)" pip install mysqlclient`.)*

3. **Configure environment variables** in `bloom_bite_project/.env` (copy from `.env.example` and enter `DJANGO_SECRET_KEY` and `DB_PASSWORD` privately):
   - `DB_ENGINE=django.db.backends.mysql`
   - `DB_NAME=bloom_bite`
   - `DB_USER=bloom_bite_app`
   - `DB_PASSWORD=<your-mysql-password>`
   - `DB_HOST=localhost`
   - `DB_PORT=3306`
   - `DB_TEST_NAME=test_bloom_bite`

4. **Run Django system checks & tests:**
   ```bash
   python manage.py check
   python manage.py test cafe -v 2
   ```

5. **Run the development server:**
   ```bash
   python manage.py runserver
   ```

## Routes

- **Customer Pages:** `/` (Home), `/menu/`, `/about/`, `/book/`, `/faq/`
- **Demo Admin Portal (local development only, `DEBUG=True` on `localhost`/`127.0.0.1`):** `/portal/`, `/portal/orders/`, `/portal/menu/`, `/portal/payments/`, `/portal/reservations/`, `/portal/events/`, `/portal/customers/`, `/portal/feedback/`, `/portal/reports/`
- **REST API v1:** `GET /api/v1/health/` → `{"status": "ok"}`

## Business Validation Note for Future APIs

All write operations in future APIs and services must go through model `save()`, `create_safe()`, or transactional service methods. Do **not** use `QuerySet.update()`, `bulk_create()`, `bulk_update()`, or raw SQL to bypass model-level business validation (order totals, payment ownership/uniqueness, snapshot immutability, booking conflicts, and capacity limits).
