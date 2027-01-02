from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.urls import reverse

from cafe.api.permissions import IsCafeAdmin, IsCafeStaff


def _is_active_cafe_admin(request):
    return IsCafeAdmin().has_permission(request, None)


def _is_active_cafe_staff(request):
    return IsCafeStaff().has_permission(request, None)


def _render_cafe_admin(request, template_name):
    """Require an authenticated active CafeAdmin for all admin portal pages."""
    if not request.user.is_authenticated:
        login_url = reverse("cafe:admin_login")
        return redirect(f"{login_url}?next={request.path}")
    if not _is_active_cafe_admin(request):
        raise PermissionDenied("Administrator privileges are required.")
    return render(request, template_name)


def _render_cafe_staff(request, template_name, context=None):
    """Require an authenticated active floor staff member or CafeAdmin for /staff/ pages."""
    if not request.user.is_authenticated:
        login_url = reverse("cafe:staff_login")
        return redirect(f"{login_url}?next={request.path}")
    if not _is_active_cafe_staff(request):
        raise PermissionDenied("Active cafe floor staff access is required.")
    return render(request, template_name, context or {})


def home(request):
    from cafe.models import Coupon

    now = timezone.now()
    active_coupons = list(
        Coupon.objects.filter(
            is_active=True,
            valid_from__lte=now,
            valid_until__gte=now,
        )
        .prefetch_related("categories", "items")
        .order_by("-updated_at", "-id")[:2]
    )
    fallback_images = [
        "cafe/images/coffee-cappuccino.jpg",
        "cafe/images/tea-masala-chai.jpg",
    ]
    dynamic_offers = []
    for idx, c in enumerate(active_coupons):
        if c.discount_type == Coupon.DiscountType.PERCENT:
            val_str = f"{c.discount_value.normalize():f}".rstrip("0").rstrip(".")
            badge_main = f"{val_str}%"
        else:
            val_str = f"{c.discount_value.normalize():f}".rstrip("0").rstrip(".")
            badge_main = f"₹{val_str}"

        cats = list(c.categories.all())
        items = list(c.items.all())
        image_path = fallback_images[idx % len(fallback_images)]
        anchor = ""
        cta_label = f"Use Code: {c.code}"
        if c.scope == Coupon.Scope.CATEGORY and cats:
            anchor = f"#{cats[0].slug}"
            first_item = cats[0].items.filter(is_available=True).first()
            if first_item and first_item.image_path:
                image_path = first_item.image_path.lstrip("/").removeprefix("static/")
        elif c.scope == Coupon.Scope.ITEM and items:
            if items[0].image_path:
                image_path = items[0].image_path.lstrip("/").removeprefix("static/")
            if items[0].category_id:
                anchor = f"#{items[0].category.slug}"

        dynamic_offers.append(
            {
                "title": c.description or f"Promo Code {c.code}",
                "badge_main": badge_main,
                "image_path": image_path,
                "anchor": anchor,
                "cta_label": cta_label,
                "code": c.code,
            }
        )

    default_showcase = [
        {
            "title": "Morning Coffee Pairing",
            "badge_main": "20%",
            "image_path": "cafe/images/coffee-cappuccino.jpg",
            "anchor": "#coffee",
            "cta_label": "View Coffee",
            "code": "",
        },
        {
            "title": "Evening Chai & Bites",
            "badge_main": "15%",
            "image_path": "cafe/images/tea-masala-chai.jpg",
            "anchor": "#tea",
            "cta_label": "View Beverages",
            "code": "",
        },
    ]
    for fallback in default_showcase:
        if len(dynamic_offers) >= 2:
            break
        dynamic_offers.append(fallback)

    return render(request, "cafe/home.html", {"dynamic_offers": dynamic_offers})


def menu(request):
    return render(request, "cafe/menu.html")


def about(request):
    return render(request, "cafe/about.html")


def book(request):
    return render(request, "cafe/book.html", {"google_maps_api_key": settings.GOOGLE_MAPS_API_KEY})


def faq(request):
    return render(request, "cafe/faq.html")


def _safe_portal_next(request, default_path: str, required_prefix: str) -> str:
    candidate = (request.GET.get("next") or "").strip()
    if (
        candidate
        and url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure())
        and candidate.startswith(required_prefix)
    ):
        return candidate
    return default_path


def admin_login(request):
    if _is_active_cafe_admin(request):
        return redirect("cafe:admin_portal")
    next_url = _safe_portal_next(request, "/portal/", "/portal/")
    return render(request, "cafe/admin_login.html", {"next_url": next_url})


def admin_portal(request):
    return _render_cafe_admin(request, "cafe/admin_portal.html")


def admin_orders(request):
    return _render_cafe_admin(request, "cafe/admin_orders.html")


def admin_menu(request):
    return _render_cafe_admin(request, "cafe/admin_menu.html")


def admin_payments(request):
    return _render_cafe_admin(request, "cafe/admin_payments.html")


def admin_reservations(request):
    return _render_cafe_admin(request, "cafe/admin_reservations.html")


def admin_events(request):
    return _render_cafe_admin(request, "cafe/admin_events.html")


def admin_customers(request):
    return _render_cafe_admin(request, "cafe/admin_customers.html")


def admin_feedback(request):
    return _render_cafe_admin(request, "cafe/admin_feedback.html")


def admin_reports(request):
    return _render_cafe_admin(request, "cafe/admin_reports.html")


def admin_markups(request):
    return _render_cafe_admin(request, "cafe/admin_markups.html")


def admin_coupons(request):
    return _render_cafe_admin(request, "cafe/admin_coupons.html")


def admin_staff(request):
    return _render_cafe_admin(request, "cafe/admin_staff.html")


def staff_login(request):
    if _is_active_cafe_staff(request):
        return redirect("cafe:staff_portal")
    next_url = _safe_portal_next(request, "/staff/", "/staff/")
    return render(request, "cafe/staff_login.html", {"next_url": next_url})


def staff_portal(request):
    return _render_cafe_staff(
        request,
        "cafe/staff_portal.html",
        {"qr_base_url": getattr(settings, "CAFE_QR_BASE_URL", "")},
    )


def staff_kitchen(request):
    return _render_cafe_staff(request, "cafe/staff_kitchen.html")
