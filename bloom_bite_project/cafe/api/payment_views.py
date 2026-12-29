from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
import razorpay
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import Notification, Order, Payment
from .permissions import IsCustomer
from .serializers import (
    OrderSerializer,
    RazorpayFailureSerializer,
    RazorpayInitiateSerializer,
    RazorpayVerifySerializer,
)


def _get_razorpay_client():
    """Return a configured Razorpay Test Mode client from Django settings."""
    key_id = (getattr(settings, "RAZORPAY_KEY_ID", "") or "").strip()
    key_secret = (getattr(settings, "RAZORPAY_KEY_SECRET", "") or "").strip()
    if not key_id or not key_secret:
        return None, None
    return razorpay.Client(auth=(key_id, key_secret)), key_id


def _embed_rzp_order_ref(existing_details: str, rzp_order_id: str) -> str:
    """Attach the Razorpay order ID to masked_details within the 100-char column limit."""
    base = (existing_details or "Online").split(" | RZP:")[0].strip()
    suffix = f" | RZP:{rzp_order_id}"
    max_base = max(0, 100 - len(suffix))
    return f"{base[:max_base]}{suffix}"[:100]


def _extract_rzp_order_ref(masked_details: str) -> str:
    """Extract stored Razorpay order ID from masked_details, if present."""
    if " | RZP:" not in (masked_details or ""):
        return ""
    return masked_details.split(" | RZP:", 1)[1].split(" | ", 1)[0].strip()


