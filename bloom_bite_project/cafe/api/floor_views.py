"""Phase 18C: Floor management, QR/PIN dining sessions, service requests, waitlist, and staff APIs."""

from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

User = get_user_model()

from cafe.floor_state import (
    activate_walkin_session,
    check_in_reservation,
    check_in_session,
    confirm_table_cleaned,
    create_table_hold,
    expire_stale_waitlist_offers,
    get_reservation_protection_minutes,
    get_upcoming_table_warnings,
    has_upcoming_booking_conflict,
    join_session_via_qr_token,
    log_floor_activity,
    reconcile_expired_holds,
    recommend_smallest_fit_table,
    regenerate_session_pin,
    regenerate_session_qr_token,
    release_customer_hold,
    release_table_to_cleaning,
    request_departure,
    seat_waitlist_entry,
    transfer_table_session,
    join_table_via_qr_and_pin,
)
from cafe.models import (
    BOOKING_BUFFER_MINUTES,
    CafeTable,
    DiningSession,
    EventBooking,
    FloorActivityLog,
    Notification,
    Order,
    Payment,
    Reservation,
    StaffMember,
    TableServiceRequest,
    WaitlistEntry,
)

STAFF_ROLE_CAPABILITIES = {
    StaffMember.Role.HOST: {"seat", "reservations", "waitlist", "clean", "check_in", "pos"},
    StaffMember.Role.WAITER: {"seat", "requests", "orders", "clean", "check_in", "transfer", "pos"},
    StaffMember.Role.RUNNER: {"requests", "orders", "clean"},
    StaffMember.Role.SUPERVISOR: {
        "seat",
        "reservations",
        "requests",
        "orders",
        "waitlist",
        "clean",
        "check_in",
        "transfer",
        "exception",
        "pos",
    },
}


def _get_staff_capabilities(user) -> tuple[str, set[str]]:
    if hasattr(user, "admin_profile") and user.admin_profile.is_active:
        return "ADMIN", set(STAFF_ROLE_CAPABILITIES[StaffMember.Role.SUPERVISOR])
    if hasattr(user, "staff_profile") and user.staff_profile.is_active:
        role = user.staff_profile.role
        return role, set(STAFF_ROLE_CAPABILITIES.get(role, set()))
    return "NONE", set()


def _require_staff_capability(request, capability: str) -> None:
    role, caps = _get_staff_capabilities(request.user)
    if capability not in caps:
        raise PermissionDenied(f"Role '{role}' does not have permission for '{capability}'.")

from .menu_views import ConflictError
from .notifications import create_notification_once
from .permissions import IsCafeAdmin, IsCafeStaff, IsCustomer
from .serializers import NotificationSerializer
from .throttles import AvailabilityRateThrottle, PinVerifyRateThrottle


def _notify_active_staff(notification_type: str, title: str, message: str, related_object_id: str, dedupe_prefix: str):
    staff_users = StaffMember.objects.select_related("user").filter(
        is_active=True, user__is_active=True, user__is_staff=False, user__is_superuser=False
    )
    for st in staff_users:
        create_notification_once(
            recipient=st.user,
            notification_type=notification_type,
            title=title,
            message=message,
            related_object_id=related_object_id,
            dedupe_key=f"{dedupe_prefix}_stf_{st.user_id}",
        )


def _authorize_session_in_cookie(request, session_id: int) -> None:
    auth_ids = list(request.session.get("authorized_dining_sessions") or [])
    if session_id not in auth_ids:
        auth_ids.append(session_id)
        request.session["authorized_dining_sessions"] = auth_ids[-20:]
        request.session.modified = True


def _get_authorized_live_session(request, customer, session_id=None):
    auth_ids = list(request.session.get("authorized_dining_sessions") or [])
    qs = DiningSession.objects.select_related("table").filter(status__in=DiningSession.LIVE_STATUSES)
    if session_id is not None:
        session = qs.filter(pk=session_id).first()
        if not session:
            return None
        if session.customer_id == customer.id or session.id in auth_ids:
            return session
        return None
    # Prefer owned live session or most recently authorized live session
    owned = qs.filter(customer=customer).order_by("-started_at").first()
    if owned:
        return owned
    if auth_ids:
        return qs.filter(pk__in=auth_ids).order_by("-started_at").first()
    return None


def _serialize_session_summary(session: DiningSession, include_orders: bool = False, include_bill: bool = False, viewer_customer=None) -> dict:
    data = {
        "id": session.id,
        "session_code": session.session_code,
        "table_id": session.table_id,
        "table_label": session.table.table_label,
        "table_capacity": session.table.capacity,
        "guest_count": session.guest_count,
        "status": session.status,
        "session_qr_token": session.session_qr_token,
        "held_by_payment": session.held_by_payment,
        "hold_expires_at": session.hold_expires_at.isoformat() if session.hold_expires_at else None,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "checked_in_at": session.checked_in_at.isoformat() if session.checked_in_at else None,
        "departure_requested_at": (
            session.departure_requested_at.isoformat() if session.departure_requested_at else None
        ),
    }
    if include_bill:
        session_orders = (
            session.orders.exclude(order_status=Order.Status.CANCELLED)
            .prefetch_related("payments")
        )
        total_amount = sum((o.total_amount for o in session_orders), start=0)
        paid_amount = 0
        unpaid_amount = 0
        order_count = 0
        for o in session_orders:
            order_count += 1
            pays = list(o.payments.all())
            if o.total_amount <= 0 or any(p.payment_status == Payment.Status.PAID for p in pays):
                paid_amount += o.total_amount
            else:
                unpaid_amount += o.total_amount
        data["bill_summary"] = {
            "order_count": order_count,
            "total_amount": f"{total_amount:.2f}",
            "paid_amount": f"{paid_amount:.2f}",
            "unpaid_amount": f"{unpaid_amount:.2f}",
        }
    if include_orders:
        orders = session.orders.select_related("table").prefetch_related("items", "payments")
        if viewer_customer is not None:
            orders = orders.filter(customer=viewer_customer)
        orders = orders.order_by("-created_at")
        data["orders"] = [
            {
                "id": o.id,
                "order_number": o.order_number,
                "order_status": o.order_status,
                "total_amount": f"{o.total_amount:.2f}",
                "created_at": o.created_at.isoformat(),
                "items": [
                    {
                        "name": it.item_name_snapshot,
                        "quantity": it.quantity,
                        "line_total": f"{it.line_total:.2f}",
                    }
                    for it in o.items.all()
                ],
            }
            for o in orders
        ]
    return data


