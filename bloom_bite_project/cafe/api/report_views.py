import csv
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.paginator import Paginator
from django.db.models import Avg, Count, DecimalField, ExpressionWrapper, F, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import (
    Coupon,
    CouponRedemption,
    Customer,
    EventBooking,
    Feedback,
    MarkupRule,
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

        active_orders_qs = Order.objects.exclude(order_status=Order.Status.CANCELLED)
        total_coupon_discounts = active_orders_qs.aggregate(
            total=Coalesce(Sum("discount_amount"), Value(Decimal("0.00")))
        )["total"]
        today_coupon_discounts = active_orders_qs.filter(
            created_at__gte=today_start,
            created_at__lt=today_end,
        ).aggregate(total=Coalesce(Sum("discount_amount"), Value(Decimal("0.00"))))["total"]
        zero_value_orders_count = active_orders_qs.filter(total_amount=Decimal("0.00")).count()

        markup_expr = ExpressionWrapper(
            F("markup_amount_snapshot") * F("quantity"),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
        total_markup_amount = (
            OrderItem.objects.exclude(order__order_status=Order.Status.CANCELLED)
            .aggregate(total=Coalesce(Sum(markup_expr), Value(Decimal("0.00"))))["total"]
        )

        # 7-day IST sales trend for the dashboard chart (computed in Python IST to avoid MySQL tzinfo table dependency)
        week_start = today - timedelta(days=6)
        week_start_dt, week_end_dt = _ist_bounds(week_start, today)
        dash_daily_paid = {}
        for paid_at, amt in Payment.objects.filter(
            payment_status=Payment.Status.PAID,
            paid_at__gte=week_start_dt,
            paid_at__lt=week_end_dt,
        ).values_list("paid_at", "amount"):
            if paid_at:
                d_iso = paid_at.astimezone(IST).date().isoformat()
                dash_daily_paid[d_iso] = dash_daily_paid.get(d_iso, Decimal("0.00")) + (amt or Decimal("0.00"))

        dash_daily_orders = {}
        for created_at in Order.objects.filter(
            created_at__gte=week_start_dt,
            created_at__lt=week_end_dt,
        ).values_list("created_at", flat=True):
            if created_at:
                d_iso = created_at.astimezone(IST).date().isoformat()
                dash_daily_orders[d_iso] = dash_daily_orders.get(d_iso, 0) + 1
        daily_sales = []
        cursor = week_start
        while cursor <= today:
            iso = cursor.isoformat()
            daily_sales.append(
                {
                    "date": iso,
                    "orders_count": dash_daily_orders.get(iso, 0),
                    "revenue": f"{dash_daily_paid.get(iso, Decimal('0.00')):.2f}",
                }
            )
            cursor += timedelta(days=1)

        recent_orders = [
            {
                "id": o.id,
                "order_number": o.order_number,
                "customer_name": o.display_customer_name,
                "total_amount": f"{o.total_amount:.2f}",
                "discount_amount": f"{o.discount_amount:.2f}",
                "order_status": o.order_status,
                "is_zero_value": o.total_amount == Decimal("0.00"),
            }
            for o in Order.objects.select_related("customer").order_by("-created_at")[:6]
        ]

        recent_res = [
            {
                "code": r.reservation_code,
                "customer_name": r.customer.full_name,
                "kind": f"Table ({r.table.table_label})",
                "status": r.status,
                "date": r.reservation_date.isoformat(),
                "time": r.start_time.strftime("%H:%M"),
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
                "time": ev.start_time.strftime("%H:%M"),
            }
            for ev in EventBooking.objects.select_related("customer").order_by("-created_at")[:5]
        ]
        recent_bookings = sorted(recent_res + recent_evt, key=lambda x: x["date"], reverse=True)[:5]

        upcoming_res_list = [
            {
                "code": r.reservation_code,
                "customer_name": r.customer.full_name,
                "kind": f"Table ({r.table.table_label})",
                "guests": r.guest_count,
                "status": r.status,
                "date": r.reservation_date.isoformat(),
                "time": r.start_time.strftime("%H:%M"),
            }
            for r in Reservation.objects.select_related("customer", "table")
            .filter(
                reservation_date__gte=today,
                status__in=(Reservation.Status.PENDING, Reservation.Status.CONFIRMED),
            )
            .order_by("reservation_date", "start_time")[:6]
        ]
        upcoming_evt_list = [
            {
                "code": ev.booking_code,
                "customer_name": ev.customer.full_name,
                "kind": ev.event_type,
                "guests": ev.guest_count,
                "status": ev.booking_status,
                "date": ev.event_date.isoformat(),
                "time": ev.start_time.strftime("%H:%M"),
            }
            for ev in EventBooking.objects.select_related("customer")
            .filter(
                event_date__gte=today,
                booking_status__in=(EventBooking.Status.PENDING, EventBooking.Status.CONFIRMED),
            )
            .order_by("event_date", "start_time")[:6]
        ]
        upcoming_bookings_list = sorted(
            upcoming_res_list + upcoming_evt_list,
            key=lambda x: (x["date"], x["time"]),
        )[:6]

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
                "reservations_count": Reservation.objects.count(),
                "events_count": EventBooking.objects.count(),
                "average_rating": round(float(avg_rating), 1),
                "total_coupon_discounts": f"{total_coupon_discounts:.2f}",
                "today_coupon_discounts": f"{today_coupon_discounts:.2f}",
                "total_markup_amount": f"{total_markup_amount:.2f}",
                "zero_value_orders_count": zero_value_orders_count,
                "daily_sales": daily_sales,
                "recent_orders": recent_orders,
                "recent_bookings": recent_bookings,
                "upcoming_bookings_list": upcoming_bookings_list,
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


def _csv_safe(val):
    s = "" if val is None else str(val)
    return ("'" + s) if s and s[0] in ("=", "+", "-", "@", "\t", "\r") else s


def _paginate_list(items, page_num, page_size):
    paginator = Paginator(items, page_size)
    page_obj = paginator.get_page(page_num)
    return {
        "count": paginator.count,
        "page": page_obj.number,
        "total_pages": paginator.num_pages,
        "has_next": page_obj.has_next(),
        "has_previous": page_obj.has_previous(),
        "results": list(page_obj.object_list),
    }


def _get_report_rows(report_type, start_d, end_d, start_dt, end_dt, search="", sort=""):
    """Build privacy-safe, snapshot-accurate report rows for Phase 13B/13C."""
    s = (search or "").strip().lower()
    sort_key = (sort or "").strip()

    if report_type == "orders":
        qs = (
            Order.objects.select_related("customer")
            .prefetch_related("items", "payments")
            .filter(created_at__gte=start_dt, created_at__lt=end_dt)
            .order_by("-created_at")
        )
        if s:
            qs = qs.filter(
                Q(order_number__icontains=s)
                | Q(customer__customer_code__icontains=s)
                | Q(customer__full_name__icontains=s)
                | Q(coupon_code_snapshot__icontains=s)
                | Q(order_status__icontains=s)
            )
        rows = []
        for o in qs:
            item_markup = sum((it.markup_amount_snapshot * it.quantity for it in o.items.all()), Decimal("0.00"))
            pay = o.payments.order_by("-created_at").first()
            pay_status = "SETTLED_FREE" if o.total_amount == Decimal("0.00") else (pay.payment_status if pay else "UNPAID")
            pay_method = "COUPON_100" if o.total_amount == Decimal("0.00") else (pay.payment_method if pay else "-")
            rows.append(
                {
                    "order_number": o.order_number,
                    "customer_code": o.customer.customer_code if o.customer_id else "WALKIN",
                    "customer_name": o.display_customer_name,
                    "service_type": o.service_type,
                    "order_status": o.order_status,
                    "payment_method": pay_method,
                    "payment_status": pay_status,
                    "subtotal_amount": f"{o.subtotal_amount:.2f}",
                    "markup_amount": f"{item_markup:.2f}",
                    "discount_amount": f"{o.discount_amount:.2f}",
                    "coupon_code": o.coupon_code_snapshot or "-",
                    "total_amount": f"{o.total_amount:.2f}",
                    "is_zero_value": o.total_amount == Decimal("0.00"),
                    "created_at_ist": o.created_at.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
                }
            )
        if sort_key == "total_asc":
            rows.sort(key=lambda r: Decimal(r["total_amount"]))
        elif sort_key == "total_desc":
            rows.sort(key=lambda r: Decimal(r["total_amount"]), reverse=True)
        elif sort_key == "discount_desc":
            rows.sort(key=lambda r: Decimal(r["discount_amount"]), reverse=True)
        return rows

    if report_type == "payments":
        qs = (
            Payment.objects.select_related("order", "customer")
            .filter(created_at__gte=start_dt, created_at__lt=end_dt)
            .order_by("-created_at")
        )
        if s:
            qs = qs.filter(
                Q(order__order_number__icontains=s)
                | Q(customer__customer_code__icontains=s)
                | Q(payment_method__icontains=s)
                | Q(payment_status__icontains=s)
                | Q(transaction_ref__icontains=s)
            )
        rows = [
            {
                "order_number": p.order.order_number,
                "customer_code": p.customer.customer_code,
                "payment_method": p.payment_method,
                "payment_status": p.payment_status,
                "amount": f"{p.amount:.2f}",
                "gateway_ref": p.transaction_ref or "-",
                "created_at_ist": p.created_at.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
                "paid_at_ist": p.paid_at.astimezone(IST).strftime("%Y-%m-%d %H:%M") if p.paid_at else "-",
            }
            for p in qs
        ]
        if sort_key == "amount_asc":
            rows.sort(key=lambda r: Decimal(r["amount"]))
        elif sort_key == "amount_desc":
            rows.sort(key=lambda r: Decimal(r["amount"]), reverse=True)
        return rows

    if report_type == "menu":
        # Historical OrderItem snapshots for paid orders or active zero-value orders
        item_qs = (
            OrderItem.objects.filter(
                order__created_at__gte=start_dt,
                order__created_at__lt=end_dt,
            )
            .exclude(order__order_status=Order.Status.CANCELLED)
            .filter(
                Q(order__payments__payment_status=Payment.Status.PAID)
                | Q(order__total_amount=Decimal("0.00"))
            )
            .distinct()
        )
        if s:
            item_qs = item_qs.filter(
                Q(item_name_snapshot__icontains=s)
                | Q(menu_item__category__name__icontains=s)
            )
        agg = {}
        for it in item_qs.select_related("menu_item__category"):
            key = it.item_name_snapshot
            cat_name = it.menu_item.category.name if (it.menu_item and it.menu_item.category) else "Uncategorized"
            if key not in agg:
                agg[key] = {
                    "item_name": key,
                    "category": cat_name,
                    "quantity_sold": 0,
                    "base_total": Decimal("0.00"),
                    "markup_total": Decimal("0.00"),
                    "selling_total": Decimal("0.00"),
                }
            agg[key]["quantity_sold"] += it.quantity
            base_unit = it.base_price_snapshot if it.base_price_snapshot is not None else it.unit_price_snapshot
            agg[key]["base_total"] += base_unit * it.quantity
            agg[key]["markup_total"] += it.markup_amount_snapshot * it.quantity
            agg[key]["selling_total"] += it.line_total
        rows = [
            {
                "item_name": v["item_name"],
                "category": v["category"],
                "quantity_sold": v["quantity_sold"],
                "base_total": f"{v['base_total']:.2f}",
                "markup_total": f"{v['markup_total']:.2f}",
                "selling_total": f"{v['selling_total']:.2f}",
            }
            for v in agg.values()
        ]
        if sort_key == "name_asc":
            rows.sort(key=lambda r: r["item_name"].lower())
        elif sort_key == "revenue_desc":
            rows.sort(key=lambda r: Decimal(r["selling_total"]), reverse=True)
        else:
            rows.sort(key=lambda r: (r["quantity_sold"], Decimal(r["selling_total"])), reverse=True)
        return rows

    if report_type == "markups":
        # Historical markup snapshot breakdown (grouped by applied markup % + active rule summary)
        item_qs = (
            OrderItem.objects.filter(
                order__created_at__gte=start_dt,
                order__created_at__lt=end_dt,
            )
            .exclude(order__order_status=Order.Status.CANCELLED)
        )
        if s:
            item_qs = item_qs.filter(
                Q(item_name_snapshot__icontains=s)
                | Q(markup_percentage_snapshot__icontains=s)
            )
        rows = []
        for it in item_qs.select_related("order").order_by("-order__created_at"):
            base_unit = it.base_price_snapshot if it.base_price_snapshot is not None else it.unit_price_snapshot
            rows.append(
                {
                    "order_number": it.order.order_number,
                    "item_name": it.item_name_snapshot,
                    "quantity": it.quantity,
                    "base_amount": f"{(base_unit * it.quantity):.2f}",
                    "markup_percentage": f"{it.markup_percentage_snapshot:.2f}",
                    "markup_amount": f"{(it.markup_amount_snapshot * it.quantity):.2f}",
                    "selling_amount": f"{it.line_total:.2f}",
                    "created_at_ist": it.order.created_at.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
                }
            )
        if sort_key == "markup_desc":
            rows.sort(key=lambda r: Decimal(r["markup_amount"]), reverse=True)
        elif sort_key == "markup_asc":
            rows.sort(key=lambda r: Decimal(r["markup_amount"]))
        return rows

    if report_type == "coupons":
        coupons_qs = Coupon.objects.all().order_by("-created_at")
        if s:
            coupons_qs = coupons_qs.filter(Q(code__icontains=s) | Q(description__icontains=s))
        coupon_list = list(coupons_qs)
        red_stats = {}
        if coupon_list:
            agg_rows = (
                CouponRedemption.objects.filter(
                    coupon_id__in=[c.id for c in coupon_list],
                    redeemed_at__gte=start_dt,
                    redeemed_at__lt=end_dt,
                )
                .values("coupon_id")
                .annotate(
                    applied_count=Count("id", filter=Q(status=CouponRedemption.Status.APPLIED)),
                    released_count=Count("id", filter=Q(status=CouponRedemption.Status.RELEASED)),
                    disc_sum=Coalesce(
                        Sum("discount_amount", filter=Q(status=CouponRedemption.Status.APPLIED)),
                        Value(Decimal("0.00")),
                    ),
                    ord_sum=Coalesce(
                        Sum("order__total_amount", filter=Q(status=CouponRedemption.Status.APPLIED)),
                        Value(Decimal("0.00")),
                    ),
                )
            )
            red_stats = {row["coupon_id"]: row for row in agg_rows}

        rows = []
        for c in coupon_list:
            st = red_stats.get(c.id, {})
            rows.append(
                {
                    "code": c.code,
                    "title": c.description or c.code,
                    "discount_type": c.discount_type,
                    "discount_value": f"{c.discount_value:.2f}",
                    "applied_count": st.get("applied_count", 0),
                    "released_count": st.get("released_count", 0),
                    "total_discount_given": f"{st.get('disc_sum', Decimal('0.00')):.2f}",
                    "net_orders_total": f"{st.get('ord_sum', Decimal('0.00')):.2f}",
                    "is_active": c.is_active,
                }
            )
        if sort_key == "discount_desc":
            rows.sort(key=lambda r: Decimal(r["total_discount_given"]), reverse=True)
        elif sort_key == "uses_desc":
            rows.sort(key=lambda r: r["applied_count"], reverse=True)
        return rows

    if report_type == "customers":
        orders_sq = (
            Order.objects.filter(customer=OuterRef("pk"), created_at__gte=start_dt, created_at__lt=end_dt)
            .values("customer")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        paid_sq = (
            Payment.objects.filter(
                customer=OuterRef("pk"),
                payment_status=Payment.Status.PAID,
                paid_at__gte=start_dt,
                paid_at__lt=end_dt,
            )
            .values("customer")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )
        disc_sq = (
            Order.objects.filter(customer=OuterRef("pk"), created_at__gte=start_dt, created_at__lt=end_dt)
            .exclude(order_status=Order.Status.CANCELLED)
            .values("customer")
            .annotate(total=Sum("discount_amount"))
            .values("total")[:1]
        )
        res_sq = (
            Reservation.objects.filter(customer=OuterRef("pk"), reservation_date__gte=start_d, reservation_date__lte=end_d)
            .values("customer")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        evt_sq = (
            EventBooking.objects.filter(customer=OuterRef("pk"), event_date__gte=start_d, event_date__lte=end_d)
            .values("customer")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        qs = Customer.objects.annotate(
            orders_count=Coalesce(Subquery(orders_sq, output_field=IntegerField()), Value(0)),
            paid_spend=Coalesce(
                Subquery(paid_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                Value(Decimal("0.00")),
            ),
            discounts_received=Coalesce(
                Subquery(disc_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                Value(Decimal("0.00")),
            ),
            res_count=Coalesce(Subquery(res_sq, output_field=IntegerField()), Value(0)),
            evt_count=Coalesce(Subquery(evt_sq, output_field=IntegerField()), Value(0)),
        ).order_by("-paid_spend", "-orders_count", "id")
        if s:
            qs = qs.filter(Q(customer_code__icontains=s) | Q(full_name__icontains=s))
        rows = [
            {
                "customer_code": c.customer_code,
                "full_name": c.full_name,
                "orders_count": c.orders_count,
                "bookings_count": c.res_count + c.evt_count,
                "discounts_received": f"{c.discounts_received:.2f}",
                "paid_spend": f"{c.paid_spend:.2f}",
            }
            for c in qs
        ]
        if sort_key == "orders_desc":
            rows.sort(key=lambda r: r["orders_count"], reverse=True)
        elif sort_key == "name_asc":
            rows.sort(key=lambda r: r["full_name"].lower())
        return rows

    if report_type == "bookings":
        res_qs = Reservation.objects.select_related("customer", "table").filter(
            reservation_date__gte=start_d, reservation_date__lte=end_d
        )
        evt_qs = EventBooking.objects.select_related("customer").filter(
            event_date__gte=start_d, event_date__lte=end_d
        )
        rows = []
        for r in res_qs:
            rows.append(
                {
                    "code": r.reservation_code,
                    "booking_type": "Table Reservation",
                    "customer_code": r.customer.customer_code,
                    "customer_name": r.customer.full_name,
                    "details": f"{r.table.table_label} ({r.guest_count} guests)",
                    "date": r.reservation_date.isoformat(),
                    "time": r.start_time.strftime("%H:%M"),
                    "status": r.status,
                }
            )
        for ev in evt_qs:
            rows.append(
                {
                    "code": ev.booking_code,
                    "booking_type": "Event Booking",
                    "customer_code": ev.customer.customer_code,
                    "customer_name": ev.customer.full_name,
                    "details": f"{ev.event_type} ({ev.guest_count} guests, Package ₹{ev.package_price_snapshot:.2f})",
                    "date": ev.event_date.isoformat(),
                    "time": ev.start_time.strftime("%H:%M"),
                    "status": ev.booking_status,
                }
            )
        if s:
            rows = [
                r
                for r in rows
                if s in r["code"].lower()
                or s in r["customer_name"].lower()
                or s in r["customer_code"].lower()
                or s in r["details"].lower()
                or s in r["status"].lower()
            ]
        if sort_key == "date_asc":
            rows.sort(key=lambda r: (r["date"], r["time"]))
        elif sort_key == "status_asc":
            rows.sort(key=lambda r: r["status"])
        else:
            rows.sort(key=lambda r: (r["date"], r["time"]), reverse=True)
        return rows

    if report_type == "feedback":
        qs = (
            Feedback.objects.select_related("customer", "order")
            .filter(created_at__gte=start_dt, created_at__lt=end_dt)
            .order_by("-created_at")
        )
        if s:
            qs = qs.filter(
                Q(order__order_number__icontains=s)
                | Q(customer__customer_code__icontains=s)
                | Q(review__icontains=s)
            )
        rows = [
            {
                "order_number": fb.order.order_number,
                "customer_code": fb.customer.customer_code,
                "rating": fb.rating,
                "comment": fb.review,
                "is_published": fb.is_published,
                "created_at_ist": fb.created_at.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
            }
            for fb in qs
        ]
        if sort_key == "rating_desc":
            rows.sort(key=lambda r: r["rating"], reverse=True)
        elif sort_key == "rating_asc":
            rows.sort(key=lambda r: r["rating"])
        return rows

    return None


class AdminReportsView(APIView):
    """Admin-only date-range analytics in Asia/Kolkata timezone (paid revenue & refunds)."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        period, start_d, end_d, err_resp = _parse_report_range(request)
        if err_resp is not None:
            return err_resp

        report_type = (request.query_params.get("report_type") or "overview").strip().lower()
        valid_types = {"overview", "orders", "payments", "menu", "markups", "coupons", "customers", "bookings", "feedback"}
        if report_type not in valid_types:
            return Response({"detail": "Invalid report_type."}, status=status.HTTP_400_BAD_REQUEST)

        start_dt, end_dt = _ist_bounds(start_d, end_d)

        orders_qs = Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        active_orders_qs = orders_qs.exclude(order_status=Order.Status.CANCELLED)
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
        completed_sales_amount = orders_qs.filter(order_status=Order.Status.COMPLETED).aggregate(
            total=Coalesce(Sum("total_amount"), Value(Decimal("0.00")))
        )["total"]
        total_coupon_discounts = active_orders_qs.aggregate(
            total=Coalesce(Sum("discount_amount"), Value(Decimal("0.00")))
        )["total"]
        zero_value_orders_count = active_orders_qs.filter(total_amount=Decimal("0.00")).count()

        markup_expr = ExpressionWrapper(
            F("markup_amount_snapshot") * F("quantity"),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
        total_markup_amount = (
            OrderItem.objects.filter(order__created_at__gte=start_dt, order__created_at__lt=end_dt)
            .exclude(order__order_status=Order.Status.CANCELLED)
            .aggregate(total=Coalesce(Sum(markup_expr), Value(Decimal("0.00"))))["total"]
        )

        reservations_count = Reservation.objects.filter(
            reservation_date__gte=start_d, reservation_date__lte=end_d
        ).count()
        events_count = EventBooking.objects.filter(
            event_date__gte=start_d, event_date__lte=end_d
        ).count()
        fb_in_range = Feedback.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        avg_rating = fb_in_range.aggregate(avg=Avg("rating"))["avg"]
        if avg_rating is None:
            avg_rating = Feedback.objects.aggregate(avg=Avg("rating"))["avg"] or 0.0

        # Daily sales series (computed in Python IST to avoid MySQL tzinfo table dependency)
        daily_paid = {}
        for paid_at, amt in paid_qs.values_list("paid_at", "amount"):
            if paid_at:
                d_iso = paid_at.astimezone(IST).date().isoformat()
                daily_paid[d_iso] = daily_paid.get(d_iso, Decimal("0.00")) + (amt or Decimal("0.00"))

        daily_orders = {}
        for created_at in orders_qs.values_list("created_at", flat=True):
            if created_at:
                d_iso = created_at.astimezone(IST).date().isoformat()
                daily_orders[d_iso] = daily_orders.get(d_iso, 0) + 1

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

        report_section = None
        if report_type != "overview":
            try:
                page_num = max(1, int(request.query_params.get("page") or 1))
                page_size = min(50, max(1, int(request.query_params.get("page_size") or 10)))
            except ValueError:
                return Response({"detail": "Invalid pagination parameters."}, status=status.HTTP_400_BAD_REQUEST)
            rows = _get_report_rows(
                report_type,
                start_d,
                end_d,
                start_dt,
                end_dt,
                search=request.query_params.get("search") or "",
                sort=request.query_params.get("sort") or "",
            )
            paginated = _paginate_list(rows or [], page_num, page_size)
            paginated["type"] = report_type
            report_section = paginated

        return Response(
            {
                "period": period,
                "start_date": start_d.isoformat(),
                "end_date": end_d.isoformat(),
                "report_type": report_type,
                "summary": {
                    "total_orders": orders_qs.count(),
                    "completed_orders": orders_qs.filter(order_status=Order.Status.COMPLETED).count(),
                    "cancelled_orders": orders_qs.filter(order_status=Order.Status.CANCELLED).count(),
                    "zero_value_orders_count": zero_value_orders_count,
                    "collected_revenue": f"{collected_revenue:.2f}",
                    "completed_sales_amount": f"{completed_sales_amount:.2f}",
                    "refunded_amount": f"{refunded_amount:.2f}",
                    "pending_payments_amount": f"{pending_amount:.2f}",
                    "total_coupon_discounts": f"{total_coupon_discounts:.2f}",
                    "total_markup_amount": f"{total_markup_amount:.2f}",
                    "reservations_count": reservations_count,
                    "events_count": events_count,
                    "average_rating": round(float(avg_rating), 1),
                    "total_feedback_count": fb_in_range.count(),
                    "published_feedback_count": fb_in_range.filter(is_published=True).count(),
                },
                "daily_sales": daily_sales,
                "popular_items": popular_items,
                "payment_breakdown": payment_breakdown,
                "category_breakdown": category_breakdown,
                "report_section": report_section,
            },
            status=status.HTTP_200_OK,
        )


class AdminReportExportCSVView(APIView):
    """Export privacy-safe financial & business report CSV (no customer PII)."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        _, start_d, end_d, err_resp = _parse_report_range(request)
        if err_resp is not None:
            return err_resp

        report_type = (request.query_params.get("report_type") or "payments").strip().lower()
        if report_type == "overview":
            report_type = "payments"
        valid_exports = {"orders", "payments", "menu", "markups", "coupons", "customers", "bookings", "feedback"}
        if report_type not in valid_exports:
            return Response({"detail": "Invalid report_type for CSV export."}, status=status.HTTP_400_BAD_REQUEST)

        start_dt, end_dt = _ist_bounds(start_d, end_d)
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="bloom-bite-{report_type}-{start_d.isoformat()}-to-{end_d.isoformat()}.csv"'
        )
        writer = csv.writer(response)

        if report_type == "payments":
            payments = (
                Payment.objects.select_related("order", "customer")
                .filter(created_at__gte=start_dt, created_at__lt=end_dt)
                .order_by("-created_at")
            )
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

        rows = _get_report_rows(
            report_type,
            start_d,
            end_d,
            start_dt,
            end_dt,
            search=request.query_params.get("search") or "",
            sort=request.query_params.get("sort") or "",
        )
        headers_map = {
            "orders": [
                ("Order Number", "order_number"),
                ("Customer Code", "customer_code"),
                ("Date (IST)", "created_at_ist"),
                ("Service Type", "service_type"),
                ("Order Status", "order_status"),
                ("Payment Method", "payment_method"),
                ("Payment Status", "payment_status"),
                ("Subtotal (INR)", "subtotal_amount"),
                ("Markup Snapshot (INR)", "markup_amount"),
                ("Coupon Code", "coupon_code"),
                ("Discount (INR)", "discount_amount"),
                ("Payable Total (INR)", "total_amount"),
            ],
            "menu": [
                ("Menu Item", "item_name"),
                ("Category", "category"),
                ("Quantity Sold", "quantity_sold"),
                ("Base Total (INR)", "base_total"),
                ("Markup Amount (INR)", "markup_total"),
                ("Selling Total (INR)", "selling_total"),
            ],
            "markups": [
                ("Order Number", "order_number"),
                ("Menu Item", "item_name"),
                ("Quantity", "quantity"),
                ("Base Amount (INR)", "base_amount"),
                ("Markup %", "markup_percentage"),
                ("Markup Amount (INR)", "markup_amount"),
                ("Selling Amount (INR)", "selling_amount"),
                ("Date (IST)", "created_at_ist"),
            ],
            "coupons": [
                ("Coupon Code", "code"),
                ("Title", "title"),
                ("Discount Type", "discount_type"),
                ("Discount Value", "discount_value"),
                ("Applied Redemptions", "applied_count"),
                ("Released Redemptions", "released_count"),
                ("Total Discount Given (INR)", "total_discount_given"),
                ("Net Orders Total (INR)", "net_orders_total"),
            ],
            "customers": [
                ("Customer Code", "customer_code"),
                ("Customer Name", "full_name"),
                ("Orders Count", "orders_count"),
                ("Bookings Count", "bookings_count"),
                ("Discounts Received (INR)", "discounts_received"),
                ("Paid Spend (INR)", "paid_spend"),
            ],
            "bookings": [
                ("Booking Code", "code"),
                ("Type", "booking_type"),
                ("Customer Code", "customer_code"),
                ("Details", "details"),
                ("Date (IST)", "date"),
                ("Time", "time"),
                ("Status", "status"),
            ],
            "feedback": [
                ("Order Number", "order_number"),
                ("Customer Code", "customer_code"),
                ("Rating", "rating"),
                ("Published", "is_published"),
                ("Comment", "comment"),
                ("Date (IST)", "created_at_ist"),
            ],
        }
        cols = headers_map[report_type]
        writer.writerow([label for label, _ in cols])
        for row in rows:
            writer.writerow([_csv_safe(row.get(key, "")) for _, key in cols])
        return response
