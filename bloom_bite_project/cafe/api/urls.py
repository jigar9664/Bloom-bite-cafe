from django.urls import path

from .auth_views import (
    AdminLoginView,
    CsrfTokenView,
    CustomerLoginView,
    CustomerProfileView,
    CustomerRegisterView,
    LogoutView,
    PasswordChangeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    SessionStatusView,
)
from .menu_views import (
    AdminMenuCategoryDetailView,
    AdminMenuCategoryListCreateView,
    AdminMenuItemDetailView,
    AdminMenuItemImageView,
    AdminMenuItemListCreateView,
    PublicMenuCategoryListView,
    PublicMenuItemDetailView,
    PublicMenuItemListView,
)
from .order_views import (
    AdminOrderDetailView,
    AdminOrderListView,
    AdminPaymentDetailView,
    AdminPaymentListView,
    CustomerCartItemAddView,
    CustomerCartItemDetailView,
    CustomerCartView,
    CustomerOrderDetailView,
    CustomerOrderListCreateView,
    CustomerOrderReorderView,
    OrderReceiptView,
    PublicCafeTableListView,
)
from .payment_views import (
    RazorpayFailureView,
    RazorpayInitiateView,
    RazorpayReconcileView,
    RazorpayVerifyView,
)
from .booking_views import (
    AdminEventBookingDetailView,
    AdminEventBookingListView,
    AdminReservationDetailView,
    AdminReservationListView,
    CustomerEventBookingCancelView,
    CustomerEventBookingListCreateView,
    CustomerReservationCancelView,
    CustomerReservationListCreateView,
    PublicBookingAvailabilityView,
    PublicEventPackageListView,
)
from .feedback_notification_views import (
    AdminFeedbackDetailView,
    AdminFeedbackListView,
    AdminNotificationListView,
    AdminNotificationReadAllView,
    AdminNotificationReadView,
    CustomerEligibleFeedbackOrdersView,
    CustomerFeedbackListCreateView,
    CustomerNotificationListView,
    CustomerNotificationReadAllView,
    CustomerNotificationReadView,
    PublicFeedbackListView,
)
from .report_views import (
    AdminCustomerListView,
    AdminDashboardStatsView,
    AdminReportExportCSVView,
    AdminReportsView,
)
from .promo_views import (
    AdminCouponDetailView,
    AdminCouponListCreateView,
    AdminMarkupDetailView,
    AdminMarkupListCreateView,
    CustomerCouponPreviewView,
    CustomerEligibleCouponsView,
)
from .views import HealthCheckView

app_name = "api_v1"

