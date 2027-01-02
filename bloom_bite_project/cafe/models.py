"""Bloom & Bite Cafe database models.

Note for future APIs: All writes must use model save(), create_safe(), or
atomic service methods. Never use QuerySet.update(), bulk_create(),
bulk_update(), or raw SQL to bypass model-level business validation.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal
import hashlib
import hmac
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

CAFE_OPEN_TIME = time(8, 0)
CAFE_CLOSE_TIME = time(22, 30)
BOOKING_BUFFER_MINUTES = 15
RESERVATION_CANCELLATION_NOTICE_MINUTES = 120
EVENT_CANCELLATION_NOTICE_MINUTES = 1440

_PHONE_VALIDATOR = RegexValidator(
    regex=r"^\+?\d{10,15}$",
    message="Phone number must contain 10 to 15 digits (optional leading +).",
)


def _time_to_dt(booking_date, clock_time):
    """Combine date and time into a naive datetime for arithmetic comparisons."""
    return datetime.combine(booking_date, clock_time)


def _windows_conflict(start_a, end_a, start_b, end_b, buffer_minutes=BOOKING_BUFFER_MINUTES):
    """Return True when two same-date time windows overlap including turnaround buffer."""
    buf = timedelta(minutes=buffer_minutes)
    return (start_a - buf) < end_b and (end_a + buf) > start_b


def _validate_cafe_hours(booking_date, start_time, duration_minutes, end_time):
    """Validate booking time slot falls within 08:00-22:30 IST and matches duration."""
    if duration_minutes is None or duration_minutes <= 0:
        raise ValidationError({"duration_minutes": "Duration must be greater than 0 minutes."})
    if start_time < CAFE_OPEN_TIME:
        raise ValidationError({"start_time": "Cafe opens at 8:00 AM."})
    if end_time <= start_time:
        raise ValidationError({"end_time": "End time must be after start time."})
    if end_time > CAFE_CLOSE_TIME:
        raise ValidationError({"end_time": "Bookings must finish by 10:30 PM."})
    expected_end = (_time_to_dt(booking_date, start_time) + timedelta(minutes=duration_minutes)).time()
    if end_time != expected_end:
        raise ValidationError({"end_time": "End time must equal start time plus duration."})


class Admin(models.Model):
    """Staff administrator profile linked 1-to-1 with Django auth.User."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="admin_profile",
    )
    employee_code = models.CharField(max_length=20, unique=True)
    role_title = models.CharField(max_length=60, default="Cafe Manager")
    phone_no = models.CharField(max_length=15, blank=True, validators=[_PHONE_VALIDATOR])
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_admin"
        ordering = ["employee_code"]

    def __str__(self):
        return f"{self.employee_code} ({self.user.username})"


class Customer(models.Model):
    """Registered customer profile linked 1-to-1 with Django auth.User."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="customer_profile",
    )
    customer_code = models.CharField(max_length=20, unique=True)
    full_name = models.CharField(max_length=120)
    phone_no = models.CharField(max_length=15, db_index=True, validators=[_PHONE_VALIDATOR])
    address = models.CharField(max_length=255, default="Ahmedabad")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_customer"
        ordering = ["customer_code"]

    def __str__(self):
        return f"{self.full_name} ({self.customer_code})"


class MenuCategory(models.Model):
    """Normalized cafe menu category."""

    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=60, unique=True)
    display_order = models.PositiveSmallIntegerField(default=0, db_index=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "cafe_menu_category"
        ordering = ["display_order", "name"]
        verbose_name_plural = "Menu categories"

    def __str__(self):
        return self.name


class MenuItem(models.Model):
    """Individual beverage, snack, or dessert item priced in INR."""

    category = models.ForeignKey(
        MenuCategory,
        on_delete=models.PROTECT,
        related_name="items",
    )
    item_code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField()
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    image_path = models.CharField(max_length=255, blank=True)
    cloudinary_url = models.URLField(max_length=500, blank=True, default="")
    cloudinary_public_id = models.CharField(max_length=255, blank=True, default="")
    is_available = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_menu_item"
        ordering = ["item_code"]
        constraints = [
            models.CheckConstraint(
                condition=Q(price__gt=Decimal("0.00")),
                name="chk_menu_item_price_positive",
            ),
        ]

    def __str__(self):
        return f"{self.item_code} - {self.name} (₹{self.price})"


class CafeTable(models.Model):
    """Physical dine-in table inside Bloom & Bite Cafe."""

    class FloorStatus(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        HELD = "HELD", "Held"
        OCCUPIED = "OCCUPIED", "Occupied"
        DEPARTURE_REQUESTED = "DEPARTURE_REQUESTED", "Departure Requested"
        CLEANING = "CLEANING", "Cleaning"
        RESERVED = "RESERVED", "Reserved"

    table_label = models.CharField(max_length=30, unique=True)
    capacity = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True, db_index=True)
    floor_status = models.CharField(
        max_length=24,
        choices=FloorStatus.choices,
        default=FloorStatus.AVAILABLE,
        db_index=True,
    )
    qr_token = models.CharField(max_length=64, null=True, blank=True, unique=True)

    class Meta:
        db_table = "cafe_table"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(capacity__gte=1),
                name="chk_cafe_table_capacity_gte_1",
            ),
        ]

    def ensure_qr_token(self, save=True):
        if not self.qr_token:
            self.qr_token = secrets.token_urlsafe(24)
            if save and self.pk:
                self.save(update_fields=["qr_token"])
        return self.qr_token

    def __str__(self):
        return f"{self.table_label} ({self.capacity} seats · {self.floor_status})"


class Cart(models.Model):
    """Per-customer active shopping cart."""

    customer = models.OneToOneField(
        Customer,
        on_delete=models.CASCADE,
        related_name="cart",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_cart"

    def __str__(self):
        return f"Cart ({self.customer.customer_code})"


class CartItem(models.Model):
    """Line item inside a customer's cart."""

    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="cart_items")
    quantity = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(50)]
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_cart_item"
        constraints = [
            models.UniqueConstraint(fields=["cart", "menu_item"], name="uq_cart_menu_item"),
            models.CheckConstraint(
                condition=Q(quantity__gte=1) & Q(quantity__lte=50),
                name="chk_cart_item_qty_range",
            ),
        ]

    def __str__(self):
        return f"{self.quantity}x {self.menu_item.name}"


