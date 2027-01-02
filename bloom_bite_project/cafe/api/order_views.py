import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.html import escape
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.floor_state import log_floor_activity, reconcile_expired_holds
from cafe.models import (
    CafeTable,
    Cart,
    CartItem,
    CouponRedemption,
    DiningSession,
    MenuItem,
    Notification,
    Order,
    OrderItem,
    Payment,
)

from .email_queue import (
    queue_order_placed_email,
    queue_order_status_email,
    queue_payment_confirmed_email,
)
from .menu_views import ConflictError
from .notifications import create_notification_once, notify_active_admins
from .permissions import IsCafeAdmin, IsCustomer
from .pricing import evaluate_coupon_for_items, load_active_markup_maps, resolve_item_pricing
from .serializers import (
    AdminOrderStatusSerializer,
    AdminPaymentStatusSerializer,
    CafeTableSerializer,
    CartItemAddSerializer,
    CartItemSerializer,
    CartItemUpdateSerializer,
    CheckoutSerializer,
    OrderSerializer,
    PaymentSerializer,
)


def _generate_order_number() -> str:
    while True:
        code = f"ORD-{uuid.uuid4().hex[:6].upper()}"
        if not Order.objects.filter(order_number=code).exists():
            return code


def _serialize_cart(cart: Cart) -> dict:
    items = list(
        cart.items.select_related("menu_item", "menu_item__category").order_by("added_at", "id")
    )
    maps = load_active_markup_maps()
    subtotal = sum(
        (resolve_item_pricing(it.menu_item, maps)["selling_price"] * it.quantity for it in items),
        Decimal("0.00"),
    )
    return {
        "items": CartItemSerializer(items, many=True, context={"markup_maps": maps}).data,
        "item_count": sum(it.quantity for it in items),
        "subtotal_amount": f"{subtotal:.2f}",
    }


class PublicCafeTableListView(APIView):
    """Public, read-only list of active cafe tables."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        tables = CafeTable.objects.filter(is_active=True).order_by("id")
        return Response(CafeTableSerializer(tables, many=True).data, status=status.HTTP_200_OK)


class CustomerCartView(APIView):
    """Retrieve or clear the authenticated customer's cart."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "delete", "options"]

    def get(self, request):
        cart, _ = Cart.objects.get_or_create(customer=request.user.customer_profile)
        return Response(_serialize_cart(cart), status=status.HTTP_200_OK)

    def delete(self, request):
        cart, _ = Cart.objects.get_or_create(customer=request.user.customer_profile)
        cart.items.all().delete()
        return Response(_serialize_cart(cart), status=status.HTTP_200_OK)


