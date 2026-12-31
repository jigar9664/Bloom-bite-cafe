"""Centralized floor table & dining session state transitions for Bloom & Bite Cafe."""

from datetime import datetime, timedelta
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    BOOKING_BUFFER_MINUTES,
    CafeTable,
    DiningSession,
    EventBooking,
    FloorActivityLog,
    Notification,
    Order,
    Payment,
    Reservation,
    TableServiceRequest,
    WaitlistEntry,
)

CHECKOUT_HOLD_MINUTES = 5
WAITLIST_OFFER_MINUTES = 5
PAID_HOLD_ARRIVAL_MINUTES = 30


def log_floor_activity(table, action: str, summary: str, dining_session=None, actor=None):
    """Record an operational floor audit entry."""
    return FloorActivityLog.objects.create(
        table=table,
        dining_session=dining_session,
        actor=actor,
        action=action,
        summary=summary[:255],
    )


def get_upcoming_table_warnings(now=None) -> dict:
    """Return upcoming reservation/event warning metadata keyed by table_id."""
    now = now or timezone.localtime()
    protection_mins = get_reservation_protection_minutes()
    window_end = now + timedelta(minutes=protection_mins)
    today = now.date()
    dates_to_check = {today, window_end.date()}
    warnings_map = {}

    reservations = (
        Reservation.objects.filter(
            reservation_date__in=dates_to_check,
            status__in=[Reservation.Status.PENDING, Reservation.Status.CONFIRMED],
        )
        .select_related("table", "customer")
        .order_by("reservation_date", "start_time")
    )
    for res in reservations:
        if not res.table_id:
            continue
        res_start = timezone.make_aware(datetime.combine(res.reservation_date, res.start_time), now.tzinfo)
        res_end = timezone.make_aware(datetime.combine(res.reservation_date, res.end_time), now.tzinfo) + timedelta(
            minutes=BOOKING_BUFFER_MINUTES
        )
        if res_start <= window_end and res_end >= now and res.table_id not in warnings_map:
            # Check if already checked into a live session
            already_seated = DiningSession.objects.filter(
                reservation=res,
                status__in=DiningSession.LIVE_STATUSES,
            ).exists()
            if not already_seated:
                warnings_map[res.table_id] = {
                    "reservation_id": res.id,
                    "reservation_code": res.reservation_code,
                    "start_time": res.start_time.strftime("%H:%M"),
                    "guest_count": res.guest_count,
                    "customer_name": res.customer.full_name if res.customer_id else "Guest",
                    "status": res.status,
                }
    return warnings_map

SESSION_TO_TABLE_STATUS = {
    DiningSession.Status.HOLD: CafeTable.FloorStatus.HELD,
    DiningSession.Status.ACTIVE: CafeTable.FloorStatus.OCCUPIED,
    DiningSession.Status.DEPARTURE_REQUESTED: CafeTable.FloorStatus.DEPARTURE_REQUESTED,
}

ALLOWED_SESSION_TRANSITIONS = {
    DiningSession.Status.HOLD: {DiningSession.Status.ACTIVE, DiningSession.Status.EXPIRED, DiningSession.Status.CLOSED},
    DiningSession.Status.ACTIVE: {DiningSession.Status.DEPARTURE_REQUESTED, DiningSession.Status.CLOSED},
    DiningSession.Status.DEPARTURE_REQUESTED: {DiningSession.Status.CLOSED},
    DiningSession.Status.CLOSED: set(),
    DiningSession.Status.EXPIRED: set(),
}

ALLOWED_TABLE_TRANSITIONS = {
    CafeTable.FloorStatus.AVAILABLE: {
        CafeTable.FloorStatus.HELD,
        CafeTable.FloorStatus.OCCUPIED,
        CafeTable.FloorStatus.RESERVED,
    },
    CafeTable.FloorStatus.RESERVED: {
        CafeTable.FloorStatus.AVAILABLE,
        CafeTable.FloorStatus.OCCUPIED,
    },
    CafeTable.FloorStatus.HELD: {
        CafeTable.FloorStatus.AVAILABLE,
        CafeTable.FloorStatus.OCCUPIED,
    },
    CafeTable.FloorStatus.OCCUPIED: {
        CafeTable.FloorStatus.DEPARTURE_REQUESTED,
        CafeTable.FloorStatus.CLEANING,
    },
    CafeTable.FloorStatus.DEPARTURE_REQUESTED: {
        CafeTable.FloorStatus.CLEANING,
    },
    CafeTable.FloorStatus.CLEANING: {
        CafeTable.FloorStatus.AVAILABLE,
    },
}


