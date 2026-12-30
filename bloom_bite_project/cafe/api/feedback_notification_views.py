from datetime import timedelta
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Avg, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import Feedback, Notification, Order
from .menu_views import ConflictError
from .permissions import IsCafeAdmin, IsCustomer
from .serializers import (
    AdminFeedbackModerationSerializer,
    AdminFeedbackSerializer,
    CustomerFeedbackSerializer,
    FeedbackCreateSerializer,
    NotificationSerializer,
    OrderSerializer,
    PublicFeedbackSerializer,
)


def _generate_feedback_code() -> str:
    while True:
        code = f"FB-{uuid.uuid4().hex[:6].upper()}"
        if not Feedback.objects.filter(feedback_code=code).exists():
            return code


class PublicFeedbackListView(APIView):
    """Public list of published reviews with masked author names (no PII exposed)."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "options"]

    def get(self, request):
        reviews = (
            Feedback.objects.select_related("customer", "order")
            .filter(is_published=True)
            .order_by("-created_at")[:12]
        )
        return Response(PublicFeedbackSerializer(reviews, many=True).data, status=status.HTTP_200_OK)


class CustomerEligibleFeedbackOrdersView(APIView):
    """List completed orders owned by the customer that have not been reviewed yet."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "options"]

    def get(self, request):
        orders = (
            Order.objects.select_related("table", "customer")
            .prefetch_related("items", "payments")
            .filter(
                customer=request.user.customer_profile,
                order_status=Order.Status.COMPLETED,
                feedback__isnull=True,
            )
            .order_by("-created_at")
        )
        return Response(OrderSerializer(orders, many=True).data, status=status.HTTP_200_OK)


class CustomerFeedbackListCreateView(APIView):
    """Customer's own reviews (list & one-review-per-completed-order submission)."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        reviews = (
            Feedback.objects.select_related("order")
            .filter(customer=request.user.customer_profile)
            .order_by("-created_at")
        )
        return Response(CustomerFeedbackSerializer(reviews, many=True).data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = FeedbackCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        customer = request.user.customer_profile

        try:
            with transaction.atomic():
                order = (
                    Order.objects.select_for_update()
                    .filter(pk=data["order_id"], customer=customer)
                    .first()
                )
                if not order:
                    return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
                if order.order_status != Order.Status.COMPLETED:
                    return Response(
                        {"detail": "Only completed orders can be reviewed."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if Feedback.objects.filter(order=order).exists():
                    raise ConflictError(
                        detail="You have already submitted feedback for this order.",
                        code="duplicate_feedback",
                    )

                fb = Feedback.objects.create(
                    feedback_code=_generate_feedback_code(),
                    customer=customer,
                    order=order,
                    rating=data["rating"],
                    review=data["review"],
                    is_published=False,
                )
        except IntegrityError as exc:
            raise ConflictError(
                detail="You have already submitted feedback for this order.",
                code="duplicate_feedback",
            ) from exc

        return Response(CustomerFeedbackSerializer(fb).data, status=status.HTTP_201_CREATED)


class AdminFeedbackListView(APIView):
    """Admin-only feedback listing with search, rating, and publish filters."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "options"]

    def get(self, request):
        qs = Feedback.objects.select_related("customer", "order").order_by("-created_at")

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(feedback_code__icontains=search)
                | Q(customer__full_name__icontains=search)
                | Q(order__order_number__icontains=search)
                | Q(review__icontains=search)
            )

        rating = (request.query_params.get("rating") or "").strip()
        if rating:
            try:
                rating_val = int(rating)
                if 1 <= rating_val <= 5:
                    qs = qs.filter(rating=rating_val)
            except ValueError:
                pass

        published = (request.query_params.get("published") or "").strip().lower()
        if published in {"true", "1", "yes"}:
            qs = qs.filter(is_published=True)
        elif published in {"false", "0", "no"}:
            qs = qs.filter(is_published=False)

        avg_rating = Feedback.objects.aggregate(avg=Avg("rating"))["avg"] or 0.0
        return Response(
            {
                "average_rating": round(float(avg_rating), 1),
                "total_count": Feedback.objects.count(),
                "results": AdminFeedbackSerializer(qs, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class AdminFeedbackDetailView(APIView):
    """Admin-only publish/hide moderation for customer feedback."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["patch", "options"]

    def patch(self, request, pk):
        serializer = AdminFeedbackModerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        fb = get_object_or_404(Feedback.objects.select_related("customer", "order"), pk=pk)
        fb.is_published = serializer.validated_data["is_published"]
        fb.save(update_fields=["is_published"])
        return Response(AdminFeedbackSerializer(fb).data, status=status.HTTP_200_OK)


class CustomerNotificationListView(APIView):
    """Authenticated customer's notifications and unread count."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "options"]

    def get(self, request):
        cutoff = timezone.now() - timedelta(minutes=2)
        completed_order_ids = [
            str(oid)
            for oid in Order.objects.filter(
                customer__user=request.user,
                order_status=Order.Status.COMPLETED,
            ).values_list("id", flat=True)
        ]
        if completed_order_ids:
            Notification.objects.filter(
                recipient=request.user,
                notification_type__in=[Notification.Type.ORDER_STATUS, Notification.Type.PAYMENT],
                related_object_id__in=completed_order_ids,
                is_read=True,
                read_at__isnull=False,
                read_at__lte=cutoff,
            ).delete()

        base_qs = Notification.objects.filter(recipient=request.user).order_by("-created_at")
        unread_count = base_qs.filter(is_read=False).count()
        items = list(base_qs[:30])
        return Response(
            {
                "unread_count": unread_count,
                "results": NotificationSerializer(items, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class CustomerNotificationReadView(APIView):
    """Mark a single owned notification as read or delete/dismiss it."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "delete", "options"]

    def post(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, recipient=request.user)
        if not notif.is_read:
            notif.is_read = True
            notif.read_at = notif.read_at or timezone.now()
            notif.save(update_fields=["is_read", "read_at"])
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response(
            {
                "notification": NotificationSerializer(notif).data,
                "unread_count": unread_count,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, recipient=request.user)
        notif.delete()
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response(
            {
                "deleted": True,
                "unread_count": unread_count,
            },
            status=status.HTTP_200_OK,
        )


class CustomerNotificationReadAllView(APIView):
    """Mark all unread notifications for the authenticated customer as read."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def post(self, request):
        updated = Notification.objects.filter(recipient=request.user, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        return Response(
            {
                "unread_count": 0,
                "updated": updated,
            },
            status=status.HTTP_200_OK,
        )


class AdminNotificationListView(APIView):
    """Authenticated cafe administrator's notifications and unread count."""

    permission_classes = [IsCafeAdmin]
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


class AdminNotificationReadView(APIView):
    """Mark a single owned admin notification as read or delete/dismiss it."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["post", "delete", "options"]

    def post(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, recipient=request.user)
        if not notif.is_read:
            notif.is_read = True
            notif.read_at = notif.read_at or timezone.now()
            notif.save(update_fields=["is_read", "read_at"])
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response(
            {
                "notification": NotificationSerializer(notif).data,
                "unread_count": unread_count,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, recipient=request.user)
        notif.delete()
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response(
            {
                "deleted": True,
                "unread_count": unread_count,
            },
            status=status.HTTP_200_OK,
        )


class AdminNotificationReadAllView(APIView):
    """Mark all unread notifications for the authenticated admin as read."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["post", "options"]

    def post(self, request):
        updated = Notification.objects.filter(recipient=request.user, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        return Response(
            {
                "unread_count": 0,
                "updated": updated,
            },
            status=status.HTTP_200_OK,
        )