class CustomerCartItemAddView(APIView):
    """Add or increment an available menu item in the customer's cart."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request):
        serializer = CartItemAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        menu_item_id = serializer.validated_data["menu_item_id"]
        quantity = serializer.validated_data["quantity"]

        menu_item = get_object_or_404(
            MenuItem.objects.select_related("category"),
            pk=menu_item_id,
            category__is_active=True,
        )
        if not menu_item.is_available:
            raise DRFValidationError({"menu_item_id": f"{menu_item.name} is currently sold out."})

        with transaction.atomic():
            cart, _ = Cart.objects.get_or_create(customer=request.user.customer_profile)
            cart_item = CartItem.objects.select_for_update().filter(cart=cart, menu_item=menu_item).first()
            if cart_item:
                new_qty = cart_item.quantity + quantity
                if new_qty > 50:
                    raise DRFValidationError({"quantity": "Maximum quantity per item is 50."})
                cart_item.quantity = new_qty
                cart_item.save()
            else:
                CartItem.objects.create(cart=cart, menu_item=menu_item, quantity=quantity)

        return Response(_serialize_cart(cart), status=status.HTTP_201_CREATED)


class CustomerCartItemDetailView(APIView):
    """Update quantity or remove a cart item owned by the authenticated customer."""

    permission_classes = [IsCustomer]
    http_method_names = ["patch", "delete", "options"]

    def patch(self, request, pk):
        serializer = CartItemUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        cart_item = get_object_or_404(
            CartItem.objects.select_related("cart", "menu_item"),
            pk=pk,
            cart__customer=request.user.customer_profile,
        )
        qty = serializer.validated_data["quantity"]
        if qty == 0:
            cart = cart_item.cart
            cart_item.delete()
        else:
            if not cart_item.menu_item.is_available:
                raise DRFValidationError({"quantity": f"{cart_item.menu_item.name} is currently sold out."})
            cart_item.quantity = qty
            cart_item.save()
            cart = cart_item.cart
        return Response(_serialize_cart(cart), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        cart_item = get_object_or_404(
            CartItem.objects.select_related("cart"),
            pk=pk,
            cart__customer=request.user.customer_profile,
        )
        cart = cart_item.cart
        cart_item.delete()
        return Response(_serialize_cart(cart), status=status.HTTP_200_OK)


class CustomerOrderListCreateView(APIView):
    """List customer's own orders or place a new order atomically from their cart."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "post", "options"]

    def get_throttles(self):
        if self.request.method == "POST":
            from .throttles import CheckoutRateThrottle

            return [CheckoutRateThrottle()]
        return super().get_throttles()

    def get(self, request):
        orders = (
            Order.objects.filter(customer=request.user.customer_profile)
            .select_related("table", "customer")
            .prefetch_related("items", "payments")
            .order_by("-created_at")
        )
        return Response(OrderSerializer(orders, many=True).data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = CheckoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        customer = request.user.customer_profile

        table = None
        dining_session = None
        dining_session_id = data.get("dining_session_id")
        direct_item_data = data.get("direct_item")
        is_direct_order = bool(direct_item_data)

        with transaction.atomic():
            if dining_session_id:
                dining_session = (
                    DiningSession.objects.select_for_update()
                    .select_related("table")
                    .filter(pk=dining_session_id)
                    .first()
                )
                auth_ids = list(request.session.get("authorized_dining_sessions") or [])
                if not dining_session:
                    raise PermissionDenied("Dining session not found or unauthorized.")
                if dining_session.status in (DiningSession.Status.CLOSED, DiningSession.Status.EXPIRED):
                    raise PermissionDenied("This dining session has ended. Please start a new session.")
                if dining_session.status == DiningSession.Status.HOLD:
                    if dining_session.customer_id != customer.id:
                        raise PermissionDenied("This table hold belongs exclusively to another customer.")
                elif dining_session.customer_id != customer.id and dining_session.id not in auth_ids:
                    raise PermissionDenied("You are not authorized to order for this dining session.")

                table = CafeTable.objects.select_for_update().get(pk=dining_session.table_id)
                if dining_session.status == DiningSession.Status.HOLD and dining_session.hold_expires_at <= timezone.now():
                    reconcile_expired_holds(table=table)
                    raise ConflictError(
                        detail="Your 5-minute table hold expired. Please select an available table or join the waitlist.",
                        code="hold_expired",
                    )
            elif data["service_type"] == Order.ServiceType.DINE_IN:
                table = CafeTable.objects.select_for_update().filter(pk=data["table_id"], is_active=True).first()
                if not table:
                    return Response({"detail": "Table not found or inactive."}, status=status.HTTP_404_NOT_FOUND)
                reconcile_expired_holds(table=table)
                table.refresh_from_db()
                if table.floor_status == CafeTable.FloorStatus.HELD:
                    # Allow only the holding customer to complete checkout against their active hold
                    own_hold = DiningSession.objects.select_for_update().filter(
                        table=table,
                        status=DiningSession.Status.HOLD,
                        customer=customer,
                    ).first()
                    if not own_hold:
                        raise ConflictError(
                            detail=f"{table.table_label} is currently held by another customer.",
                            code="table_held",
                        )
                    dining_session = own_hold
                elif table.floor_status != CafeTable.FloorStatus.AVAILABLE:
                    raise ConflictError(
                        detail=f"{table.table_label} is currently {table.floor_status.lower()}. Scan the table's session QR code from staff or pick another available table.",
                        code="table_unavailable",
                    )

            maps = load_active_markup_maps()
            priced_items = []
            cart = None

            if is_direct_order:
                menu_item = (
                    MenuItem.objects.select_related("category")
                    .select_for_update()
                    .filter(pk=direct_item_data["menu_item_id"])
                    .first()
                )
                if not menu_item:
                    raise DRFValidationError({"direct_item": "Selected menu item was not found."})
                if not menu_item.category.is_active or not menu_item.is_available:
                    raise DRFValidationError(
                        {"direct_item": f"{menu_item.name} is no longer available."}
                    )
                qty = int(direct_item_data.get("quantity") or 1)
                p = resolve_item_pricing(menu_item, maps)
                priced_items.append(
                    {
                        "cart_item": None,
                        "menu_item": menu_item,
                        "menu_item_id": menu_item.id,
                        "category_id": menu_item.category_id,
                        "base_price": p["base_price"],
                        "markup_percentage": p["markup_percentage"],
                        "markup_amount": p["markup_amount"],
                        "selling_price": p["selling_price"],
                        "quantity": qty,
                        "line_total": p["selling_price"] * qty,
                    }
                )
            else:
                cart = Cart.objects.select_for_update().filter(customer=customer).first()
                cart_items = (
                    list(
                        cart.items.select_related("menu_item", "menu_item__category").select_for_update()
                    )
                    if cart
                    else []
                )
                if not cart_items:
                    raise DRFValidationError({"cart": "Your cart is empty."})

                for ci in cart_items:
                    if not ci.menu_item.category.is_active or not ci.menu_item.is_available:
                        raise DRFValidationError(
                            {"cart": f"{ci.menu_item.name} is no longer available. Remove it before checkout."}
                        )

                for ci in cart_items:
                    p = resolve_item_pricing(ci.menu_item, maps)
                    line_total = p["selling_price"] * ci.quantity
                    priced_items.append(
                        {
                            "cart_item": ci,
                            "menu_item": ci.menu_item,
                            "menu_item_id": ci.menu_item_id,
                            "category_id": ci.menu_item.category_id,
                            "base_price": p["base_price"],
                            "markup_percentage": p["markup_percentage"],
                            "markup_amount": p["markup_amount"],
                            "selling_price": p["selling_price"],
                            "quantity": ci.quantity,
                            "line_total": line_total,
                        }
                    )

            subtotal = sum((p["line_total"] for p in priced_items), Decimal("0.00"))
            coupon_code = (data.get("coupon_code") or "").strip().upper()
            coupon = None
            discount = Decimal("0.00")
            if coupon_code:
                try:
                    coupon, discount = evaluate_coupon_for_items(
                        coupon_code, customer, priced_items, lock_coupon=True
                    )
                except DjangoValidationError as exc:
                    msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
                    raise DRFValidationError({"coupon_code": msg}) from exc

            total = subtotal - discount

            order = Order.objects.create(
                order_number=_generate_order_number(),
                customer=customer,
                table=table,
                dining_session=dining_session,
                service_type=data["service_type"],
                order_status=Order.Status.PREPARING,
                subtotal_amount=subtotal,
                discount_amount=discount,
                coupon=coupon,
                coupon_code_snapshot=coupon.code if coupon else "",
                total_amount=total,
                notes=data.get("notes", "").strip(),
            )

            for p in priced_items:
                mi = p["menu_item"]
                OrderItem.objects.create(
                    order=order,
                    menu_item=mi,
                    item_name_snapshot=mi.name,
                    base_price_snapshot=p["base_price"],
                    markup_percentage_snapshot=p["markup_percentage"],
                    markup_amount_snapshot=p["markup_amount"],
                    unit_price_snapshot=p["selling_price"],
                    quantity=p["quantity"],
                    line_total=p["line_total"],
                )

            if coupon is not None:
                CouponRedemption.objects.create(
                    coupon=coupon,
                    customer=customer,
                    order=order,
                    discount_amount=discount,
                    status=CouponRedemption.Status.APPLIED,
                )

            method = data["payment_method"]
            is_cash = method == Payment.Method.CASH
            is_zero_payable = total <= Decimal("0.00")
            if not is_zero_payable:
                Payment.objects.create(
                    order=order,
                    customer=customer,
                    payment_method=method,
                    payment_status=Payment.Status.PENDING,
                    transaction_ref=None,
                    amount=total,
                    masked_details=(data.get("masked_details") or method).strip()[:100],
                )

            if not is_direct_order and cart is not None:
                cart.items.all().delete()

            if is_zero_payable:
                msg_suffix = " Settled (₹0.00)."
            elif is_cash:
                msg_suffix = " Pay at counter."
            else:
                msg_suffix = ""

            create_notification_once(
                recipient=request.user,
                notification_type=Notification.Type.ORDER_STATUS,
                title=f"Order {order.order_number} placed",
                message=f"Total ₹{total} · Preparing.{msg_suffix}",
                related_object_id=order.order_number,
                dedupe_key=f"cust_order_placed_{order.id}",
            )
            notify_active_admins(
                notification_type=Notification.Type.ORDER_STATUS,
                title=f"New order {order.order_number}",
                message=f"{customer.full_name} · ₹{total} ({order.get_service_type_display()}).",
                related_object_id=order.order_number,
                dedupe_prefix=f"admin_order_placed_{order.id}",
            )
            queue_order_placed_email(order)

        order = (
            Order.objects.select_related("table", "customer")
            .prefetch_related("items", "payments")
            .get(pk=order.pk)
        )
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class CustomerOrderDetailView(APIView):
    """Retrieve a single order owned by the authenticated customer."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "options"]

    def get(self, request, pk):
        order = get_object_or_404(
            Order.objects.select_related("table", "customer").prefetch_related("items", "payments"),
            pk=pk,
            customer=request.user.customer_profile,
        )
        return Response(OrderSerializer(order).data, status=status.HTTP_200_OK)


class CustomerOrderReorderView(APIView):
    """Add currently available items from a previous owned order into the customer's cart without auto-charging."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        customer = request.user.customer_profile
        order = get_object_or_404(
            Order.objects.prefetch_related("items__menu_item__category"),
            pk=pk,
            customer=customer,
        )
        added_items = []
        skipped_items = []
        price_changed = False
        maps = load_active_markup_maps()

        with transaction.atomic():
            cart, _ = Cart.objects.get_or_create(customer=customer)
            for oi in order.items.all():
                mi = oi.menu_item
                if not mi or not mi.is_available or not mi.category.is_active:
                    skipped_items.append(
                        {
                            "name": oi.item_name_snapshot,
                            "reason": "Currently sold out or unavailable",
                        }
                    )
                    continue
                current_selling = resolve_item_pricing(mi, maps)["selling_price"]
                if current_selling != oi.unit_price_snapshot:
                    price_changed = True
                cart_item = CartItem.objects.select_for_update().filter(cart=cart, menu_item=mi).first()
                if cart_item:
                    cart_item.quantity = min(50, cart_item.quantity + oi.quantity)
                    cart_item.save()
                else:
                    CartItem.objects.create(cart=cart, menu_item=mi, quantity=min(50, oi.quantity))
                added_items.append(
                    {
                        "name": mi.name,
                        "quantity": oi.quantity,
                        "previous_unit_price": f"{oi.unit_price_snapshot:.2f}",
                        "current_unit_price": f"{current_selling:.2f}",
                    }
                )

        if not added_items:
            return Response(
                {
                    "detail": "None of the items from this order are currently available.",
                    "added_items": added_items,
                    "skipped_items": skipped_items,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "detail": "Available items added to your cart for review before checkout.",
                "cart": _serialize_cart(cart),
                "added_items": added_items,
                "skipped_items": skipped_items,
                "price_changed": price_changed,
            },
            status=status.HTTP_200_OK,
        )


class OrderReceiptView(APIView):
    """Downloadable/printable HTML receipt for an owned order (or any order for cafe admin)."""

    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "options"]

    def get(self, request, pk):
        is_admin = bool(
            request.user.is_staff
            and getattr(request.user, "admin_profile", None) is not None
            and request.user.admin_profile.is_active
        )
        qs = Order.objects.select_related("table", "customer").prefetch_related("items", "payments")
        if is_admin:
            order = get_object_or_404(qs, pk=pk)
        elif hasattr(request.user, "staff_profile") and request.user.staff_profile.is_active:
            order = get_object_or_404(qs, pk=pk, customer__isnull=True)
        elif hasattr(request.user, "customer_profile"):
            order = get_object_or_404(qs, pk=pk, customer=request.user.customer_profile)
        else:
            return Response({"detail": "Not authorized."}, status=status.HTTP_403_FORBIDDEN)

        payments = list(order.payments.all())
        latest_payment = payments[0] if payments else None
        is_zero = order.total_amount <= Decimal("0.00")
        if is_zero:
            payment_label = "Fully Discounted & Settled (₹0.00)"
            test_banner = ""
        elif latest_payment:
            payment_label = f"{latest_payment.get_payment_method_display()} — {latest_payment.payment_status}"
            if latest_payment.transaction_ref:
                payment_label += f" ({latest_payment.transaction_ref})"
            is_online = latest_payment.payment_method != Payment.Method.CASH
            if is_online:
                test_banner = (
                    '<div class="notice test">RAZORPAY TEST MODE TRANSACTION — No real money charged.</div>'
                )
            else:
                test_banner = ""
            if latest_payment.payment_status != Payment.Status.PAID:
                test_banner += '<div class="notice unpaid">UNPAID ORDER — Payment pending confirmation.</div>'
        else:
            payment_label = "UNPAID — No payment recorded"
            test_banner = '<div class="notice unpaid">UNPAID ORDER — Payment pending confirmation.</div>'

        local_dt = timezone.localtime(order.created_at).strftime("%d %b %Y, %I:%M %p IST")
        table_text = order.table.table_label if order.table else "Counter Pickup"
        rows_html = []
        markup_total = Decimal("0.00")
        for it in order.items.all():
            markup_total += (it.markup_amount_snapshot or Decimal("0.00")) * it.quantity
            rows_html.append(
                f"<tr><td>{escape(it.item_name_snapshot)}</td>"
                f"<td style='text-align:center'>{it.quantity}</td>"
                f"<td style='text-align:right'>₹{it.unit_price_snapshot:.2f}</td>"
                f"<td style='text-align:right'>₹{it.line_total:.2f}</td></tr>"
            )

        discount_row = ""
        if order.discount_amount > Decimal("0.00"):
            code_txt = f" ({escape(order.coupon_code_snapshot)})" if order.coupon_code_snapshot else ""
            discount_row = (
                f"<tr><td colspan='3'>Coupon Discount{code_txt}</td>"
                f"<td style='text-align:right'>-₹{order.discount_amount:.2f}</td></tr>"
            )

        markup_row = ""
        if markup_total > Decimal("0.00"):
            markup_row = (
                f"<tr><td colspan='3'>Included Markup Snapshot</td>"
                f"<td style='text-align:right'>₹{markup_total:.2f}</td></tr>"
            )

        html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Receipt {escape(order.order_number)}</title>
