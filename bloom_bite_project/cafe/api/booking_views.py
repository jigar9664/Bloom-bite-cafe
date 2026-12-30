from datetime import datetime, timedelta
import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import (
    BOOKING_BUFFER_MINUTES,
    CafeTable,
    EventBooking,
    EventPackage,
    Notification,
    Reservation,
    _validate_cafe_hours,
    _windows_conflict,
)
from .email_queue import queue_event_booking_email, queue_reservation_email
from .menu_views import ConflictError
from .notifications import notify_active_admins
from .permissions import IsCafeAdmin, IsCustomer
from .serializers import (
    AdminBookingStatusSerializer,
    CafeTableSerializer,
    EventBookingCreateSerializer,
    EventBookingSerializer,
    EventPackageSerializer,
    ReservationCreateSerializer,
    ReservationSerializer,
)


def _generate_code(prefix: str, model_cls, field_name: str) -> str:
    while True:
        code = f"{prefix}-{uuid.uuid4().hex[:6].upper()}"
        if not model_cls.objects.filter(**{field_name: code}).exists():
            return code


def _compute_end_time(booking_date, start_time, duration_minutes: int):
    end_dt = datetime.combine(booking_date, start_time) + timedelta(minutes=duration_minutes)
    if end_dt.date() != booking_date:
        raise DjangoValidationError({"end_time": "Booking cannot extend past midnight."})
    return end_dt.time()


def _format_django_validation_error(exc: DjangoValidationError) -> str:
    if hasattr(exc, "message_dict") and exc.message_dict:
        parts = []
        for msgs in exc.message_dict.values():
            parts.extend(str(m) for m in msgs)
        return " ".join(parts)
    if hasattr(exc, "messages") and exc.messages:
        return " ".join(str(m) for m in exc.messages)
    return str(exc)


def _find_available_tables(booking_date, start_time, end_time, guest_count: int):
    """Return active tables meeting capacity that do not conflict with active bookings."""
    active_tables = list(CafeTable.objects.filter(is_active=True).order_by("capacity", "id"))
    day_reservations = list(
        Reservation.objects.filter(
            reservation_date=booking_date,
            status__in=(Reservation.Status.PENDING, Reservation.Status.CONFIRMED),
        )
    )
    day_events = list(
        EventBooking.objects.select_related("package").filter(
            event_date=booking_date,
            booking_status__in=(EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED),
        )
    )

    full_lounge_blocked = any(
        ev.package.is_full_lounge
        and _windows_conflict(start_time, end_time, ev.start_time, ev.end_time, BOOKING_BUFFER_MINUTES)
        for ev in day_events
    )
    if full_lounge_blocked:
        return [], True

    available = []
    for table in active_tables:
        if table.capacity < guest_count:
            continue
        has_res_conflict = any(
            res.table_id == table.id
            and _windows_conflict(start_time, end_time, res.start_time, res.end_time, BOOKING_BUFFER_MINUTES)
            for res in day_reservations
        )
        has_evt_conflict = any(
            ev.table_id == table.id
            and _windows_conflict(start_time, end_time, ev.start_time, ev.end_time, BOOKING_BUFFER_MINUTES)
            for ev in day_events
        )
        if not has_res_conflict and not has_evt_conflict:
            available.append(table)

    return available, False


def _has_any_booking_for_full_lounge(booking_date, start_time, end_time) -> bool:
    day_reservations = Reservation.objects.filter(
        reservation_date=booking_date,
        status__in=(Reservation.Status.PENDING, Reservation.Status.CONFIRMED),
    )
    if any(
        _windows_conflict(start_time, end_time, res.start_time, res.end_time, BOOKING_BUFFER_MINUTES)
        for res in day_reservations
    ):
        return True
    day_events = EventBooking.objects.filter(
        event_date=booking_date,
        booking_status__in=(EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED),
    )
    return any(
        _windows_conflict(start_time, end_time, ev.start_time, ev.end_time, BOOKING_BUFFER_MINUTES)
        for ev in day_events
    )


