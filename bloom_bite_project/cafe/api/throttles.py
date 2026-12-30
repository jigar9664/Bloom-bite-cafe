from rest_framework.throttling import SimpleRateThrottle


class _ScopedUserOrIPThrottle(SimpleRateThrottle):
    """Enforce per-endpoint rate limit keyed by authenticated user ID or client IP."""

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            ident = f"user:{request.user.pk}"
        else:
            ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class RegisterRateThrottle(_ScopedUserOrIPThrottle):
    scope = "auth_register"


class CouponApplyRateThrottle(_ScopedUserOrIPThrottle):
    scope = "coupon_apply"


class CheckoutRateThrottle(_ScopedUserOrIPThrottle):
    scope = "checkout"


class AvailabilityRateThrottle(_ScopedUserOrIPThrottle):
    scope = "availability"


class PasswordResetRateThrottle(_ScopedUserOrIPThrottle):
    scope = "password_reset"


class OtpVerifyRateThrottle(_ScopedUserOrIPThrottle):
    scope = "otp_verify"


class PinVerifyRateThrottle(_ScopedUserOrIPThrottle):
    scope = "pin_verify"
