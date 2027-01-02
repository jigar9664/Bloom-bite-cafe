# 2. System Architecture & Diagrams

## 6. System Architecture & Secure API Communication
Bloom & Bite Café uses a **same-origin Django + DRF + MySQL** architecture:
1. **Presentation Layer:** Django server-rendered templates (`cafe/templates/cafe/*.html`) styled with `style.css` and enhanced with vanilla JS / jQuery (`custom.js`) communicating over same-origin `fetch` calls.
2. **API Layer (`/api/v1/`):** Django REST Framework enforcing `SessionAuthentication`, `CsrfViewMiddleware`, `IsAuthenticated` default permissions, `IsCafeAdmin` / `IsCustomer` object ownership checks, and `SimpleRateThrottle` endpoint limits.
3. **Domain & Transaction Layer:** Atomic `transaction.atomic()` blocks with `select_for_update()` row locking for cart checkout, coupon redemption limits, booking conflict checks, and payment transitions.
4. **Data Layer (MySQL InnoDB):** `utf8mb4` storage with strict SQL mode, `PROTECT` foreign keys on historical records, and `CheckConstraint` / `UniqueConstraint` enforcement.

---

## 7. Entity-Relationship (ER) Diagram
Editable source: [er_diagram.mmd](diagrams/er_diagram.mmd)

```mermaid
erDiagram
    AUTH_USER ||--o| CAFE_ADMIN : "has admin_profile"
    AUTH_USER ||--o| CAFE_STAFF_MEMBER : "has staff_profile"
    AUTH_USER ||--o| CAFE_CUSTOMER : "has customer_profile"
    CAFE_TABLE ||--o{ CAFE_DINING_SESSION : "hosts"
    CAFE_CUSTOMER ||--o{ CAFE_DINING_SESSION : "joins"
    CAFE_DINING_SESSION ||--o{ CAFE_ORDER : "links"
    CAFE_DINING_SESSION ||--o{ CAFE_TABLE_SERVICE_REQUEST : "tracks"
    CAFE_CUSTOMER ||--o{ CAFE_WAITLIST_ENTRY : "queues"
    CAFE_TABLE ||--o{ CAFE_FLOOR_ACTIVITY_LOG : "audits"
    AUTH_USER ||--o{ CAFE_NOTIFICATION : "receives"
    AUTH_USER ||--o{ CAFE_PASSWORD_RESET_TOKEN : "resets password via OTP"
    CAFE_PENDING_REGISTRATION ||--o{ CAFE_CUSTOMER : "promotes on OTP verify"
    CAFE_OUTBOUND_EMAIL ||--o{ AUTH_USER : "delivers transactional SMTP"

    CAFE_MENU_CATEGORY ||--o{ CAFE_MENU_ITEM : "contains"
    CAFE_MENU_CATEGORY ||--o{ CAFE_MARKUP_RULE : "category markup"
    CAFE_MENU_ITEM ||--o{ CAFE_MARKUP_RULE : "item markup"

    CAFE_CUSTOMER ||--o| CAFE_CART : "owns"
    CAFE_CART ||--o{ CAFE_CART_ITEM : "contains"
    CAFE_MENU_ITEM ||--o{ CAFE_CART_ITEM : "referenced by"

    CAFE_CUSTOMER ||--o{ CAFE_ORDER : "places"
    CAFE_TABLE ||--o{ CAFE_ORDER : "assigned for dine-in"
    CAFE_COUPON ||--o{ CAFE_ORDER : "applied to"
    CAFE_ORDER ||--|{ CAFE_ORDER_ITEM : "has line items"
    CAFE_MENU_ITEM ||--o{ CAFE_ORDER_ITEM : "snapshot from"

    CAFE_ORDER ||--o{ CAFE_PAYMENT : "paid via"
    CAFE_CUSTOMER ||--o{ CAFE_PAYMENT : "makes"

    CAFE_COUPON ||--o{ CAFE_COUPON_REDEMPTION : "tracks"
    CAFE_CUSTOMER ||--o{ CAFE_COUPON_REDEMPTION : "redeems"
    CAFE_ORDER ||--o| CAFE_COUPON_REDEMPTION : "links"
    CAFE_COUPON }o--o{ CAFE_MENU_CATEGORY : "cafe_coupon_categories"
    CAFE_COUPON }o--o{ CAFE_MENU_ITEM : "cafe_coupon_items"

    CAFE_CUSTOMER ||--o{ CAFE_RESERVATION : "books"
    CAFE_TABLE ||--o{ CAFE_RESERVATION : "reserved for"

    CAFE_CUSTOMER ||--o{ CAFE_EVENT_BOOKING : "books"
    CAFE_EVENT_PACKAGE ||--o{ CAFE_EVENT_BOOKING : "uses package"
    CAFE_TABLE ||--o{ CAFE_EVENT_BOOKING : "optional table"

    CAFE_CUSTOMER ||--o{ CAFE_FEEDBACK : "writes"
    CAFE_ORDER ||--o| CAFE_FEEDBACK : "reviewed once"
```

