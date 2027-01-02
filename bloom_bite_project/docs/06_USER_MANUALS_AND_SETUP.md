# 6. User Manuals, Setup, Limitations & Conclusion

## 15. User Manuals

### Customer User Manual
1. **Browse & Search Menu:** Visit `/` or `/menu/`, filter by category (*Coffee*, *Cold Coffee*, *Tea & Beverages*, *Cafe Snacks*, *Desserts & Bakery*), or search by keyword. Prices are shown in `₹` (INR).
2. **Account Registration, OTP & My Activity:** Click the Account icon (top-right navbar) to register via 6-digit Gmail OTP, sign in, reset a forgotten password via OTP, or manage your profile. Click **My Activity** for order tracking timelines, **Reorder**, downloadable receipts, and bookings, and the **Notifications** bell for alerts (auto-marked read on view).
3. **Order & Checkout:** Click **Order** (or the cart icon) on any available item, adjust quantities, optionally apply a coupon code, select **Dine-in** (across 16 tables / 40 seats, or scan a staff-issued **Session QR** / **Join Table Link** without a PIN) or **Counter Pickup**, and pay via **Cash at Counter** or **Razorpay Test Mode**. Holding a table during website checkout automatically authorizes **My Table** for the holding customer.
4. **Book a Table or Event (`/book/`):** Select date, time (`8:00 AM–10:30 PM IST`), guest count, or an event package (`Classic Cafe Table`, `Celebration Setup`, `Group Coffee Bar`, `Full Lounge Booking`), and submit. Use **Get Directions** for Google Maps directions.
5. **Feedback:** Once an order reaches `COMPLETED`, submit one 1–5 star review inside **Account > Orders**.

### Floor Staff User Manual (`/staff/login/`)
1. **Sign In:** Navigate to `/staff/login/` and sign in with an active `StaffMember` (`HOST`, `WAITER`, `RUNNER`, or `SUPERVISOR`) or `Admin` account (created via `python manage.py create_cafe_staff` or `/portal/` Staff management).
2. **Tables & Smart Floor (`/staff/`):** View live table states (`AVAILABLE`, `HELD`, `OCCUPIED`, `RESERVED`, `DEPARTURE_REQUESTED`, `CLEANING`), use **Smart Table Assignment** or manual seating (recording actual party size) to generate a **dynamic Session QR** (invalidated automatically when the session closes), **Check In** held/reserved guests, **Move** sessions between tables, and **New QR** to rotate active session tokens.
3. **Staff POS Tab (`/staff/` → Staff POS):** Place dine-in or counter-pickup orders for walk-in guests or existing tables using the same menu, markup pricing, optional coupon codes, preparation notes, and idempotency protection. Cash confirmation and refunds remain **Admin-only** (`/portal/`).
4. **Kitchen Display (`/staff/kitchen/`) & Service Requests:** Open the dedicated full-screen **Kitchen Display** (`/staff/kitchen/`) or Kitchen tab to monitor `PREPARING` and `READY` queues with waiting timers, preparation notes, and audio alerts. Advance orders (`PREPARING` → `READY` → `COMPLETED`; unpaid cash orders are blocked from `COMPLETED` until admin payment confirmation), acknowledge/resolve water/assistance/departure requests, and seat waiting guests.
5. **Release & Cleaning (No Auto-Release):** Occupied tables never auto-release on timers, order completion, or payment confirmation. Customer **Finish Dining** only notifies staff (`DEPARTURE_REQUESTED`). Staff must **Release** the table to `CLEANING` (blocked with `409` if any non-cancelled order has an unpaid cash or online payment unless overridden by a `SUPERVISOR`/`ADMIN`), then tap **Mark Clean** to return it to `AVAILABLE` (and auto-offer to the earliest eligible waiting guest).

