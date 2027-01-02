# 5. Testing, QA & Performance Verification

## 14. Automated Test Suite (72/72 Passing)

Executed via `python manage.py test cafe --noinput` against isolated MySQL
`test_bloom_bite` (`Ran 71 tests in 26.098s — OK`), covering all Phase 1–20 security,
concurrency, email OTP, queue leasing, smart floor management, PIN-free dynamic
session QR authorization, shared-session order privacy, no-auto-release occupied
table safeguards, `Referrer-Policy` header, login redirect validation, 16-table
full-capacity concurrent ordering (`16/16` atomic `201`), role-based permissions,
table transfers, automatic waitlist offers, unpaid cash & online payment table-close
guards, and supervisor exception overrides.

All Customer (`5` pages), Staff (`/staff/`), and Admin (`11` routes) views were
additionally verified across all 5 viewports (`375×812`, `768×1024`, `1024×768`,
`1440×900`, `1920×1080`) in Playwright Chromium (`0` console/page/HTTP errors,
`<= 1 px` horizontal overflow).

| Test Class                                   | Count | Key Verified Scenarios                                                                                                                                      |
| :------------------------------------------- | :---- | :---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DefaultAPISecurityTests`                    | 3     | SessionAuth + `IsAuthenticated` default, CSRF enforcement on `POST`, anonymous rejection                                                                    |
| `HealthEndpointTests`                        | 2     | Public `GET /api/v1/health/` (`200`), unsafe methods rejected (`405`)                                                                                       |
| `WebsiteAndAdminRoutesTests`                 | 5     | Customer routes `200`, unauthenticated `/portal/*` redirects (`302`), customer `403`, admin `200`                                                           |
| `SchemaModelsAndSeedTests`                   | 6     | Order total & snapshot integrity, unique `PAID` payment, booking conflicts/buffers, feedback uniqueness, idempotent seeding, rollback                       |
| `Phase5AuthenticationTests`                  | 5     | CSRF on auth, register validation, login lockout & session rotation, profile/password change, role separation                                               |
| `Phase6MenuManagementTests`                  | 4     | Public search/filter, admin CRUD, `PROTECT` on ordered items, `PRODUCTION_MODE` flag                                                                        |
| `Phase7CartOrderPaymentTests`                | 2     | Table listing, cart isolation, atomic checkout & cash-pending workflow                                                                                      |
| `RazorpayPaymentTests`                       | 3     | Signature + capture verification, live-key rejection, reconciliation, cash-only admin confirmation, cancel ownership                                        |
| `Phase9BookingManagementTests`               | 2     | Availability, reservation/event creation, cancellation notice, concurrent API double-booking prevention                                                     |
| `ConcurrentMySQLBookingTests`                | 2     | Multithreaded MySQL `select_for_update()` reservation & full-lounge conflict tests                                                                          |
| `Phase10FeedbackAndNotificationTests`        | 2     | Owned completed-order review, moderation, public PII masking, notification ownership & read-all                                                             |
| `Phase11AMarkupAndCouponTests`               | 3     | `Item > Category > Global` markup priority, coupon rules, concurrent redemption limit, `₹0.00` free order                                                   |
| `Phase11AdminDashboardAndReportsTests`       | 1     | Dashboard KPIs, customer directory pagination, daily/weekly/custom reports, PII-free CSV                                                                    |
| `CloudinaryImageManagementTests`             | 1     | Auth, 5 MB / 16 MP / decompression bomb rejection, failure safety, replacement/removal (mocked SDK)                                                         |
| `Phase13DashboardAndReportsTests`            | 1     | Phase 13 KPIs, historical snapshot immutability, 9 report tabs, sorting/pagination, CSV formula neutralization                                              |
| `Phase13BUIMotionAndPerfTests`               | 1     | Skeleton loaders, `fetchpriority="high"`, `prefers-reduced-motion`, `.bb_reveal`, `bbBarGrow`                                                               |
| `Phase14SecurityAndPerfRemediationTests`     | 4     | Key-free Maps fallback, `LOGGING` & security headers, `429` endpoint throttling, constant-query coupon report                                               |
| `Phase16UXAndWorkflowTests`                  | 2     | Unconfigured vs configured single-use password reset, eligible coupons, reorder, receipt ownership, admin alerts, dedupe notifications, availability toggle |
| `Phase17BEmailOtpRegistrationTests`          | 3     | OTP expiry, cumulative 5-attempt limit across resends, resend cooldown, OTP reuse block, SMTP failure safety                                                |
| `Phase17BConcurrentOtpTests`                 | 1     | Multithreaded `ThreadPoolExecutor` OTP verification race-condition safety                                                                                   |
| `Phase17CForgotPasswordOtpTests`             | 1     | Password-reset OTP cooldown, password mismatch, session invalidation, customer/admin isolation                                                              |
| `Phase17DTransactionalEmailTests`            | 1     | Branded HTML/plain-text transactional emails, `dedupe_key`, retry backoff, SMTP outage transaction safety                                                   |
| `Phase17EEmailQueueConcurrencyAndAuditTests` | 3     | Concurrent worker single-send (`PROCESSING` lease), stale `PROCESSING` recovery after restart, retry exhaustion (`FAILED`)                                  |
| `Phase21StaffPosAndKitchenTests`             | 1     | Staff POS (`POST /api/v1/staff/pos/orders/`), coupons, pricing, idempotency, guest receipts, mixed table orders, `/staff/kitchen/`, no auto-release         |

---

## 14.2 Live Browser, Performance, Security & Recovery Verification

- **Phase 17E Playwright Chromium E2E & 5-Viewport Audit (`375px`, `768px`,
  `1024px`, `1440px`, `1920px`):**
  - `39 / 39` E2E checks passed (`0` console errors, `0` HTTP `>=400` errors,
    `0 px` horizontal overflow at all 5 widths).
  - Verified OTP registration, change-password toggle, forgot-password OTP
    reset, all 11 `/portal/` admin routes (`0` 403s), 3-column desktop menu
    grid, Cash checkout, admin payment confirm + live order queue (`READY` →
    `COMPLETED`), customer notification auto-read, My Activity, and table
    reservation → admin confirmation.
  - Measured 5-viewport `/menu/` performance:
    - `375×812`: LCP `208 ms`, CLS `0.0298`, `60 FPS` (`0` dropped), INP
      `16 ms`.
    - `768×1024`: LCP `260 ms`, CLS `0.0308`, `60 FPS` (`0` dropped), INP
      `17 ms`.
    - `1024×768`: LCP `248 ms`, CLS `0.0259`, `60 FPS` (`0` dropped), INP
      `17 ms`.
    - `1440×900`: LCP `256 ms`, CLS `0.0466`, `60 FPS` (`0` dropped), INP
      `17 ms`.
    - `1920×1080`: LCP `256 ms`, CLS `0.0152`, `60 FPS` (`0` dropped), INP
      `17 ms`.
- **Live Razorpay Test Mode (Unmocked):** Verified Netbanking (`BARB_R`)
  checkout on `test_bloom_bite`: `order_UI8uzYoRsSIWDx` (`paid`),
  `pay_UI8v6IYEmbrTFy` (`captured`, `₹120.00`), MySQL `ORD-F5E361` (`PREPARING`)
  & `Payment` (`PAID`).
- **Database Backup & Isolated Restore:** `mysqldump` (`63,012` bytes) restored
  into isolated `test_bloom_bite` with all `30` tables verified (`5` categories,
  `30` items, `6` tables, `4` packages, `8` orders, `8` payments, `5`
  customers).
- **Phase 21 Playwright Chromium Audit & E2E (`test_bloom_bite`):**
  - 5-viewport three-portal audit (`375×812`, `768×1024`, `1024×768`, `1440×900`, `1920×1080`) passed across Customer (5 pages), Staff (`/staff/`), and Admin (11 routes) with `0` errors and `<=1px` overflow, plus `/book/` dynamic 1–40 guest range and 30-minute interval verification.
  - End-to-end Staff POS + Kitchen Display (`/staff/kitchen/`) + Admin cash confirmation (`PREPARING` → `READY` → `COMPLETED`) passed.
- **Security & Deploy Checks:**
  `DJANGO_DEBUG=False python manage.py check --deploy` returned `0` issues;
  `node --check custom.js` returned `0`; `pip-audit` confirmed `pip 26.3.1`
  patched (`0` `pip` CVEs) and `pillow 13.0.0` `ImageMath` unused.
