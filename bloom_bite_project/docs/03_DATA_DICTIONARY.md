# 3. Complete Data Dictionary (`bloom_bite` MySQL Schema)

## Table Classification (38 Total MySQL Tables)
The `bloom_bite` MySQL database contains **38 tables** divided clearly into:
- **28 Application Business & M2M Tables (`cafe_*`):** 26 Django models + 2 Django-managed Many-to-Many join tables (`cafe_coupon_categories`, `cafe_coupon_items`).
- **10 Django Framework & Auth System Tables:**
  - Auth/RBAC (`6`): `auth_user`, `auth_group`, `auth_permission`, `auth_group_permissions`, `auth_user_groups`, `auth_user_user_permissions`
  - Django Core (`4`): `django_admin_log`, `django_content_type`, `django_migrations`, `django_session`

---

## Business Tables Data Dictionary (`cafe_*`)

### 1. `cafe_admin` (`Admin`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `user_id` | INT | FK → `auth_user.id`, UNIQUE, `PROTECT` | One-to-one admin profile |
| `employee_code` | VARCHAR(24) | UNIQUE | |
| `role_title` | VARCHAR(60) | Default `'Cafe Administrator'` | |
| `phone_no` | VARCHAR(20) | | |
| `is_active` | BOOLEAN | Indexed | |
| `created_at` | DATETIME | Auto | |

### 2. `cafe_customer` (`Customer`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `user_id` | INT | FK → `auth_user.id`, UNIQUE, `PROTECT` | One-to-one customer profile |
| `customer_code` | VARCHAR(24) | UNIQUE | Format `CUST-XXXXXX` |
| `full_name` | VARCHAR(120) | | |
| `phone_no` | VARCHAR(20) | Indexed | |
| `address` | VARCHAR(255) | Default `'Ahmedabad'` | City/Area only |
| `created_at` | DATETIME | Auto | |

### 3. `cafe_menu_category` (`MenuCategory`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `name` | VARCHAR(80) | UNIQUE | |
| `slug` | VARCHAR(80) | UNIQUE | |
| `display_order` | SMALLINT UNSIGNED | Default `0` | |
| `is_active` | BOOLEAN | Indexed | |

### 4. `cafe_menu_item` (`MenuItem`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `category_id` | BIGINT | FK → `cafe_menu_category.id`, `PROTECT` | |
| `item_code` | VARCHAR(24) | UNIQUE | |
| `name` | VARCHAR(120) | UNIQUE | |
| `description` | TEXT | | |
| `price` | DECIMAL(10,2) | `>= 0.01` (`chk_menu_item_price_positive`) | Base price in INR |
| `is_available` | BOOLEAN | Indexed | |
| `is_featured` | BOOLEAN | Indexed | |
| `image_path` | VARCHAR(255) | | Local static fallback |
| `cloudinary_url` | VARCHAR(500) | Blank allowed | Optional CDN URL |
| `cloudinary_public_id` | VARCHAR(255) | Blank allowed | |
| `created_at` / `updated_at` | DATETIME | Auto | |

### 5. `cafe_table` (`CafeTable`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `table_label` | VARCHAR(30) | UNIQUE | `Table 1`..`Table 16` (`16` tables, `40` seats) |
| `capacity` | SMALLINT UNSIGNED | `>= 1` (`chk_table_capacity_positive`) | `1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 4, 4, 4, 4, 4, 4` |
| `floor_status` | VARCHAR(24) | Indexed | `AVAILABLE`, `HELD`, `OCCUPIED`, `DEPARTURE_REQUESTED`, `CLEANING`, `RESERVED` |
| `qr_token` | VARCHAR(64) | UNIQUE, nullable | Permanent table ID QR (identification only) |
| `is_active` | BOOLEAN | Indexed | |

