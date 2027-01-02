# 4. API Endpoint Documentation & Security Architecture

## 12. REST API Endpoints (`/api/v1/`)

All endpoints use same-origin Django `SessionAuthentication` + CSRF (`X-CSRFToken` on unsafe methods) and return structured JSON errors via `custom_exception_handler`.

### Health & Authentication
| Method | Endpoint | Permission | Throttle | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health/` | `AllowAny` | `anon` | Returns `{"status": "ok"}` |
| `GET` | `/api/v1/auth/csrf/` | `AllowAny` | `anon` | Issues `csrftoken` cookie |
| `POST` | `/api/v1/auth/register/` | `AllowAny` | `10/hour` | Legacy/direct registration (returns `403` when OTP registration is enforced) |
| `POST` | `/api/v1/auth/register/otp/request/` | `AllowAny` | `5/min` | Validate registration fields & send 6-digit Gmail OTP (`PendingRegistration`) |
| `POST` | `/api/v1/auth/register/otp/resend/` | `AllowAny` | `5/min` | Resend registration OTP (60s cooldown, preserves cumulative attempt count) |
| `POST` | `/api/v1/auth/register/otp/verify/` | `AllowAny` | `10/min` | Verify 6-digit OTP, atomically create `User` + `Customer`, login & enqueue welcome email |
| `POST` | `/api/v1/auth/login/` | `AllowAny` | 5-fail lockout | Customer email/password login |
| `POST` | `/api/v1/auth/admin/login/` | `AllowAny` | 5-fail lockout | Staff + active `Admin` login |
| `POST` | `/api/v1/auth/logout/` | `IsAuthenticated` | `user` | Session flush & logout |
| `GET/PATCH` | `/api/v1/auth/me/` | `IsAuthenticated` | `user` | Customer profile view/update |
| `POST` | `/api/v1/auth/password-change/` | `IsAuthenticated` | `user` | Password update + session cycle |
| `POST` | `/api/v1/auth/password-reset/request/` | `AllowAny` | `5/hour` | Send 6-digit password-reset OTP (`503` if SMTP not configured; generic response prevents enumeration) |
| `POST` | `/api/v1/auth/password-reset/resend/` | `AllowAny` | `5/hour` | Resend password-reset OTP (60s cooldown, preserves cumulative attempt count) |
| `POST` | `/api/v1/auth/password-reset/confirm/` | `AllowAny` | `5/hour` | Verify 6-digit OTP, update password, invalidate active sessions & send confirmation email |

### Menu, Images, Markups & Coupons
| Method | Endpoint | Permission | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/menu/categories/` | `AllowAny` | Active categories |
| `GET` | `/api/v1/menu/items/` | `AllowAny` | Searchable/filterable items with effective markup pricing |
| `GET` | `/api/v1/menu/items/<pk>/` | `AllowAny` | Single menu item details |
| `GET/POST` | `/api/v1/admin/menu/categories/` | `IsCafeAdmin` | List/create menu categories |
| `PATCH/DELETE` | `/api/v1/admin/menu/categories/<pk>/` | `IsCafeAdmin` | Update/deactivate category |
| `GET/POST` | `/api/v1/admin/menu/items/` | `IsCafeAdmin` | List/create menu items |
| `PATCH/DELETE` | `/api/v1/admin/menu/items/<pk>/` | `IsCafeAdmin` | Edit/deactivate item (`PROTECT` blocks deleting ordered items) |
| `POST/DELETE` | `/api/v1/admin/menu/items/<pk>/image/` | `IsCafeAdmin` | Upload/replace/remove Cloudinary image |
| `POST` | `/api/v1/coupons/apply/` | `IsCustomer` (`30/min`) | Validate & preview coupon against cart |
| `GET` | `/api/v1/coupons/eligible/` | `IsCustomer` | List active coupons with live cart eligibility & projected savings |
| `GET/POST/PATCH/DELETE` | `/api/v1/admin/markups/` & `<pk>/` | `IsCafeAdmin` | Manage Global/Category/Item markups |
| `GET/POST/PATCH/DELETE` | `/api/v1/admin/coupons/` & `<pk>/` | `IsCafeAdmin` | Manage promotional coupons |

