import uuid
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.models import CafeTable, Cart, CartItem, MenuItem, Notification, Order, OrderItem, Payment

from .menu_views import ConflictError
from .permissions import IsCafeAdmin, IsCustomer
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
    subtotal = sum((it.menu_item.price * it.quantity for it in items), Decimal("0.00"))
    return {
        "items": CartItemSerializer(items, many=True).data,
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

            subtotal = sum((ci.menu_item.price * ci.quantity for ci in cart_items), Decimal("0.00"))
            discount = Decimal("0.00")
            total = subtotal - discount

            order = Order.objects.create(
                order_number=_generate_order_number(),
                customer=customer,
                table=table,
                service_type=data["service_type"],
                order_status=Order.Status.PREPARING,
                subtotal_amount=subtotal,
                discount_amount=discount,
                total_amount=total,
                notes=data.get("notes", "").strip(),
            )

            for ci in cart_items:
                OrderItem.objects.create(
                    order=order,
                    menu_item=ci.menu_item,
                    item_name_snapshot=ci.menu_item.name,
                    unit_price_snapshot=ci.menu_item.price,
                    quantity=ci.quantity,
                )

            method = data["payment_method"]
            is_cash = method == Payment.Method.CASH
            Payment.objects.create(
                order=order,
                customer=customer,
                payment_method=method,
                payment_status=Payment.Status.PENDING if is_cash else Payment.Status.PAID,
                transaction_ref=None if is_cash else f"TXN-{uuid.uuid4().hex[:10].upper()}",
                amount=total,
                masked_details=(data.get("masked_details") or method).strip()[:100],
            )

            cart.items.all().delete()

            Notification.objects.create(
                recipient=request.user,
                notification_type=Notification.Type.ORDER_STATUS,
                title=f"Order {order.order_number} placed",
                message=(
                    f"Your order ({order.order_number}) totaling ₹{total} is Preparing."
                    + (" Pay at counter when ready." if is_cash else "")
                ),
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

        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_related("customer", "customer__user").select_for_update(),
                pk=pk,
            )
            order.order_status = new_status
            order.save()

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

        try:
            with transaction.atomic():
                payment = get_object_or_404(
                    Payment.objects.select_related("order", "customer", "customer__user").select_for_update(),
                    pk=pk,
                )
                payment.payment_status = new_status
                if new_status == Payment.Status.PAID:
                    if not payment.transaction_ref:
                        payment.transaction_ref = f"CTR-{uuid.uuid4().hex[:10].upper()}"
                    payment.paid_at = timezone.now()
                payment.save()

                if new_status == Payment.Status.PAID:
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
