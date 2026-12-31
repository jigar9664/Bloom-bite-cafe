from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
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
    return render(request, "cafe/home.html")


def menu(request):
    return render(request, "cafe/menu.html")


def about(request):
    return render(request, "cafe/about.html")


def book(request):
    return render(request, "cafe/book.html", {"google_maps_api_key": settings.GOOGLE_MAPS_API_KEY})


def faq(request):
    return render(request, "cafe/faq.html")


def admin_login(request):
    if _is_active_cafe_admin(request):
        return redirect("cafe:admin_portal")
    next_url = request.GET.get("next", "/portal/")
    if not next_url.startswith("/"):
        next_url = "/portal/"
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
    next_url = request.GET.get("next", "/staff/")
    if not next_url.startswith("/"):
        next_url = "/staff/"
    return render(request, "cafe/staff_login.html", {"next_url": next_url})


def staff_portal(request):
    return _render_cafe_staff(
        request,
        "cafe/staff_portal.html",
        {"qr_base_url": getattr(settings, "CAFE_QR_BASE_URL", "")},
    )