### 6. `cafe_cart` (`Cart`) & 7. `cafe_cart_item` (`CartItem`)
- `cafe_cart`: `id` (PK), `customer_id` (FK → `cafe_customer.id`, UNIQUE, `CASCADE`), `updated_at`.
- `cafe_cart_item`: `id` (PK), `cart_id` (FK → `cafe_cart.id`, `CASCADE`), `menu_item_id` (FK → `cafe_menu_item.id`, `PROTECT`), `quantity` (`>= 1`), `added_at`; `UNIQUE(cart_id, menu_item_id)`.

### 8. `cafe_order` (`Order`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `order_number` | VARCHAR(24) | UNIQUE | |
| `customer_id` | BIGINT | FK → `cafe_customer.id`, `PROTECT` | |
| `service_type` | VARCHAR(20) | `DINE_IN` \| `COUNTER_PICKUP` | Dine-in requires `table_id` |
| `table_id` | BIGINT | FK → `cafe_table.id`, nullable, `PROTECT` | |
| `order_status` | VARCHAR(20) | Indexed (`PREPARING`, `READY`, `COMPLETED`, `CANCELLED`) | |
| `subtotal_amount` | DECIMAL(10,2) | `>= 0.00` | |
| `discount_amount` | DECIMAL(10,2) | `>= 0.00` | |
| `coupon_id` | BIGINT | FK → `cafe_coupon.id`, nullable, `SET_NULL` | |
| `coupon_code_snapshot` | VARCHAR(32) | Blank allowed | Preserved if coupon edited |
| `total_amount` | DECIMAL(10,2) | `total == max(0, subtotal - discount)` (`chk_order_total_integrity`) | Supports `0.00` free orders |
| `notes` | TEXT | Blank allowed | |
| `created_at` / `updated_at` | DATETIME | Auto | |

### 9. `cafe_order_item` (`OrderItem`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `order_id` | BIGINT | FK → `cafe_order.id`, `CASCADE` | |
| `menu_item_id` | BIGINT | FK → `cafe_menu_item.id`, `PROTECT` | Prevents deleting ordered items |
| `item_name_snapshot` | VARCHAR(120) | | Historical item name |
| `base_price_snapshot` | DECIMAL(10,2) | Nullable (`>= 0.00`) | Pre-markup base price |
| `markup_percentage_snapshot` | DECIMAL(5,2) | Default `0.00` | Applied markup % |
| `markup_amount_snapshot` | DECIMAL(10,2) | Default `0.00` | Per-unit markup ₹ |
| `unit_price_snapshot` | DECIMAL(10,2) | `>= 0.01` | Final unit selling price |
| `quantity` | SMALLINT UNSIGNED | `>= 1` | |
| `line_total` | DECIMAL(10,2) | `line_total == unit_price * quantity` | Historical line total |

### 10. `cafe_payment` (`Payment`)
| Field | Type | Keys / Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | BIGINT | PK, Auto | |
| `order_id` | BIGINT | FK → `cafe_order.id`, `PROTECT` | |
| `customer_id` | BIGINT | FK → `cafe_customer.id`, `PROTECT` | |
| `paid_order_id` | BIGINT UNSIGNED | UNIQUE, nullable | MySQL-native 1 `PAID` per order |
| `transaction_ref` | VARCHAR(64) | UNIQUE, nullable | Razorpay `pay_...` or cash ref |
| `payment_method` | VARCHAR(20) | `UPI`, `CARD`, `NET_BANKING`, `CASH` | |
| `payment_status` | VARCHAR(20) | Indexed (`PENDING`, `PAID`, `FAILED`, `REFUNDED`) | |
| `amount` | DECIMAL(10,2) | `> 0.00` (`chk_payment_amount_positive`) | |
| `masked_details` | VARCHAR(100) | | Holds `RZP:order_...` ref |
| `paid_at` / `created_at` | DATETIME | | |

### 11. `cafe_reservation` (`Reservation`)
- `id` (PK), `reservation_code` (UNIQUE), `customer_id` (FK `PROTECT`), `table_id` (FK `PROTECT`), `reservation_date` (Indexed), `start_time`, `duration_minutes` (`> 0`), `end_time` (`> start_time`), `guest_count` (`>= 1`), `status` (`PENDING`, `CONFIRMED`, `CANCELLED`, `COMPLETED`), `special_request`, `created_at`. Index: `idx_res_table_date_window(table, reservation_date, start_time, end_time)`.

