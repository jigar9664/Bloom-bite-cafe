from rest_framework.permissions import BasePermission


class IsCustomer(BasePermission):
    """Allow access only to active authenticated non-staff customers with a Customer profile."""

    message = "Customer account access is required."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and not user.is_staff
            and hasattr(user, "customer_profile")
        )


class IsCafeAdmin(BasePermission):
    """Allow access only to active authenticated staff users with an active Admin profile."""

    message = "Active cafe administrator access is required."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.is_staff
            and hasattr(user, "admin_profile")
            and user.admin_profile.is_active
        )


class IsCafeStaff(BasePermission):
    """Allow access to active operational floor staff (without Django admin privileges) or active cafe admins."""

    message = "Active cafe floor staff access is required."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        is_floor_staff = (
            not user.is_staff
            and not user.is_superuser
            and hasattr(user, "staff_profile")
            and user.staff_profile.is_active
        )
        is_admin = (
            user.is_staff
            and hasattr(user, "admin_profile")
            and user.admin_profile.is_active
        )
        return bool(is_floor_staff or is_admin)