class Order(models.Model):
    """In-cafe dine-in or counter-pickup order."""

    class ServiceType(models.TextChoices):
        DINE_IN = "DINE_IN", "Dine-In"
        COUNTER_PICKUP = "COUNTER_PICKUP", "Counter Pickup"

    class Status(models.TextChoices):
        PREPARING = "PREPARING", "Preparing"
        READY = "READY", "Ready"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    order_number = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    guest_name = models.CharField(max_length=120, blank=True, default="")
    placed_by_staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pos_orders",
    )
    idempotency_key = models.CharField(max_length=64, null=True, blank=True, unique=True)
    table = models.ForeignKey(
        CafeTable,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    service_type = models.CharField(
        max_length=20,
        choices=ServiceType.choices,
        default=ServiceType.DINE_IN,
    )
    order_status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PREPARING,
        db_index=True,
    )
    subtotal_amount = models.DecimalField(max_digits=10, decimal_places=2)
    discount_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    notes = models.CharField(max_length=255, blank=True)
    coupon = models.ForeignKey(
        "Coupon",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    dining_session = models.ForeignKey(
        "DiningSession",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    coupon_code_snapshot = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_order"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["customer", "-created_at"], name="idx_order_cust_created"),
            models.Index(fields=["order_status", "-created_at"], name="idx_order_status_created"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(subtotal_amount__gte=Decimal("0.00"))
                    & Q(discount_amount__gte=Decimal("0.00"))
                    & Q(total_amount__gte=Decimal("0.00"))
                    & Q(discount_amount__lte=F("subtotal_amount"))
                    & Q(total_amount=F("subtotal_amount") - F("discount_amount"))
                ),
                name="chk_order_totals_integrity",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(service_type="DINE_IN") & Q(table__isnull=False))
                    | (Q(service_type="COUNTER_PICKUP") & Q(table__isnull=True))
                ),
                name="chk_order_service_type_table",
            ),
        ]

    def clean(self):
        if self.service_type == self.ServiceType.DINE_IN and not self.table_id:
            raise ValidationError({"table": "A dine-in order must specify a cafe table."})
        if self.service_type == self.ServiceType.COUNTER_PICKUP and self.table_id:
            raise ValidationError({"table": "Counter pickup orders cannot be assigned a table."})
        if self.subtotal_amount is not None and self.discount_amount is not None:
            if self.discount_amount > self.subtotal_amount:
                raise ValidationError({"discount_amount": "Discount cannot exceed subtotal."})
            if self.total_amount != self.subtotal_amount - self.discount_amount:
                raise ValidationError({"total_amount": "Total must equal subtotal minus discount."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.order_number} ({self.get_order_status_display()})"

    @property
    def display_customer_name(self) -> str:
        if self.customer_id:
            return self.customer.full_name
        return self.guest_name or "Walk-in Guest"


class OrderItem(models.Model):
    """Immutable price/name snapshot of an ordered menu item."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey(
        MenuItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="order_items",
    )
    item_name_snapshot = models.CharField(max_length=120)
    base_price_snapshot = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    markup_percentage_snapshot = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    markup_amount_snapshot = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    unit_price_snapshot = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    quantity = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    line_total = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        db_table = "cafe_order_item"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(unit_price_snapshot__gt=Decimal("0.00"))
                    & Q(quantity__gte=1)
                    & Q(line_total=F("unit_price_snapshot") * F("quantity"))
                ),
                name="chk_order_item_line_integrity",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            existing = OrderItem.objects.filter(pk=self.pk).values(
                "item_name_snapshot", "unit_price_snapshot", "quantity", "line_total"
            ).first()
            if existing and (
                existing["item_name_snapshot"] != self.item_name_snapshot
                or existing["unit_price_snapshot"] != self.unit_price_snapshot
                or existing["quantity"] != self.quantity
            ):
                raise ValidationError("OrderItem price/name/quantity snapshots are immutable once created.")
        if self.unit_price_snapshot is not None and self.quantity is not None:
            self.line_total = self.unit_price_snapshot * self.quantity
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.quantity}x {self.item_name_snapshot}"


class Payment(models.Model):
    """Payment record with MySQL-native unique successful payment enforcement."""

    class Method(models.TextChoices):
        UPI = "UPI", "UPI"
        CARD = "CARD", "Card"
        NET_BANKING = "NET_BANKING", "Net Banking"
        CASH = "CASH", "Cash at Counter"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        FAILED = "FAILED", "Failed"
        REFUNDED = "REFUNDED", "Refunded"

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, null=True, blank=True, related_name="payments")
    paid_order_id = models.PositiveBigIntegerField(null=True, blank=True, unique=True)
    transaction_ref = models.CharField(max_length=64, unique=True, null=True, blank=True)
    payment_method = models.CharField(max_length=20, choices=Method.choices)
    payment_status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    masked_details = models.CharField(max_length=100, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_payment"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal("0.00")),
                name="chk_payment_amount_positive",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(payment_status="PAID") & Q(paid_order_id__isnull=False))
                    | (~Q(payment_status="PAID") & Q(paid_order_id__isnull=True))
                ),
                name="chk_payment_paid_lock_nonnull",
            ),
        ]

    def clean(self):
        if self.order_id and self.customer_id and self.order.customer_id != self.customer_id:
            raise ValidationError({"customer": "Payment customer must match order customer."})
        if self.order_id and self.amount is not None and self.amount != self.order.total_amount:
            raise ValidationError({"amount": "Payment amount must match order total."})
        if self.payment_status == self.Status.PAID and not self.order_id:
            raise ValidationError({"order": "Paid payment requires an order."})
        if self.payment_status != self.Status.PAID and self.paid_order_id is not None:
            raise ValidationError({"paid_order_id": "Non-paid payment must not set paid_order_id."})

    def save(self, *args, **kwargs):
        if self.payment_status == self.Status.PAID:
            if not self.order_id:
                raise ValidationError("Paid payment requires an order.")
            self.paid_order_id = self.order_id
            if not self.paid_at:
                self.paid_at = timezone.now()
        else:
            self.paid_order_id = None
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Payment {self.id} - {self.payment_method} ({self.payment_status})"


def _assert_no_booking_conflict(
    booking_date,
    start_time,
    end_time,
    table=None,
    is_full_lounge=False,
    exclude_reservation_id=None,
    exclude_event_id=None,
):
    """Verify no overlapping active reservation or event booking (including 15-min buffer)."""
    active_statuses = ("PENDING", "CONFIRMED")
    req_start = _time_to_dt(booking_date, start_time)
    req_end = _time_to_dt(booking_date, end_time)

    res_qs = Reservation.objects.filter(
        reservation_date=booking_date,
        status__in=active_statuses,
    )
    if exclude_reservation_id:
        res_qs = res_qs.exclude(id=exclude_reservation_id)
    if not is_full_lounge and table is not None:
        res_qs = res_qs.filter(table=table)

    for existing in res_qs:
        ex_start = _time_to_dt(existing.reservation_date, existing.start_time)
        ex_end = _time_to_dt(existing.reservation_date, existing.end_time)
        if _windows_conflict(req_start, req_end, ex_start, ex_end):
            raise ValidationError("Selected table/time conflicts with an existing reservation.")

    evt_qs = EventBooking.objects.select_related("package").filter(
        event_date=booking_date,
        booking_status__in=active_statuses,
    )
    if exclude_event_id:
        evt_qs = evt_qs.exclude(id=exclude_event_id)
    if not is_full_lounge and table is not None:
        evt_qs = evt_qs.filter(Q(table=table) | Q(package__is_full_lounge=True))

    for existing in evt_qs:
        ex_start = _time_to_dt(existing.event_date, existing.start_time)
        ex_end = _time_to_dt(existing.event_date, existing.end_time)
        if _windows_conflict(req_start, req_end, ex_start, ex_end):
            raise ValidationError("Selected time conflicts with an existing event booking.")


class Reservation(models.Model):
    """Dine-in table reservation with capacity and conflict validation."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"
        COMPLETED = "COMPLETED", "Completed"

    reservation_code = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="reservations")
    table = models.ForeignKey(CafeTable, on_delete=models.PROTECT, related_name="reservations")
    reservation_date = models.DateField(db_index=True)
    start_time = models.TimeField()
    duration_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    end_time = models.TimeField()
    guest_count = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    special_request = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_reservation"
        ordering = ["-reservation_date", "-start_time"]
        indexes = [
            models.Index(
                fields=["table", "reservation_date", "start_time", "end_time"],
                name="idx_res_table_date_window",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(duration_minutes__gt=0) & Q(end_time__gt=F("start_time")) & Q(guest_count__gte=1),
                name="chk_reservation_time_and_guests",
            ),
        ]

    def clean(self):
        if self.reservation_date and self.start_time and self.end_time:
            _validate_cafe_hours(self.reservation_date, self.start_time, self.duration_minutes, self.end_time)
        if self.table_id and self.guest_count and self.guest_count > self.table.capacity:
            raise ValidationError(
                {"guest_count": f"{self.table.table_label} accommodates at most {self.table.capacity} guests."}
            )

    def can_cancel(self, now=None):
        if self.status in (self.Status.CANCELLED, self.Status.COMPLETED):
            return False
        now_local = timezone.localtime(now or timezone.now())
        start_dt = timezone.make_aware(_time_to_dt(self.reservation_date, self.start_time), timezone.get_current_timezone())
        return (start_dt - now_local) >= timedelta(minutes=RESERVATION_CANCELLATION_NOTICE_MINUTES)

    def cancel(self, now=None):
        if not self.can_cancel(now=now):
            raise ValidationError(
                f"Reservations can only be cancelled at least {RESERVATION_CANCELLATION_NOTICE_MINUTES} minutes before start time."
            )
        self.status = self.Status.CANCELLED
        self.save(update_fields=["status"])

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.table_id:
                table = CafeTable.objects.select_for_update().get(pk=self.table_id)
                if not table.is_active:
                    raise ValidationError({"table": "Selected table is inactive."})
            self.full_clean()
            if self.status in (self.Status.PENDING, self.Status.CONFIRMED):
                _assert_no_booking_conflict(
                    self.reservation_date,
                    self.start_time,
                    self.end_time,
                    table=self.table,
                    is_full_lounge=False,
                    exclude_reservation_id=self.pk,
                )
            super().save(*args, **kwargs)

    @classmethod
    def create_safe(cls, **kwargs):
        """Create a reservation inside an atomic transaction with deterministic table locking."""
        instance = cls(**kwargs)
        instance.save()
        return instance

    def __str__(self):
        return f"{self.reservation_code} ({self.table.table_label} on {self.reservation_date})"


