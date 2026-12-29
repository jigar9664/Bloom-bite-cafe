from django.conf import settings
from django.http import Http404
from django.shortcuts import render

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def _render_local_admin(request, template_name):
    """Restrict the frontend-only demo admin portal to local development."""
    host = request.get_host().split(":")[0].lower()
    if not settings.DEBUG or host not in _LOCAL_HOSTS:
        raise Http404("Demo admin portal is available in local development only.")
    return render(request, template_name)


def home(request):
    return render(request, "cafe/home.html")


def menu(request):
    return render(request, "cafe/menu.html")


def about(request):
    return render(request, "cafe/about.html")


def book(request):
    return render(request, "cafe/book.html")


def faq(request):
    return render(request, "cafe/faq.html")


def admin_portal(request):
    return _render_local_admin(request, "cafe/admin_portal.html")


def admin_orders(request):
    return _render_local_admin(request, "cafe/admin_orders.html")


def admin_menu(request):
    return _render_local_admin(request, "cafe/admin_menu.html")


def admin_payments(request):
    return _render_local_admin(request, "cafe/admin_payments.html")


def admin_reservations(request):
    return _render_local_admin(request, "cafe/admin_reservations.html")


def admin_events(request):
    return _render_local_admin(request, "cafe/admin_events.html")


def admin_customers(request):
    return _render_local_admin(request, "cafe/admin_customers.html")


def admin_feedback(request):
    return _render_local_admin(request, "cafe/admin_feedback.html")


def admin_reports(request):
    return _render_local_admin(request, "cafe/admin_reports.html")
