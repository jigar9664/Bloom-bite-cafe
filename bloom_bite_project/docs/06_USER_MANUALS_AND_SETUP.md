# 6. User Manuals, Setup, Limitations & Conclusion

## 15. User Manuals

### Customer User Manual
1. **Browse & Search Menu:** Visit `/` or `/menu/`, filter by category (*Coffee*, *Cold Coffee*, *Tea & Beverages*, *Cafe Snacks*, *Desserts & Bakery*), or search by keyword. Prices are shown in `₹` (INR).
2. **Account Registration & Login:** Click the Account icon (top-right navbar), choose **Register** or **Login**, and manage your profile, password, order history, bookings, and alerts.
3. **Order & Checkout:** Click **Order** (or the cart icon) on any available item, adjust quantities, optionally apply a coupon code, select **Table 1–6 (Dine-in)** or **Counter Pickup**, and pay via **Cash at Counter** or **Razorpay Test Mode**.
4. **Book a Table or Event (`/book/`):** Select date, time (`8:00 AM–10:30 PM IST`), guest count, or an event package (`Classic Cafe Table`, `Celebration Setup`, `Group Coffee Bar`, `Full Lounge Booking`), and submit. Use **Get Directions** for Google Maps directions.
5. **Feedback:** Once an order reaches `COMPLETED`, submit one 1–5 star review inside **Account > Orders**.

### Administrator User Manual (`/portal/login/`)
1. **Sign In:** Navigate to `/portal/login/` and sign in with an active `Admin` staff account (created via `python manage.py create_cafe_admin`).
2. **Dashboard (`/portal/`):** Monitor Today's Revenue, Collected Revenue, Pending Payments, Refunds, Coupon Discounts, Markup Snapshot, 7-day sales chart, Recent Orders, and Upcoming Bookings.
3. **Manage Operations:**
   - **Orders & Payments:** Advance orders (`PREPARING` → `READY` → `COMPLETED`), confirm pending **Cash** payments (`PAID`), or record refunds.
   - **Menu, Markups & Coupons:** Add/edit items/categories, set `GLOBAL`/`CATEGORY`/`ITEM` markup percentages, and create/toggle coupons.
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
4. **Lighthouse CLI Not Installed:**
   - Composite Lighthouse scores were not generated via `lighthouse` CLI; Core Web Vitals (`LCP`, `CLS`, `INP`), `FPS`, and DOM accessibility were measured directly in Playwright Chromium.

### Future Enhancements
- Configure a valid Cloudinary Cloud Name in `.env` for live CDN image uploads and verify domestic Indian test card & interactive UPI flows in Razorpay Test Mode.
- Add Razorpay Webhook endpoint (`payment.captured`, `refund.processed`) for asynchronous server-to-server reconciliation.
- Add kitchen display screen (KDS) auto-refresh via WebSockets/SSE and print-ready thermal receipt formatting.

### Conclusion
The Bloom & Bite Café Management Web Application successfully delivers a secure, responsive, localhost-ready Django + MySQL system covering in-cafe ordering, backend-verified pricing/markups/coupons, Razorpay Test Mode checkout, conflict-safe table and event bookings, moderated feedback, notifications, and snapshot-accurate business reporting, backed by 47 passing automated tests and verified backup/recovery procedures.
