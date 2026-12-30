# Bloom & Bite Café — Faculty Demonstration & Localhost Guide

This guide covers running, demonstrating, and troubleshooting **Bloom & Bite Café** on localhost (macOS).

---

## 1. MySQL Startup Instructions (macOS)
Ensure the MySQL server is running on `127.0.0.1:3306`:
```bash
brew services start mysql
mysqladmin -h 127.0.0.1 -P 3306 ping
```
- Database name: `bloom_bite` (`utf8mb4` InnoDB)
- Credentials are loaded exclusively from `bloom_bite_project/.env` (never committed to Git).

---

## 2. Step-by-Step Localhost Startup Commands

### Option A: Automated macOS Safe Startup Script
```bash
cd /Users/nikeshprajapati/Desktop/project/bloom_bite_project
./start_local.sh
```
The script verifies MySQL, the Python `.venv`, pending migrations (`migrate --check`), and port `8000` availability before launching Django.

### Option B: Manual Startup
```bash
cd /Users/nikeshprajapati/Desktop/project/bloom_bite_project
source ../.venv/bin/activate
python manage.py check
python manage.py migrate --check
python manage.py runserver 127.0.0.1:8000
```

---

## 3. Customer & Admin Demonstration URLs
- **Customer Home:** `http://127.0.0.1:8000/`
- **Dynamic Menu (INR, 3-col desktop):** `http://127.0.0.1:8000/menu/`
- **Events & Table Reservations:** `http://127.0.0.1:8000/book/`
- **FAQ & About:** `http://127.0.0.1:8000/faq/` · `http://127.0.0.1:8000/about/`
- **Admin Portal Login:** `http://127.0.0.1:8000/portal/login/`
- **Admin Dashboard:** `http://127.0.0.1:8000/portal/`
- **Admin Live Order Queue:** `http://127.0.0.1:8000/portal/orders/`
- **Admin Business Reports (9 tabs + CSV/Print):** `http://127.0.0.1:8000/portal/reports/`

---

## 4. Transactional Email Queue Startup & Recovery
Transactional emails (registration welcome, order placement, payment receipt, order ready/cancelled, booking confirmation/cancellation) are persisted in `cafe_outbound_email` (`OutboundEmail`) and dispatched asynchronously after database commit.

To manually flush pending emails or recover stale `PROCESSING` rows (5-minute lease) after a restart:
```bash
cd /Users/nikeshprajapati/Desktop/project/bloom_bite_project
../.venv/bin/python manage.py process_email_queue --limit 50
```

---

## 5. MySQL Workbench Demonstration
1. Open **MySQL Workbench** and connect to `127.0.0.1:3306` (`bloom_bite` schema).
2. Show the **33 total tables** (`23` `cafe_*` business/join tables across `21` `cafe` models + `10` Django auth/session/migration tables).
3. Run read-only inspection queries during the demo:
   - `SELECT order_code, order_status, service_type, subtotal, markup_total, discount_amount, total_amount FROM cafe_order ORDER BY id DESC LIMIT 5;`
   - `SELECT payment_code, method, status, amount, gateway_order_id, gateway_payment_id FROM cafe_payment ORDER BY id DESC LIMIT 5;`
   - `SELECT id, email_type, status, attempts, recipient_email, sent_at FROM cafe_outbound_email ORDER BY id DESC LIMIT 10;`

---

## 6. Recommended Faculty Demonstration Sequence (10–15 Minutes)
1. **Home & Menu (`/`, `/menu/`):** Show the black/gold/white theme, category filters, search, and 3-column desktop grid.
2. **Email OTP Registration & Account:** Open the Account modal → Register with a real Gmail address → show the 6-digit OTP email arrival → verify → show **My Activity** & **Notifications** bell.
3. **Cart, Coupon & Checkout:** Add items, apply an eligible coupon, select **Table 1–6 (Dine-in)** or **Counter Pickup**, place a **Cash at Counter** order (and optionally demonstrate **Razorpay Test Mode** Netbanking).
4. **Live Admin Portal (`/portal/`):** In a separate browser/incognito window, show the Admin notification bell, **Live Order Queue** (`Preparing` → `Mark Ready` → `Complete`), **Payments** cash confirmation, **Markups/Coupons**, **Reservations**, and **Reports** (CSV/Print).
5. **Customer Sync & Receipt:** Return to the customer window to show the **Order Ready** notification (auto-marked read), tracking timeline, downloadable receipt, and 1–5 star **Feedback** on a `COMPLETED` order.
6. **MySQL Workbench & Tests:** Show the persisted rows in `bloom_bite` and run `python manage.py test cafe --noinput` (`58/58` tests passing on isolated `test_bloom_bite`).

---

## 7. Standalone `template-demo` Instructions (No Django / MySQL)
To demonstrate the preserved original static template independently:
```bash
cd /Users/nikeshprajapati/Desktop/project
git checkout template-demo
python3 -m http.server 8080 --directory bloom_bite_project
# Open http://127.0.0.1:8080/index.html
# When finished, switch back:
git checkout development
```

---

## 8. Common Troubleshooting
- **Port 8000 already in use:** Run `lsof -iTCP:8000 -sTCP:LISTEN` and stop the old process, or run `python manage.py runserver 127.0.0.1:8010`.
- **MySQL connection refused:** Run `brew services start mysql` and re-check `mysqladmin ping`.
- **Email OTP / Transactional emails not arriving:** Verify `DJANGO_EMAIL_HOST_USER` and `DJANGO_EMAIL_HOST_PASSWORD` (Gmail App Password) in `.env`, then run `python manage.py process_email_queue --limit 50`.
- **Cloudinary upload errors:** Local static image fallbacks remain active if `CLOUDINARY_CLOUD_NAME` is not configured with a valid Cloudinary Dashboard cloud name.