def _upcoming_conflict_alerts():
    now = timezone.localtime()
    protection_mins = get_reservation_protection_minutes()
    window_end = now + timedelta(minutes=protection_mins)
    dates_to_check = {now.date(), window_end.date()}
    alerts = []

    reservations = (
        Reservation.objects.select_related("table", "customer")
        .filter(
            reservation_date__in=dates_to_check,
            status__in=[Reservation.Status.PENDING, Reservation.Status.CONFIRMED],
        )
        .order_by("reservation_date", "start_time")
    )
    for r in reservations:
        r_start = timezone.make_aware(datetime.combine(r.reservation_date, r.start_time), now.tzinfo)
        r_end = timezone.make_aware(datetime.combine(r.reservation_date, r.end_time), now.tzinfo) + timedelta(
            minutes=BOOKING_BUFFER_MINUTES
        )
        if r_start <= window_end and r_end >= now:
            alerts.append(
                {
                    "type": "RESERVATION",
                    "code": r.reservation_code,
                    "table_id": r.table_id,
                    "table_label": r.table.table_label if r.table_id else None,
                    "start_time": r.start_time.strftime("%H:%M"),
                    "guest_count": r.guest_count,
                    "status": r.status,
                }
            )

    events = (
        EventBooking.objects.select_related("package", "table")
        .filter(
            event_date__in=dates_to_check,
            booking_status__in=[EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED],
        )
        .order_by("event_date", "start_time")
    )
    for ev in events:
        e_start = timezone.make_aware(datetime.combine(ev.event_date, ev.start_time), now.tzinfo)
        e_end = timezone.make_aware(datetime.combine(ev.event_date, ev.end_time), now.tzinfo) + timedelta(
            minutes=BOOKING_BUFFER_MINUTES
        )
        if e_start <= window_end and e_end >= now:
            alerts.append(
                {
                    "type": "EVENT_BOOKING",
                    "code": ev.booking_code,
                    "table_id": ev.table_id,
                    "table_label": "Full Lounge" if ev.package.is_full_lounge else (ev.table.table_label if ev.table_id else None),
                    "is_full_lounge": ev.package.is_full_lounge,
                    "start_time": ev.start_time.strftime("%H:%M"),
                    "guest_count": ev.guest_count,
                    "status": ev.booking_status,
                }
            )
    return alerts


class PublicFloorAvailabilityView(APIView):
    """Live availability for all active cafe tables with smallest-fit recommendation."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "options"]

    def get_throttles(self):
        return [AvailabilityRateThrottle()]

    def get(self, request):
        try:
            guest_count = int(request.query_params.get("guest_count") or 1)
        except (TypeError, ValueError):
            return Response({"detail": "Invalid guest_count."}, status=status.HTTP_400_BAD_REQUEST)
        if guest_count < 1:
            return Response({"detail": "guest_count must be at least 1."}, status=status.HTTP_400_BAD_REQUEST)

        reconcile_expired_holds()
        tables = list(CafeTable.objects.filter(is_active=True).order_by("id"))
        recommended = recommend_smallest_fit_table(guest_count)
        rows = []
        for tbl in tables:
            conflict = has_upcoming_booking_conflict(tbl)
            is_selectable = (
                tbl.floor_status == CafeTable.FloorStatus.AVAILABLE
                and tbl.capacity >= guest_count
                and not conflict
            )
            rows.append(
                {
                    "id": tbl.id,
                    "table_label": tbl.table_label,
                    "capacity": tbl.capacity,
                    "floor_status": tbl.floor_status,
                    "has_upcoming_conflict": conflict,
                    "is_selectable": is_selectable,
                }
            )

        return Response(
            {
                "guest_count": guest_count,
                "reservation_protection_minutes": get_reservation_protection_minutes(),
                "recommended_table_id": recommended.id if recommended else None,
                "tables": rows,
            },
            status=status.HTTP_200_OK,
        )


class CustomerFloorHoldView(APIView):
    """Acquire an atomic 5-minute checkout hold on an available table (or smart recommendation)."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request):
        customer = request.user.customer_profile
        try:
            guest_count = int(request.data.get("guest_count") or 1)
        except (TypeError, ValueError):
            raise DRFValidationError({"guest_count": "Invalid guest_count."})
        if guest_count < 1:
            raise DRFValidationError({"guest_count": "guest_count must be at least 1."})

        table_id = request.data.get("table_id")
        if table_id:
            try:
                table_id = int(table_id)
            except (TypeError, ValueError):
                raise DRFValidationError({"table_id": "Invalid table_id."})
        else:
            rec = recommend_smallest_fit_table(guest_count)
            if not rec:
                raise ConflictError(
                    detail="All matching tables are currently occupied or protected. Please join the waiting list.",
                    code="no_table_available",
                )
            table_id = rec.id

        try:
            session, raw_pin = create_table_hold(
                table_id=table_id,
                guest_count=guest_count,
                customer=customer,
                assigned_by=request.user,
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="table_hold_conflict") from exc

        _authorize_session_in_cookie(request, session.id)
        payload = _serialize_session_summary(session)
        payload["dining_pin"] = raw_pin  # Issued once at hold creation; never stored plaintext
        return Response(payload, status=status.HTTP_201_CREATED)


class CustomerFloorHoldReleaseView(APIView):
    """Release an unpaid 5-minute HOLD session when the customer changes table or abandons checkout."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request):
        customer = request.user.customer_profile
        session_id = request.data.get("dining_session_id")
        if not session_id:
            return Response({"released": False}, status=status.HTTP_200_OK)
        try:
            session_id = int(session_id)
        except (TypeError, ValueError):
            raise DRFValidationError({"dining_session_id": "Invalid dining_session_id."})
        released = release_customer_hold(session_id=session_id, customer=customer)
        return Response({"released": released}, status=status.HTTP_200_OK)


class PublicTableIdentifyView(APIView):
    """Identify a table from its permanent QR code (signage only; never grants session authorization)."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "options"]

    def get(self, request):
        token = (request.query_params.get("table_qr") or "").strip()
        if not token:
            raise DRFValidationError({"table_qr": "table_qr query parameter is required."})
        table = CafeTable.objects.filter(qr_token=token, is_active=True).first()
        if not table:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)
        reconcile_expired_holds(table=table)
        table.refresh_from_db()
        return Response(
            {
                "id": table.id,
                "table_label": table.table_label,
                "capacity": table.capacity,
                "floor_status": table.floor_status,
            },
            status=status.HTTP_200_OK,
        )