def get_reservation_protection_minutes() -> int:
    """Configurable pre-reservation protection window (default 75 minutes, not a walk-in deadline)."""
    try:
        val = int(getattr(settings, "CAFE_RESERVATION_PROTECTION_MINUTES", 75))
        return max(15, val)
    except (TypeError, ValueError):
        return 75


def has_upcoming_booking_conflict(table: CafeTable, now=None) -> bool:
    """Return True if a confirmed/pending reservation or full-lounge event falls within the protection window."""
    now = now or timezone.localtime()
    protection_mins = get_reservation_protection_minutes()
    window_end = now + timedelta(minutes=protection_mins)
    today = now.date()
    dates_to_check = {today, window_end.date()}

    # Check active full-lounge events
    events = EventBooking.objects.filter(
        event_date__in=dates_to_check,
        booking_status__in=[EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED],
    ).select_related("package")
    for ev in events:
        ev_start = timezone.make_aware(datetime.combine(ev.event_date, ev.start_time), now.tzinfo)
        ev_end = timezone.make_aware(datetime.combine(ev.event_date, ev.end_time), now.tzinfo) + timedelta(
            minutes=BOOKING_BUFFER_MINUTES
        )
        if ev_start <= window_end and ev_end >= now:
            if ev.package.is_full_lounge or ev.table_id == table.id:
                return True

    # Check table reservations
    reservations = Reservation.objects.filter(
        table=table,
        reservation_date__in=dates_to_check,
        status__in=[Reservation.Status.PENDING, Reservation.Status.CONFIRMED],
    )
    for res in reservations:
        res_start = timezone.make_aware(datetime.combine(res.reservation_date, res.start_time), now.tzinfo)
        res_end = timezone.make_aware(datetime.combine(res.reservation_date, res.end_time), now.tzinfo) + timedelta(
            minutes=BOOKING_BUFFER_MINUTES
        )
        if res_start <= window_end and res_end >= now:
            return True

    return False


def _validate_table_transition(table: CafeTable, next_status: str) -> None:
    if table.floor_status == next_status:
        return
    allowed = ALLOWED_TABLE_TRANSITIONS.get(table.floor_status, set())
    if next_status not in allowed:
        raise ValidationError(
            f"Invalid table status transition from {table.floor_status} to {next_status}."
        )


def _validate_session_transition(session: DiningSession, next_status: str) -> None:
    if session.status == next_status:
        return
    allowed = ALLOWED_SESSION_TRANSITIONS.get(session.status, set())
    if next_status not in allowed:
        raise ValidationError(
            f"Invalid dining session transition from {session.status} to {next_status}."
        )


@transaction.atomic
def reconcile_expired_holds(table: CafeTable = None) -> int:
    """Expire stale unpaid 5-minute HOLD sessions; keep paid holds HELD awaiting physical check-in."""
    now = timezone.now()
    qs = DiningSession.objects.select_for_update().filter(
        status=DiningSession.Status.HOLD,
        hold_expires_at__lte=now,
    )
    if table is not None:
        qs = qs.filter(table=table)

    reconciled = 0
    for session in qs.select_related("table"):
        locked_table = CafeTable.objects.select_for_update().get(pk=session.table_id)
        has_paid_order = Payment.objects.filter(
            order__dining_session=session,
            payment_status=Payment.Status.PAID,
        ).exists()
        if has_paid_order:
            # Separate payment from physical seating: keep HELD awaiting QR+PIN or staff Check In
            session.held_by_payment = True
            session.hold_expires_at = now + timedelta(minutes=PAID_HOLD_ARRIVAL_MINUTES)
            session.save(update_fields=["held_by_payment", "hold_expires_at"])
            if locked_table.floor_status != CafeTable.FloorStatus.HELD:
                locked_table.floor_status = CafeTable.FloorStatus.HELD
                locked_table.save(update_fields=["floor_status"])
        else:
            session.status = DiningSession.Status.EXPIRED
            session.closed_at = now
            session.save()
            if locked_table.floor_status == CafeTable.FloorStatus.HELD:
                locked_table.floor_status = CafeTable.FloorStatus.AVAILABLE
                locked_table.save(update_fields=["floor_status"])
        reconciled += 1
    return reconciled