class RazorpayInitiateView(APIView):
    """Create a Razorpay Test Mode order for an authenticated customer's unpaid order."""

    permission_classes = [IsCustomer]

    def post(self, request):
        serializer = RazorpayInitiateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order_id = serializer.validated_data["order_id"]

        client, key_id = _get_razorpay_client()
        if client is None:
            return Response(
                {"detail": "Razorpay test credentials are not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        customer = request.user.customer_profile
        with transaction.atomic():
            order = (
                Order.objects.select_for_update()
                .select_related("customer__user")
                .filter(pk=order_id, customer=customer)
                .first()
            )
            if not order:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
            if order.order_status == Order.Status.CANCELLED:
                return Response(
                    {"detail": "Cancelled orders cannot be paid."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if Payment.objects.select_for_update().filter(
                order=order, payment_status=Payment.Status.PAID
            ).exists():
                return Response(
                    {"detail": "This order has already been paid."},
                    status=status.HTTP_409_CONFLICT,
                )

            payment = (
                Payment.objects.select_for_update()
                .filter(order=order)
                .order_by("-created_at")
                .first()
            )
            if not payment:
                return Response(
                    {"detail": "No payment record exists for this order."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if payment.payment_method == Payment.Method.CASH:
                return Response(
                    {"detail": "Cash-at-counter orders remain pending until counter confirmation."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            amount_paise = int((order.total_amount * Decimal("100")).quantize(Decimal("1")))
            if amount_paise < 100:
                return Response(
                    {"detail": "Order amount must be at least ₹1.00 for Razorpay."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                rzp_order = client.order.create(
                    {
                        "amount": amount_paise,
                        "currency": "INR",
                        "receipt": order.order_number,
                        "notes": {
                            "order_id": str(order.id),
                            "order_number": order.order_number,
                        },
                    }
                )
            except Exception:
                return Response(
                    {"detail": "Unable to initiate Razorpay test order. Please try again."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            rzp_order_id = rzp_order.get("id", "")
            if not rzp_order_id:
                return Response(
                    {"detail": "Razorpay did not return an order identifier."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            payment.payment_status = Payment.Status.PENDING
            payment.amount = order.total_amount
            payment.masked_details = _embed_rzp_order_ref(payment.masked_details, rzp_order_id)
            payment.save()

        return Response(
            {
                "key_id": key_id,
                "razorpay_order_id": rzp_order_id,
                "amount_paise": amount_paise,
                "currency": "INR",
                "order_id": order.id,
                "order_number": order.order_number,
                "prefill": {
                    "name": customer.full_name,
                    "email": customer.user.email,
                    "contact": customer.phone_no,
                },
            },
            status=status.HTTP_200_OK,
        )


class RazorpayVerifyView(APIView):
    """Verify Razorpay payment signature server-side and mark the payment PAID."""

    permission_classes = [IsCustomer]

    def post(self, request):
        serializer = RazorpayVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        client, _ = _get_razorpay_client()
        if client is None:
            return Response(
                {"detail": "Razorpay test credentials are not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        customer = request.user.customer_profile
        order_id = data["order_id"]
        rzp_order_id = data["razorpay_order_id"].strip()
        rzp_payment_id = data["razorpay_payment_id"].strip()
        rzp_signature = data["razorpay_signature"].strip()

        with transaction.atomic():
            order = (
                Order.objects.select_for_update()
                .filter(pk=order_id, customer=customer)
                .first()
            )
            if not order:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

            if Payment.objects.select_for_update().filter(
                order=order, payment_status=Payment.Status.PAID
            ).exists():
                return Response(
                    {"detail": "Duplicate payment blocked: order is already paid."},
                    status=status.HTTP_409_CONFLICT,
                )

            if Payment.objects.filter(transaction_ref=rzp_payment_id).exists():
                return Response(
                    {"detail": "Duplicate transaction reference."},
                    status=status.HTTP_409_CONFLICT,
                )

            payment = (
                Payment.objects.select_for_update()
                .filter(order=order)
                .exclude(payment_method=Payment.Method.CASH)
                .order_by("-created_at")
                .first()
            )
            if not payment:
                return Response(
                    {"detail": "No online payment record found for this order."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            stored_rzp_order_id = _extract_rzp_order_ref(payment.masked_details)
            if not stored_rzp_order_id or stored_rzp_order_id != rzp_order_id:
                return Response(
                    {"detail": "Razorpay order ID does not match the initiated payment."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                client.utility.verify_payment_signature(
                    {
                        "razorpay_order_id": rzp_order_id,
                        "razorpay_payment_id": rzp_payment_id,
                        "razorpay_signature": rzp_signature,
                    }
                )
            except razorpay.errors.SignatureVerificationError:
                payment.payment_status = Payment.Status.FAILED
                payment.save()
                return Response(
                    {"detail": "Invalid Razorpay payment signature."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            payment.payment_status = Payment.Status.PAID
            payment.transaction_ref = rzp_payment_id
            payment.amount = order.total_amount
            try:
                payment.save()
            except IntegrityError:
                return Response(
                    {"detail": "Duplicate payment blocked."},
                    status=status.HTTP_409_CONFLICT,
                )

            Notification.objects.create(
                recipient=request.user,
                title="Payment Verified",
                message=f"Payment {rzp_payment_id} verified for order {order.order_number}.",
                notification_type=Notification.Type.PAYMENT,
                related_object_id=order.order_number,
            )

        order.refresh_from_db()
        return Response(
            {
                "detail": "Payment verified successfully.",
                "order": OrderSerializer(order).data,
                "transaction_ref": rzp_payment_id,
            },
            status=status.HTTP_200_OK,
        )


class RazorpayFailureView(APIView):
    """Record a failed or customer-cancelled Razorpay test payment attempt."""

    permission_classes = [IsCustomer]

    def post(self, request):
        serializer = RazorpayFailureSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        customer = request.user.customer_profile
        with transaction.atomic():
            order = (
                Order.objects.select_for_update()
                .filter(pk=data["order_id"], customer=customer)
                .first()
            )
            if not order:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

            if Payment.objects.select_for_update().filter(
                order=order, payment_status=Payment.Status.PAID
            ).exists():
                return Response(
                    {"detail": "Paid order cannot be marked as failed."},
                    status=status.HTTP_409_CONFLICT,
                )

            payment = (
                Payment.objects.select_for_update()
                .filter(order=order)
                .exclude(payment_method=Payment.Method.CASH)
                .order_by("-created_at")
                .first()
            )
            if not payment:
                return Response(
                    {"detail": "No online payment record found for this order."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            rzp_order_id = (data.get("razorpay_order_id") or "").strip()
            stored_rzp_order_id = _extract_rzp_order_ref(payment.masked_details)
            if rzp_order_id and stored_rzp_order_id and rzp_order_id != stored_rzp_order_id:
                return Response(
                    {"detail": "Razorpay order ID mismatch."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            payment.payment_status = Payment.Status.FAILED
            payment.save()

        return Response(
            {
                "detail": data.get("reason") or "Payment failed or cancelled.",
                "payment_status": payment.payment_status,
            },
            status=status.HTTP_200_OK,
        )
