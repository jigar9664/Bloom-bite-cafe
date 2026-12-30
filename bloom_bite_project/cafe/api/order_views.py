import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.models import (
    CafeTable,
    Cart,
    CartItem,
    CouponRedemption,
    MenuItem,
    Notification,
    Order,
    OrderItem,
    Payment,
)

from .menu_views import ConflictError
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
        if data["service_type"] == Order.ServiceType.DINE_IN:
            table = get_object_or_404(CafeTable, pk=data["table_id"], is_active=True)

        with transaction.atomic():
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

            maps = load_active_markup_maps()
            priced_items = []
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
                ci = p["cart_item"]
                OrderItem.objects.create(
                    order=order,
                    menu_item=ci.menu_item,
                    item_name_snapshot=ci.menu_item.name,
                    base_price_snapshot=p["base_price"],
                    markup_percentage_snapshot=p["markup_percentage"],
                    markup_amount_snapshot=p["markup_amount"],
                    unit_price_snapshot=p["selling_price"],
                    quantity=ci.quantity,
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

            cart.items.all().delete()

            if is_zero_payable:
                msg_suffix = " Fully discounted and settled (₹0.00)."
            elif is_cash:
                msg_suffix = " Pay at counter when ready."
            else:
                msg_suffix = ""

            Notification.objects.create(
                recipient=request.user,
                notification_type=Notification.Type.ORDER_STATUS,
                title=f"Order {order.order_number} placed",
                message=f"Your order ({order.order_number}) totaling ₹{total} is Preparing.{msg_suffix}",
                related_object_id=order.order_number,
            )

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

        allowed_order_transitions = {
            Order.Status.PREPARING: {Order.Status.PREPARING, Order.Status.READY, Order.Status.COMPLETED, Order.Status.CANCELLED},
            Order.Status.READY: {Order.Status.READY, Order.Status.COMPLETED, Order.Status.CANCELLED},
            Order.Status.COMPLETED: {Order.Status.COMPLETED},
            Order.Status.CANCELLED: {Order.Status.CANCELLED},
        }

        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_related("customer", "customer__user").select_for_update(),
                pk=pk,
            )
            if new_status not in allowed_order_transitions.get(order.order_status, set()):
                return Response(
                    {"detail": f"Invalid order status transition from {order.order_status} to {new_status}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if new_status in {Order.Status.READY, Order.Status.COMPLETED}:
                is_zero_settled = order.total_amount <= Decimal("0.00")
                if not is_zero_settled:
                    order_payments = list(order.payments.select_for_update())
                    has_paid = any(p.payment_status == Payment.Status.PAID for p in order_payments)
                    is_online_order = any(p.payment_method != Payment.Method.CASH for p in order_payments)
                    if is_online_order and not has_paid:
                        return Response(
                            {"detail": "Unpaid online orders cannot be fulfilled until Razorpay payment is verified."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    if new_status == Order.Status.COMPLETED and not has_paid:
                        return Response(
                            {"detail": "Order cannot be marked COMPLETED without a verified PAID payment."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            if new_status != order.order_status:
                order.order_status = new_status
                order.save()

                if new_status == Order.Status.CANCELLED:
                    CouponRedemption.objects.filter(
                        order=order, status=CouponRedemption.Status.APPLIED
                    ).update(status=CouponRedemption.Status.RELEASED)

                Notification.objects.create(
                    recipient=order.customer.user,
                    notification_type=Notification.Type.ORDER_STATUS,
                    title=f"Order {order.order_number} is {order.get_order_status_display()}",
                    message=f"Your order {order.order_number} status updated to {order.get_order_status_display()}.",
                    related_object_id=order.order_number,
                )

        order = (
            Order.objects.select_related("table", "customer")
            .prefetch_related("items", "payments")
            .get(pk=order.pk)
        )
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

                if changed and new_status == Payment.Status.PAID:
                    Notification.objects.create(
                        recipient=payment.customer.user,
                        notification_type=Notification.Type.PAYMENT,
                        title=f"Payment confirmed for {payment.order.order_number}",
                        message=f"Payment of ₹{payment.amount} ({payment.get_payment_method_display()}) confirmed.",
                        related_object_id=payment.order.order_number,
                    )
        except IntegrityError as exc:
            raise ConflictError(
                detail="This order already has a confirmed paid payment.",
                code="duplicate_paid_payment",
            ) from exc

        return Response(PaymentSerializer(payment).data, status=status.HTTP_200_OK)
