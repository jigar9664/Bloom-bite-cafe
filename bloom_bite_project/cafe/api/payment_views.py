from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
import razorpay
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.floor_state import reconcile_session_after_paid_order
from ..models import Notification, Order, Payment
from .email_queue import queue_payment_confirmed_email
from .notifications import create_notification_once, notify_active_admins
from .permissions import IsCafeAdmin, IsCustomer
from .serializers import (
    OrderSerializer,
    RazorpayFailureSerializer,
    RazorpayInitiateSerializer,
    RazorpayReconcileSerializer,
    RazorpayVerifySerializer,
)


def _get_razorpay_client():
    """Return a strictly Test-Mode Razorpay client or (None, None, error_response)."""
    key_id = (getattr(settings, "RAZORPAY_KEY_ID", "") or "").strip()
    key_secret = (getattr(settings, "RAZORPAY_KEY_SECRET", "") or "").strip()
    if not key_id or not key_secret:
        return (
            None,
            None,
            Response(
                {"detail": "Razorpay test credentials are not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )
    if not key_id.startswith("rzp_test_"):
        return (
            None,
            None,
            Response(
                {"detail": "Live Razorpay credentials are rejected; only Test Mode (rzp_test_*) is permitted."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )
    return razorpay.Client(auth=(key_id, key_secret)), key_id, None


def _expected_amount_paise(order: Order) -> int:
    return int((order.total_amount * Decimal("100")).quantize(Decimal("1")))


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


def _reconcile_gateway_payments(client, order: Order, payment: Payment, rzp_order_id: str, recipient_user):
    """Query Razorpay for captured payments on rzp_order_id and mark PAID if verified."""
    if not rzp_order_id:
        return False, None
    expected_paise = _expected_amount_paise(order)
    try:
        resp = client.order.payments(rzp_order_id)
    except Exception:
        return False, None

    for item in resp.get("items", []) if isinstance(resp, dict) else []:
        if (
            item.get("status") == "captured"
            and item.get("order_id") == rzp_order_id
            and item.get("currency") == "INR"
            and int(item.get("amount") or 0) == expected_paise
        ):
            rzp_payment_id = (item.get("id") or "").strip()
            if not rzp_payment_id:
                continue
            if Payment.objects.filter(transaction_ref=rzp_payment_id).exclude(pk=payment.pk).exists():
                continue
            payment.payment_status = Payment.Status.PAID
            payment.transaction_ref = rzp_payment_id
            payment.amount = order.total_amount
            payment.save()
            sess_rec = reconcile_session_after_paid_order(order)
            if sess_rec.get("table_reassignment_required"):
                notify_active_admins(
                    notification_type=Notification.Type.PAYMENT,
                    title=f"Table reassignment needed ({order.order_number})",
                    message=f"Late payment verified after hold expiry; assign another table or counter pickup.",
                    related_object_id=order.order_number,
                    dedupe_prefix=f"admin_late_pay_reassign_{order.id}",
                )
            create_notification_once(
                recipient=recipient_user,
                title=f"Payment verified ({order.order_number})",
                message=f"₹{payment.amount} paid via Razorpay.",
                notification_type=Notification.Type.PAYMENT,
                related_object_id=order.order_number,
                dedupe_key=f"cust_pay_paid_{payment.id}",
            )
            notify_active_admins(
                notification_type=Notification.Type.PAYMENT,
                title=f"Payment received ({order.order_number})",
                message=f"₹{payment.amount} verified via Razorpay.",
                related_object_id=order.order_number,
                dedupe_prefix=f"admin_pay_paid_{payment.id}",
            )
            queue_payment_confirmed_email(payment)
            return True, rzp_payment_id
    return False, None


class RazorpayInitiateView(APIView):
    """Idempotently create or reuse a Razorpay Test Mode order for an unpaid order."""

    permission_classes = [IsCustomer]

    def get_throttles(self):
        from .throttles import CheckoutRateThrottle

        return [CheckoutRateThrottle()]

    def post(self, request):
        serializer = RazorpayInitiateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order_id = serializer.validated_data["order_id"]

        client, key_id, err_resp = _get_razorpay_client()
        if err_resp is not None:
            return err_resp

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
            if order.total_amount <= Decimal("0.00"):
                return Response(
                    {"detail": "Zero-value orders are fully discounted and settled without Razorpay payment."},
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

            amount_paise = _expected_amount_paise(order)
            if amount_paise < 100:
                return Response(
                    {"detail": "Order amount must be at least ₹1.00 for Razorpay."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            existing_rzp_order_id = _extract_rzp_order_ref(payment.masked_details)
            rzp_order_id = ""
            if existing_rzp_order_id:
                reconciled, txn_id = _reconcile_gateway_payments(
                    client, order, payment, existing_rzp_order_id, customer.user
                )
                if reconciled:
                    return Response(
                        {
                            "detail": "This order was already paid on Razorpay and has been reconciled.",
                            "transaction_ref": txn_id,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                try:
                    existing_gw = client.order.fetch(existing_rzp_order_id)
                except Exception:
                    return Response(
                        {"detail": "Unable to verify existing Razorpay order status. Please retry."},
                        status=status.HTTP_502_BAD_GATEWAY,
                    )
                if (
                    isinstance(existing_gw, dict)
                    and existing_gw.get("status") in {"created", "attempted"}
                    and int(existing_gw.get("amount") or 0) == amount_paise
                    and existing_gw.get("currency") == "INR"
                ):
                    rzp_order_id = existing_rzp_order_id

            if not rzp_order_id:
                try:
                    rzp_order = client.order.create(
                        {
                            "amount": amount_paise,
                            "currency": "INR",
                            "receipt": order.order_number,
                            "payment_capture": 1,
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
    """Verify signature + gateway capture/amount/currency server-side and mark PAID."""

    permission_classes = [IsCustomer]

    def post(self, request):
        serializer = RazorpayVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        client, _, err_resp = _get_razorpay_client()
        if err_resp is not None:
            return err_resp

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

            paid_payment = (
                Payment.objects.select_for_update()
                .filter(order=order, payment_status=Payment.Status.PAID)
                .first()
            )
            if paid_payment:
                if paid_payment.transaction_ref == rzp_payment_id:
                    return Response(
                        {
                            "detail": "Payment already verified.",
                            "order": OrderSerializer(order).data,
                            "transaction_ref": rzp_payment_id,
                        },
                        status=status.HTTP_200_OK,
                    )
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

            try:
                gw_payment = client.payment.fetch(rzp_payment_id)
            except Exception:
                return Response(
                    {"detail": "Unable to verify captured status with Razorpay. Please retry reconciliation."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            expected_paise = _expected_amount_paise(order)
            if (
                not isinstance(gw_payment, dict)
                or gw_payment.get("order_id") != rzp_order_id
                or gw_payment.get("status") != "captured"
                or gw_payment.get("currency") != "INR"
                or int(gw_payment.get("amount") or 0) != expected_paise
            ):
                payment.payment_status = Payment.Status.FAILED
                payment.save()
                return Response(
                    {"detail": "Gateway payment capture, amount, currency, or order ID mismatch."},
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
            sess_rec = reconcile_session_after_paid_order(order)
            if sess_rec.get("table_reassignment_required"):
                notify_active_admins(
                    notification_type=Notification.Type.PAYMENT,
                    title=f"Table reassignment needed ({order.order_number})",
                    message=f"Late payment verified after hold expiry; assign another table or counter pickup.",
                    related_object_id=order.order_number,
                    dedupe_prefix=f"admin_late_pay_reassign_{order.id}",
                )

            create_notification_once(
                recipient=request.user,
                title=f"Payment verified ({order.order_number})",
                message=f"₹{payment.amount} paid via Razorpay.",
                notification_type=Notification.Type.PAYMENT,
                related_object_id=order.order_number,
                dedupe_key=f"cust_pay_paid_{payment.id}",
            )
            notify_active_admins(
                notification_type=Notification.Type.PAYMENT,
                title=f"Payment received ({order.order_number})",
                message=f"₹{payment.amount} verified via Razorpay.",
                related_object_id=order.order_number,
                dedupe_prefix=f"admin_pay_paid_{payment.id}",
            )
            queue_payment_confirmed_email(payment)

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

        client, _, _ = _get_razorpay_client()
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

            effective_rzp_order_id = rzp_order_id or stored_rzp_order_id
            if client and effective_rzp_order_id:
                reconciled, txn_id = _reconcile_gateway_payments(
                    client, order, payment, effective_rzp_order_id, request.user
                )
                if reconciled:
                    return Response(
                        {
                            "detail": "Payment was captured on Razorpay and reconciled as PAID.",
                            "payment_status": Payment.Status.PAID,
                            "transaction_ref": txn_id,
                        },
                        status=status.HTTP_409_CONFLICT,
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


class RazorpayReconcileView(APIView):
    """Recover missed Razorpay callbacks by querying gateway order payments server-side."""

    permission_classes = [IsCustomer | IsCafeAdmin]

    def post(self, request):
        serializer = RazorpayReconcileSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order_id = serializer.validated_data["order_id"]

        client, _, err_resp = _get_razorpay_client()
        if err_resp is not None:
            return err_resp

        is_admin = IsCafeAdmin().has_permission(request, self)
        with transaction.atomic():
            qs = Order.objects.select_for_update().select_related("customer__user").filter(pk=order_id)
            if not is_admin:
                qs = qs.filter(customer=request.user.customer_profile)
            order = qs.first()
            if not order:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

            paid_payment = (
                Payment.objects.select_for_update()
                .filter(order=order, payment_status=Payment.Status.PAID)
                .first()
            )
            if paid_payment:
                return Response(
                    {
                        "reconciled": True,
                        "detail": "Payment is already verified.",
                        "transaction_ref": paid_payment.transaction_ref,
                        "order": OrderSerializer(order).data,
                    },
                    status=status.HTTP_200_OK,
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

            rzp_order_id = _extract_rzp_order_ref(payment.masked_details)
            if not rzp_order_id:
                return Response(
                    {"detail": "No Razorpay order ID recorded for this order yet."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            reconciled, txn_id = _reconcile_gateway_payments(
                client, order, payment, rzp_order_id, order.customer.user
            )

        order.refresh_from_db()
        if reconciled:
            return Response(
                {
                    "reconciled": True,
                    "detail": "Payment reconciled from Razorpay gateway.",
                    "transaction_ref": txn_id,
                    "order": OrderSerializer(order).data,
                },
                status=status.HTTP_200_OK,
            )
        return Response(
            {
                "reconciled": False,
                "detail": "No captured payment found on Razorpay yet.",
                "payment_status": payment.payment_status,
            },
            status=status.HTTP_200_OK,
        )