class CustomerSessionJoinView(APIView):
    """PIN-free dining session authorization via dynamic session QR token."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        return [PinVerifyRateThrottle()]

    def post(self, request):
        session_qr = (request.data.get("session_qr") or "").strip()
        if not session_qr:
            raise DRFValidationError({"session_qr": "Dynamic session_qr token is required."})

        customer = request.user.customer_profile
        try:
            session = join_session_via_qr_token(session_qr=session_qr, customer=customer)
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        _authorize_session_in_cookie(request, session.id)
        return Response(_serialize_session_summary(session, include_orders=True, viewer_customer=customer), status=status.HTTP_200_OK)


class CustomerQrJoinView(APIView):
    """Verify table QR token + 6-digit HMAC PIN and authorize customer to the live session."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        return [PinVerifyRateThrottle()]

    def post(self, request):
        qr_token = (request.data.get("qr_token") or "").strip()
        pin = (request.data.get("pin") or "").strip()
        if not qr_token or not pin:
            raise DRFValidationError({"detail": "Both qr_token and 6-digit dining PIN are required."})

        customer = request.user.customer_profile
        try:
            session = join_table_via_qr_and_pin(qr_token=qr_token, raw_pin=pin, customer=customer)
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        _authorize_session_in_cookie(request, session.id)
        return Response(_serialize_session_summary(session, include_orders=True, viewer_customer=customer), status=status.HTTP_200_OK)