@transaction.atomic
def release_customer_hold(session_id: int, customer) -> bool:
    """Release an unpaid HOLD session owned by `customer` so they can change table or cancel."""
    session = DiningSession.objects.select_for_update().select_related("table").filter(
        pk=session_id,
        customer=customer,
        status=DiningSession.Status.HOLD,
    ).first()
    if not session:
        return False

    locked_table = CafeTable.objects.select_for_update().get(pk=session.table_id)
    has_paid_order = Payment.objects.filter(
        order__dining_session=session,
        payment_status=Payment.Status.PAID,
    ).exists()
    if has_paid_order:
        session.held_by_payment = True
        session.save(update_fields=["held_by_payment"])
        return False

    session.status = DiningSession.Status.EXPIRED
    session.closed_at = timezone.now()
    session.save()
    if locked_table.floor_status == CafeTable.FloorStatus.HELD:
        locked_table.floor_status = CafeTable.FloorStatus.AVAILABLE
        locked_table.save(update_fields=["floor_status"])
    return True


@transaction.atomic
def create_table_hold(
    table_id: int,
    guest_count: int,
    customer=None,
    assigned_by=None,
    hold_minutes: int = CHECKOUT_HOLD_MINUTES,
):
    """Atomically lock CafeTable and issue a 5-minute checkout HOLD + 6-digit HMAC PIN."""
    locked_table = CafeTable.objects.select_for_update().filter(pk=table_id, is_active=True).first()
    if not locked_table:
        raise ValidationError("Selected table is unavailable or inactive.")
    reconcile_expired_holds(table=locked_table)
    locked_table.refresh_from_db()

    if locked_table.floor_status != CafeTable.FloorStatus.AVAILABLE:
        raise ValidationError(f"{locked_table.table_label} is currently {locked_table.floor_status.lower()}.")
    if has_upcoming_booking_conflict(locked_table):
        raise ValidationError(f"{locked_table.table_label} is protected for an upcoming reservation or event.")

    session = DiningSession(
        session_code=f"SES-{secrets.token_hex(4).upper()}",
        table=locked_table,
        customer=customer,
        guest_count=guest_count,
        status=DiningSession.Status.HOLD,
        hold_expires_at=timezone.now() + timedelta(minutes=hold_minutes),
        assigned_by=assigned_by,
    )
    raw_pin = session.issue_pin(save=False)
    session.save()

    _validate_table_transition(locked_table, CafeTable.FloorStatus.HELD)
    locked_table.floor_status = CafeTable.FloorStatus.HELD
    locked_table.save(update_fields=["floor_status"])
    return session, raw_pin


@transaction.atomic
def activate_walkin_session(
    table_id: int,
    guest_count: int,
    customer=None,
    assigned_by=None,
    reservation=None,
):
    """Atomically seat a walk-in or reservation party with no fixed walk-in time limit."""
    locked_table = CafeTable.objects.select_for_update().filter(pk=table_id, is_active=True).first()
    if not locked_table:
        raise ValidationError("Selected table is unavailable or inactive.")
    reconcile_expired_holds(table=locked_table)
    locked_table.refresh_from_db()

    if locked_table.floor_status not in (CafeTable.FloorStatus.AVAILABLE, CafeTable.FloorStatus.RESERVED):
        raise ValidationError(f"{locked_table.table_label} is currently {locked_table.floor_status.lower()}.")
    if reservation is None and has_upcoming_booking_conflict(locked_table):
        raise ValidationError(f"{locked_table.table_label} is protected for an upcoming reservation or event.")

    now = timezone.now()
    session = DiningSession(
        session_code=f"SES-{secrets.token_hex(4).upper()}",
        table=locked_table,
        customer=customer,
        reservation=reservation,
        guest_count=guest_count,
        status=DiningSession.Status.ACTIVE,
        hold_expires_at=None,
        checked_in_at=now,
        assigned_by=assigned_by,
    )
    raw_pin = session.issue_pin(save=False)
    session.save()

    _validate_table_transition(locked_table, CafeTable.FloorStatus.OCCUPIED)
    locked_table.floor_status = CafeTable.FloorStatus.OCCUPIED
    locked_table.save(update_fields=["floor_status"])
    log_floor_activity(
        locked_table,
        "SEATED",
        f"Seated {guest_count} guest(s) on {locked_table.table_label} ({session.session_code}).",
        dining_session=session,
        actor=assigned_by,
    )
    return session, raw_pin