<style>
body{{font-family:Arial,sans-serif;background:#111;color:#f5f5f5;padding:24px}}
.card{{max-width:680px;margin:0 auto;background:#1c1917;border:1px solid #d49a3a;border-radius:12px;padding:24px}}
h1{{margin:0 0 4px;color:#f3c669;font-size:22px}}
.meta{{color:#d6cfc7;font-size:13px;margin-bottom:16px;line-height:1.5}}
.notice{{padding:10px 12px;border-radius:8px;font-size:13px;font-weight:bold;margin-bottom:12px}}
.notice.test{{background:rgba(212,154,58,0.18);border:1px solid #d49a3a;color:#f3c669}}
.notice.unpaid{{background:rgba(220,53,69,0.18);border:1px solid #dc3545;color:#ff9aa2}}
table{{width:100%;border-collapse:collapse;margin:14px 0}}
th,td{{padding:9px 8px;border-bottom:1px solid #332e2a;font-size:14px}}
th{{color:#f3c669;text-align:left}}
.total td{{font-weight:bold;font-size:16px;color:#f3c669;border-top:2px solid #d49a3a}}
</style></head><body><div class="card">
<h1>Bloom &amp; Bite Cafe — Order Receipt</h1>
<div class="meta">
<strong>Order Ref:</strong> {escape(order.order_number)} &middot; <strong>Status:</strong> {escape(order.get_order_status_display())}<br>
<strong>Date:</strong> {escape(local_dt)} &middot; <strong>Service:</strong> {escape(table_text)}<br>
<strong>Customer:</strong> {escape(order.display_customer_name)} ({escape(order.customer.customer_code if order.customer_id else "WALKIN")})<br>
<strong>Payment:</strong> {escape(payment_label)}
</div>
{test_banner}
<table><thead><tr><th>Item</th><th style="text-align:center">Qty</th><th style="text-align:right">Unit Price</th><th style="text-align:right">Line Total</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody>
<tfoot>
<tr><td colspan="3">Subtotal</td><td style="text-align:right">₹{order.subtotal_amount:.2f}</td></tr>
{markup_row}
{discount_row}
<tr class="total"><td colspan="3">Total Payable</td><td style="text-align:right">₹{order.total_amount:.2f}</td></tr>
</tfoot></table>
<p style="font-size:12px;color:#a89f95;margin-top:16px">Khokhra, Maninagar, Ahmedabad - 380008 &middot; Dine-in &amp; Counter Pickup Only</p>
</div></body></html>"""
        resp = HttpResponse(html, content_type="text/html; charset=utf-8")
        if request.query_params.get("download") in {"1", "true"}:
            resp["Content-Disposition"] = f'attachment; filename="receipt-{order.order_number}.html"'
        return resp


class AdminOrderListView(APIView):
    """Admin-only list of all cafe orders."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        orders = (
            Order.objects.select_related("table", "customer")
            .prefetch_related("items", "payments")
            .order_by("-created_at")
        )
        return Response(OrderSerializer(orders, many=True).data, status=status.HTTP_200_OK)


def transition_order_status(order_id: int, new_status: str, actor=None, allow_cancel: bool = True):
    """Centralized atomic order status transition shared by Admin and Staff portals."""
    allowed_order_transitions = {
        Order.Status.PREPARING: {Order.Status.PREPARING, Order.Status.READY, Order.Status.COMPLETED, Order.Status.CANCELLED},
        Order.Status.READY: {Order.Status.READY, Order.Status.COMPLETED, Order.Status.CANCELLED},
        Order.Status.COMPLETED: {Order.Status.COMPLETED},
        Order.Status.CANCELLED: {Order.Status.CANCELLED},
    }
    if not allow_cancel and new_status == Order.Status.CANCELLED:
        raise DRFValidationError({"order_status": "Staff can only mark orders READY or COMPLETED."})

    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_related("customer", "customer__user", "table").select_for_update(),
            pk=order_id,
        )
        if new_status not in allowed_order_transitions.get(order.order_status, set()):
            raise DRFValidationError(
                {"detail": f"Invalid order status transition from {order.order_status} to {new_status}."}
            )
        if new_status in {Order.Status.READY, Order.Status.COMPLETED}:
            is_zero_settled = order.total_amount <= Decimal("0.00")
            if not is_zero_settled:
                order_payments = list(order.payments.select_for_update())
                has_paid = any(p.payment_status == Payment.Status.PAID for p in order_payments)
                is_online_order = any(p.payment_method != Payment.Method.CASH for p in order_payments)
                if is_online_order and not has_paid:
                    raise DRFValidationError(
                        {"detail": "Unpaid online orders cannot be fulfilled until Razorpay payment is verified."}
                    )
                if new_status == Order.Status.COMPLETED and not has_paid:
                    raise DRFValidationError(
                        {"detail": "Payment must be confirmed by an administrator before completing this order."}
                    )
        if new_status != order.order_status:
            order.order_status = new_status
            order.save(update_fields=["order_status", "updated_at"])

            if new_status == Order.Status.CANCELLED:
                CouponRedemption.objects.filter(
                    order=order, status=CouponRedemption.Status.APPLIED
                ).update(status=CouponRedemption.Status.RELEASED)

            if order.customer_id and order.customer.user_id:
                Notification.objects.create(
                    recipient=order.customer.user,
                    notification_type=Notification.Type.ORDER_STATUS,
                    title=f"Order {order.order_number} {order.get_order_status_display()}",
                    message=f"Status: {order.get_order_status_display()}.",
                    related_object_id=order.order_number,
                )
                if new_status in {Order.Status.READY, Order.Status.CANCELLED}:
                    queue_order_status_email(order, new_status)

            if order.table_id and new_status in {Order.Status.READY, Order.Status.COMPLETED}:
                log_floor_activity(
                    order.table,
                    f"ORDER_{new_status}",
                    f"Order {order.order_number} marked {new_status.lower()}.",
                    dining_session=order.dining_session,
                    actor=actor,
                )

    return (
        Order.objects.select_related("table", "customer")
        .prefetch_related("items", "payments")
        .get(pk=order.pk)
    )


class AdminOrderDetailView(APIView):
    """Admin-only order status update with customer notification."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "patch", "options"]

    def get(self, request, pk):
        order = get_object_or_404(
            Order.objects.select_related("table", "customer").prefetch_related("items", "payments"),
            pk=pk,
        )
        return Response(OrderSerializer(order).data, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        serializer = AdminOrderStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data["order_status"]
        order = transition_order_status(pk, new_status, actor=request.user, allow_cancel=True)
        return Response(OrderSerializer(order).data, status=status.HTTP_200_OK)



class AdminPaymentListView(APIView):
    """Admin-only list of all payment records."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        payments = Payment.objects.select_related("order", "customer").order_by("-created_at")
        return Response(PaymentSerializer(payments, many=True).data, status=status.HTTP_200_OK)


class AdminPaymentDetailView(APIView):
    """Admin-only payment status confirmation (e.g. pending cash at counter)."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "patch", "options"]

    def get(self, request, pk):
        payment = get_object_or_404(Payment.objects.select_related("order", "customer"), pk=pk)
        return Response(PaymentSerializer(payment).data, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        serializer = AdminPaymentStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data["payment_status"]

        allowed_payment_transitions = {
            Payment.Status.PENDING: {Payment.Status.PENDING, Payment.Status.PAID, Payment.Status.FAILED},
            Payment.Status.FAILED: {Payment.Status.FAILED, Payment.Status.PAID},
            Payment.Status.PAID: {Payment.Status.PAID, Payment.Status.REFUNDED},
            Payment.Status.REFUNDED: {Payment.Status.REFUNDED},
        }

        try:
            with transaction.atomic():
                payment = get_object_or_404(
                    Payment.objects.select_related("order", "customer", "customer__user").select_for_update(),
                    pk=pk,
                )
                if new_status not in allowed_payment_transitions.get(payment.payment_status, set()):
                    return Response(
                        {"detail": f"Invalid payment status transition from {payment.payment_status} to {new_status}."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if new_status == Payment.Status.PAID and payment.payment_method != Payment.Method.CASH:
                    return Response(
                        {"detail": "Only cash-at-counter payments can be manually confirmed as PAID. Online payments require Razorpay verification."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if new_status == Payment.Status.PAID and payment.order.order_status == Order.Status.CANCELLED:
                    return Response(
                        {"detail": "Cannot confirm payment for a cancelled order."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if (
                    new_status == Payment.Status.REFUNDED
                    and new_status != payment.payment_status
                    and payment.payment_method != Payment.Method.CASH
                ):
                    from .payment_views import _expected_amount_paise, _get_razorpay_client

                    client, _, err_resp = _get_razorpay_client()
                    if err_resp is not None:
                        return err_resp
                    if not payment.transaction_ref:
                        return Response(
                            {"detail": "Cannot mark online payment REFUNDED without a Razorpay transaction reference."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    try:
                        gw_payment = client.payment.fetch(payment.transaction_ref)
                    except Exception:
                        return Response(
                            {"detail": "Unable to confirm refund status with Razorpay gateway."},
                            status=status.HTTP_502_BAD_GATEWAY,
                        )
                    expected_paise = _expected_amount_paise(payment.order)
                    is_gw_refunded = isinstance(gw_payment, dict) and (
                        gw_payment.get("status") == "refunded"
                        or int(gw_payment.get("amount_refunded") or 0) >= expected_paise
                    )
                    if not is_gw_refunded:
                        return Response(
                            {"detail": "Online refund cannot be marked REFUNDED without Razorpay gateway refund confirmation."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )

                changed = new_status != payment.payment_status
                payment.payment_status = new_status
                if new_status == Payment.Status.PAID:
                    if not payment.transaction_ref:
                        payment.transaction_ref = f"CTR-{uuid.uuid4().hex[:10].upper()}"
                    if not payment.paid_at:
                        payment.paid_at = timezone.now()
                payment.save()

                if changed and new_status == Payment.Status.PAID and payment.customer_id and payment.customer.user_id:
                    Notification.objects.create(
                        recipient=payment.customer.user,
                        notification_type=Notification.Type.PAYMENT,
                        title=f"Payment confirmed ({payment.order.order_number})",
                        message=f"₹{payment.amount} paid ({payment.get_payment_method_display()}).",
                        related_object_id=payment.order.order_number,
                    )
                    queue_payment_confirmed_email(payment)
        except IntegrityError as exc:
            raise ConflictError(
                detail="This order already has a confirmed paid payment.",
                code="duplicate_paid_payment",
            ) from exc

        return Response(PaymentSerializer(payment).data, status=status.HTTP_200_OK)