class EventPackage(models.Model):
    """Approved in-cafe event package with fixed price, duration, and guest cap."""

    name = models.CharField(max_length=80, unique=True)
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    max_guests = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    default_duration_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    is_full_lounge = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "cafe_event_package"
        ordering = ["price", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(price__gte=Decimal("0.00")) & Q(max_guests__gte=1) & Q(default_duration_minutes__gt=0),
                name="chk_event_package_bounds",
            ),
        ]

    def __str__(self):
        return f"{self.name} (₹{self.price})"


class EventBooking(models.Model):
    """In-cafe special event booking with package snapshot and shared conflict checks."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"
        COMPLETED = "COMPLETED", "Completed"

    booking_code = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="event_bookings")
    package = models.ForeignKey(EventPackage, on_delete=models.PROTECT, related_name="bookings")
    table = models.ForeignKey(
        CafeTable,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="event_bookings",
    )
    package_price_snapshot = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    event_type = models.CharField(max_length=50)
    event_date = models.DateField(db_index=True)
    start_time = models.TimeField()
    duration_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    end_time = models.TimeField()
    guest_count = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    special_request = models.TextField(blank=True)
    booking_status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_event_booking"
        ordering = ["-event_date", "-start_time"]
        indexes = [
            models.Index(
                fields=["event_date", "start_time", "end_time", "booking_status"],
                name="idx_evt_date_window_status",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(package_price_snapshot__gte=Decimal("0.00"))
                    & Q(duration_minutes__gt=0)
                    & Q(end_time__gt=F("start_time"))
                    & Q(guest_count__gte=1)
                ),
                name="chk_event_booking_bounds",
            ),
        ]

    def clean(self):
        if self.event_date and self.start_time and self.end_time:
            _validate_cafe_hours(self.event_date, self.start_time, self.duration_minutes, self.end_time)
        if self.package_id:
            if self.guest_count and self.guest_count > self.package.max_guests:
                raise ValidationError(
                    {"guest_count": f"{self.package.name} allows at most {self.package.max_guests} guests."}
                )
            if self.package.is_full_lounge:
                if self.table_id is not None:
                    raise ValidationError({"table": "Full lounge bookings should not specify a single table."})
                total_capacity = (
                    CafeTable.objects.filter(is_active=True).aggregate(total=Sum("capacity"))["total"] or 0
                )
                if self.guest_count and self.guest_count > total_capacity:
                    raise ValidationError(
                        {"guest_count": f"Full lounge bookings cannot exceed total active cafe capacity ({total_capacity} guests)."}
                    )
            if not self.package.is_full_lounge and not self.table_id:
                raise ValidationError({"table": "Non-lounge event bookings must specify a cafe table."})
        if self.table_id and self.guest_count and self.guest_count > self.table.capacity:
            raise ValidationError(
                {"guest_count": f"{self.table.table_label} accommodates at most {self.table.capacity} guests."}
            )

    def can_cancel(self, now=None):
        if self.booking_status in (self.Status.CANCELLED, self.Status.COMPLETED):
            return False
        now_local = timezone.localtime(now or timezone.now())
        start_dt = timezone.make_aware(_time_to_dt(self.event_date, self.start_time), timezone.get_current_timezone())
        return (start_dt - now_local) >= timedelta(minutes=EVENT_CANCELLATION_NOTICE_MINUTES)

    def cancel(self, now=None):
        if not self.can_cancel(now=now):
            raise ValidationError(
                f"Event bookings can only be cancelled at least {EVENT_CANCELLATION_NOTICE_MINUTES} minutes before start time."
            )
        self.booking_status = self.Status.CANCELLED
        self.save(update_fields=["booking_status"])

    def save(self, *args, **kwargs):
        with transaction.atomic():
            package = self.package
            if package.is_full_lounge:
                list(CafeTable.objects.order_by("id").select_for_update())
                table = None
            else:
                table = CafeTable.objects.select_for_update().get(pk=self.table_id) if self.table_id else None
                if table and not table.is_active:
                    raise ValidationError({"table": "Selected table is inactive."})
            if self.package_price_snapshot is None:
                self.package_price_snapshot = package.price
            if self.duration_minutes is None:
                self.duration_minutes = package.default_duration_minutes
            self.full_clean()
            if self.booking_status in (self.Status.PENDING, self.Status.CONFIRMED):
                _assert_no_booking_conflict(
                    self.event_date,
                    self.start_time,
                    self.end_time,
                    table=table,
                    is_full_lounge=package.is_full_lounge,
                    exclude_event_id=self.pk,
                )
            super().save(*args, **kwargs)

    @classmethod
    def create_safe(cls, **kwargs):
        """Create an event booking atomically with deterministic CafeTable locking."""
        package = kwargs["package"]
        kwargs.setdefault("package_price_snapshot", package.price)
        kwargs.setdefault("duration_minutes", package.default_duration_minutes)
        instance = cls(**kwargs)
        instance.save()
        return instance

    def __str__(self):
        return f"{self.booking_code} ({self.package.name} on {self.event_date})"


class Feedback(models.Model):
    """Customer feedback with one-review-per-completed-order enforcement."""

    feedback_code = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="feedbacks")
    order = models.OneToOneField(
        Order,
        on_delete=models.PROTECT,
        related_name="feedback",
    )
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    review = models.TextField()
    is_published = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "cafe_feedback"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name="chk_feedback_rating_range",
            ),
        ]

    def clean(self):
        if not self.order_id:
            raise ValidationError({"order": "Feedback must reference a completed order."})
        if self.order.customer_id != self.customer_id:
            raise ValidationError({"order": "Feedback order must belong to the same customer."})
        if self.order.order_status != Order.Status.COMPLETED:
            raise ValidationError({"order": "Feedback can only be linked to a completed order."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.feedback_code} ({self.rating}/5)"


class Notification(models.Model):
    """In-app notification for a customer or staff user."""

    class Type(models.TextChoices):
        ORDER_STATUS = "ORDER_STATUS", "Order Status"
        PAYMENT = "PAYMENT", "Payment"
        RESERVATION = "RESERVATION", "Reservation"
        EVENT_BOOKING = "EVENT_BOOKING", "Event Booking"
        SYSTEM = "SYSTEM", "System"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    notification_type = models.CharField(max_length=30, choices=Type.choices)
    title = models.CharField(max_length=120)
    message = models.TextField()
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True, db_index=True)
    related_object_id = models.CharField(max_length=32, blank=True)
    dedupe_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_notification"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "-created_at"], name="idx_notif_recip_read_created"),
        ]

    def __str__(self):
        return f"{self.notification_type}: {self.title}"


class MarkupRule(models.Model):
    """Percentage markup rule with priority Item-wise > Category-wise > Global (never stacked)."""

    class Scope(models.TextChoices):
        GLOBAL = "GLOBAL", "Global"
        CATEGORY = "CATEGORY", "Category-wise"
        ITEM = "ITEM", "Item-wise"

    name = models.CharField(max_length=100)
    scope = models.CharField(max_length=20, choices=Scope.choices, db_index=True)
    category = models.ForeignKey(
        MenuCategory,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="markup_rules",
    )
    menu_item = models.ForeignKey(
        MenuItem,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="markup_rules",
    )
    percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("200.00"))],
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_markup_rule"
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(percentage__gte=Decimal("0.00")) & Q(percentage__lte=Decimal("200.00")),
                name="chk_markup_pct_range",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(scope="GLOBAL") & Q(category__isnull=True) & Q(menu_item__isnull=True))
                    | (Q(scope="CATEGORY") & Q(category__isnull=False) & Q(menu_item__isnull=True))
                    | (Q(scope="ITEM") & Q(menu_item__isnull=False) & Q(category__isnull=True))
                ),
                name="chk_markup_scope_target",
            ),
        ]

    def clean(self):
        if self.scope == self.Scope.GLOBAL:
            if self.category_id or self.menu_item_id:
                raise ValidationError("Global markup rule cannot target a category or menu item.")
        elif self.scope == self.Scope.CATEGORY:
            if not self.category_id or self.menu_item_id:
                raise ValidationError({"category": "Category-wise markup requires a category and no menu item."})
        elif self.scope == self.Scope.ITEM:
            if not self.menu_item_id or self.category_id:
                raise ValidationError({"menu_item": "Item-wise markup requires a menu item and no category."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.scope}: +{self.percentage}%)"


class Coupon(models.Model):
    """Promotional coupon supporting percentage or fixed discounts across items/categories/all."""

    class DiscountType(models.TextChoices):
        PERCENT = "PERCENT", "Percentage"
        FIXED = "FIXED", "Fixed Amount"

    class Scope(models.TextChoices):
        ALL = "ALL", "All Items"
        CATEGORY = "CATEGORY", "Selected Categories"
        ITEM = "ITEM", "Selected Items"

    code = models.CharField(max_length=32, unique=True)
    description = models.CharField(max_length=200, blank=True)
    discount_type = models.CharField(max_length=20, choices=DiscountType.choices)
    discount_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    min_order_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    max_discount_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    scope = models.CharField(max_length=20, choices=Scope.choices, default=Scope.ALL)
    categories = models.ManyToManyField(MenuCategory, blank=True, related_name="coupons")
    items = models.ManyToManyField(MenuItem, blank=True, related_name="coupons")
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    total_usage_limit = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    per_customer_limit = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_coupon"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_value__gt=Decimal("0.00")),
                name="chk_coupon_val_gt_0",
            ),
            models.CheckConstraint(
                condition=Q(min_order_amount__gte=Decimal("0.00")),
                name="chk_coupon_min_order_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(per_customer_limit__gte=1),
                name="chk_coupon_per_cust_gte_1",
            ),
        ]

    def clean(self):
        if self.code:
            self.code = self.code.strip().upper()
        if self.discount_type == self.DiscountType.PERCENT and self.discount_value and self.discount_value > Decimal("100.00"):
            raise ValidationError({"discount_value": "Percentage discount cannot exceed 100%."})
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValidationError({"valid_until": "Expiry date/time must be after valid_from."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} ({self.discount_type}: {self.discount_value})"


class CouponRedemption(models.Model):
    """Atomic coupon redemption record linked 1-to-1 with an Order."""

    class Status(models.TextChoices):
        APPLIED = "APPLIED", "Applied"
        RELEASED = "RELEASED", "Released"

    coupon = models.ForeignKey(Coupon, on_delete=models.PROTECT, related_name="redemptions")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="coupon_redemptions")
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="coupon_redemption")
    discount_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.APPLIED, db_index=True)
    redeemed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_coupon_redemption"
        ordering = ["-redeemed_at"]
        indexes = [
            models.Index(fields=["coupon", "customer", "status"], name="idx_redemp_coup_cust_stat"),
        ]

    def __str__(self):
        return f"{self.coupon.code} -> {self.order.order_number} ({self.status})"


class PasswordResetToken(models.Model):
    """Single-use, expiring, session-bound keyed-HMAC password reset OTP token."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="password_reset_tokens",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    session_token_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    purpose = models.CharField(max_length=24, default="PASSWORD_RESET", db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    resend_available_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_password_reset_token"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "expires_at"], name="idx_pwd_reset_user_exp"),
        ]

    def __str__(self):
        return f"ResetToken({self.user_id}, used={self.used_at is not None})"


