# 1. Profile, Objectives, Scope, Requirements & Modules

## 1.1 Company & Project Profile
- **Establishment Name:** Bloom & Bite Café
- **Location:** Khokhra, Maninagar, Ahmedabad – 380008, Gujarat, India
- **Operating Hours:** Everyday, 8:00 AM – 10:30 PM (`Asia/Kolkata` / IST)
- **Seating Capacity:** 6 dine-in tables (capacities: `2, 2, 4, 4, 6, 8`; total capacity `26` guests)
- **Project Title:** Bloom & Bite Café Management Web Application
- **Service Model:** Strictly **in-cafe dine-in and counter pickup only** (no home delivery), with prices exclusively in Indian Rupees (`₹` / `INR`).

## 1.2 Objectives & Scope
- Digitize in-cafe menu browsing, category filtering, search, and table/counter ordering.
- Enforce backend-only pricing using `Decimal`, configurable percentage markups (`Item > Category > Global`), and validated promotional coupons.
- Provide Razorpay **Test Mode** online checkout alongside **Cash at Counter** (pending until administrator confirmation).
- Manage table reservations and special event packages with real-time slot availability, 15-minute turnaround buffers, and atomic conflict locking.
- Provide a dedicated Admin Portal (`/portal/`) for managing orders, payments, menu items, markups, coupons, bookings, customers, moderated feedback, and date-range business reports (CSV export & printable reports).

## 2. Existing System vs Proposed System

| Aspect | Existing Manual / Static System | Proposed Web Application |
| :--- | :--- | :--- |
| **Ordering** | Verbal/paper counter orders; manual billing | Real-time MySQL cart, table/counter checkout, atomic order snapshots |
| **Pricing & Promos** | Static printed menus; manual discount math | Backend `Decimal` pricing, non-stacking markup rules, validated coupons |
| **Bookings** | Paper register; risk of double-booking | Atomic `select_for_update()` locking, 15-min buffer, 2h/24h cancellation rules |
| **Payments** | Cash-only or unverified manual entries | Cash pending until admin confirmation + Razorpay Test Mode HMAC & capture checks |
| **Reporting** | Manual end-of-day tallying | Live MySQL KPIs, 7-day/30-day IST charts, 9 report tabs, safe CSV & print |

## 3. Hardware & Software Requirements

### Hardware Requirements (Development & Localhost)
- **Processor:** Multi-core x86_64 or Apple Silicon (ARM64) CPU
- **RAM:** 8 GB minimum (16 GB recommended)
- **Storage:** 2 GB free disk space (for Python `.venv`, MySQL data, static assets, and backups)

### Software Requirements
- **Operating System:** macOS, Linux, or Windows 10/11
- **Python:** `3.14` (`3.14.6` verified)
- **Database:** MySQL `8.0+` / `9.6.0` (InnoDB, `utf8mb4`, strict SQL mode)
- **Browser:** Modern Chrome / Edge / Firefox / Safari

## 4. Tools & Technologies
- **Backend Framework:** Django `6.1.4`, Django REST Framework `3.18.3`
- **Database Driver:** `mysqlclient==2.3.2`
- **Payment & Email SDKs:** `razorpay==2.0.2` (Test Mode), Django SMTP (`smtp.gmail.com:587` TLS) with persistent `OutboundEmail` queue
- **Image Processing & Media:** `Pillow==13.0.0`, `cloudinary==1.49.0` (with local static fallbacks)
- **Frontend:** HTML5, CSS3 (custom black `#1f1b18`, gold `#d49a3a`, white theme with GPU-composited animations & `prefers-reduced-motion`), Bootstrap 4, jQuery `3.4.1`, Owl Carousel, Font Awesome
- **Testing & QA:** Django `TransactionTestCase` / `APITestCase`, Playwright Chromium, `pip-audit`, `node --check`

## 5. Customer & Admin Modules

### Customer Modules
1. **Home, About, FAQ & Directions:** Hero showcase, featured items, offers, published reviews, cafe story, FAQ accordion, and key-free Google Maps directions link (`/book/`).
2. **Dynamic Menu & Search (`/menu/`):** 30 seeded items across 5 categories, 3-column desktop grid, live search, category pills, and **Order** quick-checkout button.
3. **Authentication, Email OTP & Profile:** Session + CSRF registration via 6-digit Gmail OTP (`PendingRegistration`), Forgot Password 6-digit OTP (`PasswordResetToken`), login, profile update, collapsible password change, and **My Activity** drawer (orders, tracking timeline, reorder, downloadable receipts, and bookings).
4. **In-Cafe Cart, Coupons & Checkout:** MySQL-backed cart, eligible coupon preview/apply, service type (`DINE_IN` with table selection or `COUNTER_PICKUP`), Cash at Counter, Razorpay Test Mode, and zero-value (`₹0.00`) free order settlement.
5. **Table Reservations & Event Bookings (`/book/`):** Live slot/table availability checker, 4 event packages (`Classic Cafe Table`, `Celebration Setup`, `Group Coffee Bar`, `Full Lounge Booking`), and booking history/cancellation.
6. **Feedback, Notifications & Transactional Emails:** One 1–5 star review per owned `COMPLETED` order; navbar notification bell with auto-read on view; branded HTML/plain-text transactional emails dispatched via `OutboundEmail`.

### Admin Portal Modules (`/portal/`)
1. **Dashboard (`/portal/`):** Today's & total collected revenue, pending payments, refunds, orders, zero-value orders, coupon discounts, menu markup snapshot, 7-day IST chart, recent orders, and upcoming bookings.
2. **Orders & Payments (`/portal/orders/`, `/portal/payments/`):** Live order queue with quick-action status buttons (`Preparing` → `Mark Ready` → `Complete` / `Cancel`), wait-time indicators, notification bell with optional audio alert, unpaid online order protection, cash-only manual confirmation, and refund tracking.
3. **Menu, Categories, Availability & Images (`/portal/menu/`):** Full CRUD for categories/items, quick Available/Sold Out toggle, historical order protection (`PROTECT`), and Cloudinary/local image handling.
4. **Markups & Coupons (`/portal/markups/`, `/portal/coupons/`):** Global/Category/Item markup rules and percentage/fixed coupon rules with usage limits.
5. **Bookings, Customers & Feedback (`/portal/reservations/`, `/portal/events/`, `/portal/customers/`, `/portal/feedback/`):** Approval/cancellation workflows, paginated customer directory, and review publish/hide moderation.
6. **Business Reports (`/portal/reports/`):** Date-range filtering (`daily`, `weekly`, `monthly`, `custom` IST), 9 report tabs, search/sort/pagination, formula-safe CSV export, and `@media print` view.