@transaction.atomic
def check_in_session(table_id: int, staff_user):
    """Staff Check In for a HELD session awaiting physical arrival."""
    locked_table = CafeTable.objects.select_for_update().get(pk=table_id)
    session = DiningSession.objects.select_for_update().filter(
        table=locked_table,
        status=DiningSession.Status.HOLD,
    ).first()
    if not session:
        raise ValidationError(f"{locked_table.table_label} does not have a held session awaiting check-in.")

    now = timezone.now()
    _validate_session_transition(session, DiningSession.Status.ACTIVE)
    _validate_table_transition(locked_table, CafeTable.FloorStatus.OCCUPIED)
    session.status = DiningSession.Status.ACTIVE
    session.hold_expires_at = None
    session.held_by_payment = False
    session.checked_in_at = now
    session.save()

    locked_table.floor_status = CafeTable.FloorStatus.OCCUPIED
    locked_table.save(update_fields=["floor_status"])
    log_floor_activity(
        locked_table,
        "CHECKED_IN",
        f"Checked in held session {session.session_code} ({session.guest_count} guests).",
        dining_session=session,
        actor=staff_user,
    )
    return session


@transaction.atomic
def check_in_reservation(reservation_id: int, staff_user, table_id: int = None):
    """Link an existing reservation to an active DiningSession upon guest arrival."""
    res = Reservation.objects.select_for_update().select_related("table", "customer").get(pk=reservation_id)
    if res.status not in (Reservation.Status.CONFIRMED, Reservation.Status.PENDING):
        raise ValidationError(f"Reservation {res.reservation_code} is {res.status.lower()} and cannot be checked in.")
    existing = DiningSession.objects.filter(
        reservation=res,
        status__in=DiningSession.LIVE_STATUSES,
    ).first()
    if existing:
        raise ValidationError(f"Reservation {res.reservation_code} is already checked in on {existing.table.table_label}.")

    target_table_id = table_id or res.table_id
    if not target_table_id:
        fit = recommend_smallest_fit_table(res.guest_count)
        if not fit:
            raise ValidationError("No suitable available table found for this reservation.")
        target_table_id = fit.id

    session, raw_pin = activate_walkin_session(
        table_id=target_table_id,
        guest_count=res.guest_count,
        customer=res.customer,
        assigned_by=staff_user,
        reservation=res,
    )
    if res.status == Reservation.Status.PENDING:
        res.status = Reservation.Status.CONFIRMED
        res.save(update_fields=["status", "updated_at"])
    log_floor_activity(
        session.table,
        "RESERVATION_CHECKED_IN",
        f"Checked in reservation {res.reservation_code} ({res.guest_count} guests) at {session.table.table_label}.",
        dining_session=session,
        actor=staff_user,
    )
    return res, session, raw_pin


@transaction.atomic
def request_departure(session_id: int, customer=None):
    """Transition an ACTIVE session and table to DEPARTURE_REQUESTED (never auto-releases)."""
    session = DiningSession.objects.select_for_update().select_related("table").get(pk=session_id)
    locked_table = CafeTable.objects.select_for_update().get(pk=session.table_id)
    _validate_session_transition(session, DiningSession.Status.DEPARTURE_REQUESTED)
    _validate_table_transition(locked_table, CafeTable.FloorStatus.DEPARTURE_REQUESTED)

    session.status = DiningSession.Status.DEPARTURE_REQUESTED
    session.departure_requested_at = timezone.now()
    session.save()

    locked_table.floor_status = CafeTable.FloorStatus.DEPARTURE_REQUESTED
    locked_table.save(update_fields=["floor_status"])

    TableServiceRequest.objects.create(
        dining_session=session,
        table=locked_table,
        customer=customer or session.customer,
        request_type=TableServiceRequest.RequestType.DEPARTURE,
        note="Customer requested departure.",
    )
    return session