---

## 8. UML Class Diagram
Editable source: [uml_class_diagram.mmd](diagrams/uml_class_diagram.mmd)

```mermaid
classDiagram
    class User {
        +int id
        +string username
        +string email
        +bool is_staff
        +bool is_active
    }
    class Admin {
        +string employee_code
        +string role_title
        +bool is_active
    }
    class Customer {
        +string customer_code
        +string full_name
        +string phone_no
    }
    class MenuCategory {
        +string name
        +string slug
        +bool is_active
    }
    class MenuItem {
        +string item_code
        +string name
        +Decimal price
        +bool is_available
    }
    class MarkupRule {
        +string scope
        +Decimal percentage
        +bool is_active
    }
    class Coupon {
        +string code
        +string discount_type
        +Decimal discount_value
        +string scope
    }
    class Order {
        +string order_number
        +string service_type
        +string order_status
        +Decimal total_amount
    }
    class OrderItem {
        +string item_name_snapshot
        +Decimal base_price_snapshot
        +Decimal markup_amount_snapshot
        +Decimal line_total
    }
    class Payment {
        +string payment_method
        +string payment_status
        +Decimal amount
        +string transaction_ref
    }
    class Reservation {
        +string reservation_code
        +date reservation_date
        +time start_time
        +string status
    }
    class EventBooking {
        +string booking_code
        +date event_date
        +int guest_count
        +string booking_status
    }
    class Feedback {
        +string feedback_code
        +int rating
        +bool is_published
    }

    User "1" --> "0..1" Admin
    User "1" --> "0..1" Customer
    MenuCategory "1" --> "0..*" MenuItem
    Customer "1" --> "0..*" Order
    Order "1" --> "1..*" OrderItem
    Order "1" --> "0..*" Payment
    Customer "1" --> "0..*" Reservation
    Customer "1" --> "0..*" EventBooking
    Order "1" --> "0..1" Feedback
```

---

## 9. Customer & Admin Use Case Diagram
Editable source: [use_case_diagram.mmd](diagrams/use_case_diagram.mmd)

```mermaid
flowchart LR
    Guest(["Walk-in / Guest"])
    Cust(["Authenticated Customer"])
    Adm(["Cafe Administrator"])
    Rzp(["Razorpay Test Mode Gateway"])

    subgraph Public["Public Cafe Flows"]
        UC1["Browse Menu & Search (INR)"]
        UC2["Check Table & Slot Availability"]
        UC3["View Published Reviews & FAQ"]
        UC4["Register / Sign In"]
    end

    subgraph CustomerFlows["Authenticated Customer Flows"]
        UC5["Manage In-Cafe Cart"]
        UC6["Apply Promotional Coupon"]
        UC7["Place Dine-In / Counter Order"]
        UC8["Pay via Razorpay Test Mode / Cash"]
        UC9["Book Table Reservation / Event"]
        UC10["Cancel Booking (2h / 24h Notice)"]
        UC11["Submit Order Feedback & Read Alerts"]
    end

    subgraph AdminFlows["Admin Portal Flows"]
        UC12["View Dashboard KPIs & 7-Day Chart"]
        UC13["Manage Menu, Images & Categories"]
        UC14["Configure Markups & Coupons"]
        UC15["Update Order Status & Confirm Cash"]
        UC16["Approve/Cancel Reservations & Events"]
        UC17["Moderate Feedback & Export Reports (CSV/Print)"]
    end

    Guest --> UC1
    Guest --> UC2
    Guest --> UC3
    Guest --> UC4

    Cust --> UC5
    Cust --> UC6
    Cust --> UC7
    Cust --> UC8
    Cust --> UC9
    Cust --> UC10
    Cust --> UC11
    UC8 --> Rzp

    Adm --> UC12
    Adm --> UC13
    Adm --> UC14
    Adm --> UC15
    Adm --> UC16
    Adm --> UC17
```

---

## 10. Activity & Sequence Diagrams

### 10.1 Checkout, Coupon & Payment Activity Flow
Editable source: [activity_flows.mmd](diagrams/activity_flows.mmd)

