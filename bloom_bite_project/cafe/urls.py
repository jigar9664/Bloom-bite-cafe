from django.urls import path
from . import views

app_name = "cafe"

urlpatterns = [
    path("", views.home, name="home"),
    path("menu/", views.menu, name="menu"),
    path("about/", views.about, name="about"),
    path("book/", views.book, name="book"),
    path("faq/", views.faq, name="faq"),
    path("portal/login/", views.admin_login, name="admin_login"),
    path("portal/", views.admin_portal, name="admin_portal"),
    path("portal/orders/", views.admin_orders, name="admin_orders"),
    path("portal/menu/", views.admin_menu, name="admin_menu"),
    path("portal/payments/", views.admin_payments, name="admin_payments"),
    path("portal/reservations/", views.admin_reservations, name="admin_reservations"),
    path("portal/events/", views.admin_events, name="admin_events"),
    path("portal/customers/", views.admin_customers, name="admin_customers"),
    path("portal/feedback/", views.admin_feedback, name="admin_feedback"),
    path("portal/reports/", views.admin_reports, name="admin_reports"),
    path("portal/markups/", views.admin_markups, name="admin_markups"),
    path("portal/coupons/", views.admin_coupons, name="admin_coupons"),
    path("portal/staff/", views.admin_staff, name="admin_staff"),
    path("staff/login/", views.staff_login, name="staff_login"),
    path("staff/", views.staff_portal, name="staff_portal"),
    path("staff/kitchen/", views.staff_kitchen, name="staff_kitchen"),
]