@transaction.atomic
def release_table_to_cleaning(session_id: int, staff_user, force_exception: bool = False):
    """Staff-controlled release of an occupied/departing table into CLEANING."""
    session = DiningSession.objects.select_for_update().select_related("table").get(pk=session_id)
    locked_table = CafeTable.objects.select_for_update().get(pk=session.table_id)
    _validate_session_transition(session, DiningSession.Status.CLOSED)
    _validate_table_transition(locked_table, CafeTable.FloorStatus.CLEANING)

    # Validate ALL outstanding bills (both cash and online) before normal closure
    unresolved = (
        Payment.objects.filter(
            order__dining_session=session,
            payment_status__in=(Payment.Status.PENDING, Payment.Status.FAILED),
            order__total_amount__gt=0,
        )
        .exclude(order__order_status=Order.Status.CANCELLED)
        .select_related("order")
        .first()
    )
    if unresolved and not force_exception:
        kind = "cash" if unresolved.payment_method == Payment.Method.CASH else "online"
        raise ValidationError(
            f"Cannot close {locked_table.table_label}: order {unresolved.order.order_number} has an unpaid {kind} payment."
        )

    now = timezone.now()
    session.status = DiningSession.Status.CLOSED
    session.closed_at = now
    session.save()

    TableServiceRequest.objects.filter(
        dining_session=session,
        status__in=[TableServiceRequest.Status.OPEN, TableServiceRequest.Status.ACKNOWLEDGED],
    ).update(status=TableServiceRequest.Status.RESOLVED, handled_by=staff_user, resolved_at=now)

    locked_table.floor_status = CafeTable.FloorStatus.CLEANING
    locked_table.save(update_fields=["floor_status"])
    log_floor_activity(
        locked_table,
        "EXCEPTION_OVERRIDE" if (unresolved and force_exception) else "RELEASED",
        (
            f"Supervisor exception release with unpaid order {unresolved.order.order_number}."
            if (unresolved and force_exception)
            else f"Released {locked_table.table_label} ({session.session_code}) to cleaning."
        ),
        dining_session=session,
        actor=staff_user,
    )
    return locked_table


@transaction.atomic
def expire_stale_waitlist_offers(now=None) -> int:
    """Expire NOTIFIED waitlist offers whose 5-minute acceptance window has elapsed."""
    now = now or timezone.now()
    return WaitlistEntry.objects.filter(
        status=WaitlistEntry.Status.NOTIFIED,
        expires_at__lte=now,
    ).update(status=WaitlistEntry.Status.EXPIRED)


@transaction.atomic
def confirm_table_cleaned(table_id: int, staff_user):
    """Staff confirmation required to move a CLEANING table back to AVAILABLE and auto-offer waitlist."""
    locked_table = CafeTable.objects.select_for_update().get(pk=table_id)
    _validate_table_transition(locked_table, CafeTable.FloorStatus.AVAILABLE)
    locked_table.floor_status = CafeTable.FloorStatus.AVAILABLE
    locked_table.save(update_fields=["floor_status"])
    log_floor_activity(
        locked_table,
        "CLEANED",
        f"Marked {locked_table.table_label} clean and available.",
        actor=staff_user,
    )

    now = timezone.now()
    expire_stale_waitlist_offers(now=now)

    offered_entry = None
    if not has_upcoming_booking_conflict(locked_table):
        candidate = (
            WaitlistEntry.objects.select_for_update()
            .select_related("customer__user")
            .filter(
                status=WaitlistEntry.Status.WAITING,
                party_size__lte=locked_table.capacity,
            )
            .order_by("created_at", "id")
            .first()
        )
        if candidate:
            candidate.status = WaitlistEntry.Status.NOTIFIED
            candidate.assigned_table = locked_table
            candidate.notified_at = now
            candidate.expires_at = now + timedelta(minutes=WAITLIST_OFFER_MINUTES)
            candidate.save(update_fields=["status", "assigned_table", "notified_at", "expires_at"])
            offered_entry = candidate
            if candidate.customer_id and candidate.customer.user_id:
                Notification.objects.create(
                    recipient=candidate.customer.user,
                    notification_type=Notification.Type.SYSTEM,
                    title=f"{locked_table.table_label} Available",
                    message=(
                        f"{locked_table.table_label} ({locked_table.capacity} seats) is ready for your party of "
                        f"{candidate.party_size}. Please check in within {WAITLIST_OFFER_MINUTES} minutes."
                    ),
                    related_object_id=candidate.waitlist_code,
                    dedupe_key=f"wl_offer_{candidate.id}_{locked_table.id}_{int(now.timestamp())}",
                )
            log_floor_activity(
                locked_table,
                "WAITLIST_OFFERED",
                f"Suggested {locked_table.table_label} to {candidate.guest_name} ({candidate.party_size}p, 5m window).",
                actor=staff_user,
            )

    return locked_table, offered_entry