class PendingRegistration(models.Model):
    """Session-bound, expiring pending registration with keyed-hash 6-digit email OTP."""

    email = models.EmailField(db_index=True)
    full_name = models.CharField(max_length=120)
    phone_no = models.CharField(max_length=20)
    address = models.CharField(max_length=255, default="Ahmedabad")
    password_hash = models.CharField(max_length=255)
    session_token_hash = models.CharField(max_length=64, unique=True)
    otp_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField(db_index=True)
    resend_available_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    is_consumed = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_pending_registration"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["email", "is_consumed", "expires_at"], name="idx_pend_reg_email_exp"),
        ]

    def __str__(self):
        return f"PendingReg({self.email}, consumed={self.is_consumed})"


class OutboundEmail(models.Model):
    """Persistent transactional email queue with dedupe, retries, and delivery status."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    recipient_email = models.EmailField(db_index=True)
    email_type = models.CharField(max_length=40, db_index=True)
    dedupe_key = models.CharField(max_length=140, unique=True)
    subject = models.CharField(max_length=160)
    text_body = models.TextField()
    html_body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)
    last_error = models.CharField(max_length=255, blank=True, default="")
    next_retry_at = models.DateTimeField(null=True, blank=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cafe_outbound_email"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "next_retry_at"], name="idx_out_email_stat_retry"),
        ]

    def __str__(self):
        return f"{self.email_type} -> {self.recipient_email} ({self.status})"


class StaffMember(models.Model):
    """Operational floor staff profile without Django admin privileges."""

    class Role(models.TextChoices):
        HOST = "HOST", "Host"
        WAITER = "WAITER", "Waiter"
        RUNNER = "RUNNER", "Runner"
        SUPERVISOR = "SUPERVISOR", "Supervisor"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_profile",
    )
    staff_code = models.CharField(max_length=20, unique=True)
    full_name = models.CharField(max_length=120)
    phone_no = models.CharField(max_length=20, blank=True, default="")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.WAITER)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_staff"
        ordering = ["id"]

    def clean(self):
        if self.user_id:
            if self.user.is_staff or self.user.is_superuser:
                raise ValidationError({"user": "Operational staff accounts must not have Django admin privileges."})
            if hasattr(self.user, "admin_profile") or hasattr(self.user, "customer_profile"):
                raise ValidationError({"user": "User already belongs to another portal role."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.full_name} ({self.staff_code} · {self.role})"


class DiningSession(models.Model):
    """In-cafe table dining session (5-minute checkout hold or open-ended active session)."""

    class Status(models.TextChoices):
        HOLD = "HOLD", "Hold"
        ACTIVE = "ACTIVE", "Active"
        DEPARTURE_REQUESTED = "DEPARTURE_REQUESTED", "Departure Requested"
        CLOSED = "CLOSED", "Closed"
        EXPIRED = "EXPIRED", "Expired"

    LIVE_STATUSES = (Status.HOLD, Status.ACTIVE, Status.DEPARTURE_REQUESTED)

    objects = models.Manager()

    session_code = models.CharField(max_length=24, unique=True)
    table = models.ForeignKey(
        CafeTable,
        on_delete=models.PROTECT,
        related_name="dining_sessions",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dining_sessions",
    )
    reservation = models.ForeignKey(
        Reservation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dining_sessions",
    )
    guest_count = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    pin_hash = models.CharField(max_length=64, blank=True, default="")
    session_qr_token = models.CharField(max_length=64, null=True, blank=True, unique=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    # MySQL-compatible uniqueness guard: equals table_id while session is live, NULL when CLOSED/EXPIRED.
    active_table_lock_id = models.PositiveBigIntegerField(null=True, blank=True, unique=True)
    hold_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    held_by_payment = models.BooleanField(default=False)
    started_at = models.DateTimeField(auto_now_add=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    departure_requested_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_dining_sessions",
    )

    class Meta:
        db_table = "cafe_dining_session"
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["table", "status"], name="idx_session_table_status"),
            models.Index(fields=["customer", "status"], name="idx_session_cust_status"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(guest_count__gte=1),
                name="chk_dining_session_guests_gte_1",
            ),
            models.CheckConstraint(
                condition=~Q(status="HOLD") | Q(hold_expires_at__isnull=False),
                name="chk_dining_hold_requires_expiry",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["CLOSED", "EXPIRED"]) | Q(active_table_lock_id__isnull=True),
                name="chk_dining_closed_releases_lock",
            ),
        ]

    @staticmethod
    def hash_pin(session_code: str, raw_pin: str) -> str:
        key = settings.SECRET_KEY.encode("utf-8")
        msg = f"dining-pin:{session_code}:{str(raw_pin).strip()}".encode("utf-8")
        return hmac.new(key, msg, hashlib.sha256).hexdigest()

    def issue_pin(self, save: bool = True) -> str:
        """Generate a 6-digit PIN, store only its keyed HMAC hash, and return plaintext once."""
        raw_pin = f"{secrets.randbelow(900000) + 100000}"
        self.pin_hash = self.hash_pin(self.session_code, raw_pin)
        if save and self.pk:
            self.save(update_fields=["pin_hash"])
        return raw_pin

    def verify_pin(self, candidate_pin: str) -> bool:
        if not self.pin_hash or not candidate_pin:
            return False
        expected = self.hash_pin(self.session_code, str(candidate_pin).strip())
        return hmac.compare_digest(self.pin_hash, expected)

    def clean(self):
        if self.table_id and self.guest_count and self.guest_count > self.table.capacity:
            raise ValidationError(
                {"guest_count": f"{self.table.table_label} accommodates at most {self.table.capacity} guests."}
            )
        if self.status in self.LIVE_STATUSES:
            self.active_table_lock_id = self.table_id
            if not self.session_qr_token:
                self.session_qr_token = secrets.token_urlsafe(24)
        else:
            self.active_table_lock_id = None
            self.session_qr_token = None
        if self.status == self.Status.HOLD and not self.hold_expires_at:
            raise ValidationError({"hold_expires_at": "Checkout hold requires a 5-minute expiry timestamp."})
        if self.status == self.Status.ACTIVE:
            self.hold_expires_at = None

    def save(self, *args, **kwargs):
        if not self.session_code:
            self.session_code = f"SES-{secrets.token_hex(4).upper()}"
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.session_code} ({self.table.table_label} · {self.status})"


class TableServiceRequest(models.Model):
    """Customer assistance, water, departure, or cleaning request linked to a session."""

    class RequestType(models.TextChoices):
        WATER = "WATER", "Water"
        ASSISTANCE = "ASSISTANCE", "Staff Assistance"
        DEPARTURE = "DEPARTURE", "Departure Request"
        CLEANING = "CLEANING", "Table Cleaning"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        ACKNOWLEDGED = "ACKNOWLEDGED", "Acknowledged"
        RESOLVED = "RESOLVED", "Resolved"

    dining_session = models.ForeignKey(
        DiningSession,
        on_delete=models.CASCADE,
        related_name="service_requests",
    )
    table = models.ForeignKey(
        CafeTable,
        on_delete=models.CASCADE,
        related_name="service_requests",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="service_requests",
    )
    request_type = models.CharField(max_length=20, choices=RequestType.choices)
    note = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="handled_service_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "cafe_table_service_request"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="idx_srv_req_stat_created"),
        ]

    def __str__(self):
        return f"{self.request_type} @ {self.table.table_label} ({self.status})"


class WaitlistEntry(models.Model):
    """Smart waiting list entry without fabricated wait-time estimates."""

    class Status(models.TextChoices):
        WAITING = "WAITING", "Waiting"
        NOTIFIED = "NOTIFIED", "Notified"
        SEATED = "SEATED", "Seated"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"

    waitlist_code = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waitlist_entries",
    )
    guest_name = models.CharField(max_length=120)
    phone_no = models.CharField(max_length=20)
    party_size = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    preferred_table = models.ForeignKey(
        CafeTable,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waitlist_preferences",
    )
    assigned_table = models.ForeignKey(
        CafeTable,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waitlist_assignments",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING, db_index=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cafe_waitlist_entry"
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["status", "party_size", "created_at"], name="idx_waitlist_stat_party"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(party_size__gte=1),
                name="chk_waitlist_party_size_gte_1",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.waitlist_code:
            self.waitlist_code = f"WL-{secrets.token_hex(4).upper()}"
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.waitlist_code} ({self.guest_name}, {self.party_size}p · {self.status})"


class FloorActivityLog(models.Model):
    """Audit trail of operational floor actions (seat, check-in, transfer, order, clean, exception)."""

    table = models.ForeignKey(
        CafeTable,
        on_delete=models.CASCADE,
        related_name="activity_logs",
    )
    dining_session = models.ForeignKey(
        DiningSession,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="activity_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="floor_activity_logs",
    )
    action = models.CharField(max_length=32, db_index=True)
    summary = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "cafe_floor_activity_log"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.action} @ {self.table.table_label}: {self.summary}"
