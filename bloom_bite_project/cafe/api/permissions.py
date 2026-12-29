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
