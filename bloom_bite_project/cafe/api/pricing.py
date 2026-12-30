from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone

from ..models import Coupon, CouponRedemption, MarkupRule

TWO_DP = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def load_active_markup_maps():
    """Load active markup rules once; priority is Item > Category > Global (newest wins within same scope)."""
    item_rules = {}
    category_rules = {}
    global_rule = None
    for rule in MarkupRule.objects.filter(is_active=True).order_by("-updated_at", "-id"):
        if rule.scope == MarkupRule.Scope.ITEM and rule.menu_item_id and rule.menu_item_id not in item_rules:
            item_rules[rule.menu_item_id] = rule
        elif rule.scope == MarkupRule.Scope.CATEGORY and rule.category_id and rule.category_id not in category_rules:
            category_rules[rule.category_id] = rule
        elif rule.scope == MarkupRule.Scope.GLOBAL and global_rule is None:
            global_rule = rule
    return {
        "item": item_rules,
        "category": category_rules,
        "global": global_rule,
    }


def resolve_item_pricing(menu_item, maps=None) -> dict:
    """Compute base_price, markup, and final selling_price using Item > Category > Global (no stacking)."""
    if maps is None:
        maps = load_active_markup_maps()

    rule = (
        maps["item"].get(menu_item.id)
        or maps["category"].get(menu_item.category_id)
        or maps["global"]
    )
    base_price = _q(Decimal(menu_item.price))
    if rule is None or rule.percentage <= Decimal("0.00"):
        return {
            "base_price": base_price,
            "markup_percentage": Decimal("0.00"),
            "markup_amount": Decimal("0.00"),
            "selling_price": base_price,
            "markup_scope": None,
            "markup_rule_name": "",
        }

    pct = Decimal(rule.percentage)
    markup_amount = _q(base_price * pct / Decimal("100"))
    selling_price = _q(base_price + markup_amount)
    return {
        "base_price": base_price,
        "markup_percentage": pct,
        "markup_amount": markup_amount,
        "selling_price": selling_price,
        "markup_scope": rule.scope,
        "markup_rule_name": rule.name,
    }


def evaluate_coupon_for_items(coupon_code: str, customer, priced_items: list, lock_coupon: bool = False):
    """Validate coupon rules, usage limits, and scope against marked-up priced_items."""
    code = (coupon_code or "").strip().upper()
    if not code:
        return None, Decimal("0.00")

    qs = Coupon.objects.prefetch_related("categories", "items")
    if lock_coupon:
        qs = qs.select_for_update()
    coupon = qs.filter(code=code).first()
    if not coupon:
        raise DjangoValidationError(f"Coupon '{code}' does not exist.")
    if not coupon.is_active:
        raise DjangoValidationError(f"Coupon '{code}' is inactive.")

    now = timezone.now()
    if now < coupon.valid_from:
        raise DjangoValidationError(f"Coupon '{code}' is not valid yet.")
    if now > coupon.valid_until:
        raise DjangoValidationError(f"Coupon '{code}' has expired.")

    applied_qs = CouponRedemption.objects.filter(coupon=coupon, status=CouponRedemption.Status.APPLIED)
    if lock_coupon:
        applied_qs = applied_qs.select_for_update()

    if coupon.total_usage_limit is not None and applied_qs.count() >= coupon.total_usage_limit:
        raise DjangoValidationError(f"Coupon '{code}' has reached its maximum usage limit.")

    if customer is not None:
        cust_used = applied_qs.filter(customer=customer).count()
        if cust_used >= coupon.per_customer_limit:
            raise DjangoValidationError(
                f"You have already used coupon '{code}' the maximum number of times ({coupon.per_customer_limit})."
            )

    total_subtotal = sum((p["line_total"] for p in priced_items), Decimal("0.00"))
    if total_subtotal < coupon.min_order_amount:
        raise DjangoValidationError(
            f"Minimum order of ₹{coupon.min_order_amount:.2f} required for coupon '{code}'."
        )

    if coupon.scope == Coupon.Scope.ALL:
        eligible_subtotal = total_subtotal
    elif coupon.scope == Coupon.Scope.CATEGORY:
        cat_ids = set(coupon.categories.values_list("id", flat=True))
        eligible_subtotal = sum(
            (p["line_total"] for p in priced_items if p["category_id"] in cat_ids),
            Decimal("0.00"),
        )
    else:
        item_ids = set(coupon.items.values_list("id", flat=True))
        eligible_subtotal = sum(
            (p["line_total"] for p in priced_items if p["menu_item_id"] in item_ids),
            Decimal("0.00"),
        )

    if eligible_subtotal <= Decimal("0.00"):
        raise DjangoValidationError(f"Coupon '{code}' is not applicable to any items in your cart.")

    if coupon.discount_type == Coupon.DiscountType.PERCENT:
        discount = _q(eligible_subtotal * Decimal(coupon.discount_value) / Decimal("100"))
    else:
        discount = _q(Decimal(coupon.discount_value))

    if coupon.max_discount_amount is not None:
        discount = min(discount, _q(Decimal(coupon.max_discount_amount)))
    discount = min(discount, eligible_subtotal, total_subtotal)
    if discount < Decimal("0.00"):
        discount = Decimal("0.00")

    return coupon, discount