@transaction.atomic
def transfer_table_session(from_table_id: int, to_table_id: int, staff_user):
    """Atomically transfer a live dining session and its orders to another eligible available table."""
    if from_table_id == to_table_id:
        raise ValidationError("Source and target tables must be different.")

    first_id, second_id = sorted([from_table_id, to_table_id])
    first_tbl = CafeTable.objects.select_for_update().get(pk=first_id)
    second_tbl = CafeTable.objects.select_for_update().get(pk=second_id)
    from_tbl = first_tbl if first_tbl.id == from_table_id else second_tbl
    to_tbl = second_tbl if second_tbl.id == to_table_id else first_tbl

    reconcile_expired_holds(table=to_tbl)
    to_tbl.refresh_from_db()

    session = DiningSession.objects.select_for_update().filter(
        table=from_tbl,
        status__in=[DiningSession.Status.ACTIVE, DiningSession.Status.DEPARTURE_REQUESTED],
    ).first()
    if not session:
        raise ValidationError(f"{from_tbl.table_label} does not have an active dining session to transfer.")
    if not to_tbl.is_active or to_tbl.floor_status != CafeTable.FloorStatus.AVAILABLE:
        raise ValidationError(f"{to_tbl.table_label} is currently {to_tbl.floor_status.lower()}.")
    if to_tbl.capacity < session.guest_count:
        raise ValidationError(
            f"{to_tbl.table_label} ({to_tbl.capacity} seats) cannot accommodate {session.guest_count} guests."
        )
    if has_upcoming_booking_conflict(to_tbl):
        raise ValidationError(f"{to_tbl.table_label} is protected for an upcoming reservation or event.")

    session.table = to_tbl
    session.active_table_lock_id = to_tbl.id
    session.save()

    Order.objects.filter(dining_session=session).exclude(order_status=Order.Status.CANCELLED).update(table=to_tbl)
    TableServiceRequest.objects.filter(
        dining_session=session,
        status__in=[TableServiceRequest.Status.OPEN, TableServiceRequest.Status.ACKNOWLEDGED],
    ).update(table=to_tbl)

    from_tbl.floor_status = CafeTable.FloorStatus.CLEANING
    from_tbl.save(update_fields=["floor_status"])
    to_tbl.floor_status = (
        CafeTable.FloorStatus.DEPARTURE_REQUESTED
        if session.status == DiningSession.Status.DEPARTURE_REQUESTED
        else CafeTable.FloorStatus.OCCUPIED
    )
    to_tbl.save(update_fields=["floor_status"])

    log_floor_activity(
        to_tbl,
        "TRANSFERRED",
        f"Transferred {session.session_code} ({session.guest_count}p) from {from_tbl.table_label} to {to_tbl.table_label}.",
        dining_session=session,
        actor=staff_user,
    )
    return session, from_tbl, to_tbl


@transaction.atomic
def regenerate_session_qr_token(table_id: int, staff_user=None):
    """Rotate the dynamic session QR token for a live table session (invalidates prior session QR)."""
    locked_table = CafeTable.objects.select_for_update().get(pk=table_id)
    session = DiningSession.objects.select_for_update().filter(
        table=locked_table,
        status__in=DiningSession.LIVE_STATUSES,
    ).first()
    if not session:
        raise ValidationError(f"No live dining session exists for {locked_table.table_label}.")
    session.session_qr_token = secrets.token_urlsafe(24)
    session.save(update_fields=["session_qr_token"])
    if staff_user:
        log_floor_activity(
            locked_table,
            "QR_ROTATED",
            f"Rotated dynamic session QR for {locked_table.table_label} ({session.session_code}).",
            dining_session=session,
            actor=staff_user,
        )
    return session


