import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives, send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.html import escape
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, Throttled
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.models import Customer, PasswordResetToken, PendingRegistration

from .permissions import IsCustomer
from .serializers import (
    CustomerProfileSerializer,
    CustomerRegisterSerializer,
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    RegisterOtpRequestSerializer,
    RegisterOtpVerifySerializer,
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
    """Block direct unverified registration; require email OTP verification."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import RegisterRateThrottle

        return [RegisterRateThrottle()]

    def post(self, request):
        return Response(
            {"detail": "Email OTP verification is required to complete registration."},
            status=status.HTTP_403_FORBIDDEN,
        )


def _hash_pending_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _hash_registration_otp(session_token_hash: str, otp: str) -> str:
    msg = f"{session_token_hash}:{otp}".encode("utf-8")
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _cleanup_expired_pending_registrations() -> None:
    now = timezone.now()
    PendingRegistration.objects.filter(expires_at__lt=now - timedelta(minutes=10)).delete()


def _check_email_otp_send_limit(email: str) -> None:
    key = f"bb_reg_otp_email:{email}"
    count = cache.get(key, 0)
    if count >= 5:
        raise Throttled(wait=900, detail="Too many verification emails requested for this address. Try again later.")


def _record_email_otp_send(email: str) -> None:
    key = f"bb_reg_otp_email:{email}"
    if cache.add(key, 1, timeout=900):
        return
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=900)


def _check_reg_otp_fail_limit(email: str) -> None:
    if cache.get(f"bb_reg_otp_fail:{email}", 0) >= 5:
        raise Throttled(wait=900, detail="Too many incorrect verification attempts. Try again later.")


def _record_reg_otp_failure(email: str) -> int:
    key = f"bb_reg_otp_fail:{email}"
    if cache.add(key, 1, timeout=900):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=900)
        return 1


def _send_registration_otp_email(email: str, full_name: str, otp: str) -> None:
    safe_name = escape(full_name.strip() or "Guest")
    subject = "Bloom & Bite Cafe — Email Verification Code"
    text_body = (
        f"Hello {full_name.strip() or 'Guest'},\n\n"
        f"Your Bloom & Bite Cafe verification code is: {otp}\n\n"
        "This 6-digit code expires in 5 minutes. Do not share it with anyone.\n"
        "If you did not request this, you can safely ignore this email."
    )
    html_body = (
        '<div style="font-family:Arial,sans-serif;background:#111111;padding:24px;color:#fffaf2;">'
        '<div style="max-width:520px;margin:0 auto;background:#1c1917;border:1px solid #d49a3a;border-radius:12px;padding:24px;">'
        '<h2 style="margin:0 0 8px;color:#f3c669;font-size:22px;">Bloom &amp; Bite Cafe</h2>'
        f'<p style="margin:0 0 14px;font-size:14px;color:#e7e0d8;">Hello {safe_name},</p>'
        '<p style="margin:0 0 14px;font-size:14px;color:#e7e0d8;">Use this 6-digit verification code to complete your registration:</p>'
        f'<div style="font-size:30px;font-weight:bold;letter-spacing:8px;text-align:center;padding:14px;border-radius:8px;background:#111111;border:1px solid #d49a3a;color:#ffbe33;margin:16px 0;">{otp}</div>'
        '<p style="margin:0;font-size:12.5px;color:#a89f95;">Expires in 5 minutes &middot; Single-use &middot; Never share this code.</p>'
        '</div></div>'
    )
    msg = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "Bloom & Bite Cafe <hello@bloomandbitecafe.in>"),
        to=[email],
    )
    msg.attach_alternative(html_body, "text/html")
    msg.send(fail_silently=False)


@method_decorator(csrf_protect, name="dispatch")
class CustomerRegisterOtpRequestView(APIView):
    """Validate registration details, store hashed pending data, and send 6-digit email OTP."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import RegisterRateThrottle

        return [RegisterRateThrottle()]

    def post(self, request):
        serializer = RegisterOtpRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email = data["email"]

        if not _is_email_delivery_configured():
            return Response(
                {
                    "detail": "Email verification service is not configured on this server.",
                    "email_configured": False,
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        _cleanup_expired_pending_registrations()
        _check_reg_otp_fail_limit(email)
        _check_email_otp_send_limit(email)

        raw_session_token = secrets.token_urlsafe(32)
        session_token_hash = _hash_pending_session_token(raw_session_token)

        # Prevent account enumeration: return identical 200 response if email already exists
        if User.objects.filter(username=email).exists() or User.objects.filter(email__iexact=email).exists():
            _record_email_otp_send(email)
            request.session["bb_pending_reg_token"] = raw_session_token
            return Response(
                {
                    "detail": "If this email is eligible, a 6-digit verification code has been sent.",
                    "cooldown_seconds": 60,
                    "expires_in_seconds": 300,
                },
                status=status.HTTP_200_OK,
            )

        otp = f"{secrets.randbelow(1_000_000):06d}"
        otp_hash = _hash_registration_otp(session_token_hash, otp)
        now = timezone.now()

        with transaction.atomic():
            PendingRegistration.objects.filter(email=email, is_consumed=False).update(is_consumed=True)
            pending = PendingRegistration.objects.create(
                email=email,
                full_name=data["full_name"].strip(),
                phone_no=data["phone_no"].strip(),
                address=(data.get("address") or "Ahmedabad").strip(),
                password_hash=make_password(data["password"]),
                session_token_hash=session_token_hash,
                otp_hash=otp_hash,
                expires_at=now + timedelta(minutes=5),
                resend_available_at=now + timedelta(seconds=60),
            )

        try:
            _send_registration_otp_email(email, pending.full_name, otp)
        except Exception:
            pending.delete()
            return Response(
                {"detail": "Unable to send verification email right now. Please try again."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        _record_email_otp_send(email)
        request.session["bb_pending_reg_token"] = raw_session_token
        return Response(
            {
                "detail": "If this email is eligible, a 6-digit verification code has been sent.",
                "cooldown_seconds": 60,
                "expires_in_seconds": 300,
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(csrf_protect, name="dispatch")
class CustomerRegisterOtpResendView(APIView):
    """Resend a fresh 6-digit OTP for the active pending registration session after 60s cooldown."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import RegisterRateThrottle

        return [RegisterRateThrottle()]

    def post(self, request):
        if not _is_email_delivery_configured():
            return Response(
                {"detail": "Email verification service is not configured on this server."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        raw_session_token = request.session.get("bb_pending_reg_token") or ""
        if not raw_session_token:
            return Response(
                {"detail": "No active registration session. Please submit your details again."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        session_token_hash = _hash_pending_session_token(raw_session_token)
        now = timezone.now()

        try:
            with transaction.atomic():
                pending = (
                    PendingRegistration.objects.select_for_update()
                    .filter(session_token_hash=session_token_hash, is_consumed=False)
                    .first()
                )
                if not pending or pending.expires_at <= now:
                    return Response(
                        {"detail": "Registration session expired. Please register again."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if now < pending.resend_available_at:
                    wait_sec = max(1, int((pending.resend_available_at - now).total_seconds()))
                    return Response(
                        {"detail": f"Please wait {wait_sec}s before requesting a new code.", "retry_after": wait_sec},
                        status=status.HTTP_429_TOO_MANY_REQUESTS,
                    )

                _check_reg_otp_fail_limit(pending.email)
                _check_email_otp_send_limit(pending.email)
                otp = f"{secrets.randbelow(1_000_000):06d}"
                pending.otp_hash = _hash_registration_otp(pending.session_token_hash, otp)
                pending.expires_at = now + timedelta(minutes=5)
                pending.resend_available_at = now + timedelta(seconds=60)
                pending.save(update_fields=["otp_hash", "expires_at", "resend_available_at", "updated_at"])

                _send_registration_otp_email(pending.email, pending.full_name, otp)
        except Throttled:
            raise
        except Exception:
            return Response(
                {"detail": "Unable to resend verification email right now. Please try again."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        _record_email_otp_send(pending.email)
        return Response(
            {
                "detail": "A new 6-digit verification code has been sent.",
                "cooldown_seconds": 60,
                "expires_in_seconds": 300,
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(csrf_protect, name="dispatch")
class CustomerRegisterOtpVerifyView(APIView):
    """Verify session-bound 6-digit OTP and atomically create User + Customer + login."""

    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def get_throttles(self):
        from .throttles import OtpVerifyRateThrottle

        return [OtpVerifyRateThrottle()]

    def post(self, request):
        serializer = RegisterOtpVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        otp = serializer.validated_data["otp"]

        raw_session_token = request.session.get("bb_pending_reg_token") or ""
        if not raw_session_token:
            return Response(
                {"detail": "Registration session missing or expired. Please register again."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        session_token_hash = _hash_pending_session_token(raw_session_token)
        now = timezone.now()

        with transaction.atomic():
            pending = (
                PendingRegistration.objects.select_for_update()
                .filter(session_token_hash=session_token_hash, is_consumed=False)
                .first()
            )
            if not pending or pending.expires_at <= now:
                return Response(
                    {"detail": "Verification code expired or invalid. Please register again."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            _check_reg_otp_fail_limit(pending.email)
            if pending.attempts >= 5:
                pending.is_consumed = True
                pending.save(update_fields=["is_consumed", "updated_at"])
                return Response(
                    {"detail": "Maximum verification attempts exceeded. Please register again."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            expected_hash = _hash_registration_otp(pending.session_token_hash, otp)
            if not hmac.compare_digest(pending.otp_hash, expected_hash):
                pending.attempts += 1
                total_fails = _record_reg_otp_failure(pending.email)
                if pending.attempts >= 5 or total_fails >= 5:
                    pending.is_consumed = True
                pending.save(update_fields=["attempts", "is_consumed", "updated_at"])
                msg = (
                    "Maximum verification attempts exceeded. Please register again."
                    if pending.is_consumed
                    else f"Incorrect verification code ({max(0, 5 - max(pending.attempts, total_fails))} attempts left)."
                )
                return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

            if User.objects.filter(username=pending.email).exists() or User.objects.filter(email__iexact=pending.email).exists():
                pending.is_consumed = True
                pending.save(update_fields=["is_consumed", "updated_at"])
                return Response(
                    {"detail": "An account with this email already exists."},
                    status=status.HTTP_409_CONFLICT,
                )

            pending.is_consumed = True
            pending.save(update_fields=["is_consumed", "updated_at"])

            try:
                user = User.objects.create(
                    username=pending.email,
                    email=pending.email,
                    password=pending.password_hash,
                    is_staff=False,
                    is_active=True,
                )
                customer = Customer.objects.create(
                    user=user,
                    customer_code=_generate_customer_code(),
                    full_name=pending.full_name,
                    phone_no=pending.phone_no,
                    address=pending.address,
                )
            except IntegrityError:
                return Response(
                    {"detail": "An account with this email already exists."},
                    status=status.HTTP_409_CONFLICT,
                )

        request.session.pop("bb_pending_reg_token", None)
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
    opts = mailer.get("OPTIONS") or {}
    host = (opts.get("host") or "").strip()
    backend = (mailer.get("BACKEND") or "").strip()
    if backend == "django.core.mail.backends.locmem.EmailBackend":
        return True
    if not host or backend in {
        "django.core.mail.backends.console.EmailBackend",
        "django.core.mail.backends.dummy.EmailBackend",
    }:
        return False
    if backend == "django.core.mail.backends.smtp.EmailBackend":
        if not ((opts.get("username") or "").strip() and (opts.get("password") or "").strip()):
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
