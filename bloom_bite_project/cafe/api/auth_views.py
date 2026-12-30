import hashlib
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, Throttled
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.models import Customer, PasswordResetToken

from .permissions import IsCustomer
from .serializers import (
    CustomerProfileSerializer,
    CustomerRegisterSerializer,
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
)

User = get_user_model()

_LOGIN_MAX_ATTEMPTS = 5
_LOGIN_WINDOW_SECONDS = 300


def _client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _rate_limit_key(scope: str, request, email: str) -> str:
    return f"bb_login_fail:{scope}:{_client_ip(request)}:{email}"


def _check_rate_limit(scope: str, request, email: str) -> None:
    key = _rate_limit_key(scope, request, email)
    attempts = cache.get(key, 0)
    if attempts >= _LOGIN_MAX_ATTEMPTS:
        raise Throttled(wait=_LOGIN_WINDOW_SECONDS, detail="Too many failed login attempts. Try again later.")


def _record_failure(scope: str, request, email: str) -> None:
    key = _rate_limit_key(scope, request, email)
    if cache.add(key, 1, timeout=_LOGIN_WINDOW_SECONDS):
        return
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=_LOGIN_WINDOW_SECONDS)


def _clear_failures(scope: str, request, email: str) -> None:
    cache.delete(_rate_limit_key(scope, request, email))


def _generate_customer_code() -> str:
    while True:
        code = f"CUST-{uuid.uuid4().hex[:6].upper()}"
        if not Customer.objects.filter(customer_code=code).exists():
            return code


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfTokenView(APIView):
    """Issue a CSRF cookie for same-origin frontend requests."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        return Response({"detail": "CSRF cookie set."}, status=status.HTTP_200_OK)


@method_decorator(csrf_protect, name="dispatch")
class CustomerRegisterView(APIView):
    """Register a new customer account with hashed password and session login."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import RegisterRateThrottle

        return [RegisterRateThrottle()]

    def post(self, request):
        serializer = CustomerRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            user = User.objects.create_user(
                username=data["email"],
                email=data["email"],
                password=data["password"],
                is_staff=False,
                is_active=True,
            )
            customer = Customer.objects.create(
                user=user,
                customer_code=_generate_customer_code(),
                full_name=data["full_name"].strip(),
                phone_no=data["phone_no"].strip(),
                address=(data.get("address") or "Ahmedabad").strip(),
            )

        login(request, user)
        request.session.cycle_key()
        return Response(CustomerProfileSerializer(customer).data, status=status.HTTP_201_CREATED)