### 12. `cafe_event_package` (`EventPackage`) & 13. `cafe_event_booking` (`EventBooking`)
- `cafe_event_package`: `id` (PK), `name` (UNIQUE), `price` (`>= 0.01`), `duration_minutes` (`> 0`), `max_guests` (`>= 1`), `is_full_lounge`, `description`, `is_active`.
- `cafe_event_booking`: `id` (PK), `booking_code` (UNIQUE), `customer_id` (FK `PROTECT`), `package_id` (FK `PROTECT`), `table_id` (FK nullable `PROTECT`), `event_type`, `event_date` (Indexed), `start_time`, `duration_minutes`, `end_time`, `guest_count`, `package_price_snapshot`, `booking_status` (`PENDING`, `CONFIRMED`, `CANCELLED`, `COMPLETED`), `special_notes`, `created_at`. Index: `idx_evt_date_window(event_date, start_time, end_time)`.

### 14. `cafe_feedback` (`Feedback`) & 15. `cafe_notification` (`Notification`)
- `cafe_feedback`: `id` (PK), `feedback_code` (UNIQUE), `customer_id` (FK `PROTECT`), `order_id` (OneToOne FK → `cafe_order.id`, `PROTECT`), `rating` (`1..5` `chk_feedback_rating_range`), `review`, `is_published` (Indexed), `created_at` (Indexed).
- `cafe_notification`: `id` (PK), `recipient_id` (FK → `auth_user.id`, `CASCADE`), `title`, `message`, `notification_type`, `related_object_id`, `dedupe_key` (VARCHAR(120), UNIQUE, nullable), `is_read` (Indexed), `created_at` (Indexed).

### 19. `cafe_password_reset_token` (`PasswordResetToken`)
- `id` (PK), `user_id` (FK → `auth_user.id`, `CASCADE`), `token_hash` (VARCHAR(64), UNIQUE), `expires_at` (DATETIME, Indexed), `used_at` (DATETIME, nullable), `created_at` (DATETIME). Index: `idx_pwd_reset_user_exp(user, expires_at)`.

### 16. `cafe_markup_rule` (`MarkupRule`), 17. `cafe_coupon` (`Coupon`), & 18. `cafe_coupon_redemption` (`CouponRedemption`)
- `cafe_markup_rule`: `id` (PK), `name`, `scope` (`GLOBAL`, `CATEGORY`, `ITEM`), `category_id` (FK nullable `CASCADE`), `menu_item_id` (FK nullable `CASCADE`), `percentage` (`0..200` `chk_markup_percentage_range`), `is_active` (Indexed), `created_at`, `updated_at`.
- `cafe_coupon`: `id` (PK), `code` (UNIQUE), `description`, `discount_type` (`PERCENT`, `FIXED`), `discount_value` (`>= 0.01`), `min_order_amount` (`>= 0.00`), `max_discount_amount` (nullable), `scope` (`ALL`, `CATEGORY`, `ITEM`), `valid_from`, `valid_until` (`> valid_from`), `total_usage_limit`, `per_customer_limit`, `is_active`, `created_at`, `updated_at`. M2M join tables: `cafe_coupon_categories`, `cafe_coupon_items`.
- `cafe_coupon_redemption`: `id` (PK), `coupon_id` (FK `PROTECT`), `customer_id` (FK `PROTECT`), `order_id` (OneToOne FK `CASCADE`), `discount_amount`, `status` (`APPLIED`, `RELEASED`), `redeemed_at`.