@transaction.atomic
def join_session_via_qr_token(session_qr: str, customer=None):
    """Verify dynamic session QR token (PIN-free) and authorize customer to the live DiningSession."""
    token = (session_qr or "").strip()
    if not token:
        raise ValidationError("Missing dining session QR token.")

    session = (
        DiningSession.objects.select_for_update()
        .select_related("table")
        .filter(session_qr_token=token, status__in=DiningSession.LIVE_STATUSES)
        .first()
    )
    if not session:
        raise ValidationError("This dining session QR code is invalid or has expired.")

    table = CafeTable.objects.select_for_update().get(pk=session.table_id)
    reconcile_expired_holds(table=table)
    session.refresh_from_db()
    if session.status not in DiningSession.LIVE_STATUSES:
        raise ValidationError("This dining session has expired.")

    if session.status == DiningSession.Status.HOLD:
        if session.customer_id is not None and (customer is None or session.customer_id != customer.id):
            raise PermissionError("This table is currently held by another customer.")
        session.status = DiningSession.Status.ACTIVE
        session.hold_expires_at = None
        session.held_by_payment = False
        session.checked_in_at = session.checked_in_at or timezone.now()
        if customer is not None and session.customer is None:
            session.customer = customer
        session.save()
        table.floor_status = CafeTable.FloorStatus.OCCUPIED
        table.save(update_fields=["floor_status"])
        log_floor_activity(
            table,
            "CHECKED_IN",
            f"Customer checked in via session QR ({session.session_code}).",
            dining_session=session,
            actor=customer.user if customer else None,
        )
    else:
        if customer is not None and session.customer is None:
            session.customer = customer
            session.save(update_fields=["customer"])
        log_floor_activity(
            table,
            "SESSION_JOINED",
            f"Customer joined {table.table_label} via session QR ({session.session_code}).",
            dining_session=session,
            actor=customer.user if customer else None,
        )
    return session


@transaction.atomic
def regenerate_session_pin(table_id: int):
    """Securely regenerate a 6-digit HMAC PIN for a live table session, returning plaintext once."""
    locked_table = CafeTable.objects.select_for_update().get(pk=table_id)
    session = DiningSession.objects.select_for_update().filter(
        table=locked_table,
        status__in=DiningSession.LIVE_STATUSES,
    ).first()
    if not session:
        raise ValidationError(f"No live dining session exists for {locked_table.table_label}.")
    raw_pin = session.issue_pin(save=True)
    return session, raw_pin


@transaction.atomic
def recommend_smallest_fit_table(guest_count: int):
    """Return the smallest-fit active AVAILABLE table without upcoming booking conflicts."""
    reconcile_expired_holds()
    candidates = CafeTable.objects.filter(
        is_active=True,
        floor_status=CafeTable.FloorStatus.AVAILABLE,
        capacity__gte=guest_count,
    ).order_by("capacity", "id")
    for tbl in candidates:
        if not has_upcoming_booking_conflict(tbl):
            return tbl
    return None


@transaction.atomic
def join_table_via_qr_and_pin(qr_token: str, raw_pin: str, customer=None):
    """Verify QR token + 6-digit HMAC PIN and return the authorized live DiningSession."""
    table = CafeTable.objects.select_for_update().filter(qr_token=qr_token, is_active=True).first()
    if not table:
        raise ValidationError("Invalid or inactive table QR code.")
    reconcile_expired_holds(table=table)
    session = DiningSession.objects.select_for_update().filter(
        table=table,
        status__in=DiningSession.LIVE_STATUSES,
    ).first()
    if not session:
        raise ValidationError(f"{table.table_label} does not have an active dining session.")
    if session.status == DiningSession.Status.HOLD:
        if session.customer_id is not None and (customer is None or session.customer_id != customer.id):
            raise PermissionError("This table is currently held by another customer.")
    if not session.verify_pin(raw_pin):
        raise ValidationError("Invalid 6-digit dining PIN.")
    if session.status == DiningSession.Status.HOLD:
        # Joining via physical table QR + PIN by the holding customer activates the held session
        session.status = DiningSession.Status.ACTIVE
        session.hold_expires_at = None
        session.held_by_payment = False
        session.checked_in_at = timezone.now()
        if customer is not None and session.customer is None:
            session.customer = customer
        session.save()
        table.floor_status = CafeTable.FloorStatus.OCCUPIED
        table.save(update_fields=["floor_status"])
        log_floor_activity(
            table,
            "CHECKED_IN",
            f"Customer checked in via QR + PIN ({session.session_code}).",
            dining_session=session,
            actor=customer.user if customer else None,
        )
    elif customer is not None and session.customer is None:
        session.customer = customer
        session.save(update_fields=["customer"])
    return session