@method_decorator(csrf_protect, name="dispatch")
class CustomerLoginView(APIView):
    """Authenticate an active customer account via email and password."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        password = serializer.validated_data["password"]

        _check_rate_limit("customer", request, email)

        existing = User.objects.filter(username=email).first()
        if existing and not existing.is_active:
            _record_failure("customer", request, email)
            raise AuthenticationFailed("Invalid email or password.")

        user = authenticate(request, username=email, password=password)
        if user is None:
            _record_failure("customer", request, email)
            raise AuthenticationFailed("Invalid email or password.")

        if user.is_staff or not hasattr(user, "customer_profile"):
            _record_failure("customer", request, email)
            raise AuthenticationFailed("Invalid email or password.")

        _clear_failures("customer", request, email)
        login(request, user)
        request.session.cycle_key()
        return Response(CustomerProfileSerializer(user.customer_profile).data, status=status.HTTP_200_OK)


@method_decorator(csrf_protect, name="dispatch")
class AdminLoginView(APIView):
    """Authenticate an active cafe administrator account via email and password."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        password = serializer.validated_data["password"]

        _check_rate_limit("admin", request, email)

        existing = User.objects.filter(username=email).first()
        if existing and not existing.is_active:
            _record_failure("admin", request, email)
            raise AuthenticationFailed("Invalid email or password.")

        user = authenticate(request, username=email, password=password)
        if user is None:
            _record_failure("admin", request, email)
            raise AuthenticationFailed("Invalid email or password.")

        admin_profile = getattr(user, "admin_profile", None)
        if not user.is_staff or admin_profile is None or not admin_profile.is_active:
            _record_failure("admin", request, email)
            raise PermissionDenied("Administrator privileges are required.")

        _clear_failures("admin", request, email)
        login(request, user)
        request.session.cycle_key()
        return Response(
            {
                "employee_code": admin_profile.employee_code,
                "role_title": admin_profile.role_title,
                "email": user.email,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    """Log out the current authenticated user and flush the session."""

    permission_classes = [IsAuthenticated]
    http_method_names = ["post", "options"]

    def post(self, request):
        logout(request)
        request.session.flush()
        return Response({"detail": "Signed out."}, status=status.HTTP_200_OK)


class SessionStatusView(APIView):
    """Non-sensitive session status endpoint so guest/admin page loads avoid 403 console noise."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "options"]

    def get(self, request):
        user = request.user
        if not user or not user.is_authenticated:
            return Response({"authenticated": False, "role": None, "customer": None}, status=status.HTTP_200_OK)
        if user.is_staff and getattr(user, "admin_profile", None) is not None and user.admin_profile.is_active:
            return Response({"authenticated": True, "role": "admin", "customer": None}, status=status.HTTP_200_OK)
        if hasattr(user, "customer_profile"):
            return Response(
                {
                    "authenticated": True,
                    "role": "customer",
                    "customer": CustomerProfileSerializer(user.customer_profile).data,
                },
                status=status.HTTP_200_OK,
            )
        return Response({"authenticated": False, "role": None, "customer": None}, status=status.HTTP_200_OK)


class CustomerProfileView(APIView):
    """Retrieve or update the authenticated customer's profile."""

    permission_classes = [IsCustomer]
    http_method_names = ["get", "patch", "options"]

    def get(self, request):
        return Response(CustomerProfileSerializer(request.user.customer_profile).data, status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = CustomerProfileSerializer(
            request.user.customer_profile,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)


class PasswordChangeView(APIView):
    """Change password for the authenticated user and rotate session key."""

    permission_classes = [IsAuthenticated]
    http_method_names = ["post", "options"]

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = request.user
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        update_session_auth_hash(request, user)
        request.session.cycle_key()
        return Response({"detail": "Password updated successfully."}, status=status.HTTP_200_OK)


def _is_email_delivery_configured() -> bool:
    mailer = getattr(settings, "MAILERS", {}).get("default", {})
    host = (mailer.get("HOST") or "").strip()
    backend = (mailer.get("BACKEND") or "").strip()
    if backend == "django.core.mail.backends.locmem.EmailBackend" and host:
        return True
    if not host or backend in {
        "django.core.mail.backends.console.EmailBackend",
        "django.core.mail.backends.dummy.EmailBackend",
    }:
        return False
    return True


@method_decorator(csrf_protect, name="dispatch")
class PasswordResetRequestView(APIView):
    """Request a single-use expiring password reset link when genuine email delivery is configured."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import PasswordResetRateThrottle

        return [PasswordResetRateThrottle()]

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not _is_email_delivery_configured():
            return Response(
                {
                    "detail": (
                        "Password reset email delivery is not configured on this localhost server. "
                        "Please contact the café administrator to reset your password."
                    ),
                    "email_configured": False,
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        email = serializer.validated_data["email"]
        user = User.objects.filter(username=email, is_active=True, is_staff=False).first()
        if user is not None and hasattr(user, "customer_profile"):
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            expires_at = timezone.now() + timedelta(minutes=15)
            with transaction.atomic():
                PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
                PasswordResetToken.objects.create(
                    user=user,
                    token_hash=token_hash,
                    expires_at=expires_at,
                )
            reset_url = request.build_absolute_uri(f"/?reset_token={raw_token}")
            send_mail(
                subject="Bloom & Bite Cafe — Password Reset Request",
                message=(
                    f"Use this single-use link within 15 minutes to reset your password:\n{reset_url}\n\n"
                    "If you did not request this, you can safely ignore this email."
                ),
                from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "hello@bloomandbitecafe.in"),
                recipient_list=[user.email],
                fail_silently=False,
            )

        return Response(
            {
                "detail": "If an active customer account exists for that email, a password reset link has been sent.",
                "email_configured": True,
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(csrf_protect, name="dispatch")
class PasswordResetConfirmView(APIView):
    """Consume a single-use expiring reset token to set a new password."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import PasswordResetRateThrottle

        return [PasswordResetRateThrottle()]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_token = serializer.validated_data["token"].strip()
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        now = timezone.now()

        with transaction.atomic():
            token_obj = (
                PasswordResetToken.objects.select_related("user")
                .select_for_update()
                .filter(token_hash=token_hash, used_at__isnull=True, expires_at__gt=now)
                .first()
            )
            if not token_obj or not token_obj.user.is_active:
                return Response(
                    {"detail": "This password reset link is invalid or has expired."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            user = token_obj.user
            user.set_password(serializer.validated_data["new_password"])
            user.save(update_fields=["password"])
            token_obj.used_at = now
            token_obj.save(update_fields=["used_at"])
            PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=now)

        return Response({"detail": "Password has been reset. You can now log in."}, status=status.HTTP_200_OK)
