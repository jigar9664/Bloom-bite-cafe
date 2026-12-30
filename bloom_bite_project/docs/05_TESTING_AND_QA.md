# 5. Testing, QA & Performance Verification

## 14. Automated Test Suite (49/49 Passing)
Executed via `python manage.py test cafe -v 2` against isolated MySQL `test_bloom_bite` (`Ran 49 tests in 18.757s — OK`):

| Test Class | Count | Key Verified Scenarios |
| :--- | :--- | :--- |
| `DefaultAPISecurityTests` | 3 | SessionAuth + `IsAuthenticated` default, CSRF enforcement on `POST`, anonymous rejection |
| `HealthEndpointTests` | 2 | Public `GET /api/v1/health/` (`200`), unsafe methods rejected (`405`) |
| `WebsiteAndAdminRoutesTests` | 5 | Customer routes `200`, unauthenticated `/portal/*` redirects (`302`), customer `403`, admin `200` |
| `SchemaModelsAndSeedTests` | 6 | Order total & snapshot integrity, unique `PAID` payment, booking conflicts/buffers, feedback uniqueness, idempotent seeding, rollback |
| `Phase5AuthenticationTests` | 5 | CSRF on auth, register validation, login lockout & session rotation, profile/password change, role separation |
| `Phase6MenuManagementTests` | 4 | Public search/filter, admin CRUD, `PROTECT` on ordered items, `PRODUCTION_MODE` flag |
| `Phase7CartOrderPaymentTests` | 2 | Table listing, cart isolation, atomic checkout & cash-pending workflow |
| `RazorpayPaymentTests` | 3 | Signature + capture verification, live-key rejection, reconciliation, cash-only admin confirmation, cancel ownership |
| `Phase9BookingManagementTests` | 2 | Availability, reservation/event creation, cancellation notice, concurrent API double-booking prevention |
| `ConcurrentMySQLBookingTests` | 2 | Multithreaded MySQL `select_for_update()` reservation & full-lounge conflict tests |
| `Phase10FeedbackAndNotificationTests` | 2 | Owned completed-order review, moderation, public PII masking, notification ownership & read-all |
| `Phase11AMarkupAndCouponTests` | 3 | `Item > Category > Global` markup priority, coupon rules, concurrent redemption limit, `₹0.00` free order |
| `Phase11AdminDashboardAndReportsTests` | 1 | Dashboard KPIs, customer directory pagination, daily/weekly/custom reports, PII-free CSV |
| `CloudinaryImageManagementTests` | 1 | Auth, 5 MB / 16 MP / decompression bomb rejection, failure safety, replacement/removal (mocked SDK) |
| `Phase13DashboardAndReportsTests` | 1 | Phase 13 KPIs, historical snapshot immutability, 9 report tabs, sorting/pagination, CSV formula neutralization |
| `Phase13BUIMotionAndPerfTests` | 1 | Skeleton loaders, `fetchpriority="high"`, `prefers-reduced-motion`, `.bb_reveal`, `bbBarGrow` |
| `Phase14SecurityAndPerfRemediationTests` | 4 | Key-free Maps fallback, `LOGGING` & security headers, `429` endpoint throttling, constant-query coupon report |
| `Phase16UXAndWorkflowTests` | 2 | Unconfigured vs configured single-use password reset, eligible coupons, reorder, receipt ownership, admin alerts, dedupe notifications, availability toggle |

---

## 14.2 Live Browser, Performance, Security & Recovery Verification
- **Playwright Chromium Responsive & Functional QA (`375px`, `768px`, `1024px`, `1440px`):**
  - `0` horizontal overflows across all 5 customer pages and 11 admin pages.
  - `0` browser console errors, `0` uncaught `pageerror`s, `0` failed network requests (`4xx/5xx`).
  - Verified all `30` menu cards render **Order**, registration/account modal, coupon `QASAVE20` checkout discount, event packages, admin dashboard KPIs, all `8` detailed report tabs, and CSV download.
- **Performance & Accessibility (Playwright Chromium, mobile `375px` with 4x CPU throttling):**
  - Home (`1440px`): LCP `324 ms`, CLS `0.0269`, `62 FPS`.
  - Home (`375px`, 4x CPU): LCP `224 ms`, CLS `0.0001`, `62 FPS`.
  - Menu (`1440px`): LCP `264 ms`, CLS `0.0410` (reduced from `0.3083`), `63 FPS`.
  - Menu (`375px`, 4x CPU): LCP `356 ms`, CLS `0.0598` (reduced from `0.3208`), `62 FPS`.
  - INP (`6` interactions on `/menu/`): `MAX_INP_MS = 32 ms` (`≤ 200 ms`).
  - Accessibility: `lang="en"`, `<main>`, `0` missing `alt`, `0` unlabeled inputs, `0` empty buttons.
- **Live Razorpay Test Mode (Unmocked):** Verified Netbanking (`BARB_R`) checkout on `test_bloom_bite`: `order_UI8uzYoRsSIWDx` (`paid`), `pay_UI8v6IYEmbrTFy` (`captured`, `₹120.00`), MySQL `ORD-F5E361` (`PREPARING`) & `Payment` (`PAID`).
- **Database Backup & Isolated Restore:** `mysqldump` (`63,012` bytes) restored into isolated `test_bloom_bite` with all `30` tables verified (`5` categories, `30` items, `6` tables, `4` packages, `8` orders, `8` payments, `5` customers).
- **Security & Deploy Checks:** `DJANGO_DEBUG=False python manage.py check --deploy` returned `0` issues; `node --check custom.js` returned `0`; `pip-audit` confirmed `pip 26.3.1` patched (`0` `pip` CVEs) and `pillow 13.0.0` `ImageMath` unused.