```mermaid
flowchart TD
    Start([Customer Opens Menu]) --> AddCart[Add Items to MySQL Cart]
    AddCart --> CouponCheck{Apply Coupon?}
    CouponCheck -- Yes --> ValidateCoupon[Backend Validates Min Order, Dates, Scope & Usage Limits]
    CouponCheck -- No --> CalcTotals
    ValidateCoupon --> CalcTotals[Compute Base + Markup - Discount in Decimal]
    CalcTotals --> ZeroCheck{Total == ₹0.00?}
    ZeroCheck -- Yes --> CreateFreeOrder[Create Order Without Payment Row - Settled Free]
    ZeroCheck -- No --> PayMethod{Payment Method}
    PayMethod -- Cash at Counter --> CashPending[Create Order + PENDING Cash Payment]
    CashPending --> AdminConfirm[Admin Confirms Cash Payment -> PAID]
    PayMethod -- UPI / Card / Netbanking --> RzpInit[Initiate Razorpay Test Mode Order]
    RzpInit --> RzpModal[Customer Completes Razorpay Test Checkout]
    RzpModal -- Success --> RzpVerify[Verify HMAC Signature + Gateway Captured Status -> PAID]
    RzpModal -- Cancelled / Failed --> RzpFail[Mark FAILED; Allow Retry or Reconcile]
    CreateFreeOrder --> Notify[Create In-App Notification & Enqueue OutboundEmail on_commit]
    AdminConfirm --> Notify
    RzpVerify --> Notify
    Notify --> EmailQueue[Worker Claims PROCESSING Lease via select_for_update -> Gmail SMTP]
    EmailQueue --> End([Order Fulfilled & Eligible for Feedback when COMPLETED])
```

### 10.2 Authentication, Ordering & Razorpay Sequence
Editable source: [seq_auth_order_payment.mmd](diagrams/seq_auth_order_payment.mmd)

```mermaid
sequenceDiagram
    actor C as Customer Browser
    participant DJ as Django DRF API
    participant DB as MySQL (bloom_bite)
    participant RZP as Razorpay Test API

    C->>DJ: GET /api/v1/auth/csrf/
    DJ-->>C: 200 OK (csrftoken cookie)
    C->>DJ: POST /api/v1/auth/login/ (X-CSRFToken)
    DJ->>DB: Verify User + Customer profile
    DJ-->>C: 200 OK (Session rotated)

    C->>DJ: POST /api/v1/cart/items/
    DJ->>DB: Upsert CartItem
    C->>DJ: POST /api/v1/orders/ (atomic)
    DJ->>DB: Lock Cart + Coupon, create Order + OrderItems + PENDING Payment
    C->>DJ: POST /api/v1/payments/razorpay/initiate/
    DJ->>RZP: orders.create(amount_paise, INR)
    RZP-->>DJ: rzp_order_id
    DJ-->>C: 200 OK (key_id=rzp_test_*, rzp_order_id)
    C->>RZP: Complete Test Checkout
    RZP-->>C: razorpay_payment_id + signature
    C->>DJ: POST /api/v1/payments/razorpay/verify/
    DJ->>DJ: Verify HMAC-SHA256 signature
    DJ->>RZP: payment.fetch(razorpay_payment_id)
    RZP-->>DJ: status=captured, amount, INR
    DJ->>DB: Mark Payment PAID + create Notification
    DJ-->>C: 200 OK
```

### 10.3 Reservations, Event Bookings & Feedback Sequence
Editable source: [seq_booking_coupon_feedback.mmd](diagrams/seq_booking_coupon_feedback.mmd)

```mermaid
sequenceDiagram
    actor C as Customer Browser
    participant DJ as Django DRF API
    participant DB as MySQL (InnoDB)
    actor A as Admin Portal

    C->>DJ: GET /api/v1/bookings/availability/?date=...&start_time=...
    DJ->>DB: Check cafe hours (08:00-22:30 IST) + 15-min buffer
    DJ-->>C: Available tables & status
    C->>DJ: POST /api/v1/reservations/ (or /api/v1/events/)
    DJ->>DB: transaction.atomic() + select_for_update()
    DJ->>DB: Create PENDING booking + Notification
    DJ-->>C: 201 Created

    A->>DJ: PATCH /api/v1/admin/reservations/<id>/ (status=CONFIRMED)
    DJ->>DB: Update status + notify Customer
    A->>DJ: PATCH /api/v1/admin/orders/<id>/ (order_status=COMPLETED)
    C->>DJ: POST /api/v1/feedback/ (order_id, rating 1-5, review)
    DJ->>DB: Verify owned COMPLETED order & uniqueness -> save Feedback
    DJ-->>C: 201 Created
```
