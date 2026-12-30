"""Phase 18C: Floor management, QR/PIN dining sessions, service requests, waitlist, and staff APIs."""

from datetime import datetime, timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.floor_state import (
    activate_walkin_session,
    confirm_table_cleaned,
    create_table_hold,
    get_reservation_protection_minutes,
    has_upcoming_booking_conflict,
    reconcile_expired_holds,
    recommend_smallest_fit_table,
    regenerate_session_pin,
    release_table_to_cleaning,
    request_departure,
    seat_waitlist_entry,
    join_table_via_qr_and_pin,
)
from cafe.models import (
    BOOKING_BUFFER_MINUTES,
    CafeTable,
    DiningSession,
    EventBooking,
    Notification,
    Order,
    Reservation,
    TableServiceRequest,
    WaitlistEntry,
)

from .menu_views import ConflictError
from .notifications import create_notification_once
from .permissions import IsCafeStaff, IsCustomer
from .throttles import AvailabilityRateThrottle, PinVerifyRateThrottle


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


def _serialize_session_summary(session: DiningSession, include_orders: bool = False) -> dict:
    data = {
        "id": session.id,
        "session_code": session.session_code,
        "table_id": session.table_id,
        "table_label": session.table.table_label,
        "table_capacity": session.table.capacity,
        "guest_count": session.guest_count,
        "status": session.status,
        "hold_expires_at": session.hold_expires_at.isoformat() if session.hold_expires_at else None,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "departure_requested_at": (
            session.departure_requested_at.isoformat() if session.departure_requested_at else None
        ),
    }
    if include_orders:
        orders = (
            session.orders.select_related("table")
            .prefetch_related("items", "payments")
            .order_by("-created_at")
        )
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
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        _authorize_session_in_cookie(request, session.id)
        return Response(_serialize_session_summary(session, include_orders=True), status=status.HTTP_200_OK)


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
                "session": _serialize_session_summary(session, include_orders=True),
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


# --- Operational Floor Staff APIs (IsCafeStaff) ---


class StaffFloorMapView(APIView):
    """Live 16-table floor map, active sessions, service requests, waitlist, and booking alerts."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["get", "options"]

    def get(self, request):
        reconcile_expired_holds()
        tables = list(CafeTable.objects.filter(is_active=True).order_by("id"))
        live_sessions = {
            s.table_id: s
            for s in DiningSession.objects.select_related("table", "customer")
            .filter(status__in=DiningSession.LIVE_STATUSES)
        }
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
                    "active_session": _serialize_session_summary(sess) if sess else None,
                }
            )

        open_requests = list(
            TableServiceRequest.objects.select_related("table", "dining_session")
            .filter(status__in=[TableServiceRequest.Status.OPEN, TableServiceRequest.Status.ACKNOWLEDGED])
            .order_by("created_at")
            .values(
                "id",
                "table_id",
                "table__table_label",
                "dining_session__session_code",
                "request_type",
                "note",
                "status",
                "created_at",
            )
        )
        waitlist = list(
            WaitlistEntry.objects.filter(status__in=[WaitlistEntry.Status.WAITING, WaitlistEntry.Status.NOTIFIED])
            .order_by("created_at")
            .values("id", "waitlist_code", "guest_name", "phone_no", "party_size", "status", "created_at")
        )
        return Response(
            {
                "tables": table_rows,
                "service_requests": open_requests,
                "waitlist": waitlist,
                "conflict_alerts": _upcoming_conflict_alerts(),
            },
            status=status.HTTP_200_OK,
        )


class StaffTableSeatView(APIView):
    """Staff seats a walk-in or reservation party onto a table and receives a 6-digit PIN once."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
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
        session = DiningSession.objects.filter(table_id=pk, status__in=DiningSession.LIVE_STATUSES).first()
        if not session:
            return Response({"detail": "No live session on this table."}, status=status.HTTP_404_NOT_FOUND)
        try:
            table = release_table_to_cleaning(session.id, staff_user=request.user)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="release_conflict") from exc
        return Response(
            {"id": table.id, "table_label": table.table_label, "floor_status": table.floor_status},
            status=status.HTTP_200_OK,
        )