class CustomerMyTableView(APIView):
    """Retrieve the customer's authorized live dining session, linked orders, and service requests."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "options"]

    def get(self, request):
        reconcile_expired_holds()
        customer = request.user.customer_profile
        session = _get_authorized_live_session(request, customer)
        if not session:
            return Response({"active": False, "session": None, "service_requests": []}, status=status.HTTP_200_OK)

        reqs = list(
            session.service_requests.order_by("-created_at").values(
                "id", "request_type", "note", "status", "created_at", "resolved_at"
            )[:20]
        )
        return Response(
            {
                "active": True,
                "session": _serialize_session_summary(session, include_orders=True, viewer_customer=customer),
                "service_requests": reqs,
            },
            status=status.HTTP_200_OK,
        )


class CustomerTableServiceRequestView(APIView):
    """Create a Water, Staff Assistance, or Departure request on an authorized live session."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request):
        customer = request.user.customer_profile
        req_type = (request.data.get("request_type") or "").strip().upper()
        note = (request.data.get("note") or "").strip()[:255]
        if req_type not in (
            TableServiceRequest.RequestType.WATER,
            TableServiceRequest.RequestType.ASSISTANCE,
            TableServiceRequest.RequestType.DEPARTURE,
        ):
            raise DRFValidationError({"request_type": "Must be WATER, ASSISTANCE, or DEPARTURE."})

        session_id = request.data.get("dining_session_id")
        session = _get_authorized_live_session(request, customer, session_id=session_id)
        if not session:
            return Response(
                {"detail": "No active authorized dining session found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        with transaction.atomic():
            dup = TableServiceRequest.objects.select_for_update().filter(
                dining_session=session,
                request_type=req_type,
                status__in=[TableServiceRequest.Status.OPEN, TableServiceRequest.Status.ACKNOWLEDGED],
            ).first()
            if dup:
                raise ConflictError(
                    detail=f"A {req_type.lower()} request is already open for {session.table.table_label}.",
                    code="duplicate_service_request",
                )

            if req_type == TableServiceRequest.RequestType.DEPARTURE:
                try:
                    request_departure(session.id, customer=customer)
                except DjangoValidationError as exc:
                    msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
                    raise ConflictError(detail=msg, code="invalid_departure") from exc
                srv = session.service_requests.filter(
                    request_type=TableServiceRequest.RequestType.DEPARTURE
                ).order_by("-created_at").first()
            else:
                srv = TableServiceRequest.objects.create(
                    dining_session=session,
                    table=session.table,
                    customer=customer,
                    request_type=req_type,
                    note=note,
                )
            _notify_active_staff(
                notification_type=Notification.Type.SYSTEM,
                title=f"{session.table.table_label}: {req_type.title()}",
                message=note or f"Customer requested {req_type.lower()} at {session.table.table_label}.",
                related_object_id=session.session_code,
                dedupe_prefix=f"staff_srv_{srv.id}",
            )

        return Response(
            {
                "id": srv.id,
                "request_type": srv.request_type,
                "status": srv.status,
                "table_label": session.table.table_label,
                "created_at": srv.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class CustomerWaitlistView(APIView):
    """Customer smart waiting list (no fabricated wait-time estimates)."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        customer = request.user.customer_profile
        entries = WaitlistEntry.objects.filter(customer=customer).select_related("assigned_table").order_by("-created_at")[:10]
        return Response(
            [
                {
                    "id": e.id,
                    "waitlist_code": e.waitlist_code,
                    "party_size": e.party_size,
                    "status": e.status,
                    "assigned_table_label": e.assigned_table.table_label if e.assigned_table else None,
                    "created_at": e.created_at.isoformat(),
                }
                for e in entries
            ],
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        customer = request.user.customer_profile
        try:
            party_size = int(request.data.get("party_size") or 1)
        except (TypeError, ValueError):
            raise DRFValidationError({"party_size": "Invalid party_size."})
        if party_size < 1 or party_size > 4:
            raise DRFValidationError({"party_size": "Walk-in waitlist supports 1 to 4 guests per table."})

        with transaction.atomic():
            existing = WaitlistEntry.objects.select_for_update().filter(
                customer=customer,
                status__in=[WaitlistEntry.Status.WAITING, WaitlistEntry.Status.NOTIFIED],
            ).first()
            if existing:
                raise ConflictError(
                    detail=f"You are already on the waiting list ({existing.waitlist_code}).",
                    code="duplicate_waitlist",
                )
            entry = WaitlistEntry.objects.create(
                customer=customer,
                guest_name=(request.data.get("guest_name") or customer.full_name).strip()[:120],
                phone_no=(request.data.get("phone_no") or customer.phone_no).strip()[:20],
                party_size=party_size,
            )

        return Response(
            {
                "id": entry.id,
                "waitlist_code": entry.waitlist_code,
                "party_size": entry.party_size,
                "status": entry.status,
                "created_at": entry.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class CustomerWaitlistCancelView(APIView):
    """Cancel customer's own waiting list entry."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        entry = get_object_or_404(WaitlistEntry, pk=pk, customer=request.user.customer_profile)
        if entry.status not in (WaitlistEntry.Status.WAITING, WaitlistEntry.Status.NOTIFIED):
            return Response({"detail": "Waitlist entry cannot be cancelled."}, status=status.HTTP_400_BAD_REQUEST)
        entry.status = WaitlistEntry.Status.CANCELLED
        entry.save(update_fields=["status"])
        return Response({"id": entry.id, "status": entry.status}, status=status.HTTP_200_OK)


class CustomerWaitlistAcceptView(APIView):
    """Customer accepts a 5-minute NOTIFIED table offer from the waiting list."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    @transaction.atomic
    def post(self, request, pk):
        expire_stale_waitlist_offers()
        entry = get_object_or_404(
            WaitlistEntry.objects.select_for_update().select_related("assigned_table"),
            pk=pk,
            customer=request.user.customer_profile,
        )
        if entry.status != WaitlistEntry.Status.NOTIFIED or not entry.assigned_table_id:
            raise ConflictError(
                detail="This table offer is no longer active or has expired.",
                code="waitlist_offer_expired",
            )
        try:
            entry, session, raw_pin = seat_waitlist_entry(
                waitlist_id=entry.id,
                table_id=entry.assigned_table_id,
                staff_user=request.user,
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="waitlist_accept_conflict") from exc
        _authorize_session_in_cookie(request, session.id)
        data = _serialize_session_summary(session, include_orders=True)
        data["dining_pin"] = raw_pin
        return Response(data, status=status.HTTP_200_OK)


# --- Operational Floor Staff APIs (IsCafeStaff) ---


class StaffFloorMapView(APIView):
    """Live 16-table floor map, active sessions, service requests, waitlist, and booking alerts."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["get", "options"]

    def get(self, request):
        reconcile_expired_holds()
        expire_stale_waitlist_offers()
        staff_role, caps = _get_staff_capabilities(request.user)
        tables = list(CafeTable.objects.filter(is_active=True).order_by("id"))
        live_sessions = {
            s.table_id: s
            for s in DiningSession.objects.select_related("table", "customer")
            .filter(status__in=DiningSession.LIVE_STATUSES)
        }
        upcoming_warnings = get_upcoming_table_warnings()
        table_rows = []
        for tbl in tables:
            tbl.ensure_qr_token()
            sess = live_sessions.get(tbl.id)
            table_rows.append(
                {
                    "id": tbl.id,
                    "table_label": tbl.table_label,
                    "capacity": tbl.capacity,
                    "floor_status": tbl.floor_status,
                    "qr_token": tbl.qr_token,
                    "has_upcoming_conflict": has_upcoming_booking_conflict(tbl),
                    "upcoming_warning": upcoming_warnings.get(tbl.id),
                    "active_session": _serialize_session_summary(sess, include_bill=True) if sess else None,
                }
            )

        open_requests = []
        for r in (
            TableServiceRequest.objects.select_related("table", "dining_session", "handled_by")
            .filter(status__in=[TableServiceRequest.Status.OPEN, TableServiceRequest.Status.ACKNOWLEDGED])
            .order_by("created_at")
        ):
            handler_name = None
            if r.handled_by_id:
                if hasattr(r.handled_by, "staff_profile"):
                    handler_name = r.handled_by.staff_profile.full_name
                else:
                    handler_name = r.handled_by.email
            open_requests.append(
                {
                    "id": r.id,
                    "table_id": r.table_id,
                    "table__table_label": r.table.table_label,
                    "dining_session__session_code": r.dining_session.session_code,
                    "request_type": r.request_type,
                    "note": r.note,
                    "status": r.status,
                    "handled_by_id": r.handled_by_id,
                    "handled_by_name": handler_name,
                    "accepted_at": r.accepted_at.isoformat() if r.accepted_at else None,
                    "created_at": r.created_at.isoformat(),
                }
            )

        waitlist = list(
            WaitlistEntry.objects.filter(status__in=[WaitlistEntry.Status.WAITING, WaitlistEntry.Status.NOTIFIED])
            .order_by("created_at")
            .values(
                "id",
                "waitlist_code",
                "guest_name",
                "phone_no",
                "party_size",
                "status",
                "assigned_table_id",
                "assigned_table__table_label",
                "expires_at",
                "created_at",
            )
        )
        today = timezone.localdate()
        seated_res_ids = set(
            DiningSession.objects.filter(
                reservation__isnull=False,
                status__in=DiningSession.LIVE_STATUSES,
            ).values_list("reservation_id", flat=True)
        )
        upcoming_reservations = [
            {
                "id": res.id,
                "reservation_code": res.reservation_code,
                "customer_name": res.customer.full_name if res.customer_id else "Guest",
                "guest_count": res.guest_count,
                "table_id": res.table_id,
                "table_label": res.table.table_label if res.table_id else None,
                "start_time": res.start_time.strftime("%H:%M"),
                "end_time": res.end_time.strftime("%H:%M"),
                "status": res.status,
            }
            for res in Reservation.objects.select_related("table", "customer")
            .filter(
                reservation_date=today,
                status__in=[Reservation.Status.CONFIRMED, Reservation.Status.PENDING],
            )
            .exclude(id__in=seated_res_ids)
            .order_by("start_time")
        ]
        recent_activity = [
            {
                "id": act.id,
                "table_label": act.table.table_label,
                "action": act.action,
                "summary": act.summary,
                "actor": (
                    act.actor.staff_profile.full_name
                    if act.actor_id and hasattr(act.actor, "staff_profile")
                    else (act.actor.email if act.actor_id else "System")
                ),
                "created_at": act.created_at.isoformat(),
            }
            for act in FloorActivityLog.objects.select_related("table", "actor").order_by("-created_at", "-id")[:25]
        ]
        return Response(
            {
                "staff_role": staff_role,
                "capabilities": sorted(caps),
                "tables": table_rows,
                "service_requests": open_requests,
                "waitlist": waitlist,
                "upcoming_reservations": upcoming_reservations,
                "recent_activity": recent_activity,
                "conflict_alerts": _upcoming_conflict_alerts(),
            },
            status=status.HTTP_200_OK,
        )


class StaffTableSeatView(APIView):
    """Staff seats a walk-in or reservation party onto a table and receives a 6-digit PIN once."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "seat")
        try:
            guest_count = int(request.data.get("guest_count") or 1)
        except (TypeError, ValueError):
            raise DRFValidationError({"guest_count": "Invalid guest_count."})
        if guest_count < 1:
            raise DRFValidationError({"guest_count": "guest_count must be at least 1."})

        try:
            session, raw_pin = activate_walkin_session(
                table_id=pk,
                guest_count=guest_count,
                assigned_by=request.user,
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="seat_conflict") from exc

        data = _serialize_session_summary(session)
        data["dining_pin"] = raw_pin
        return Response(data, status=status.HTTP_201_CREATED)


class StaffTableRegenerateQrView(APIView):
    """Rotate the dynamic session QR token for a live table session (invalidates prior QR)."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "seat")
        try:
            session = regenerate_session_qr_token(table_id=pk, staff_user=request.user)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            return Response({"detail": msg}, status=status.HTTP_404_NOT_FOUND)
        return Response(_serialize_session_summary(session), status=status.HTTP_200_OK)


class StaffTableRegeneratePinView(APIView):
    """Regenerate a 6-digit HMAC dining PIN for a live table session."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        try:
            session, raw_pin = regenerate_session_pin(table_id=pk)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            return Response({"detail": msg}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "session_code": session.session_code,
                "table_label": session.table.table_label,
                "dining_pin": raw_pin,
            },
            status=status.HTTP_200_OK,
        )


class StaffTableReleaseView(APIView):
    """Staff-controlled release of a live table session -> CLEANING."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "seat")
        force_exception = bool(request.data.get("force_exception"))
        if force_exception:
            _require_staff_capability(request, "exception")
        session = DiningSession.objects.filter(table_id=pk, status__in=DiningSession.LIVE_STATUSES).first()
        if not session:
            return Response({"detail": "No live session on this table."}, status=status.HTTP_404_NOT_FOUND)
        try:
            table = release_table_to_cleaning(
                session.id,
                staff_user=request.user,
                force_exception=force_exception,
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="release_conflict") from exc
        return Response(
            {"id": table.id, "table_label": table.table_label, "floor_status": table.floor_status},
            status=status.HTTP_200_OK,
        )


class StaffTableCheckInView(APIView):
    """Staff Check In for a HELD table awaiting physical arrival."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "check_in")
        try:
            session = check_in_session(table_id=pk, staff_user=request.user)
        except CafeTable.DoesNotExist:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="check_in_conflict") from exc
        return Response(_serialize_session_summary(session, include_bill=True), status=status.HTTP_200_OK)


class StaffTableTransferView(APIView):
    """Atomically transfer a live dining session to another available table."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "transfer")
        try:
            to_table_id = int(request.data.get("to_table_id"))
        except (TypeError, ValueError):
            raise DRFValidationError({"to_table_id": "Valid target table ID is required."})
        try:
            session, from_tbl, to_tbl = transfer_table_session(
                from_table_id=pk,
                to_table_id=to_table_id,
                staff_user=request.user,
            )
        except CafeTable.DoesNotExist:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="transfer_conflict") from exc
        return Response(
            {
                "from_table_id": from_tbl.id,
                "to_table_id": to_tbl.id,
                "session": _serialize_session_summary(session, include_bill=True),
            },
            status=status.HTTP_200_OK,
        )


class StaffReservationCheckInView(APIView):
    """Check in an existing reservation into a live DiningSession."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "reservations")
        table_id = request.data.get("table_id")
        if table_id is not None and table_id != "":
            try:
                table_id = int(table_id)
            except (TypeError, ValueError):
                raise DRFValidationError({"table_id": "Invalid table_id."})
        else:
            table_id = None
        try:
            res, session, raw_pin = check_in_reservation(
                reservation_id=pk,
                staff_user=request.user,
                table_id=table_id,
            )
        except Reservation.DoesNotExist:
            return Response({"detail": "Reservation not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="reservation_check_in_conflict") from exc
        data = _serialize_session_summary(session, include_bill=True)
        data["dining_pin"] = raw_pin
        data["reservation_code"] = res.reservation_code
        return Response(data, status=status.HTTP_201_CREATED)


class StaffTableMarkCleanView(APIView):
    """Staff confirmation required to move a CLEANING table back to AVAILABLE."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "clean")
        try:
            table, offered_entry = confirm_table_cleaned(table_id=pk, staff_user=request.user)
        except CafeTable.DoesNotExist:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="clean_conflict") from exc
        payload = {
            "id": table.id,
            "table_label": table.table_label,
            "floor_status": table.floor_status,
            "suggested_waitlist": (
                {
                    "id": offered_entry.id,
                    "waitlist_code": offered_entry.waitlist_code,
                    "guest_name": offered_entry.guest_name,
                    "party_size": offered_entry.party_size,
                    "expires_at": offered_entry.expires_at.isoformat() if offered_entry.expires_at else None,
                }
                if offered_entry
                else None
            ),
        }
        return Response(payload, status=status.HTTP_200_OK)


class StaffServiceRequestUpdateView(APIView):
    """Accept (atomic lock) or resolve a customer service request."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        _require_staff_capability(request, "requests")
        next_status = (request.data.get("status") or "").strip().upper()
        if next_status not in (TableServiceRequest.Status.ACKNOWLEDGED, TableServiceRequest.Status.RESOLVED):
            raise DRFValidationError({"status": "Must be ACKNOWLEDGED or RESOLVED."})
        with transaction.atomic():
            srv = get_object_or_404(
                TableServiceRequest.objects.select_for_update().select_related("table", "dining_session", "handled_by"),
                pk=pk,
            )
            if srv.status == TableServiceRequest.Status.RESOLVED:
                raise ConflictError(detail="Service request is already resolved.", code="request_already_resolved")
            if (
                next_status == TableServiceRequest.Status.ACKNOWLEDGED
                and srv.status == TableServiceRequest.Status.ACKNOWLEDGED
                and srv.handled_by_id != request.user.id
            ):
                handler = (
                    srv.handled_by.staff_profile.full_name
                    if srv.handled_by_id and hasattr(srv.handled_by, "staff_profile")
                    else "another staff member"
                )
                raise ConflictError(
                    detail=f"Request is already accepted by {handler}.",
                    code="request_already_accepted",
                )
            now = timezone.now()
            srv.status = next_status
            srv.handled_by = request.user
            if next_status == TableServiceRequest.Status.ACKNOWLEDGED:
                srv.accepted_at = srv.accepted_at or now
                srv.save(update_fields=["status", "handled_by", "accepted_at"])
                log_floor_activity(
                    srv.table,
                    "REQUEST_ACCEPTED",
                    f"Accepted {srv.request_type} request on {srv.table.table_label}.",
                    dining_session=srv.dining_session,
                    actor=request.user,
                )
            else:
                srv.accepted_at = srv.accepted_at or now
                srv.resolved_at = now
                srv.save(update_fields=["status", "handled_by", "accepted_at", "resolved_at"])
                log_floor_activity(
                    srv.table,
                    "REQUEST_RESOLVED",
                    f"Resolved {srv.request_type} request on {srv.table.table_label}.",
                    dining_session=srv.dining_session,
                    actor=request.user,
                )
        return Response({"id": srv.id, "status": srv.status}, status=status.HTTP_200_OK)


class StaffWaitlistListView(APIView):
    """View active waiting list entries."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["get", "options"]

    def get(self, request):
        entries = list(
            WaitlistEntry.objects.filter(
                status__in=[WaitlistEntry.Status.WAITING, WaitlistEntry.Status.NOTIFIED]
            )
            .order_by("created_at")
            .values("id", "waitlist_code", "guest_name", "phone_no", "party_size", "status", "created_at")
        )
        return Response(entries, status=status.HTTP_200_OK)


class StaffWaitlistSeatView(APIView):
    """Seat a waiting list entry onto an eligible available table (smallest-fit or chosen)."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        _require_staff_capability(request, "waitlist")
        entry = get_object_or_404(WaitlistEntry, pk=pk)
        table_id = request.data.get("table_id")
        if table_id:
            try:
                table_id = int(table_id)
            except (TypeError, ValueError):
                raise DRFValidationError({"table_id": "Invalid table_id."})
        else:
            rec = recommend_smallest_fit_table(entry.party_size)
            if not rec:
                raise ConflictError(
                    detail="No eligible table is currently available for this party size.",
                    code="no_table_available",
                )
            table_id = rec.id

        try:
            entry, session, raw_pin = seat_waitlist_entry(
                waitlist_id=entry.id,
                table_id=table_id,
                staff_user=request.user,
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="waitlist_seat_conflict") from exc

        return Response(
            {
                "waitlist_code": entry.waitlist_code,
                "status": entry.status,
                "session": _serialize_session_summary(session),
                "dining_pin": raw_pin,
            },
            status=status.HTTP_200_OK,
        )


class StaffOrderListView(APIView):
    """View active kitchen orders for floor staff (read-only on financials; no reports/refunds)."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["get", "options"]

    def get(self, request):
        orders = (
            Order.objects.select_related("table", "dining_session", "customer")
            .prefetch_related("items", "payments")
            .filter(order_status__in=[Order.Status.PREPARING, Order.Status.READY])
            .order_by("created_at")[:50]
        )
        rows = []
        for o in orders:
            pays = list(o.payments.all())
            is_paid = o.total_amount <= 0 or any(p.payment_status == Payment.Status.PAID for p in pays)
            pay_method = pays[0].payment_method if pays else "CASH"
            pay_status = "PAID" if is_paid else (pays[0].payment_status if pays else "PENDING")
            rows.append(
                {
                    "id": o.id,
                    "order_number": o.order_number,
                    "order_status": o.order_status,
                    "service_type": o.service_type,
                    "table_label": o.table.table_label if o.table else "Counter Pickup",
                    "session_code": o.dining_session.session_code if o.dining_session else None,
                    "customer_name": o.display_customer_name,
                    "notes": o.notes,
                    "total_amount": f"{o.total_amount:.2f}",
                    "payment_method": pay_method,
                    "payment_status": pay_status,
                    "is_paid": is_paid,
                    "created_at": o.created_at.isoformat(),
                    "items": [
                        {"name": it.item_name_snapshot, "quantity": it.quantity}
                        for it in o.items.all()
                    ],
                }
            )
        return Response(rows, status=status.HTTP_200_OK)


class StaffOrderDetailView(APIView):
    """Allow floor staff to advance kitchen order status via centralized transition logic."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        _require_staff_capability(request, "orders")
        next_status = (request.data.get("order_status") or "").strip().upper()
        if next_status not in (Order.Status.READY, Order.Status.COMPLETED):
            raise DRFValidationError({"order_status": "Staff can only mark orders READY or COMPLETED."})

        from .order_views import transition_order_status

        order = transition_order_status(pk, next_status, actor=request.user, allow_cancel=False)
        return Response({"id": order.id, "order_number": order.order_number, "order_status": order.order_status}, status=status.HTTP_200_OK)


class StaffPosOrderCreateView(APIView):
    """Staff POS: create guest walk-in or counter-pickup orders reusing pricing, markup, and session rules."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request):
        _require_staff_capability(request, "pos")
        from decimal import Decimal
        import secrets
        from cafe.api.pricing import evaluate_coupon_for_items, load_active_markup_maps, resolve_item_pricing
        from cafe.api.serializers import OrderSerializer
        from cafe.models import Coupon, CouponRedemption, MenuItem, OrderItem

        data = request.data or {}
        service_type = (data.get("service_type") or Order.ServiceType.COUNTER_PICKUP).strip().upper()
        if service_type not in (Order.ServiceType.DINE_IN, Order.ServiceType.COUNTER_PICKUP):
            raise DRFValidationError({"service_type": "Must be DINE_IN or COUNTER_PICKUP."})

        raw_items = data.get("items") or []
        if not isinstance(raw_items, list) or not raw_items:
            raise DRFValidationError({"items": "At least one menu item is required."})

        qty_by_id = {}
        for entry in raw_items:
            try:
                mid = int(entry.get("menu_item_id"))
                qty = int(entry.get("quantity") or 0)
            except (TypeError, ValueError, AttributeError):
                raise DRFValidationError({"items": "Invalid item or quantity."})
            if qty < 1:
                raise DRFValidationError({"items": "Quantity must be at least 1."})
            qty_by_id[mid] = qty_by_id.get(mid, 0) + qty

        guest_name = (data.get("guest_name") or "").strip()[:120]
        notes = (data.get("notes") or "").strip()[:500]
        coupon_code = (data.get("coupon_code") or "").strip().upper()
        idempotency_key = (data.get("idempotency_key") or "").strip()[:64] or None
        table_id = data.get("table_id")

        if service_type == Order.ServiceType.DINE_IN:
            if not table_id:
                raise DRFValidationError({"table_id": "Active table is required for Dine-In POS orders."})
            try:
                table_id = int(table_id)
            except (TypeError, ValueError):
                raise DRFValidationError({"table_id": "Invalid table_id."})

        with transaction.atomic():
            if idempotency_key:
                existing = (
                    Order.objects.select_related("table", "customer")
                    .prefetch_related("items", "payments")
                    .filter(idempotency_key=idempotency_key)
                    .first()
                )
                if existing:
                    return Response(OrderSerializer(existing).data, status=status.HTTP_200_OK)

            table = None
            dining_session = None
            linked_customer = None
            if service_type == Order.ServiceType.DINE_IN:
                table = CafeTable.objects.select_for_update().filter(pk=table_id, is_active=True).first()
                if not table:
                    return Response({"detail": "Table not found or inactive."}, status=status.HTTP_404_NOT_FOUND)
                reconcile_expired_holds(table=table)
                dining_session = DiningSession.objects.select_for_update().filter(
                    table=table,
                    status__in=[DiningSession.Status.ACTIVE, DiningSession.Status.DEPARTURE_REQUESTED],
                ).first()
                if not dining_session:
                    raise ConflictError(
                        detail=f"{table.table_label} does not have an active seated session. Seat guests first.",
                        code="pos_table_not_seated",
                    )
                linked_customer = dining_session.customer

            menu_items = {
                m.id: m
                for m in MenuItem.objects.select_related("category").filter(id__in=qty_by_id.keys())
            }
            if len(menu_items) != len(qty_by_id):
                raise DRFValidationError({"items": "One or more selected menu items were not found."})

            maps = load_active_markup_maps()
            priced_items = []
            subtotal_amount = Decimal("0.00")
            for mid, qty in qty_by_id.items():
                m_item = menu_items[mid]
                if not m_item.is_available or not m_item.category.is_active:
                    raise DRFValidationError({"items": f"{m_item.name} is currently unavailable."})
                pricing = resolve_item_pricing(m_item, maps)
                line_total = (pricing["selling_price"] * qty).quantize(Decimal("0.01"))
                subtotal_amount += line_total
                priced_items.append((m_item, qty, pricing, line_total))

            coupon_obj = None
            discount_amount = Decimal("0.00")
            if coupon_code:
                if linked_customer is not None:
                    coupon_eval = evaluate_coupon_for_items(
                        coupon_code,
                        linked_customer,
                        [{"menu_item": m, "quantity": q, "line_total": lt} for m, q, _, lt in priced_items],
                        lock_coupon=True,
                    )
                    coupon_obj = coupon_eval["coupon"]
                    discount_amount = coupon_eval["discount_amount"]
                else:
                    now_ts = timezone.now()
                    coupon_obj = Coupon.objects.select_for_update().filter(code=coupon_code).first()
                    if not coupon_obj or not coupon_obj.is_active:
                        raise DRFValidationError({"coupon_code": "Coupon code is invalid or inactive."})
                    if now_ts < coupon_obj.valid_from or now_ts > coupon_obj.valid_until:
                        raise DRFValidationError({"coupon_code": "This coupon is expired or not yet active."})
                    if coupon_obj.total_usage_limit is not None:
                        used_total = (
                            CouponRedemption.objects.filter(coupon=coupon_obj, status=CouponRedemption.Status.APPLIED).count()
                            + Order.objects.filter(coupon=coupon_obj, customer__isnull=True).exclude(order_status=Order.Status.CANCELLED).count()
                        )
                        if used_total >= coupon_obj.total_usage_limit:
                            raise DRFValidationError({"coupon_code": "This coupon has reached its total usage limit."})
                    if subtotal_amount < coupon_obj.min_order_amount:
                        raise DRFValidationError({"coupon_code": f"Minimum order of ₹{coupon_obj.min_order_amount:.2f} required."})
                    if coupon_obj.scope == Coupon.Scope.ALL:
                        eligible_total = subtotal_amount
                    elif coupon_obj.scope == Coupon.Scope.CATEGORY:
                        cat_ids = set(coupon_obj.categories.values_list("id", flat=True))
                        eligible_total = sum((lt for m, _, _, lt in priced_items if m.category_id in cat_ids), Decimal("0.00"))
                    else:
                        item_ids = set(coupon_obj.items.values_list("id", flat=True))
                        eligible_total = sum((lt for m, _, _, lt in priced_items if m.id in item_ids), Decimal("0.00"))
                    if eligible_total <= Decimal("0.00"):
                        raise DRFValidationError({"coupon_code": "Coupon does not apply to any items in this order."})
                    if coupon_obj.discount_type == Coupon.DiscountType.PERCENT:
                        discount_amount = ((eligible_total * coupon_obj.discount_value) / Decimal("100.00")).quantize(Decimal("0.01"))
                    else:
                        discount_amount = min(eligible_total, coupon_obj.discount_value).quantize(Decimal("0.01"))
                    if coupon_obj.max_discount_amount is not None:
                        discount_amount = min(discount_amount, coupon_obj.max_discount_amount)
                    discount_amount = min(discount_amount, subtotal_amount)

            total_amount = max(Decimal("0.00"), subtotal_amount - discount_amount).quantize(Decimal("0.01"))

            order = Order.objects.create(
                order_number=f"ORD-{secrets.token_hex(3).upper()}",
                customer=linked_customer,
                guest_name=guest_name or ("Walk-in Guest" if service_type == Order.ServiceType.DINE_IN else "Counter Guest"),
                placed_by_staff=request.user,
                idempotency_key=idempotency_key,
                table=table,
                dining_session=dining_session,
                service_type=service_type,
                order_status=Order.Status.PREPARING,
                subtotal_amount=subtotal_amount,
                discount_amount=discount_amount,
                coupon=coupon_obj,
                coupon_code_snapshot=coupon_obj.code if coupon_obj else "",
                total_amount=total_amount,
                notes=notes,
            )
            if coupon_obj and linked_customer is not None:
                CouponRedemption.objects.create(
                    coupon=coupon_obj,
                    customer=linked_customer,
                    order=order,
                    discount_amount=discount_amount,
                    status=CouponRedemption.Status.APPLIED,
                )
            for m_item, qty, pricing, line_total in priced_items:
                OrderItem.objects.create(
                    order=order,
                    menu_item=m_item,
                    item_name_snapshot=m_item.name,
                    base_price_snapshot=pricing["base_price"],
                    markup_percentage_snapshot=pricing["markup_percentage"],
                    markup_amount_snapshot=pricing["markup_amount"],
                    unit_price_snapshot=pricing["selling_price"],
                    quantity=qty,
                    line_total=line_total,
                )

            if order.total_amount > Decimal("0.00"):
                Payment.objects.create(
                    order=order,
                    customer=linked_customer,
                    payment_method=Payment.Method.CASH,
                    payment_status=Payment.Status.PENDING,
                    transaction_ref=f"POS-{order.order_number}-{secrets.token_hex(3).upper()}",
                    amount=order.total_amount,
                    masked_details="Staff POS — Cash Pending Admin Confirmation",
                )

            if table:
                log_floor_activity(
                    table,
                    "POS_ORDER",
                    f"Staff POS placed {order.order_number} (₹{order.total_amount:.2f}).",
                    dining_session=dining_session,
                    actor=request.user,
                )

            _notify_active_staff(
                Notification.Type.ORDER_STATUS,
                f"New Order {order.order_number}",
                f"{table.table_label if table else 'Counter Pickup'} · ₹{order.total_amount:.2f}",
                order.order_number,
                f"pos_new_{order.id}",
            )

        order = Order.objects.select_related("table", "customer").prefetch_related("items", "payments").get(pk=order.pk)
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class StaffSmartSeatView(APIView):
    """Smart smallest-fit table assignment and seating by guest count."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request):
        _require_staff_capability(request, "seat")
        try:
            guest_count = int(request.data.get("guest_count") or 1)
        except (TypeError, ValueError):
            raise DRFValidationError({"guest_count": "Invalid guest_count."})
        if guest_count < 1:
            raise DRFValidationError({"guest_count": "guest_count must be at least 1."})

        rec = recommend_smallest_fit_table(guest_count)
        if not rec:
            raise ConflictError(
                detail=f"No available table fits {guest_count} guests right now (or protected by upcoming booking).",
                code="no_table_available",
            )
        try:
            session, raw_pin = activate_walkin_session(
                table_id=rec.id,
                guest_count=guest_count,
                assigned_by=request.user,
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="seat_conflict") from exc

        data = _serialize_session_summary(session)
        data["dining_pin"] = raw_pin
        return Response(data, status=status.HTTP_201_CREATED)


class StaffNotificationListView(APIView):
    """Operational floor staff notifications and unread count."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["get", "options"]

    def get(self, request):
        base_qs = Notification.objects.filter(recipient=request.user).order_by("-created_at")
        unread_count = base_qs.filter(is_read=False).count()
        items = list(base_qs[:40])
        return Response(
            {
                "unread_count": unread_count,
                "results": NotificationSerializer(items, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class StaffNotificationReadView(APIView):
    """Mark single staff notification read or delete/dismiss it."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "delete", "options"]

    def post(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, recipient=request.user)
        if not notif.is_read:
            notif.is_read = True
            notif.read_at = notif.read_at or timezone.now()
            notif.save(update_fields=["is_read", "read_at"])
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response({"notification": NotificationSerializer(notif).data, "unread_count": unread_count}, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, recipient=request.user)
        notif.delete()
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response({"deleted": True, "unread_count": unread_count}, status=status.HTTP_200_OK)


class StaffNotificationReadAllView(APIView):
    """Mark all unread staff notifications as read."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request):
        updated = Notification.objects.filter(recipient=request.user, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        return Response({"unread_count": 0, "updated": updated}, status=status.HTTP_200_OK)


class AdminStaffListCreateView(APIView):
    """Admin-only staff account listing and safe non-admin provisioning."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        staff_rows = StaffMember.objects.select_related("user").order_by("id")
        return Response(
            [
                {
                    "id": s.id,
                    "staff_code": s.staff_code,
                    "full_name": s.full_name,
                    "email": s.user.email,
                    "phone_no": s.phone_no,
                    "role": s.role,
                    "is_active": s.is_active,
                    "created_at": s.created_at.isoformat(),
                }
                for s in staff_rows
            ],
            status=status.HTTP_200_OK,
        )

    @transaction.atomic
    def post(self, request):
        email = (request.data.get("email") or "").strip().lower()
        full_name = (request.data.get("full_name") or "").strip()
        phone_no = (request.data.get("phone_no") or "").strip()[:20]
        role = (request.data.get("role") or StaffMember.Role.WAITER).strip().upper()
        password = request.data.get("password") or ""
        staff_code = (request.data.get("staff_code") or "").strip().upper()

        if not email or "@" not in email:
            raise DRFValidationError({"email": "Valid staff email is required."})
        if not full_name:
            raise DRFValidationError({"full_name": "Full name is required."})
        if role not in dict(StaffMember.Role.choices):
            raise DRFValidationError({"role": "Invalid staff role."})
        if User.objects.filter(email__iexact=email).exists() or User.objects.filter(username__iexact=email).exists():
            raise ConflictError(detail="A user with this email already exists.", code="duplicate_email")

        user = User(username=email, email=email, is_staff=False, is_superuser=False, is_active=True)
        try:
            validate_password(password, user=user)
        except DjangoValidationError as exc:
            raise DRFValidationError({"password": "; ".join(exc.messages)}) from exc

        user.set_password(password)
        user.save()

        if not staff_code:
            import secrets as _secrets
            staff_code = f"STF-{_secrets.token_hex(3).upper()}"
        if StaffMember.objects.filter(staff_code=staff_code).exists():
            raise ConflictError(detail="Staff code already exists.", code="duplicate_staff_code")

        staff = StaffMember.objects.create(
            user=user,
            staff_code=staff_code,
            full_name=full_name,
            phone_no=phone_no,
            role=role,
            is_active=True,
        )
        return Response(
            {
                "id": staff.id,
                "staff_code": staff.staff_code,
                "full_name": staff.full_name,
                "email": user.email,
                "phone_no": staff.phone_no,
                "role": staff.role,
                "is_active": staff.is_active,
                "created_at": staff.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class AdminStaffDetailView(APIView):
    """Admin-only staff role update and activation/deactivation."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["patch", "options"]

    @transaction.atomic
    def patch(self, request, pk):
        staff = get_object_or_404(StaffMember.objects.select_related("user"), pk=pk)
        if "full_name" in request.data:
            fn = (request.data.get("full_name") or "").strip()
            if not fn:
                raise DRFValidationError({"full_name": "Full name cannot be empty."})
            staff.full_name = fn
        if "phone_no" in request.data:
            staff.phone_no = (request.data.get("phone_no") or "").strip()[:20]
        if "role" in request.data:
            role = (request.data.get("role") or "").strip().upper()
            if role not in dict(StaffMember.Role.choices):
                raise DRFValidationError({"role": "Invalid staff role."})
            staff.role = role
        if "is_active" in request.data:
            active = bool(request.data.get("is_active"))
            staff.is_active = active
            staff.user.is_active = active
            staff.user.save(update_fields=["is_active"])
        staff.save()
        return Response(
            {
                "id": staff.id,
                "staff_code": staff.staff_code,
                "full_name": staff.full_name,
                "email": staff.user.email,
                "phone_no": staff.phone_no,
                "role": staff.role,
                "is_active": staff.is_active,
            },
            status=status.HTTP_200_OK,
        )
