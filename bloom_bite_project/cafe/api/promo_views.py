from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import Cart, Coupon, MarkupRule, MenuItem
from .permissions import IsCafeAdmin, IsCustomer
from .pricing import evaluate_coupon_for_items, load_active_markup_maps, resolve_item_pricing
from .serializers import CouponPreviewSerializer, CouponSerializer, MarkupRuleSerializer


class AdminMarkupListCreateView(APIView):
    """Admin-only list (with resolved item price preview) and creation of markup rules."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        rules = MarkupRule.objects.select_related("category", "menu_item").order_by("-updated_at", "-id")
        maps = load_active_markup_maps()
        items = MenuItem.objects.select_related("category").order_by("category__display_order", "name")
        preview = []
        for it in items:
            p = resolve_item_pricing(it, maps)
            preview.append(
                {
                    "id": it.id,
                    "item_code": it.item_code,
                    "name": it.name,
                    "category_name": it.category.name,
                    "base_price": f"{p['base_price']:.2f}",
                    "markup_percentage": f"{p['markup_percentage']:.2f}",
                    "markup_amount": f"{p['markup_amount']:.2f}",
                    "selling_price": f"{p['selling_price']:.2f}",
                    "markup_scope": p["markup_scope"] or "NONE",
                    "markup_rule_name": p["markup_rule_name"],
                }
            )
        return Response(
            {
                "rules": MarkupRuleSerializer(rules, many=True).data,
                "item_pricing_preview": preview,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = MarkupRuleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            rule = serializer.save()
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MarkupRuleSerializer(rule).data, status=status.HTTP_201_CREATED)


class AdminMarkupDetailView(APIView):
    """Admin-only update, activate/deactivate, or delete of a markup rule."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["patch", "delete", "options"]

    def patch(self, request, pk):
        rule = get_object_or_404(MarkupRule, pk=pk)
        serializer = MarkupRuleSerializer(rule, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            rule = serializer.save()
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MarkupRuleSerializer(rule).data, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        rule = get_object_or_404(MarkupRule, pk=pk)
        rule.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminCouponListCreateView(APIView):
    """Admin-only list and creation of promotional coupons."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        coupons = Coupon.objects.prefetch_related("categories", "items", "redemptions").order_by("-created_at")
        return Response(CouponSerializer(coupons, many=True).data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = CouponSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            coupon = serializer.save()
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(CouponSerializer(coupon).data, status=status.HTTP_201_CREATED)


class AdminCouponDetailView(APIView):
    """Admin-only update, activate/deactivate, or delete of a coupon."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["patch", "delete", "options"]

    def patch(self, request, pk):
        coupon = get_object_or_404(Coupon, pk=pk)
        serializer = CouponSerializer(coupon, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            coupon = serializer.save()
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(CouponSerializer(coupon).data, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        coupon = get_object_or_404(Coupon, pk=pk)
        try:
            coupon.delete()
        except ProtectedError:
            return Response(
                {"detail": "This coupon has historical redemptions and cannot be deleted; deactivate it instead."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class CustomerCouponPreviewView(APIView):
    """Validate and preview a coupon against the authenticated customer's current cart."""

    permission_classes = [IsCustomer]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import CouponApplyRateThrottle

        return [CouponApplyRateThrottle()]

    def post(self, request):
        serializer = CouponPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        customer = request.user.customer_profile

        maps = load_active_markup_maps()
        priced_items = []
        direct_item_id = request.data.get("direct_item_id")
        if direct_item_id:
            try:
                qty = max(1, min(50, int(request.data.get("direct_qty") or 1)))
                menu_item = MenuItem.objects.select_related("category").get(
                    pk=int(direct_item_id), is_available=True, category__is_active=True
                )
            except (TypeError, ValueError, MenuItem.DoesNotExist):
                return Response({"detail": "Selected menu item is unavailable."}, status=status.HTTP_400_BAD_REQUEST)
            p = resolve_item_pricing(menu_item, maps)
            priced_items.append(
                {
                    "menu_item_id": menu_item.id,
                    "category_id": menu_item.category_id,
                    "line_total": p["selling_price"] * qty,
                }
            )
        else:
            cart, _ = Cart.objects.get_or_create(customer=customer)
            cart_items = list(cart.items.select_related("menu_item", "menu_item__category"))
            if not cart_items:
                return Response({"detail": "Your cart is empty."}, status=status.HTTP_400_BAD_REQUEST)

            for ci in cart_items:
                p = resolve_item_pricing(ci.menu_item, maps)
                priced_items.append(
                    {
                        "menu_item_id": ci.menu_item_id,
                        "category_id": ci.menu_item.category_id,
                        "line_total": p["selling_price"] * ci.quantity,
                    }
                )
        subtotal = sum((p["line_total"] for p in priced_items), Decimal("0.00"))

        try:
            coupon, discount = evaluate_coupon_for_items(
                serializer.validated_data["coupon_code"], customer, priced_items, lock_coupon=False
            )
        except DjangoValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        total = subtotal - discount
        return Response(
            {
                "coupon_code": coupon.code,
                "discount_type": coupon.discount_type,
                "discount_value": f"{coupon.discount_value:.2f}",
                "subtotal_amount": f"{subtotal:.2f}",
                "discount_amount": f"{discount:.2f}",
                "total_amount": f"{total:.2f}",
            },
            status=status.HTTP_200_OK,
        )


class CustomerEligibleCouponsView(APIView):
    """List active coupons with live eligibility and projected discount against the customer's cart."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "options"]

    def get(self, request):
        customer = request.user.customer_profile
        maps = load_active_markup_maps()
        priced_items = []
        direct_item_id = request.query_params.get("direct_item_id")
        if direct_item_id:
            try:
                qty = max(1, min(50, int(request.query_params.get("direct_qty") or 1)))
                menu_item = MenuItem.objects.select_related("category").get(
                    pk=int(direct_item_id), is_available=True, category__is_active=True
                )
            except (TypeError, ValueError, MenuItem.DoesNotExist):
                menu_item = None
            if menu_item:
                p = resolve_item_pricing(menu_item, maps)
                priced_items.append(
                    {
                        "menu_item_id": menu_item.id,
                        "category_id": menu_item.category_id,
                        "line_total": p["selling_price"] * qty,
                    }
                )
        else:
            cart, _ = Cart.objects.get_or_create(customer=customer)
            cart_items = list(cart.items.select_related("menu_item", "menu_item__category"))
            for ci in cart_items:
                p = resolve_item_pricing(ci.menu_item, maps)
                priced_items.append(
                    {
                        "menu_item_id": ci.menu_item_id,
                        "category_id": ci.menu_item.category_id,
                        "line_total": p["selling_price"] * ci.quantity,
                    }
                )
        now = timezone.now()
        coupons = (
            Coupon.objects.prefetch_related("categories", "items")
            .filter(is_active=True, valid_from__lte=now, valid_until__gte=now)
            .order_by("-created_at")
        )
        results = []
        for coupon in coupons:
            eligible = False
            discount_amount = Decimal("0.00")
            reason = "Add items to your cart to apply this coupon."
            if priced_items:
                try:
                    _, discount_amount = evaluate_coupon_for_items(
                        coupon.code, customer, priced_items, lock_coupon=False
                    )
                    eligible = True
                    reason = f"Saves ₹{discount_amount:.2f} on your current cart."
                except DjangoValidationError as exc:
                    reason = exc.messages[0] if hasattr(exc, "messages") and exc.messages else str(exc)
            results.append(
                {
                    "id": coupon.id,
                    "code": coupon.code,
                    "description": coupon.description,
                    "discount_type": coupon.discount_type,
                    "discount_value": f"{coupon.discount_value:.2f}",
                    "min_order_amount": f"{coupon.min_order_amount:.2f}",
                    "max_discount_amount": (
                        f"{coupon.max_discount_amount:.2f}" if coupon.max_discount_amount is not None else None
                    ),
                    "scope": coupon.scope,
                    "valid_until": coupon.valid_until.isoformat(),
                    "eligible": eligible,
                    "discount_amount": f"{discount_amount:.2f}",
                    "reason": reason,
                }
            )
        return Response({"results": results}, status=status.HTTP_200_OK)
