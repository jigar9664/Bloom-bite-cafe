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
    Payment,
    Reservation,
    TableServiceRequest,
)

CHECKOUT_HOLD_MINUTES = 5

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
    """Expire stale 5-minute HOLD sessions safely, promoting any hold that already has a PAID payment."""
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
            session.status = DiningSession.Status.ACTIVE
            session.hold_expires_at = None
            session.save()
            locked_table.floor_status = CafeTable.FloorStatus.OCCUPIED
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

    session = DiningSession(
        session_code=f"SES-{secrets.token_hex(4).upper()}",
        table=locked_table,
        customer=customer,
        reservation=reservation,
        guest_count=guest_count,
        status=DiningSession.Status.ACTIVE,
        hold_expires_at=None,
        assigned_by=assigned_by,
    )
    raw_pin = session.issue_pin(save=False)
    session.save()

    _validate_table_transition(locked_table, CafeTable.FloorStatus.OCCUPIED)
    locked_table.floor_status = CafeTable.FloorStatus.OCCUPIED
    locked_table.save(update_fields=["floor_status"])
    return session, raw_pin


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
def release_table_to_cleaning(session_id: int, staff_user):
    """Staff-controlled release of an occupied/departing table into CLEANING."""
    session = DiningSession.objects.select_for_update().select_related("table").get(pk=session_id)
    locked_table = CafeTable.objects.select_for_update().get(pk=session.table_id)
    _validate_session_transition(session, DiningSession.Status.CLOSED)
    _validate_table_transition(locked_table, CafeTable.FloorStatus.CLEANING)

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
    return locked_table


@transaction.atomic
def confirm_table_cleaned(table_id: int, staff_user):
    """Staff confirmation required to move a CLEANING table back to AVAILABLE."""
    locked_table = CafeTable.objects.select_for_update().get(pk=table_id)
    _validate_table_transition(locked_table, CafeTable.FloorStatus.AVAILABLE)
    locked_table.floor_status = CafeTable.FloorStatus.AVAILABLE
    locked_table.save(update_fields=["floor_status"])
    return locked_table