class StaffTableMarkCleanView(APIView):
    """Staff confirmation required to move a CLEANING table back to AVAILABLE."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        try:
            table = confirm_table_cleaned(table_id=pk, staff_user=request.user)
        except CafeTable.DoesNotExist:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            raise ConflictError(detail=msg, code="clean_conflict") from exc
        return Response(
            {"id": table.id, "table_label": table.table_label, "floor_status": table.floor_status},
            status=status.HTTP_200_OK,
        )


class StaffServiceRequestUpdateView(APIView):
    """Acknowledge or resolve a customer service request."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        srv = get_object_or_404(TableServiceRequest, pk=pk)
        next_status = (request.data.get("status") or "").strip().upper()
        if next_status not in (TableServiceRequest.Status.ACKNOWLEDGED, TableServiceRequest.Status.RESOLVED):
            raise DRFValidationError({"status": "Must be ACKNOWLEDGED or RESOLVED."})
        srv.status = next_status
        srv.handled_by = request.user
        if next_status == TableServiceRequest.Status.RESOLVED:
            srv.resolved_at = timezone.now()
            srv.save(update_fields=["status", "handled_by", "resolved_at"])
        else:
            srv.save(update_fields=["status", "handled_by"])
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
        return Response(
            [
                {
                    "id": o.id,
                    "order_number": o.order_number,
                    "order_status": o.order_status,
                    "service_type": o.service_type,
                    "table_label": o.table.table_label if o.table else "Counter Pickup",
                    "session_code": o.dining_session.session_code if o.dining_session else None,
                    "customer_name": o.customer.full_name,
                    "created_at": o.created_at.isoformat(),
                    "items": [
                        {"name": it.item_name_snapshot, "quantity": it.quantity}
                        for it in o.items.all()
                    ],
                }
                for o in orders
            ],
            status=status.HTTP_200_OK,
        )


class StaffOrderDetailView(APIView):
    """Allow floor staff to advance kitchen order status (PREPARING -> READY -> COMPLETED)."""

    permission_classes = [IsCafeStaff]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        next_status = (request.data.get("order_status") or "").strip().upper()
        if next_status not in (Order.Status.READY, Order.Status.COMPLETED):
            raise DRFValidationError({"order_status": "Staff can only mark orders READY or COMPLETED."})

        with transaction.atomic():
            order = Order.objects.select_for_update().select_related("customer__user").filter(pk=pk).first()
            if not order:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
            if next_status == Order.Status.READY and order.order_status != Order.Status.PREPARING:
                return Response({"detail": "Only PREPARING orders can be marked READY."}, status=status.HTTP_400_BAD_REQUEST)
            if next_status == Order.Status.COMPLETED:
                if order.order_status != Order.Status.READY:
                    return Response({"detail": "Only READY orders can be marked COMPLETED."}, status=status.HTTP_400_BAD_REQUEST)
                has_unpaid = order.payments.filter(payment_status__in=["PENDING", "FAILED"]).exists()
                if has_unpaid:
                    return Response(
                        {"detail": "Payment must be confirmed by an administrator before completing this order."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            order.order_status = next_status
            order.save(update_fields=["order_status", "updated_at"])
            create_notification_once(
                recipient=order.customer.user,
                notification_type=Notification.Type.ORDER_STATUS,
                title=f"Order {order.order_number} {next_status.title()}",
                message=f"Your order {order.order_number} is {next_status.lower()}.",
                related_object_id=order.order_number,
                dedupe_key=f"cust_order_{next_status.lower()}_{order.id}",
            )

        return Response({"id": order.id, "order_number": order.order_number, "order_status": order.order_status}, status=status.HTTP_200_OK)