### 11.7 Email OTP, Password Reset & Transactional Email Queue Tables
- `cafe_pending_registration`: `id` (PK), `email` (`db_index`), `full_name`, `phone_no`, `address`, `password_hash`, `session_token_hash` (UNIQUE `64`), `otp_hash` (`64`), `expires_at` (`db_index`), `resend_available_at`, `attempts` (max 5 cumulative), `is_consumed` (`db_index`), `created_at`, `updated_at`.
- `cafe_password_reset_token`: `id` (PK), `user_id` (FK `CASCADE`), `token_hash` (UNIQUE `64`), `otp_hash` (`64`), `expires_at` (`db_index`), `resend_available_at`, `attempts` (max 5 cumulative), `is_used` (`db_index`), `created_at`.
- `cafe_outbound_email`: `id` (PK), `recipient_email` (`db_index`), `email_type` (`40`, `db_index`), `dedupe_key` (UNIQUE `140`), `subject` (`160`), `text_body`, `html_body`, `status` (`PENDING`, `PROCESSING`, `SENT`, `FAILED`, `db_index`), `attempts`, `max_attempts` (`3`), `last_error` (`255`), `next_retry_at` (`db_index`, used for backoff & 5-minute `PROCESSING` lease), `sent_at`, `created_at`, `updated_at`.

### 11.8 Smart Floor, Staff, Dining Sessions, Waitlist & Activity Audit Tables
- `cafe_staff` (`StaffMember`): `id` (PK), `user_id` (OneToOne FK → `auth_user.id`, `CASCADE`, `is_staff=False`), `staff_code` (UNIQUE `20`), `full_name` (`120`), `phone_no` (`20`), `role` (`HOST`, `WAITER`, `RUNNER`, `SUPERVISOR`), `is_active` (`db_index`), `created_at`.
- `cafe_dining_session` (`DiningSession`): `id` (PK), `session_code` (UNIQUE `24`), `table_id` (FK → `cafe_table.id`, `PROTECT`), `customer_id` (FK nullable `SET_NULL`), `reservation_id` (FK nullable `SET_NULL`), `guest_count` (`>= 1`), `pin_hash` (`64`), `session_qr_token` (UNIQUE nullable `64`, cleared on `CLOSED`/`EXPIRED`), `status` (`HOLD`, `ACTIVE`, `DEPARTURE_REQUESTED`, `CLOSED`, `EXPIRED`), `active_table_lock_id` (UNIQUE nullable BIGINT), `hold_expires_at` (nullable), `held_by_payment` (BOOLEAN), `started_at`, `checked_in_at` (nullable), `departure_requested_at` (nullable), `closed_at` (nullable), `assigned_by_id` (FK nullable `SET_NULL`).
- `cafe_table_service_request` (`TableServiceRequest`): `id` (PK), `dining_session_id` (FK `CASCADE`), `table_id` (FK `CASCADE`), `customer_id` (FK nullable `SET_NULL`), `request_type` (`WATER`, `ASSISTANCE`, `DEPARTURE`, `CLEANING`), `note` (`255`), `status` (`OPEN`, `ACKNOWLEDGED`, `RESOLVED`), `handled_by_id` (FK nullable `SET_NULL`), `created_at`, `accepted_at` (nullable), `resolved_at` (nullable).
- `cafe_waitlist_entry` (`WaitlistEntry`): `id` (PK), `waitlist_code` (UNIQUE `24`), `customer_id` (FK nullable `SET_NULL`), `guest_name`, `phone_no`, `party_size` (`>= 1`), `preferred_table_id`, `assigned_table_id`, `status` (`WAITING`, `NOTIFIED`, `SEATED`, `CANCELLED`, `EXPIRED`), `notified_at`, `expires_at`, `created_at`.
- `cafe_floor_activity_log` (`FloorActivityLog`): `id` (PK), `table_id` (FK `CASCADE`), `dining_session_id` (FK nullable `SET_NULL`), `actor_id` (FK nullable `SET_NULL`), `action` (`32`, `db_index`), `summary` (`255`), `created_at` (`db_index`).

> **Schema Totals:** `26` Django `cafe` models (`28` `cafe_*` tables including `cafe_coupon_categories` & `cafe_coupon_items`) + `10` Django framework/auth tables = **`38` total MySQL tables** in `bloom_bite`.
