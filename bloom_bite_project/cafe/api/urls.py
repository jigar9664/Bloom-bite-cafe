from django.urls import path

from .auth_views import (
    AdminLoginView,
    CsrfTokenView,
    CustomerLoginView,
    CustomerProfileView,
    CustomerRegisterView,
    LogoutView,
    PasswordChangeView,
)
from .menu_views import (
    AdminMenuCategoryDetailView,
    AdminMenuCategoryListCreateView,
    AdminMenuItemDetailView,
    AdminMenuItemListCreateView,
    PublicMenuCategoryListView,
    PublicMenuItemDetailView,
    PublicMenuItemListView,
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
    path("auth/password-change/", PasswordChangeView.as_view(), name="auth_password_change"),
    # Public Read-Only Menu
    path("menu/categories/", PublicMenuCategoryListView.as_view(), name="menu_categories"),
    path("menu/items/", PublicMenuItemListView.as_view(), name="menu_items"),
    path("menu/items/<int:pk>/", PublicMenuItemDetailView.as_view(), name="menu_item_detail"),
    # Admin Menu Management
    path("admin/menu/categories/", AdminMenuCategoryListCreateView.as_view(), name="admin_menu_categories"),
    path("admin/menu/categories/<int:pk>/", AdminMenuCategoryDetailView.as_view(), name="admin_menu_category_detail"),
    path("admin/menu/items/", AdminMenuItemListCreateView.as_view(), name="admin_menu_items"),
    path("admin/menu/items/<int:pk>/", AdminMenuItemDetailView.as_view(), name="admin_menu_item_detail"),
]