### Cart, Orders & Razorpay Test Mode Payments
| Method | Endpoint | Permission | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/tables/` | `AllowAny` | Active café tables (`2,2,4,4,6,8`) |
| `GET/DELETE` | `/api/v1/cart/` | `IsCustomer` | View or clear owned cart |
| `POST` | `/api/v1/cart/items/` | `IsCustomer` | Add item to cart |
| `PATCH/DELETE` | `/api/v1/cart/items/<pk>/` | `IsCustomer` | Update quantity or remove cart item |
| `GET/POST` | `/api/v1/orders/` | `IsCustomer` (`POST: 20/min`) | List own orders or atomic checkout |
| `GET/PATCH` | `/api/v1/orders/<pk>/` | `IsCustomer` | Order detail / customer cancellation |
| `POST` | `/api/v1/orders/<pk>/reorder/` | `IsCustomer` | Add available items from a previous order to cart (never auto-charges) |
| `GET` | `/api/v1/orders/<pk>/receipt/` | `IsAuthenticated` (owner or admin) | Printable/downloadable HTML receipt (`?download=1`) |
| `POST` | `/api/v1/payments/razorpay/initiate/` | `IsCustomer` (`20/min`) | Idempotent Razorpay Test Mode order creation |
| `POST` | `/api/v1/payments/razorpay/verify/` | `IsCustomer` | HMAC-SHA256 signature + gateway `captured` verification |
| `POST` | `/api/v1/payments/razorpay/failure/` | `IsCustomer` | Record failed/dismissed payment attempt |
| `POST` | `/api/v1/payments/razorpay/reconcile/` | `IsCustomer` | Recover captured payment from Razorpay API |
| `GET/PATCH` | `/api/v1/admin/orders/` & `<pk>/` | `IsCafeAdmin` | Manage orders (blocks fulfilling unpaid online orders) |
| `GET/PATCH` | `/api/v1/admin/payments/` & `<pk>/` | `IsCafeAdmin` | Confirm cash payments (`PAID`) or record refunds |

### Bookings, Feedback, Notifications & Reports
| Method | Endpoint | Permission | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/event-packages/` | `AllowAny` | 4 approved event packages |
| `GET` | `/api/v1/bookings/availability/` | `AllowAny` (`60/min`) | Live slot & table availability (`08:00–22:30` IST + 15-min buffer) |
| `GET/POST` | `/api/v1/reservations/` | `IsCustomer` | List/create table reservations |
| `POST` | `/api/v1/reservations/<pk>/cancel/` | `IsCustomer` | Cancel ≥ 120 mins before start |
| `GET/POST` | `/api/v1/events/` | `IsCustomer` | List/create event bookings |
| `POST` | `/api/v1/events/<pk>/cancel/` | `IsCustomer` | Cancel ≥ 1440 mins (24h) before start |
| `GET/PATCH` | `/api/v1/admin/reservations/` & `/admin/events/` | `IsCafeAdmin` | Admin booking management |
| `GET` | `/api/v1/feedback/public/` | `AllowAny` | Published reviews with masked customer names |
| `GET/POST` | `/api/v1/feedback/` & `eligible-orders/` | `IsCustomer` | 1 review per owned `COMPLETED` order |
| `GET/PATCH` | `/api/v1/admin/feedback/` & `<pk>/` | `IsCafeAdmin` | Moderate (`is_published`) feedback |
| `GET/POST` | `/api/v1/notifications/`, `<pk>/read/`, `read-all/` | `IsCustomer` | Read/mark customer notifications |
| `GET/POST` | `/api/v1/admin/notifications/`, `<pk>/read/`, `read-all/` | `IsCafeAdmin` | Read/mark admin live business alerts |
| `POST` | `/api/v1/staff/pos/orders/` | `IsCafeStaff` (`pos`) | Create Staff POS guest walk-in, dine-in, or counter-pickup orders with idempotency & coupons |
| `GET` | `/staff/kitchen/` | `IsCafeStaff` | Dedicated responsive full-screen Kitchen Display queue (`PREPARING` / `READY`) |
| `GET` | `/api/v1/admin/dashboard/` | `IsCafeAdmin` | Real-time MySQL KPIs & 7-day IST trend |
| `GET` | `/api/v1/admin/customers/` | `IsCafeAdmin` | Paginated customer directory |
| `GET` | `/api/v1/admin/reports/` & `export/` | `IsCafeAdmin` | 9 business reports, CSV export (`_csv_safe`, no PII) |

---

## 13. Security Measures & Business Validation Rules
1. **Authentication & Session Security:** Django PBKDF2 password hashing, `SESSION_COOKIE_HTTPONLY = True`, `SameSite=Lax`, session key rotation on login (`request.session.cycle_key()`), `X_FRAME_OPTIONS = 'DENY'`, `SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin-allow-popups'` (supporting Razorpay Checkout popups).
2. **CSRF & CORS:** `CsrfViewMiddleware` enforced on all unsafe requests; no permissive CORS headers (same-origin only).
3. **Rate Limiting & Concurrency:** Login 5-attempt lockout with atomic `cache.add`/`cache.incr`, DRF global + scoped endpoint throttles, and `transaction.atomic()` + `select_for_update()` preventing double bookings, coupon over-redemption, and duplicate payments.
4. **Pricing & Payment Integrity:** All prices, non-stacking markups (`Item > Category > Global`), coupon discounts, and `₹0.00` zero-value settlements are computed server-side in `Decimal`. Live Razorpay keys (`rzp_live_*`) are explicitly rejected.
5. **Booking & Floor Business Rules:** Operating hours `8:00 AM–10:30 PM IST`, 16 tables (`40` total seats), 15-minute turnaround buffer, full-lounge events block overlapping table reservations, 2h reservation / 24h event cancellation notice, Staff Portal (`/staff/`) role isolation (`HOST`, `WAITER`, `RUNNER`, `SUPERVISOR` + `Admin`), PIN-free dynamic `session_qr` dining authorization (invalidated on session close/rotation; permanent `table_qr` used for identification only), shared-session order privacy (`viewer_customer` isolation), `Referrer-Policy: strict-origin-when-cross-origin`, unpaid cash & online payment table-close guards (`409`), and supervisor-only exception overrides.
6. **CSV & File Upload Safety:** `_csv_safe` prefixes leading `=`, `+`, `-`, `@`, `\t`, `\r` with `'`; image uploads enforce `5 MB`, `4096x4096`, `16 MP`, and `Image.verify()`.
7. **SMTP, OTP & Email Queue Security:**
   - 6-digit registration and password-reset OTPs are stored exclusively as keyed HMAC/SHA-256 hashes (never plaintext), expire in 5 minutes, enforce a 60-second resend cooldown, and preserve cumulative attempt limits (`max 5`) across resends.
   - Registration OTP verification is bound to an HTTP-only/session token (`PendingRegistration.session_token_hash`), and password reset invalidates all active sessions (`user` session cleanup) without auto-logging in.
   - Transactional emails (`OutboundEmail`) are enqueued via `transaction.on_commit()` with unique `dedupe_key`s and claimed by workers under `select_for_update()` with a 5-minute `PROCESSING` lease so simultaneous workers cannot send duplicates and crashed jobs recover cleanly. SMTP errors never roll back completed orders, payments, or bookings.