### Administrator User Manual (`/portal/login/`)
1. **Sign In:** Navigate to `/portal/login/` and sign in with an active `Admin` staff account (created via `python manage.py create_cafe_admin`).
2. **Dashboard (`/portal/`):** Monitor Today's Revenue, Collected Revenue, Pending Payments, Refunds, Coupon Discounts, Markup Snapshot, 7-day sales chart, Recent Orders, and Upcoming Bookings.
3. **Manage Operations:**
   - **Orders & Payments:** Use the live order queue quick-action buttons (`Preparing` → `Mark Ready` → `Complete` / `Cancel`), monitor the admin notification bell, confirm pending **Cash** payments (`PAID`), or record refunds.
   - **Menu, Availability, Markups & Coupons:** Add/edit items/categories, toggle Available/Sold Out, set `GLOBAL`/`CATEGORY`/`ITEM` markup percentages, and create/toggle coupons.
   - **Email Queue:** Flush or recover pending/stale transactional emails with `python manage.py process_email_queue --limit 50`.
   - **Bookings & Feedback:** Confirm/cancel reservations & events; publish/hide customer reviews.
   - **Reports (`/portal/reports/`):** Filter by `daily`, `weekly`, `monthly`, or `custom` IST dates across 9 report tabs, search/sort, **Print Report**, or **Export CSV**.

---

## 16. Localhost Installation, Backup & Recovery
Full step-by-step instructions are maintained in:
- [START_PROJECT.md](../START_PROJECT.md) — Python `.venv`, MySQL `bloom_bite` & `bloom_bite_app` setup, `.env`, migrations, `seed_cafe_data`, `create_cafe_admin`, and `runserver`.
- [RECOVERY.md](../RECOVERY.md) — Complete macOS/Windows recovery from GitHub or `.tar.gz` + `.sql` dump and secure offline `.env` backup.

---

## 17. Actual Limitations, Future Enhancements & Conclusion

### Actual Verified Limitations
1. **Razorpay Test Mode & Payment Method Coverage:**
   - Razorpay runs strictly in **Test Mode** (`rzp_test_*`); no real money is processed.
   - Online capture was verified end-to-end via **Netbanking (`BARB_R`)** (`pay_UI8v6IYEmbrTFy`).
   - International test card `4111 1111 1111 1111` was rejected by merchant settings (`international_transaction_not_allowed` — domestic Indian cards/methods only).
   - Interactive browser **UPI** (`success@razorpay`) in Razorpay's QR-first modal remains pending manual verification.
2. **Cloudinary Live Configuration:**
   - Live Cloudinary upload/replace/removal currently fails with `AuthorizationRequired: Invalid cloud_name Cafe` until `.env` is updated with a valid Cloudinary Dashboard Cloud Name. Local static image fallbacks remain active.
3. **Pillow `13.0.0` Advisory (`CVE-2026-137940`):**
   - No upstream patched release is available on PyPI at audit time. `PIL.ImageMath` is not used anywhere in the codebase, and uploads are restricted to authenticated admins with `5 MB`, `4096x4096`, `16 MP`, and `Image.verify()` checks.
4. **At-Least-Once Transactional SMTP Delivery:**
   - Workers claim `OutboundEmail` rows with a 5-minute `PROCESSING` lease under `select_for_update()`. If the SMTP server accepts a message and the Python process crashes before committing `status=SENT`, the lease expires after 5 minutes and a retry can send one duplicate email. Completed orders, payments, and bookings are never rolled back.
5. **Lighthouse CLI Not Installed:**
   - Composite Lighthouse scores were not generated via `lighthouse` CLI; Core Web Vitals (`LCP`, `CLS`, `INP`), `FPS`, and DOM accessibility were measured directly in Playwright Chromium across 5 viewports (`375px`–`1920px`).

### Future Enhancements
- Configure a valid Cloudinary Cloud Name in `.env` for live CDN image uploads and verify domestic Indian test card & interactive UPI flows in Razorpay Test Mode.
- Add Razorpay Webhook endpoint (`payment.captured`, `refund.processed`) for asynchronous server-to-server reconciliation.
- Add kitchen display screen (KDS) auto-refresh via WebSockets/SSE and print-ready thermal receipt formatting.

### Conclusion
The Bloom & Bite Café Management Web Application successfully delivers a secure, responsive, localhost-ready Django + MySQL system covering in-cafe ordering, backend-verified pricing/markups/coupons, Razorpay Test Mode checkout, conflict-safe table and event bookings, moderated feedback, notifications, and snapshot-accurate business reporting, backed by 58 passing automated tests, 39 Playwright E2E checks, and verified backup/recovery procedures.
