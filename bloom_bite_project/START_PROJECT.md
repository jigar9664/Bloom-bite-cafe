# Bloom & Bite Café — Project Setup & Startup Guide (`START_PROJECT.md`)

## 1. Prerequisites
- **Python:** 3.14+
- **MySQL Server:** 8.0+ or 9.x (running locally on port `3306`)
- **Node.js** *(optional, for `node --check` syntax verification)*

## 2. Clone & Create Virtual Environment

### macOS / Linux
```bash
git clone -b development https://github.com/jigar9664/Bloom-bite-cafe.git
cd Bloom-bite-cafe
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r bloom_bite_project/requirements.txt
```

### Windows (PowerShell)
```powershell
git clone -b development https://github.com/jigar9664/Bloom-bite-cafe.git
cd Bloom-bite-cafe
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r bloom_bite_project\requirements.txt
```

## 3. MySQL Database & Least-Privilege User Setup
Run in your MySQL root shell:
```sql
CREATE DATABASE IF NOT EXISTS bloom_bite
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'bloom_bite_app'@'localhost' IDENTIFIED BY 'YOUR_STRONG_PASSWORD';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES, DROP
  ON bloom_bite.* TO 'bloom_bite_app'@'localhost';

-- Isolated test database privileges (required for manage.py test)
GRANT ALL PRIVILEGES ON test_bloom_bite.* TO 'bloom_bite_app'@'localhost';
FLUSH PRIVILEGES;
```

## 4. Environment Variables (`.env`)
Copy `.env.example` to `.env` inside `bloom_bite_project/` and fill in your private values:
```bash
cp bloom_bite_project/.env.example bloom_bite_project/.env
```
Required keys in `bloom_bite_project/.env`:
- `DJANGO_SECRET_KEY` — generate with `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`
- `DJANGO_DEBUG=True`
- `DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1`
- `DB_ENGINE=django.db.backends.mysql`
- `DB_NAME=bloom_bite`
- `DB_USER=bloom_bite_app`
- `DB_PASSWORD` *(your private MySQL password)*
- `DB_HOST=localhost`
- `DB_PORT=3306`

## 5. Processing the Local Transactional Email Queue
Transactional emails are persisted in `cafe_outbound_email` (`OutboundEmail`) and dispatched asynchronously after database commit. Workers claim rows atomically under `select_for_update()` with a 5-minute `PROCESSING` lease (`next_retry_at`) before sending via SMTP, preventing simultaneous workers from sending the same email and allowing stale `PROCESSING` rows to be recovered automatically after a server restart. To manually flush or retry due pending/stale emails locally:
```bash
cd bloom_bite_project
python manage.py process_email_queue --limit 50
```
**At-least-once delivery limitation:** If the SMTP server accepts a message (`msg.send()` succeeds) and the Python process crashes before committing `status=SENT` to MySQL, the 5-minute `PROCESSING` lease will expire and a subsequent worker retry may deliver one duplicate email. Completed orders, payments, and bookings are never rolled back by email queue failures.

- `RAZORPAY_KEY_ID=rzp_test_...` and `RAZORPAY_KEY_SECRET=...` *(Test Mode only)*
- `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` *(optional; local static fallbacks work if blank)*

## 5. Migrations, Seed Data & Admin Account
```bash
cd bloom_bite_project
python manage.py check
python manage.py migrate
python manage.py seed_cafe_data
python manage.py create_cafe_admin
```

## 6. Start Localhost Server
```bash
python manage.py runserver 127.0.0.1:8000
```
- **Customer Website:** http://127.0.0.1:8000/
- **Menu:** http://127.0.0.1:8000/menu/
- **Events & Table Booking:** http://127.0.0.1:8000/book/
- **Admin Portal:** http://127.0.0.1:8000/portal/login/
- **Health Check:** http://127.0.0.1:8000/api/v1/health/

## 7. Run Automated Tests
```bash
python manage.py test cafe -v 2
```