@transaction.atomic
def reconcile_session_after_paid_order(order):
    """Handle late Razorpay captures after hold expiry without ever stealing an occupied table."""
    if not order.dining_session_id:
        return {"table_reassignment_required": False}
    session = DiningSession.objects.select_for_update().select_related("table").get(pk=order.dining_session_id)
    if session.status != DiningSession.Status.EXPIRED:
        return {"table_reassignment_required": False}

    locked_table = CafeTable.objects.select_for_update().get(pk=session.table_id)
    has_other_live = DiningSession.objects.filter(
        table=locked_table,
        status__in=DiningSession.LIVE_STATUSES,
    ).exclude(pk=session.pk).exists()
    if (
        not has_other_live
        and locked_table.floor_status == CafeTable.FloorStatus.AVAILABLE
        and not has_upcoming_booking_conflict(locked_table)
    ):
        session.status = DiningSession.Status.HOLD
        session.hold_expires_at = timezone.now() + timedelta(minutes=CHECKOUT_HOLD_MINUTES)
        session.closed_at = None
        session.save()
        locked_table.floor_status = CafeTable.FloorStatus.HELD
        locked_table.save(update_fields=["floor_status"])
        return {"table_reassignment_required": False, "hold_restored": True}

    return {"table_reassignment_required": True, "hold_restored": False}


@transaction.atomic
def reconcile_existing_active_orders_and_tables():
    """Reconcile any in-progress PREPARING/READY dine-in orders on AVAILABLE tables into OCCUPIED sessions."""
    reconciled = []
    active_orders = (
        Order.objects.select_for_update()
        .select_related("table", "customer")
        .filter(
            service_type=Order.ServiceType.DINE_IN,
            order_status__in=[Order.Status.PREPARING, Order.Status.READY],
            table__isnull=False,
            dining_session__isnull=True,
        )
        .order_by("created_at")
    )
    for ord_obj in active_orders:
        locked_table = CafeTable.objects.select_for_update().get(pk=ord_obj.table_id)
        existing_live = DiningSession.objects.select_for_update().filter(
            table=locked_table,
            status__in=DiningSession.LIVE_STATUSES,
        ).first()
        if existing_live:
            ord_obj.dining_session = existing_live
            ord_obj.save(update_fields=["dining_session"])
            reconciled.append((ord_obj.order_number, locked_table.table_label, existing_live.session_code))
            continue

        session = DiningSession(
            session_code=f"SES-{secrets.token_hex(4).upper()}",
            table=locked_table,
            customer=ord_obj.customer,
            guest_count=min(locked_table.capacity, max(1, locked_table.capacity)),
            status=DiningSession.Status.ACTIVE,
            hold_expires_at=None,
        )
        session.issue_pin(save=False)
        session.save()
        locked_table.floor_status = CafeTable.FloorStatus.OCCUPIED
        locked_table.save(update_fields=["floor_status"])
        ord_obj.dining_session = session
        ord_obj.save(update_fields=["dining_session"])
        reconciled.append((ord_obj.order_number, locked_table.table_label, session.session_code))
    return reconciled


@transaction.atomic
def seat_waitlist_entry(waitlist_id: int, table_id: int, staff_user):
    """Seat a WAITING/NOTIFIED waitlist entry onto an eligible available table atomically."""
    entry = WaitlistEntry.objects.select_for_update().get(pk=waitlist_id)
    if entry.status not in (WaitlistEntry.Status.WAITING, WaitlistEntry.Status.NOTIFIED):
        raise ValidationError(f"Waitlist entry {entry.waitlist_code} is already {entry.status.lower()}.")
    session, raw_pin = activate_walkin_session(
        table_id=table_id,
        guest_count=entry.party_size,
        customer=entry.customer,
        assigned_by=staff_user,
    )
    entry.status = WaitlistEntry.Status.SEATED
    entry.assigned_table = session.table
    entry.save(update_fields=["status", "assigned_table"])
    return entry, session, raw_pin