urlpatterns = [
    path("health/", HealthCheckView.as_view(), name="health"),
    # Authentication & Profile
    path("auth/csrf/", CsrfTokenView.as_view(), name="auth_csrf"),
    path("auth/register/", CustomerRegisterView.as_view(), name="auth_register"),
    path("auth/login/", CustomerLoginView.as_view(), name="auth_login"),
    path("auth/admin/login/", AdminLoginView.as_view(), name="auth_admin_login"),
    path("auth/logout/", LogoutView.as_view(), name="auth_logout"),
    path("auth/me/", CustomerProfileView.as_view(), name="auth_me"),
    path("auth/session/", SessionStatusView.as_view(), name="auth_session"),
    path("auth/password-change/", PasswordChangeView.as_view(), name="auth_password_change"),
    path("auth/password-reset/request/", PasswordResetRequestView.as_view(), name="auth_password_reset_request"),
    path("auth/password-reset/confirm/", PasswordResetConfirmView.as_view(), name="auth_password_reset_confirm"),
    # Public Read-Only Menu
    path("menu/categories/", PublicMenuCategoryListView.as_view(), name="menu_categories"),
    path("menu/items/", PublicMenuItemListView.as_view(), name="menu_items"),
    path("menu/items/<int:pk>/", PublicMenuItemDetailView.as_view(), name="menu_item_detail"),
    # Admin Menu Management
    path("admin/menu/categories/", AdminMenuCategoryListCreateView.as_view(), name="admin_menu_categories"),
    path("admin/menu/categories/<int:pk>/", AdminMenuCategoryDetailView.as_view(), name="admin_menu_category_detail"),
    path("admin/menu/items/", AdminMenuItemListCreateView.as_view(), name="admin_menu_items"),
    path("admin/menu/items/<int:pk>/", AdminMenuItemDetailView.as_view(), name="admin_menu_item_detail"),
    path("admin/menu/items/<int:pk>/image/", AdminMenuItemImageView.as_view(), name="admin_menu_item_image"),
    # Tables, Cart, Orders & Payments
    path("tables/", PublicCafeTableListView.as_view(), name="tables"),
    path("cart/", CustomerCartView.as_view(), name="cart"),
    path("cart/items/", CustomerCartItemAddView.as_view(), name="cart_item_add"),
    path("cart/items/<int:pk>/", CustomerCartItemDetailView.as_view(), name="cart_item_detail"),
    path("orders/", CustomerOrderListCreateView.as_view(), name="orders"),
    path("orders/<int:pk>/", CustomerOrderDetailView.as_view(), name="order_detail"),
    path("orders/<int:pk>/reorder/", CustomerOrderReorderView.as_view(), name="order_reorder"),
    path("orders/<int:pk>/receipt/", OrderReceiptView.as_view(), name="order_receipt"),
    path("admin/orders/", AdminOrderListView.as_view(), name="admin_orders"),
    path("admin/orders/<int:pk>/", AdminOrderDetailView.as_view(), name="admin_order_detail"),
    path("admin/payments/", AdminPaymentListView.as_view(), name="admin_payments"),
    path("admin/payments/<int:pk>/", AdminPaymentDetailView.as_view(), name="admin_payment_detail"),
    # Razorpay Test Mode Payments
    path("payments/razorpay/initiate/", RazorpayInitiateView.as_view(), name="razorpay_initiate"),
    path("payments/razorpay/verify/", RazorpayVerifyView.as_view(), name="razorpay_verify"),
    path("payments/razorpay/failure/", RazorpayFailureView.as_view(), name="razorpay_failure"),
    path("payments/razorpay/reconcile/", RazorpayReconcileView.as_view(), name="razorpay_reconcile"),
    # Table Reservations & Event Bookings
    path("event-packages/", PublicEventPackageListView.as_view(), name="event_packages"),
    path("bookings/availability/", PublicBookingAvailabilityView.as_view(), name="booking_availability"),
    path("reservations/", CustomerReservationListCreateView.as_view(), name="reservations"),
    path("reservations/<int:pk>/cancel/", CustomerReservationCancelView.as_view(), name="reservation_cancel"),
    path("events/", CustomerEventBookingListCreateView.as_view(), name="events"),
    path("events/<int:pk>/cancel/", CustomerEventBookingCancelView.as_view(), name="event_cancel"),
    path("admin/reservations/", AdminReservationListView.as_view(), name="admin_reservations"),
    path("admin/reservations/<int:pk>/", AdminReservationDetailView.as_view(), name="admin_reservation_detail"),
    path("admin/events/", AdminEventBookingListView.as_view(), name="admin_events"),
    path("admin/events/<int:pk>/", AdminEventBookingDetailView.as_view(), name="admin_event_detail"),
    # Feedback & Notifications
    path("feedback/public/", PublicFeedbackListView.as_view(), name="feedback_public"),
    path("feedback/eligible-orders/", CustomerEligibleFeedbackOrdersView.as_view(), name="feedback_eligible_orders"),
    path("feedback/", CustomerFeedbackListCreateView.as_view(), name="feedback"),
    path("admin/feedback/", AdminFeedbackListView.as_view(), name="admin_feedback"),
    path("admin/feedback/<int:pk>/", AdminFeedbackDetailView.as_view(), name="admin_feedback_detail"),
    path("notifications/", CustomerNotificationListView.as_view(), name="notifications"),
    path("notifications/<int:pk>/read/", CustomerNotificationReadView.as_view(), name="notification_read"),
    path("notifications/read-all/", CustomerNotificationReadAllView.as_view(), name="notifications_read_all"),
    path("admin/notifications/", AdminNotificationListView.as_view(), name="admin_notifications"),
    path("admin/notifications/<int:pk>/read/", AdminNotificationReadView.as_view(), name="admin_notification_read"),
    path("admin/notifications/read-all/", AdminNotificationReadAllView.as_view(), name="admin_notifications_read_all"),
    # Admin Dashboard, Customers & Reports
    path("admin/dashboard/", AdminDashboardStatsView.as_view(), name="admin_dashboard"),
    path("admin/customers/", AdminCustomerListView.as_view(), name="admin_customers"),
    path("admin/reports/", AdminReportsView.as_view(), name="admin_reports"),
    path("admin/reports/export/", AdminReportExportCSVView.as_view(), name="admin_report_export"),
    # Markup & Coupon Management
    path("coupons/apply/", CustomerCouponPreviewView.as_view(), name="coupon_apply"),
    path("coupons/eligible/", CustomerEligibleCouponsView.as_view(), name="coupons_eligible"),
    path("admin/markups/", AdminMarkupListCreateView.as_view(), name="admin_markups"),
    path("admin/markups/<int:pk>/", AdminMarkupDetailView.as_view(), name="admin_markup_detail"),
    path("admin/coupons/", AdminCouponListCreateView.as_view(), name="admin_coupons"),
    path("admin/coupons/<int:pk>/", AdminCouponDetailView.as_view(), name="admin_coupon_detail"),
]