class PublicEventPackageListView(APIView):
    """Public list of approved in-cafe event packages."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "options"]

    def get(self, request):
        packages = EventPackage.objects.filter(is_active=True).order_by("price", "id")
        return Response(EventPackageSerializer(packages, many=True).data, status=status.HTTP_200_OK)


class PublicBookingAvailabilityView(APIView):
    """Public slot & table availability checker enforcing cafe hours and 15-min buffer."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "options"]

    def get_throttles(self):
        from .throttles import AvailabilityRateThrottle

        return [AvailabilityRateThrottle()]

    def get(self, request):
        date_str = (request.query_params.get("date") or "").strip()
        time_str = (request.query_params.get("start_time") or "").strip()
        package_id = request.query_params.get("package_id")
        try:
            guest_count = int(request.query_params.get("guest_count") or 2)
        except (TypeError, ValueError):
            return Response({"detail": "Invalid guest_count."}, status=status.HTTP_400_BAD_REQUEST)
        if guest_count < 1:
            return Response({"detail": "guest_count must be at least 1."}, status=status.HTTP_400_BAD_REQUEST)

        if not date_str or not time_str:
            return Response(
                {"detail": "Both date (YYYY-MM-DD) and start_time (HH:MM) are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            booking_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            start_time = datetime.strptime(time_str, "%H:%M").time()
        except ValueError:
            return Response(
                {"detail": "Invalid date or start_time format (expected YYYY-MM-DD and HH:MM)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        package = None
        if package_id:
            package = EventPackage.objects.filter(pk=package_id, is_active=True).first()
            if not package:
                return Response({"detail": "Selected event package not found."}, status=status.HTTP_404_NOT_FOUND)
            duration_minutes = package.default_duration_minutes
        else:
            try:
                duration_minutes = int(request.query_params.get("duration_minutes") or 60)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid duration_minutes."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            end_time = _compute_end_time(booking_date, start_time, duration_minutes)
            _validate_cafe_hours(booking_date, start_time, duration_minutes, end_time)
        except DjangoValidationError as exc:
            return Response({"detail": _format_django_validation_error(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if package and package.is_full_lounge:
            total_cap = sum(t.capacity for t in CafeTable.objects.filter(is_active=True))
            if guest_count > package.max_guests or guest_count > total_cap:
                return Response(
                    {
                        "is_available": False,
                        "full_lounge": True,
                        "available_tables": [],
                        "detail": f"Full Lounge Booking accommodates up to {min(package.max_guests, total_cap)} guests.",
                    },
                    status=status.HTTP_200_OK,
                )
            blocked = _has_any_booking_for_full_lounge(booking_date, start_time, end_time)
            return Response(
                {
                    "is_available": not blocked,
                    "full_lounge": True,
                    "available_tables": [],
                    "detail": "Full Lounge is available." if not blocked else "Another reservation or event overlaps this window.",
                },
                status=status.HTTP_200_OK,
            )

        available_tables, full_lounge_blocked = _find_available_tables(booking_date, start_time, end_time, guest_count)
        return Response(
            {
                "is_available": bool(available_tables) and not full_lounge_blocked,
                "full_lounge": False,
                "full_lounge_blocked": full_lounge_blocked,
                "available_tables": CafeTableSerializer(available_tables, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class CustomerReservationListCreateView(APIView):
    """Customer's own table reservations (list & atomic conflict-safe creation)."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        reservations = (
            Reservation.objects.select_related("table", "customer__user")
            .filter(customer=request.user.customer_profile)
            .order_by("-reservation_date", "-start_time")
        )
        return Response(ReservationSerializer(reservations, many=True).data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = ReservationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        customer = request.user.customer_profile

        booking_date = data["reservation_date"]
        if booking_date < timezone.localdate():
            return Response(
                {"detail": "Reservation date cannot be in the past."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        start_time = data["start_time"]
        duration_minutes = data["duration_minutes"]
        guest_count = data["guest_count"]

        try:
            end_time = _compute_end_time(booking_date, start_time, duration_minutes)
            _validate_cafe_hours(booking_date, start_time, duration_minutes, end_time)
        except DjangoValidationError as exc:
            return Response({"detail": _format_django_validation_error(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                # Lock active tables deterministically before selecting/saving
                locked_tables = list(
                    CafeTable.objects.filter(is_active=True).order_by("capacity", "id").select_for_update()
                )
                requested_table_id = data.get("table_id")
                if requested_table_id:
                    target_table = next((t for t in locked_tables if t.id == requested_table_id), None)
                    if not target_table:
                        return Response({"detail": "Selected table not found or inactive."}, status=status.HTTP_404_NOT_FOUND)
                else:
                    available, _ = _find_available_tables(booking_date, start_time, end_time, guest_count)
                    if not available:
                        raise ConflictError(
                            detail=f"All matching tables are currently booked for {booking_date} at {start_time.strftime('%H:%M')}. Please wait for the next available slot (15-minute turnaround) or choose another time.",
                            code="booking_conflict",
                        )
                    target_table = available[0]

                reservation = Reservation.create_safe(
                    reservation_code=_generate_code("RES", Reservation, "reservation_code"),
                    customer=customer,
                    table=target_table,
                    reservation_date=booking_date,
                    start_time=start_time,
                    duration_minutes=duration_minutes,
                    end_time=end_time,
                    guest_count=guest_count,
                    special_request=(data.get("special_request") or "").strip(),
                    status=Reservation.Status.PENDING,
                )

                Notification.objects.create(
                    recipient=request.user,
                    notification_type=Notification.Type.RESERVATION,
                    title=f"Reservation {reservation.reservation_code} requested",
                    message=f"{target_table.table_label} · {booking_date} at {start_time.strftime('%H:%M')} (Pending).",
                    related_object_id=reservation.reservation_code,
                )
                notify_active_admins(
                    notification_type=Notification.Type.RESERVATION,
                    title=f"New reservation {reservation.reservation_code}",
                    message=f"{customer.full_name} · {target_table.table_label} on {booking_date} {start_time.strftime('%H:%M')}.",
                    related_object_id=reservation.reservation_code,
                    dedupe_prefix=f"admin_res_req_{reservation.id}",
                )
                queue_reservation_email(reservation, "REQUESTED")
        except DjangoValidationError as exc:
            msg = _format_django_validation_error(exc)
            if "overlaps" in msg.lower() or "conflict" in msg.lower() or "full-lounge" in msg.lower():
                raise ConflictError(detail=msg, code="booking_conflict") from exc
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        reservation = Reservation.objects.select_related("table", "customer__user").get(pk=reservation.pk)
        return Response(ReservationSerializer(reservation).data, status=status.HTTP_201_CREATED)


class CustomerReservationCancelView(APIView):
    """Cancel customer's own reservation respecting the 2-hour cancellation notice."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        with transaction.atomic():
            reservation = get_object_or_404(
                Reservation.objects.select_related("table", "customer__user").select_for_update(),
                pk=pk,
                customer=request.user.customer_profile,
            )
            try:
                reservation.cancel()
            except DjangoValidationError as exc:
                return Response({"detail": _format_django_validation_error(exc)}, status=status.HTTP_400_BAD_REQUEST)

            Notification.objects.create(
                recipient=request.user,
                notification_type=Notification.Type.RESERVATION,
                title=f"Reservation {reservation.reservation_code} cancelled",
                message="Your table reservation was cancelled.",
                related_object_id=reservation.reservation_code,
            )
            notify_active_admins(
                notification_type=Notification.Type.RESERVATION,
                title=f"Reservation {reservation.reservation_code} cancelled",
                message=f"Cancelled by {reservation.customer.full_name}.",
                related_object_id=reservation.reservation_code,
                dedupe_prefix=f"admin_res_cancel_{reservation.id}",
            )
            queue_reservation_email(reservation, "CANCELLED")

        return Response(ReservationSerializer(reservation).data, status=status.HTTP_200_OK)


class CustomerEventBookingListCreateView(APIView):
    """Customer's own event bookings (list & atomic conflict-safe creation)."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        bookings = (
            EventBooking.objects.select_related("package", "table", "customer__user")
            .filter(customer=request.user.customer_profile)
            .order_by("-event_date", "-start_time")
        )
        return Response(EventBookingSerializer(bookings, many=True).data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = EventBookingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        customer = request.user.customer_profile

        event_date = data["event_date"]
        if event_date < timezone.localdate():
            return Response(
                {"detail": "Event date cannot be in the past."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        start_time = data["start_time"]
        guest_count = data["guest_count"]

        try:
            with transaction.atomic():
                package = get_object_or_404(EventPackage, pk=data["package_id"], is_active=True)
                duration_minutes = package.default_duration_minutes
                end_time = _compute_end_time(event_date, start_time, duration_minutes)
                _validate_cafe_hours(event_date, start_time, duration_minutes, end_time)

                locked_tables = list(
                    CafeTable.objects.filter(is_active=True).order_by("capacity", "id").select_for_update()
                )
                target_table = None
                if not package.is_full_lounge:
                    requested_table_id = data.get("table_id")
                    if requested_table_id:
                        target_table = next((t for t in locked_tables if t.id == requested_table_id), None)
                        if not target_table:
                            return Response({"detail": "Selected table not found or inactive."}, status=status.HTTP_404_NOT_FOUND)
                    else:
                        available, _ = _find_available_tables(event_date, start_time, end_time, guest_count)
                        if not available:
                            raise ConflictError(
                                detail=f"All matching tables are currently booked for {package.name} ({guest_count} guests) on {event_date} at {start_time.strftime('%H:%M')}. Please wait for the next available slot or choose another time.",
                                code="booking_conflict",
                            )
                        target_table = available[0]

                booking = EventBooking(
                    booking_code=_generate_code("EVT", EventBooking, "booking_code"),
                    customer=customer,
                    package=package,
                    table=target_table,
                    package_price_snapshot=package.price,
                    event_type=data["event_type"].strip(),
                    event_date=event_date,
                    start_time=start_time,
                    duration_minutes=duration_minutes,
                    end_time=end_time,
                    guest_count=guest_count,
                    special_request=(data.get("special_request") or "").strip(),
                    booking_status=EventBooking.Status.PENDING,
                )
                booking.save()

                Notification.objects.create(
                    recipient=request.user,
                    notification_type=Notification.Type.EVENT_BOOKING,
                    title=f"Event {booking.booking_code} requested",
                    message=f"{package.name} · {event_date} at {start_time.strftime('%H:%M')} (Pending).",
                    related_object_id=booking.booking_code,
                )
                notify_active_admins(
                    notification_type=Notification.Type.EVENT_BOOKING,
                    title=f"New event {booking.booking_code}",
                    message=f"{customer.full_name} · {package.name} on {event_date} ({guest_count} guests).",
                    related_object_id=booking.booking_code,
                    dedupe_prefix=f"admin_evt_req_{booking.id}",
                )
        except DjangoValidationError as exc:
            msg = _format_django_validation_error(exc)
            if "overlaps" in msg.lower() or "conflict" in msg.lower() or "full-lounge" in msg.lower():
                raise ConflictError(detail=msg, code="booking_conflict") from exc
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        booking = EventBooking.objects.select_related("package", "table", "customer__user").get(pk=booking.pk)
        return Response(EventBookingSerializer(booking).data, status=status.HTTP_201_CREATED)


class CustomerEventBookingCancelView(APIView):
    """Cancel customer's own event booking respecting the 24-hour cancellation notice."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        with transaction.atomic():
            booking = get_object_or_404(
                EventBooking.objects.select_related("package", "table", "customer__user").select_for_update(),
                pk=pk,
                customer=request.user.customer_profile,
            )
            try:
                booking.cancel()
            except DjangoValidationError as exc:
                return Response({"detail": _format_django_validation_error(exc)}, status=status.HTTP_400_BAD_REQUEST)

            Notification.objects.create(
                recipient=request.user,
                notification_type=Notification.Type.EVENT_BOOKING,
                title=f"Event {booking.booking_code} cancelled",
                message="Your event booking was cancelled.",
                related_object_id=booking.booking_code,
            )
            notify_active_admins(
                notification_type=Notification.Type.EVENT_BOOKING,
                title=f"Event {booking.booking_code} cancelled",
                message=f"Cancelled by {booking.customer.full_name}.",
                related_object_id=booking.booking_code,
                dedupe_prefix=f"admin_evt_cancel_{booking.id}",
            )
            queue_event_booking_email(booking, "CANCELLED")

        return Response(EventBookingSerializer(booking).data, status=status.HTTP_200_OK)


class AdminReservationListView(APIView):
    """Admin-only list of all table reservations."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        reservations = Reservation.objects.select_related("table", "customer__user").order_by(
            "-reservation_date", "-start_time"
        )
        return Response(ReservationSerializer(reservations, many=True).data, status=status.HTTP_200_OK)


class AdminReservationDetailView(APIView):
    """Admin-only reservation status confirmation / cancellation / completion."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        serializer = AdminBookingStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data["status"]

        allowed = {
            Reservation.Status.PENDING: {Reservation.Status.PENDING, Reservation.Status.CONFIRMED, Reservation.Status.CANCELLED},
            Reservation.Status.CONFIRMED: {Reservation.Status.CONFIRMED, Reservation.Status.COMPLETED, Reservation.Status.CANCELLED},
            Reservation.Status.COMPLETED: {Reservation.Status.COMPLETED},
            Reservation.Status.CANCELLED: {Reservation.Status.CANCELLED},
        }

        try:
            with transaction.atomic():
                reservation = get_object_or_404(
                    Reservation.objects.select_related("table", "customer__user").select_for_update(),
                    pk=pk,
                )
                if new_status not in allowed.get(reservation.status, set()):
                    return Response(
                        {"detail": f"Invalid reservation transition from {reservation.status} to {new_status}."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if new_status != reservation.status:
                    reservation.status = new_status
                    reservation.save()
                    Notification.objects.create(
                        recipient=reservation.customer.user,
                        notification_type=Notification.Type.RESERVATION,
                        title=f"Reservation {reservation.reservation_code} {reservation.get_status_display()}",
                        message=f"{reservation.table.table_label} · {reservation.get_status_display()}.",
                        related_object_id=reservation.reservation_code,
                    )
                    if new_status in {Reservation.Status.CONFIRMED, Reservation.Status.CANCELLED}:
                        queue_reservation_email(reservation, new_status)
        except DjangoValidationError as exc:
            msg = _format_django_validation_error(exc)
            if "overlaps" in msg.lower() or "conflict" in msg.lower():
                raise ConflictError(detail=msg, code="booking_conflict") from exc
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        return Response(ReservationSerializer(reservation).data, status=status.HTTP_200_OK)


class AdminEventBookingListView(APIView):
    """Admin-only list of all event bookings."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        bookings = EventBooking.objects.select_related("package", "table", "customer__user").order_by(
            "-event_date", "-start_time"
        )
        return Response(EventBookingSerializer(bookings, many=True).data, status=status.HTTP_200_OK)


class AdminEventBookingDetailView(APIView):
    """Admin-only event booking status confirmation / cancellation / completion."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        serializer = AdminBookingStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data["status"]

        allowed = {
            EventBooking.Status.PENDING: {EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED, EventBooking.Status.CANCELLED},
            EventBooking.Status.CONFIRMED: {EventBooking.Status.CONFIRMED, EventBooking.Status.COMPLETED, EventBooking.Status.CANCELLED},
            EventBooking.Status.COMPLETED: {EventBooking.Status.COMPLETED},
            EventBooking.Status.CANCELLED: {EventBooking.Status.CANCELLED},
        }

        try:
            with transaction.atomic():
                booking = get_object_or_404(
                    EventBooking.objects.select_related("package", "table", "customer__user").select_for_update(),
                    pk=pk,
                )
                if new_status not in allowed.get(booking.booking_status, set()):
                    return Response(
                        {"detail": f"Invalid event booking transition from {booking.booking_status} to {new_status}."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if new_status != booking.booking_status:
                    booking.booking_status = new_status
                    booking.save()
                    Notification.objects.create(
                        recipient=booking.customer.user,
                        notification_type=Notification.Type.EVENT_BOOKING,
                        title=f"Event {booking.booking_code} {booking.get_booking_status_display()}",
                        message=f"{booking.package.name} · {booking.get_booking_status_display()}.",
                        related_object_id=booking.booking_code,
                    )
                    if new_status in {EventBooking.Status.CONFIRMED, EventBooking.Status.CANCELLED}:
                        queue_event_booking_email(booking, new_status)
        except DjangoValidationError as exc:
            msg = _format_django_validation_error(exc)
            if "overlaps" in msg.lower() or "conflict" in msg.lower():
                raise ConflictError(detail=msg, code="booking_conflict") from exc
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        return Response(EventBookingSerializer(booking).data, status=status.HTTP_200_OK)
