import csv
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.paginator import Paginator
from django.db.models import Avg, Count, DecimalField, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import (
    Customer,
    EventBooking,
    Feedback,
    MenuCategory,
    Order,
    OrderItem,
    Payment,
    Reservation,
)
from .permissions import IsCafeAdmin

IST = ZoneInfo("Asia/Kolkata")


def _ist_today():
    return timezone.now().astimezone(IST).date()


def _ist_bounds(start_date, end_date):
    start_dt = datetime.combine(start_date, time.min, tzinfo=IST)
    end_dt = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=IST)
    return start_dt, end_dt


def _parse_report_range(request):
    today = _ist_today()
    period = (request.query_params.get("period") or "monthly").strip().lower()
    if period == "daily":
        return period, today, today, None
    if period == "weekly":
        return period, today - timedelta(days=6), today, None
    if period == "monthly":
        return period, today - timedelta(days=29), today, None
    if period == "custom":
        start_str = (request.query_params.get("start_date") or "").strip()
        end_str = (request.query_params.get("end_date") or "").strip()
        if not start_str or not end_str:
            return None, None, None, Response(
                {"detail": "start_date and end_date (YYYY-MM-DD) are required for custom range."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            start_d = datetime.strptime(start_str, "%Y-%m-%d").date()
            end_d = datetime.strptime(end_str, "%Y-%m-%d").date()
        except ValueError:
            return None, None, None, Response(
                {"detail": "Invalid date format. Expected YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if start_d > end_d:
            return None, None, None, Response(
                {"detail": "start_date cannot be after end_date."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return period, start_d, end_d, None
    return None, None, None, Response(
        {"detail": "Invalid period. Use daily, weekly, monthly, or custom."},
        status=status.HTTP_400_BAD_REQUEST,
    )


class AdminDashboardStatsView(APIView):
    """Real-time MySQL KPIs and recent activity for the Admin Dashboard."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        today = _ist_today()
        today_start, today_end = _ist_bounds(today, today)

        today_revenue = (
            Payment.objects.filter(
                payment_status=Payment.Status.PAID,
                paid_at__gte=today_start,
                paid_at__lt=today_end,
            ).aggregate(total=Coalesce(Sum("amount"), Value(Decimal("0.00"))))["total"]
        )
        total_revenue = (
            Payment.objects.filter(payment_status=Payment.Status.PAID).aggregate(
                total=Coalesce(Sum("amount"), Value(Decimal("0.00")))
            )["total"]
        )
        refunded_total = (
            Payment.objects.filter(payment_status=Payment.Status.REFUNDED).aggregate(
                total=Coalesce(Sum("amount"), Value(Decimal("0.00")))
            )["total"]
        )
        pending_payments = Payment.objects.filter(payment_status=Payment.Status.PENDING).aggregate(
            cnt=Count("id"),
            total=Coalesce(Sum("amount"), Value(Decimal("0.00"))),
        )

        total_orders = Order.objects.count()
        pending_orders = Order.objects.filter(
            order_status__in=(Order.Status.PREPARING, Order.Status.READY)
        ).count()
        total_customers = Customer.objects.count()

        upcoming_reservations = Reservation.objects.filter(
            reservation_date__gte=today,
            status__in=(Reservation.Status.PENDING, Reservation.Status.CONFIRMED),
        ).count()
        upcoming_events = EventBooking.objects.filter(
            event_date__gte=today,
            booking_status__in=(EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED),
        ).count()

        avg_rating = Feedback.objects.aggregate(avg=Avg("rating"))["avg"] or 0.0

        recent_orders = [
            {
                "id": o.id,
                "order_number": o.order_number,
                "customer_name": o.customer.full_name,
                "total_amount": f"{o.total_amount:.2f}",
                "order_status": o.order_status,
            }
            for o in Order.objects.select_related("customer").order_by("-created_at")[:5]
        ]

        recent_res = [
            {
                "code": r.reservation_code,
                "customer_name": r.customer.full_name,
                "kind": f"Table ({r.table.table_label})",
                "status": r.status,
                "date": r.reservation_date.isoformat(),
            }
            for r in Reservation.objects.select_related("customer", "table").order_by("-created_at")[:5]
        ]
        recent_evt = [
            {
                "code": ev.booking_code,
                "customer_name": ev.customer.full_name,
                "kind": ev.event_type,
                "status": ev.booking_status,
                "date": ev.event_date.isoformat(),
            }
            for ev in EventBooking.objects.select_related("customer").order_by("-created_at")[:5]
        ]
        recent_bookings = sorted(recent_res + recent_evt, key=lambda x: x["date"], reverse=True)[:5]

        return Response(
            {
                "today_revenue": f"{today_revenue:.2f}",
                "total_revenue": f"{total_revenue:.2f}",
                "refunded_total": f"{refunded_total:.2f}",
                "pending_payments_count": pending_payments["cnt"],
                "pending_payments_amount": f"{pending_payments['total']:.2f}",
                "total_orders": total_orders,
                "pending_orders": pending_orders,
                "total_customers": total_customers,
                "upcoming_reservations": upcoming_reservations,
                "upcoming_events": upcoming_events,
                "upcoming_bookings": upcoming_reservations + upcoming_events,
                "average_rating": round(float(avg_rating), 1),
                "recent_orders": recent_orders,
                "recent_bookings": recent_bookings,
            },
            status=status.HTTP_200_OK,
        )


class AdminCustomerListView(APIView):
    """Admin-only paginated customer directory with search, status filter, and MySQL aggregates."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        orders_sq = (
            Order.objects.filter(customer=OuterRef("pk"))
            .values("customer")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        res_sq = (
            Reservation.objects.filter(customer=OuterRef("pk"))
            .values("customer")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        evt_sq = (
            EventBooking.objects.filter(customer=OuterRef("pk"))
            .values("customer")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        paid_sq = (
            Payment.objects.filter(customer=OuterRef("pk"), payment_status=Payment.Status.PAID)
            .values("customer")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )

        qs = (
            Customer.objects.select_related("user")
            .annotate(
                orders_count=Coalesce(Subquery(orders_sq, output_field=IntegerField()), Value(0)),
                reservations_count=Coalesce(Subquery(res_sq, output_field=IntegerField()), Value(0)),
                events_count=Coalesce(Subquery(evt_sq, output_field=IntegerField()), Value(0)),
                paid_spend=Coalesce(
                    Subquery(paid_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                    Value(Decimal("0.00")),
                ),
            )
            .order_by("-created_at")
        )

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(customer_code__icontains=search)
                | Q(full_name__icontains=search)
                | Q(user__email__icontains=search)
                | Q(phone_no__icontains=search)
            )

        active_filter = (request.query_params.get("status") or "").strip().lower()
        if active_filter == "active":
            qs = qs.filter(user__is_active=True)
        elif active_filter == "inactive":
            qs = qs.filter(user__is_active=False)

        try:
            page_num = max(1, int(request.query_params.get("page") or 1))
            page_size = min(50, max(1, int(request.query_params.get("page_size") or 10)))
        except ValueError:
            return Response({"detail": "Invalid pagination parameters."}, status=status.HTTP_400_BAD_REQUEST)

        paginator = Paginator(qs, page_size)
        page_obj = paginator.get_page(page_num)

        results = [
            {
                "id": c.id,
                "customer_code": c.customer_code,
                "full_name": c.full_name,
                "email": c.user.email,
                "phone_no": c.phone_no,
                "address": c.address,
                "is_active": c.user.is_active,
                "orders_count": c.orders_count,
                "bookings_count": c.reservations_count + c.events_count,
                "paid_spend": f"{c.paid_spend:.2f}",
                "created_at": c.created_at.isoformat(),
            }
            for c in page_obj.object_list
        ]

        return Response(
            {
                "count": paginator.count,
                "page": page_obj.number,
                "total_pages": paginator.num_pages,
                "has_next": page_obj.has_next(),
                "has_previous": page_obj.has_previous(),
                "results": results,
            },
            status=status.HTTP_200_OK,
        )


class AdminReportsView(APIView):
    """Admin-only date-range analytics in Asia/Kolkata timezone (paid revenue & refunds)."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        period, start_d, end_d, err_resp = _parse_report_range(request)
        if err_resp is not None:
            return err_resp

        start_dt, end_dt = _ist_bounds(start_d, end_d)

        orders_qs = Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        paid_qs = Payment.objects.filter(
            payment_status=Payment.Status.PAID,
            paid_at__gte=start_dt,
            paid_at__lt=end_dt,
        )
        refunded_qs = Payment.objects.filter(
            payment_status=Payment.Status.REFUNDED,
            created_at__gte=start_dt,
            created_at__lt=end_dt,
        )
        pending_qs = Payment.objects.filter(
            payment_status=Payment.Status.PENDING,
            created_at__gte=start_dt,
            created_at__lt=end_dt,
        )

        collected_revenue = paid_qs.aggregate(total=Coalesce(Sum("amount"), Value(Decimal("0.00"))))["total"]
        refunded_amount = refunded_qs.aggregate(total=Coalesce(Sum("amount"), Value(Decimal("0.00"))))["total"]
        pending_amount = pending_qs.aggregate(total=Coalesce(Sum("amount"), Value(Decimal("0.00"))))["total"]

        reservations_count = Reservation.objects.filter(
            reservation_date__gte=start_d, reservation_date__lte=end_d
        ).count()
        events_count = EventBooking.objects.filter(
            event_date__gte=start_d, event_date__lte=end_d
        ).count()
        avg_rating = Feedback.objects.filter(
            created_at__gte=start_dt, created_at__lt=end_dt
        ).aggregate(avg=Avg("rating"))["avg"]
        if avg_rating is None:
            avg_rating = Feedback.objects.aggregate(avg=Avg("rating"))["avg"] or 0.0

        # Daily sales series (in Asia/Kolkata)
        daily_paid = {
            row["day"].isoformat(): row["rev"]
            for row in paid_qs.annotate(day=TruncDate("paid_at", tzinfo=IST))
            .values("day")
            .annotate(rev=Coalesce(Sum("amount"), Value(Decimal("0.00"))))
            if row["day"]
        }
        daily_orders = {
            row["day"].isoformat(): row["cnt"]
            for row in orders_qs.annotate(day=TruncDate("created_at", tzinfo=IST))
            .values("day")
            .annotate(cnt=Count("id"))
            if row["day"]
        }

        daily_sales = []
        cursor = start_d
        while cursor <= end_d and len(daily_sales) < 62:
            iso = cursor.isoformat()
            daily_sales.append(
                {
                    "date": iso,
                    "orders_count": daily_orders.get(iso, 0),
                    "revenue": f"{daily_paid.get(iso, Decimal('0.00')):.2f}",
                }
            )
            cursor += timedelta(days=1)

        # Popular menu items (from paid orders only so unpaid/cancelled orders don't inflate sales)
        popular_items = [
            {
                "item_name": row["item_name_snapshot"],
                "quantity_sold": row["qty"],
                "revenue": f"{row['rev']:.2f}",
            }
            for row in OrderItem.objects.filter(
                order__payments__payment_status=Payment.Status.PAID,
                order__payments__paid_at__gte=start_dt,
                order__payments__paid_at__lt=end_dt,
            )
            .values("item_name_snapshot")
            .annotate(
                qty=Coalesce(Sum("quantity"), 0),
                rev=Coalesce(Sum("line_total"), Value(Decimal("0.00"))),
            )
            .order_by("-qty", "-rev")[:8]
        ]

        # Payment method breakdown
        payment_breakdown = []
        for method_code, method_label in Payment.Method.choices:
            m_paid = paid_qs.filter(payment_method=method_code).aggregate(
                cnt=Count("id"), total=Coalesce(Sum("amount"), Value(Decimal("0.00")))
            )
            m_pending = pending_qs.filter(payment_method=method_code).aggregate(
                cnt=Count("id"), total=Coalesce(Sum("amount"), Value(Decimal("0.00")))
            )
            m_ref = refunded_qs.filter(payment_method=method_code).aggregate(
                cnt=Count("id"), total=Coalesce(Sum("amount"), Value(Decimal("0.00")))
            )
            payment_breakdown.append(
                {
                    "method": method_code,
                    "label": method_label,
                    "paid_count": m_paid["cnt"],
                    "paid_amount": f"{m_paid['total']:.2f}",
                    "pending_count": m_pending["cnt"],
                    "pending_amount": f"{m_pending['total']:.2f}",
                    "refunded_amount": f"{m_ref['total']:.2f}",
                }
            )

        category_breakdown = [
            {
                "name": cat.name,
                "total_items": cat.total_items,
                "available_items": cat.available_items,
            }
            for cat in MenuCategory.objects.filter(is_active=True)
            .annotate(
                total_items=Count("items"),
                available_items=Count("items", filter=Q(items__is_available=True)),
            )
            .order_by("display_order", "id")
        ]

        return Response(
            {
                "period": period,
                "start_date": start_d.isoformat(),
                "end_date": end_d.isoformat(),
                "summary": {
                    "total_orders": orders_qs.count(),
                    "completed_orders": orders_qs.filter(order_status=Order.Status.COMPLETED).count(),
                    "cancelled_orders": orders_qs.filter(order_status=Order.Status.CANCELLED).count(),
                    "collected_revenue": f"{collected_revenue:.2f}",
                    "refunded_amount": f"{refunded_amount:.2f}",
                    "pending_payments_amount": f"{pending_amount:.2f}",
                    "reservations_count": reservations_count,
                    "events_count": events_count,
                    "average_rating": round(float(avg_rating), 1),
                },
                "daily_sales": daily_sales,
                "popular_items": popular_items,
                "payment_breakdown": payment_breakdown,
                "category_breakdown": category_breakdown,
            },
            status=status.HTTP_200_OK,
        )


class AdminReportExportCSVView(APIView):
    """Export privacy-safe financial & order report CSV (no customer PII)."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        _, start_d, end_d, err_resp = _parse_report_range(request)
        if err_resp is not None:
            return err_resp

        start_dt, end_dt = _ist_bounds(start_d, end_d)
        payments = (
            Payment.objects.select_related("order", "customer")
            .filter(created_at__gte=start_dt, created_at__lt=end_dt)
            .order_by("-created_at")
        )

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="bloom-bite-report-{start_d.isoformat()}-to-{end_d.isoformat()}.csv"'
        )

        writer = csv.writer(response)
        writer.writerow(
            [
                "Order Number",
                "Customer Code",
                "Date (IST)",
                "Service Type",
                "Order Status",
                "Payment Method",
                "Payment Status",
                "Collected Amount (INR)",
                "Refunded Amount (INR)",
            ]
        )

        def _csv_safe(val):
            s = str(val)
            return ("'" + s) if s and s[0] in ("=", "+", "-", "@") else s

        total_collected = Decimal("0.00")
        total_refunded = Decimal("0.00")
        for p in payments:
            ist_date = p.created_at.astimezone(IST).strftime("%Y-%m-%d %H:%M")
            collected = p.amount if p.payment_status == Payment.Status.PAID else Decimal("0.00")
            refunded = p.amount if p.payment_status == Payment.Status.REFUNDED else Decimal("0.00")
            total_collected += collected
            total_refunded += refunded
            writer.writerow(
                [
                    _csv_safe(p.order.order_number),
                    _csv_safe(p.customer.customer_code),
                    ist_date,
                    _csv_safe(p.order.service_type),
                    _csv_safe(p.order.order_status),
                    _csv_safe(p.payment_method),
                    _csv_safe(p.payment_status),
                    f"{collected:.2f}",
                    f"{refunded:.2f}",
                ]
            )

        writer.writerow([])
        writer.writerow(["TOTAL", "", "", "", "", "", "", f"{total_collected:.2f}", f"{total_refunded:.2f}"])
        return response
