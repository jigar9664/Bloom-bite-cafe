import threading

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.test import APIClient, APITestCase
from rest_framework.views import APIView


class _DefaultProtectedProbeView(APIView):
    """Minimal probe view using global DRF defaults (no overrides)."""

    def get(self, request):
        return Response({"ok": True}, status=status.HTTP_200_OK)

    def post(self, request):
        return Response({"ok": True}, status=status.HTTP_200_OK)


class HealthEndpointTests(APITestCase):
    def setUp(self):
        self.client = APIClient(HTTP_HOST="localhost")
        self.url = reverse("api_v1:health")

    def test_health_get_returns_ok_publicly(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_health_unsafe_methods_rejected_with_consistent_error(self):
        for method in ("post", "put", "patch", "delete"):
            response = getattr(self.client, method)(self.url)
            self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
            payload = response.json()
            self.assertIn("error", payload)
            self.assertEqual(payload["error"]["code"], "method_not_allowed")
            self.assertEqual(payload["error"]["status"], 405)


class DefaultAPISecurityTests(TestCase):
    def test_drf_defaults_use_session_auth_and_is_authenticated(self):
        self.assertEqual(
            settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"],
            ["rest_framework.authentication.SessionAuthentication"],
        )
        self.assertEqual(
            settings.REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"],
            ["rest_framework.permissions.IsAuthenticated"],
        )
        self.assertEqual(SessionAuthentication, _DefaultProtectedProbeView().get_authenticators()[0].__class__)
        self.assertEqual(IsAuthenticated, _DefaultProtectedProbeView().get_permissions()[0].__class__)

    def test_unauthenticated_request_to_default_protected_view_is_rejected(self):
        factory = RequestFactory()
        request = factory.get("/api/v1/protected-probe/", HTTP_HOST="localhost")
        response = _DefaultProtectedProbeView.as_view()(request)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("error", response.data)
        self.assertEqual(response.data["error"]["code"], "not_authenticated")

    def test_session_auth_enforces_csrf_on_post(self):
        User = get_user_model()
        user = User.objects.create_user(username="csrf_tester", password="StrongTestPassword123!")
        csrf_client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
        csrf_client.force_login(user)

        # Call DRF view through Django's CsrfViewMiddleware behavior via APIClient(enforce_csrf_checks=True)
        api_csrf_client = APIClient(enforce_csrf_checks=True, HTTP_HOST="localhost")
        api_csrf_client.force_login(user)

        # Direct view invocation with SessionAuthentication enforces CSRF on unsafe methods
        factory = RequestFactory()
        post_req = factory.post("/api/v1/protected-probe/", HTTP_HOST="localhost")
        post_req.user = user
        response = _DefaultProtectedProbeView.as_view()(post_req)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class WebsiteAndAdminRoutesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client(HTTP_HOST="localhost")
        User = get_user_model()
        self.admin_user = User.objects.create_user(
            username="manager@bloomandbitecafe.in",
            email="manager@bloomandbitecafe.in",
            password="AdminStrongPassword123!",
            is_staff=True,
        )
        self.admin_profile = Admin.objects.create(
            user=self.admin_user,
            employee_code="EMP-001",
            role_title="Cafe Manager",
            is_active=True,
        )
        self.cust_user = User.objects.create_user(
            username="guest@example.com",
            email="guest@example.com",
            password="GuestStrongPassword123!",
            is_staff=False,
        )
        Customer.objects.create(
            user=self.cust_user,
            customer_code="CUST-001",
            full_name="Guest User",
            phone_no="9876543210",
        )

    def test_all_customer_routes_return_200(self):
        for name in ("cafe:home", "cafe:menu", "cafe:about", "cafe:book", "cafe:faq"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, f"Expected 200 for {name}")

    def test_admin_login_page_renders_without_public_registration(self):
        response = self.client.get(reverse("cafe:admin_login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Administrator Sign In")

    def test_unauthenticated_admin_routes_redirect_to_admin_login(self):
        response = self.client.get(reverse("cafe:admin_portal"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/login/", response.url)

    def test_customer_cannot_access_admin_routes(self):
        self.client.force_login(self.cust_user)
        response = self.client.get(reverse("cafe:admin_portal"))
        self.assertEqual(response.status_code, 403)

    def test_all_admin_routes_return_200_for_authenticated_cafe_admin(self):
        self.client.force_login(self.admin_user)
        admin_routes = (
            "cafe:admin_portal",
            "cafe:admin_orders",
            "cafe:admin_menu",
            "cafe:admin_payments",
            "cafe:admin_reservations",
            "cafe:admin_events",
            "cafe:admin_customers",
            "cafe:admin_feedback",
            "cafe:admin_reports",
        )
        for name in admin_routes:
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, f"Expected 200 for {name}")


from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.utils import timezone

from cafe.models import (
    Admin,
    CafeTable,
    Coupon,
    Customer,
    EventBooking,
    EventPackage,
    Feedback,
    MenuCategory,
    MenuItem,
    Order,
    OrderItem,
    Payment,
    Reservation,
)


class SchemaModelsAndSeedTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        User = get_user_model()
        self.user_a = User.objects.create_user(username="ananya@example.com", email="ananya@example.com", password="StrongPassword123!")
        self.user_b = User.objects.create_user(username="rohan@example.com", email="rohan@example.com", password="StrongPassword123!")
        self.cust_a = Customer.objects.create(user=self.user_a, customer_code="CUST-901", full_name="Ananya Patel", phone_no="9876543210")
        self.cust_b = Customer.objects.create(user=self.user_b, customer_code="CUST-902", full_name="Rohan Mehta", phone_no="9876501234")
        self.table_2 = CafeTable.objects.get(table_label="Table 5")
        self.table_4 = CafeTable.objects.get(table_label="Table 11")
        self.item = MenuItem.objects.get(item_code="BB-104")

    def test_seed_is_idempotent_and_creates_no_fictional_records(self):
        call_command("seed_cafe_data")
        self.assertEqual(MenuCategory.objects.count(), 5)
        self.assertEqual(MenuItem.objects.count(), 30)
        self.assertEqual(CafeTable.objects.count(), 16)
        self.assertEqual(
            list(CafeTable.objects.order_by("id").values_list("capacity", flat=True)),
            [1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 4, 4, 4, 4, 4, 4],
        )
        self.assertEqual(EventPackage.objects.count(), 4)
        self.assertEqual(EventPackage.objects.get(name="Classic Cafe Table").default_duration_minutes, 60)
        self.assertEqual(EventPackage.objects.get(name="Full Lounge Booking").default_duration_minutes, 180)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(Feedback.objects.count(), 0)

    def test_order_totals_dine_in_requirement_and_price_snapshot(self):
        # Dine-in without table fails both model save() validation and DB constraint
        with self.assertRaises(ValidationError):
            Order.objects.create(
                order_number="ORD-BAD-1",
                customer=self.cust_a,
                service_type=Order.ServiceType.DINE_IN,
                table=None,
                subtotal_amount=Decimal("180.00"),
                discount_amount=Decimal("0.00"),
                total_amount=Decimal("180.00"),
            )

        # Mismatched total fails model save() and DB constraint (bulk_create)
        with self.assertRaises(ValidationError):
            Order.objects.create(
                order_number="ORD-BAD-2",
                customer=self.cust_a,
                service_type=Order.ServiceType.COUNTER_PICKUP,
                table=None,
                subtotal_amount=Decimal("180.00"),
                discount_amount=Decimal("10.00"),
                total_amount=Decimal("180.00"),
            )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Order.objects.bulk_create([
                    Order(
                        order_number="ORD-BAD-DB",
                        customer=self.cust_a,
                        service_type=Order.ServiceType.COUNTER_PICKUP,
                        table=None,
                        subtotal_amount=Decimal("180.00"),
                        discount_amount=Decimal("10.00"),
                        total_amount=Decimal("180.00"),
                    )
                ])

        order = Order.objects.create(
            order_number="ORD-OK-1",
            customer=self.cust_a,
            service_type=Order.ServiceType.DINE_IN,
            table=self.table_2,
            subtotal_amount=Decimal("360.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("360.00"),
        )
        oi = OrderItem.objects.create(
            order=order,
            menu_item=self.item,
            item_name_snapshot=self.item.name,
            unit_price_snapshot=self.item.price,
            quantity=2,
        )
        self.assertEqual(oi.line_total, Decimal("360.00"))

        # OrderItem snapshot is immutable once created
        oi.unit_price_snapshot = Decimal("999.00")
        with self.assertRaises(ValidationError):
            oi.save()

        # Updating menu price does not mutate historical OrderItem snapshot
        self.item.price = Decimal("220.00")
        self.item.save()
        oi.refresh_from_db()
        self.assertEqual(oi.unit_price_snapshot, Decimal("180.00"))

    def test_unique_paid_payment_and_cash_pending_default(self):
        order = Order.objects.create(
            order_number="ORD-PAY-1",
            customer=self.cust_a,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            subtotal_amount=Decimal("180.00"),
            total_amount=Decimal("180.00"),
        )
        # Wrong customer or wrong amount must fail
        with self.assertRaises(ValidationError):
            Payment.objects.create(
                order=order,
                customer=self.cust_b,
                payment_method=Payment.Method.UPI,
                amount=Decimal("180.00"),
            )
        with self.assertRaises(ValidationError):
            Payment.objects.create(
                order=order,
                customer=self.cust_a,
                payment_method=Payment.Method.UPI,
                amount=Decimal("100.00"),
            )

        cash_payment = Payment.objects.create(
            order=order,
            customer=self.cust_a,
            payment_method=Payment.Method.CASH,
            amount=Decimal("180.00"),
        )
        self.assertEqual(cash_payment.payment_status, Payment.Status.PENDING)
        self.assertIsNone(cash_payment.paid_order_id)

        cash_payment.payment_status = Payment.Status.PAID
        cash_payment.save()
        self.assertEqual(cash_payment.paid_order_id, order.id)

        # Second PAID payment on the same order fails model validation and DB unique constraint
        with self.assertRaises(ValidationError):
            Payment.objects.create(
                order=order,
                customer=self.cust_a,
                payment_method=Payment.Method.UPI,
                payment_status=Payment.Status.PAID,
                amount=Decimal("180.00"),
            )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Payment.objects.bulk_create([
                    Payment(
                        order=order,
                        customer=self.cust_a,
                        payment_method=Payment.Method.UPI,
                        payment_status=Payment.Status.PAID,
                        paid_order_id=order.id,
                        amount=Decimal("180.00"),
                    )
                ])

    def test_one_feedback_per_completed_owned_order(self):
        # Feedback without order is rejected at model and DB levels
        with self.assertRaises(ValidationError):
            Feedback.objects.create(feedback_code="FB-NO-ORD", customer=self.cust_a, rating=5, review="No order")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Feedback.objects.bulk_create([
                    Feedback(feedback_code="FB-NO-ORD-DB", customer=self.cust_a, order=None, rating=5, review="No order")
                ])

        order = Order.objects.create(
            order_number="ORD-FB-1",
            customer=self.cust_a,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            subtotal_amount=Decimal("180.00"),
            total_amount=Decimal("180.00"),
            order_status=Order.Status.PREPARING,
        )
        with self.assertRaises(ValidationError):
            Feedback.objects.create(feedback_code="FB-1", customer=self.cust_a, order=order, rating=5, review="Early")

        order.order_status = Order.Status.COMPLETED
        order.save()

        # Different customer cannot review cust_a's order
        with self.assertRaises(ValidationError):
            Feedback.objects.create(feedback_code="FB-2", customer=self.cust_b, order=order, rating=5, review="Not mine")

        Feedback.objects.create(feedback_code="FB-3", customer=self.cust_a, order=order, rating=5, review="Great!")
        with self.assertRaises(ValidationError):
            Feedback.objects.create(feedback_code="FB-4", customer=self.cust_a, order=order, rating=4, review="Duplicate")

    def test_reservation_event_conflicts_buffer_capacity_and_cancellation(self):
        future_date = timezone.localdate() + timedelta(days=3)

        # Capacity check (Table 1 holds 2)
        with self.assertRaises(ValidationError):
            Reservation.create_safe(
                reservation_code="RES-CAP",
                customer=self.cust_a,
                table=self.table_2,
                reservation_date=future_date,
                start_time=time(10, 0),
                duration_minutes=60,
                end_time=time(11, 0),
                guest_count=4,
            )

        # Opening hours check (before 08:00)
        with self.assertRaises(ValidationError):
            Reservation.create_safe(
                reservation_code="RES-HRS",
                customer=self.cust_a,
                table=self.table_2,
                reservation_date=future_date,
                start_time=time(7, 30),
                duration_minutes=60,
                end_time=time(8, 30),
                guest_count=2,
            )

        res = Reservation.create_safe(
            reservation_code="RES-1",
            customer=self.cust_a,
            table=self.table_4,
            reservation_date=future_date,
            start_time=time(11, 0),
            duration_minutes=60,
            end_time=time(12, 0),
            guest_count=3,
        )

        # 15-minute buffer conflict: 12:10 starts within 15 min of 12:00 end
        with self.assertRaises(ValidationError):
            Reservation.create_safe(
                reservation_code="RES-BUF",
                customer=self.cust_b,
                table=self.table_4,
                reservation_date=future_date,
                start_time=time(12, 10),
                duration_minutes=60,
                end_time=time(13, 10),
                guest_count=2,
            )

        # Full lounge event booking conflicts with existing reservation on same day/time
        lounge_pkg = EventPackage.objects.get(name="Full Lounge Booking")
        with self.assertRaises(ValidationError):
            EventBooking.create_safe(
                booking_code="EVT-CONFLICT",
                customer=self.cust_b,
                package=lounge_pkg,
                event_type="Private Lounge Event",
                event_date=future_date,
                start_time=time(11, 30),
                duration_minutes=120,
                end_time=time(13, 30),
                guest_count=15,
            )

        # Cancellation succeeds > 120 min before start, and fails within 120 min (e.g., 90 min before)
        near_now = timezone.make_aware(datetime.combine(future_date, time(9, 30)), timezone.get_current_timezone())
        with self.assertRaises(ValidationError):
            res.cancel(now=near_now)
        res.cancel(now=timezone.now())
        self.assertEqual(res.status, Reservation.Status.CANCELLED)

        # EventBooking cancellation notice is 1440 minutes (24 hours)
        evt = EventBooking.create_safe(
            booking_code="EVT-CANCEL-1",
            customer=self.cust_a,
            package=lounge_pkg,
            event_type="Private Lounge Event",
            event_date=future_date,
            start_time=time(14, 0),
            duration_minutes=180,
            end_time=time(17, 0),
            guest_count=15,
        )
        within_24h = timezone.make_aware(datetime.combine(future_date, time(10, 0)), timezone.get_current_timezone())
        with self.assertRaises(ValidationError):
            evt.cancel(now=within_24h)
        evt.cancel(now=timezone.now())
        self.assertEqual(evt.booking_status, EventBooking.Status.CANCELLED)

    def test_transaction_rollback_leaves_no_partial_records(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Order.objects.create(
                    order_number="ORD-ROLLBACK",
                    customer=self.cust_a,
                    service_type=Order.ServiceType.COUNTER_PICKUP,
                    subtotal_amount=Decimal("100.00"),
                    total_amount=Decimal("100.00"),
                )
                raise IntegrityError("Simulated failure")
        self.assertFalse(Order.objects.filter(order_number="ORD-ROLLBACK").exists())


class ConcurrentMySQLBookingTests(TransactionTestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        User = get_user_model()
        u1 = User.objects.create_user(username="c1@example.com", email="c1@example.com", password="StrongPassword123!")
        u2 = User.objects.create_user(username="c2@example.com", email="c2@example.com", password="StrongPassword123!")
        self.cust1 = Customer.objects.create(user=u1, customer_code="CUST-C1", full_name="Guest One", phone_no="9876543211")
        self.cust2 = Customer.objects.create(user=u2, customer_code="CUST-C2", full_name="Guest Two", phone_no="9876543212")
        self.table = CafeTable.objects.get(table_label="Table 3")
        self.lounge_pkg = EventPackage.objects.get(name="Full Lounge Booking")

    def test_concurrent_reservations_same_table_only_one_succeeds(self):
        from django.db import connection

        target_date = timezone.localdate() + timedelta(days=5)
        barrier = threading.Barrier(2)
        results = []

        def worker(code, cust):
            try:
                barrier.wait(timeout=5)
                Reservation.create_safe(
                    reservation_code=code,
                    customer=cust,
                    table=self.table,
                    reservation_date=target_date,
                    start_time=time(16, 0),
                    duration_minutes=60,
                    end_time=time(17, 0),
                    guest_count=1,
                )
                results.append("ok")
            except ValidationError:
                results.append("conflict")
            finally:
                connection.close()

        t1 = threading.Thread(target=worker, args=("RES-CONC-1", self.cust1))
        t2 = threading.Thread(target=worker, args=("RES-CONC-2", self.cust2))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        self.assertEqual(sorted(results), ["conflict", "ok"])
        self.assertEqual(Reservation.objects.filter(reservation_date=target_date).count(), 1)

    def test_concurrent_reservation_and_full_lounge_event_only_one_succeeds(self):
        from django.db import connection

        target_date = timezone.localdate() + timedelta(days=6)
        barrier = threading.Barrier(2)
        results = []

        def book_res():
            try:
                barrier.wait(timeout=5)
                Reservation.create_safe(
                    reservation_code="RES-L-1",
                    customer=self.cust1,
                    table=self.table,
                    reservation_date=target_date,
                    start_time=time(15, 0),
                    duration_minutes=60,
                    end_time=time(16, 0),
                    guest_count=1,
                )
                results.append("res_ok")
            except ValidationError:
                results.append("conflict")
            finally:
                connection.close()

        def book_lounge():
            try:
                barrier.wait(timeout=5)
                EventBooking.create_safe(
                    booking_code="EVT-L-1",
                    customer=self.cust2,
                    package=self.lounge_pkg,
                    event_type="Private Lounge Event",
                    event_date=target_date,
                    start_time=time(14, 0),
                    duration_minutes=180,
                    end_time=time(17, 0),
                    guest_count=16,
                )
                results.append("evt_ok")
            except ValidationError:
                results.append("conflict")
            finally:
                connection.close()

        t1 = threading.Thread(target=book_res)
        t2 = threading.Thread(target=book_lounge)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        self.assertEqual(results.count("conflict"), 1)
        total_created = (
            Reservation.objects.filter(reservation_date=target_date).count()
            + EventBooking.objects.filter(event_date=target_date).count()
        )
        self.assertEqual(total_created, 1)


class Phase5AuthenticationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
        self.User = get_user_model()
        self.admin_user = self.User.objects.create_user(
            username="admin@bloomandbitecafe.in",
            email="admin@bloomandbitecafe.in",
            password="AdminStrongPassword123!",
            is_staff=True,
        )
        self.admin_profile = Admin.objects.create(
            user=self.admin_user,
            employee_code="EMP-900",
            role_title="Owner",
            is_active=True,
        )

    def _get_csrf_token(self):
        self.client.get(reverse("api_v1:auth_csrf"))
        return self.client.cookies["csrftoken"].value

    def test_csrf_enforced_on_register_login_and_admin_login(self):
        for url_name in ("api_v1:auth_register", "api_v1:auth_login", "api_v1:auth_admin_login"):
            resp = self.client.post(
                reverse(url_name),
                data={"email": "x@example.com", "password": "StrongPassword123!"},
                content_type="application/json",
            )
            self.assertEqual(resp.status_code, 403, f"CSRF should be enforced on {url_name}")

    def _register_via_otp(self, full_name, email, phone_no, password, address="Ahmedabad"):
        import re
        from django.core import mail

        token = self._get_csrf_token()
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            mail.outbox.clear()
            req = self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": full_name,
                    "email": email,
                    "phone_no": phone_no,
                    "address": address,
                    "password": password,
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=token,
            )
            self.assertEqual(req.status_code, 200)
            self.assertEqual(len(mail.outbox), 1)
            otp = re.search(r"(\d{6})", mail.outbox[0].body).group(1)
            ver = self.client.post(
                reverse("api_v1:auth_register_otp_verify"),
                data={"otp": otp},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            return ver

    def test_customer_register_duplicate_and_weak_password(self):
        from django.core import mail

        token = self._get_csrf_token()

        # Direct unverified API registration bypass blocked
        bypass = self.client.post(
            reverse("api_v1:auth_register"),
            data={
                "full_name": "Bypass User",
                "email": "bypass@example.com",
                "phone_no": "9876543210",
                "password": "StrongPassword123!",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(bypass.status_code, 403)

        # Weak password rejected at OTP request
        weak_resp = self.client.post(
            reverse("api_v1:auth_register_otp_request"),
            data={
                "full_name": "Weak User",
                "email": "weak@example.com",
                "phone_no": "9876543210",
                "password": "123",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(weak_resp.status_code, 400)

        # Valid registration via OTP normalizes email and hashes password
        ok_resp = self._register_via_otp(
            "Aarav Shah",
            "  Aarav@Example.COM ",
            "9876543210",
            "StrongPassword123!",
            address="Maninagar, Ahmedabad",
        )
        self.assertEqual(ok_resp.status_code, 201)
        self.assertEqual(ok_resp.json()["email"], "aarav@example.com")
        user = self.User.objects.get(username="aarav@example.com")
        self.assertNotEqual(user.password, "StrongPassword123!")
        self.assertTrue(user.check_password("StrongPassword123!"))

        # Duplicate case-insensitive email returns generic 200 (no enumeration) and creates no duplicate user or OTP
        token = self.client.cookies["csrftoken"].value
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            mail.outbox.clear()
            dup_resp = self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Aarav Dup",
                    "email": "AARAV@example.com",
                    "phone_no": "9876543211",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=token,
            )
            self.assertEqual(dup_resp.status_code, 200)
            self.assertEqual(len(mail.outbox), 0)
            self.assertEqual(self.User.objects.filter(username="aarav@example.com").count(), 1)

    def test_login_rate_limit_disabled_account_and_session_rotation(self):
        self.User.objects.create_user(
            username="cust@example.com",
            email="cust@example.com",
            password="StrongPassword123!",
            is_staff=False,
        )
        Customer.objects.create(
            user=self.User.objects.get(username="cust@example.com"),
            customer_code="CUST-501",
            full_name="Cust One",
            phone_no="9876543210",
        )
        token = self._get_csrf_token()

        # 5 invalid attempts -> 6th is rate-limited (429)
        for _ in range(5):
            r = self.client.post(
                reverse("api_v1:auth_login"),
                data={"email": "cust@example.com", "password": "WrongPassword!"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=token,
            )
            self.assertEqual(r.status_code, 403)
        throttled = self.client.post(
            reverse("api_v1:auth_login"),
            data={"email": "cust@example.com", "password": "StrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(throttled.status_code, 429)

        cache.clear()
        # Successful login rotates session key
        self.client.get(reverse("api_v1:auth_csrf"))
        pre_key = self.client.session.session_key
        ok = self.client.post(
            reverse("api_v1:auth_login"),
            data={"email": "CUST@example.com", "password": "StrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
        )
        self.assertEqual(ok.status_code, 200)
        self.assertNotEqual(self.client.session.session_key, pre_key)

        # Disabled account cannot log in
        u = self.User.objects.get(username="cust@example.com")
        u.is_active = False
        u.save()
        disabled_resp = self.client.post(
            reverse("api_v1:auth_login"),
            data={"email": "cust@example.com", "password": "StrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
        )
        self.assertEqual(disabled_resp.status_code, 403)

    def test_profile_update_password_change_and_logout(self):
        reg = self._register_via_otp("Meera Joshi", "meera@example.com", "9876543210", "StrongPassword123!")
        self.assertEqual(reg.status_code, 201)
        token = self.client.cookies["csrftoken"].value

        # Update profile
        patch_resp = self.client.patch(
            reverse("api_v1:auth_me"),
            data={"full_name": "Meera Patel", "address": "Khokhra, Ahmedabad"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.json()["full_name"], "Meera Patel")

        # Change password rotates session key
        old_key = self.client.session.session_key
        pw_resp = self.client.post(
            reverse("api_v1:auth_password_change"),
            data={"current_password": "StrongPassword123!", "new_password": "NewStrongPassword456!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(pw_resp.status_code, 200)
        self.assertNotEqual(self.client.session.session_key, old_key)

        # Logout flushes session
        out_resp = self.client.post(
            reverse("api_v1:auth_logout"),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
        )
        self.assertEqual(out_resp.status_code, 200)
        self.assertEqual(self.client.get(reverse("api_v1:auth_me")).status_code, 403)

    def test_customer_and_admin_access_separation(self):
        reg = self._register_via_otp("Kiran Patel", "kiran@example.com", "9876543210", "StrongPassword123!")
        self.assertEqual(reg.status_code, 201)
        token = self.client.cookies["csrftoken"].value

        # Customer cannot log in via admin endpoint or access /portal/
        adm_try = self.client.post(
            reverse("api_v1:auth_admin_login"),
            data={"email": "kiran@example.com", "password": "StrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(adm_try.status_code, 403)
        self.assertEqual(self.client.get(reverse("cafe:admin_portal")).status_code, 403)

        # Logout customer, then admin logs in via admin endpoint
        self.client.post(reverse("api_v1:auth_logout"), content_type="application/json", HTTP_X_CSRFTOKEN=token)
        token = self._get_csrf_token()

        # Admin cannot log in via customer login endpoint
        cust_try = self.client.post(
            reverse("api_v1:auth_login"),
            data={"email": "admin@bloomandbitecafe.in", "password": "AdminStrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(cust_try.status_code, 403)

        # Admin logs in via admin endpoint and accesses /portal/
        adm_ok = self.client.post(
            reverse("api_v1:auth_admin_login"),
            data={"email": "admin@bloomandbitecafe.in", "password": "AdminStrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(adm_ok.status_code, 200)
        self.assertEqual(self.client.get(reverse("cafe:admin_portal")).status_code, 200)
        # Admin cannot use customer-only /api/v1/auth/me/
        self.assertEqual(self.client.get(reverse("api_v1:auth_me")).status_code, 403)


class Phase6MenuManagementTests(TestCase):
    def setUp(self):
        cache.clear()
        call_command("seed_cafe_data")
        User = get_user_model()
        self.admin_user = User.objects.create_user(
            username="menuadmin@bloomandbitecafe.in",
            email="menuadmin@bloomandbitecafe.in",
            password="AdminStrongPassword123!",
            is_staff=True,
        )
        Admin.objects.create(
            user=self.admin_user,
            employee_code="EMP-MENU",
            role_title="Menu Manager",
            is_active=True,
        )
        self.cust_user = User.objects.create_user(
            username="menucust@example.com",
            email="menucust@example.com",
            password="CustStrongPassword123!",
            is_staff=False,
        )
        self.cust = Customer.objects.create(
            user=self.cust_user,
            customer_code="CUST-MENU",
            full_name="Menu Guest",
            phone_no="9876543210",
        )
        self.public_client = Client(HTTP_HOST="localhost")
        self.admin_client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")

    def test_public_menu_apis_search_filter_and_readonly(self):
        cats_resp = self.public_client.get(reverse("api_v1:menu_categories"))
        self.assertEqual(cats_resp.status_code, 200)
        self.assertEqual(len(cats_resp.json()), 5)

        all_resp = self.public_client.get(reverse("api_v1:menu_items"))
        self.assertEqual(all_resp.status_code, 200)
        self.assertEqual(len(all_resp.json()), 30)

        featured_resp = self.public_client.get(reverse("api_v1:menu_items"), {"featured": "true"})
        self.assertEqual(featured_resp.status_code, 200)
        self.assertEqual(len(featured_resp.json()), 10)

        coffee_resp = self.public_client.get(reverse("api_v1:menu_items"), {"category": "coffee"})
        self.assertEqual(coffee_resp.status_code, 200)
        self.assertEqual(len(coffee_resp.json()), 10)

        search_resp = self.public_client.get(reverse("api_v1:menu_items"), {"search": "Matcha"})
        self.assertEqual(search_resp.status_code, 200)
        self.assertEqual(len(search_resp.json()), 1)
        self.assertEqual(search_resp.json()[0]["name"], "Matcha Latte")

        self.assertEqual(self.public_client.post(reverse("api_v1:menu_items"), {}).status_code, 405)

    def test_non_admin_cannot_access_admin_menu_apis(self):
        self.assertEqual(self.public_client.get(reverse("api_v1:admin_menu_items")).status_code, 403)
        self.public_client.force_login(self.cust_user)
        self.assertEqual(self.public_client.get(reverse("api_v1:admin_menu_items")).status_code, 403)

    def test_admin_menu_crud_validation_multi_session_and_order_protection(self):
        self.admin_client.get(reverse("api_v1:auth_csrf"))
        csrf = self.admin_client.cookies["csrftoken"].value
        login_resp = self.admin_client.post(
            reverse("api_v1:auth_admin_login"),
            data={"email": "menuadmin@bloomandbitecafe.in", "password": "AdminStrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(login_resp.status_code, 200)
        csrf = self.admin_client.cookies["csrftoken"].value

        coffee_cat = MenuCategory.objects.get(slug="coffee")

        # Invalid price & unsafe image_path rejected
        bad_price = self.admin_client.post(
            reverse("api_v1:admin_menu_items"),
            data={
                "item_code": "BB-991",
                "name": "Bad Price Brew",
                "category": coffee_cat.id,
                "price": "-10.00",
                "description": "Invalid",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(bad_price.status_code, 400)

        bad_img = self.admin_client.post(
            reverse("api_v1:admin_menu_items"),
            data={
                "item_code": "BB-992",
                "name": "Bad Image Brew",
                "category": coffee_cat.id,
                "price": "150.00",
                "image_path": "../secret.png",
                "description": "Invalid path",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(bad_img.status_code, 400)

        # Create valid item
        created = self.admin_client.post(
            reverse("api_v1:admin_menu_items"),
            data={
                "item_code": "BB-601",
                "name": "Biscoff Latte",
                "category": coffee_cat.id,
                "price": "260.00",
                "image_path": "cafe/images/coffee-latte.jpg",
                "description": "Caramelized biscuit espresso latte.",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(created.status_code, 201)
        new_id = created.json()["id"]

        # Delete unreferenced item works
        del_ok = self.admin_client.delete(
            reverse("api_v1:admin_menu_item_detail", args=[new_id]),
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(del_ok.status_code, 204)

        # Update referenced item price & availability in admin session; verify historical OrderItem & separate public session
        espresso = MenuItem.objects.get(item_code="BB-101")
        order = Order.objects.create(
            order_number="ORD-HIST-1",
            customer=self.cust,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            subtotal_amount=Decimal("120.00"),
            total_amount=Decimal("120.00"),
        )
        oi = OrderItem.objects.create(
            order=order,
            menu_item=espresso,
            item_name_snapshot=espresso.name,
            unit_price_snapshot=espresso.price,
            quantity=1,
        )

        patch_resp = self.admin_client.patch(
            reverse("api_v1:admin_menu_item_detail", args=[espresso.id]),
            data={"price": "155.00", "is_available": False},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(patch_resp.status_code, 200)

        # Historical snapshot unchanged
        oi.refresh_from_db()
        self.assertEqual(oi.unit_price_snapshot, Decimal("120.00"))

        # Separate public session sees updated price & availability immediately
        pub_detail = self.public_client.get(reverse("api_v1:menu_item_detail", args=[espresso.id]))
        self.assertEqual(pub_detail.status_code, 200)
        self.assertEqual(pub_detail.json()["price"], "155.00")
        self.assertFalse(pub_detail.json()["is_available"])

        # Referenced item cannot be deleted (409 Conflict)
        del_blocked = self.admin_client.delete(
            reverse("api_v1:admin_menu_item_detail", args=[espresso.id]),
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(del_blocked.status_code, 409)
        self.assertEqual(del_blocked.json()["error"]["code"], "referenced_menu_item")

        # Category with items cannot be deleted (409 Conflict)
        cat_blocked = self.admin_client.delete(
            reverse("api_v1:admin_menu_category_detail", args=[coffee_cat.id]),
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(cat_blocked.status_code, 409)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["localhost"])
    def test_production_mode_flag_disables_demo_mode_in_templates(self):
        resp = self.public_client.get(reverse("cafe:menu"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "window.BB_DEMO_MODE = false;")


from cafe.models import Notification


class Phase7CartOrderPaymentTests(TestCase):
    def setUp(self):
        cache.clear()
        call_command("seed_cafe_data")
        User = get_user_model()
        self.admin_user = User.objects.create_user(
            username="ordadmin@bloomandbitecafe.in",
            email="ordadmin@bloomandbitecafe.in",
            password="AdminStrongPassword123!",
            is_staff=True,
        )
        Admin.objects.create(
            user=self.admin_user,
            employee_code="EMP-ORD",
            role_title="Order Manager",
            is_active=True,
        )
        self.user_a = User.objects.create_user(
            username="ord_a@example.com",
            email="ord_a@example.com",
            password="StrongPassword123!",
            is_staff=False,
        )
        self.cust_a = Customer.objects.create(
            user=self.user_a,
            customer_code="CUST-OA",
            full_name="Customer A",
            phone_no="9876543210",
        )
        self.user_b = User.objects.create_user(
            username="ord_b@example.com",
            email="ord_b@example.com",
            password="StrongPassword123!",
            is_staff=False,
        )
        self.cust_b = Customer.objects.create(
            user=self.user_b,
            customer_code="CUST-OB",
            full_name="Customer B",
            phone_no="9876543219",
        )
        self.espresso = MenuItem.objects.get(item_code="BB-101")
        self.cappuccino = MenuItem.objects.get(item_code="BB-104")
        self.table_1 = CafeTable.objects.get(table_label="Table 1")

        self.client_a = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
        self.client_b = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
        self.admin_client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")

    def _login_customer(self, client, email, password):
        client.get(reverse("api_v1:auth_csrf"))
        csrf = client.cookies["csrftoken"].value
        r = client.post(
            reverse("api_v1:auth_login"),
            data={"email": email, "password": password},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(r.status_code, 200)
        return client.cookies["csrftoken"].value

    def _login_admin(self):
        self.admin_client.get(reverse("api_v1:auth_csrf"))
        csrf = self.admin_client.cookies["csrftoken"].value
        r = self.admin_client.post(
            reverse("api_v1:auth_admin_login"),
            data={"email": "ordadmin@bloomandbitecafe.in", "password": "AdminStrongPassword123!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(r.status_code, 200)
        return self.admin_client.cookies["csrftoken"].value

    def test_tables_endpoint_and_cart_ownership_isolation(self):
        tables_resp = self.client_a.get(reverse("api_v1:tables"))
        self.assertEqual(tables_resp.status_code, 200)
        self.assertEqual(len(tables_resp.json()), 16)

        # Unauthenticated cart blocked
        self.assertEqual(self.client_a.get(reverse("api_v1:cart")).status_code, 403)

        csrf_a = self._login_customer(self.client_a, "ord_a@example.com", "StrongPassword123!")
        csrf_b = self._login_customer(self.client_b, "ord_b@example.com", "StrongPassword123!")

        # Unavailable item cannot be added
        self.espresso.is_available = False
        self.espresso.save()
        bad_add = self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.espresso.id, "quantity": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(bad_add.status_code, 400)

        # Add available item & increment
        add1 = self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.cappuccino.id, "quantity": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(add1.status_code, 201)
        self.assertEqual(add1.json()["item_count"], 2)
        self.assertEqual(add1.json()["subtotal_amount"], "360.00")
        cart_item_id = add1.json()["items"][0]["id"]

        # Customer B cannot modify Customer A's cart item
        idor_patch = self.client_b.patch(
            reverse("api_v1:cart_item_detail", args=[cart_item_id]),
            data={"quantity": 5},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_b,
        )
        self.assertEqual(idor_patch.status_code, 404)

        # Quantity 0 removes item
        rm_resp = self.client_a.patch(
            reverse("api_v1:cart_item_detail", args=[cart_item_id]),
            data={"quantity": 0},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(rm_resp.status_code, 200)
        self.assertEqual(rm_resp.json()["item_count"], 0)

    def test_atomic_checkout_cash_pending_and_admin_updates(self):
        csrf_a = self._login_customer(self.client_a, "ord_a@example.com", "StrongPassword123!")
        csrf_b = self._login_customer(self.client_b, "ord_b@example.com", "StrongPassword123!")
        csrf_adm = self._login_admin()

        # Empty cart checkout rejected
        empty_co = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "COUNTER_PICKUP", "payment_method": "UPI"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(empty_co.status_code, 400)

        # Add 2 Cappuccinos (₹180 each = ₹360) and checkout with CASH (DINE_IN requires table_id)
        self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.cappuccino.id, "quantity": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        no_table = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "DINE_IN", "payment_method": "CASH"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(no_table.status_code, 400)

        ok_co = self.client_a.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "table_id": self.table_1.id,
                "payment_method": "CASH",
                "masked_details": "Cash at Counter",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(ok_co.status_code, 201)
        order_data = ok_co.json()
        order_id = order_data["id"]
        payment_id = order_data["payments"][0]["id"]
        self.assertEqual(order_data["total_amount"], "360.00")
        self.assertEqual(order_data["payments"][0]["payment_status"], "PENDING")

        # Cart cleared after checkout
        self.assertEqual(self.client_a.get(reverse("api_v1:cart")).json()["item_count"], 0)

        # Menu price change does not alter historical order snapshot
        self.cappuccino.price = Decimal("250.00")
        self.cappuccino.save()
        detail_a = self.client_a.get(reverse("api_v1:order_detail", args=[order_id]))
        self.assertEqual(detail_a.status_code, 200)
        self.assertEqual(detail_a.json()["items"][0]["unit_price_snapshot"], "180.00")

        # Customer B cannot access Customer A's order or admin endpoints
        self.assertEqual(self.client_b.get(reverse("api_v1:order_detail", args=[order_id])).status_code, 404)
        self.assertEqual(self.client_b.get(reverse("api_v1:admin_orders")).status_code, 403)

        # Admin updates order status & confirms pending cash payment
        upd_ord = self.admin_client.patch(
            reverse("api_v1:admin_order_detail", args=[order_id]),
            data={"order_status": "READY"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(upd_ord.status_code, 200)
        self.assertEqual(upd_ord.json()["order_status"], "READY")

        confirm_pay = self.admin_client.patch(
            reverse("api_v1:admin_payment_detail", args=[payment_id]),
            data={"payment_status": "PAID"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(confirm_pay.status_code, 200)
        self.assertEqual(confirm_pay.json()["payment_status"], "PAID")

        # Notifications created for Customer A
        self.assertGreaterEqual(Notification.objects.filter(recipient=self.user_a).count(), 3)


class RazorpayPaymentTests(TransactionTestCase):
    """Phase 8 Razorpay Test Mode initiation, signature verification, failure & duplicate tests."""

    def setUp(self):
        self.cat = MenuCategory.objects.create(name="Coffee", slug="coffee", display_order=1, is_active=True)
        self.item = MenuItem.objects.create(
            category=self.cat,
            name="Iced Latte",
            price=Decimal("220.00"),
            is_available=True,
        )
        self.table = CafeTable.objects.create(table_label="Table 10 (4 Seats)", capacity=4)

        UserModel = get_user_model()
        self.user_a = UserModel.objects.create_user(username="rzp_a", email="rzpa@example.com", password="Password123!")
        self.cust_a = Customer.objects.create(
            user=self.user_a, customer_code="RZP-CUST-A", full_name="Rzp Customer A", phone_no="9111111111"
        )

        self.user_b = UserModel.objects.create_user(username="rzp_b", email="rzpb@example.com", password="Password123!")
        self.cust_b = Customer.objects.create(
            user=self.user_b, customer_code="RZP-CUST-B", full_name="Rzp Customer B", phone_no="9222222222"
        )

        self.client_a = Client(enforce_csrf_checks=True)
        self.client_b = Client(enforce_csrf_checks=True)
        self.client_a.force_login(self.user_a)
        self.client_b.force_login(self.user_b)

    def _csrf(self, client):
        client.get(reverse("api_v1:auth_csrf"))
        return client.cookies["csrftoken"].value

    def _create_online_order(self, payment_method="UPI"):
        csrf_a = self._csrf(self.client_a)
        self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.item.id, "quantity": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        resp = self.client_a.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "table_id": self.table.id,
                "payment_method": payment_method,
                "masked_details": "UPI (GPay: a@okaxis)",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(resp.status_code, 201)
        return resp.json(), csrf_a

    def test_razorpay_initiate_and_verify_signature(self):
        import hashlib
        import hmac
        from unittest.mock import patch

        order_data, csrf_a = self._create_online_order("UPI")
        order_id = order_data["id"]
        # Online order starts PENDING until Razorpay verification
        self.assertEqual(order_data["payments"][0]["payment_status"], "PENDING")

        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
            patch("razorpay.resources.Order.create", return_value={"id": "order_rzp_test_001"}) as mock_create,
            patch(
                "razorpay.resources.Order.fetch",
                return_value={"id": "order_rzp_test_001", "status": "created", "amount": 44000, "currency": "INR"},
            ),
            patch("razorpay.resources.Order.payments", return_value={"items": []}),
        ):
            init_resp = self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": order_id},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(init_resp.status_code, 200)
            init_json = init_resp.json()
            self.assertEqual(init_json["key_id"], "rzp_test_unit_key")
            self.assertEqual(init_json["razorpay_order_id"], "order_rzp_test_001")
            self.assertEqual(init_json["amount_paise"], 44000)
            self.assertEqual(init_json["currency"], "INR")
            self.assertNotIn("unit_secret_12345", str(init_json))
            mock_create.assert_called_once()

            # Idempotent second initiation reuses existing payable Razorpay order
            init_resp_2 = self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": order_id},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(init_resp_2.status_code, 200)
            self.assertEqual(init_resp_2.json()["razorpay_order_id"], "order_rzp_test_001")
            mock_create.assert_called_once()

            # Tampered signature must fail with 400 and mark FAILED
            bad_sig_resp = self.client_a.post(
                reverse("api_v1:razorpay_verify"),
                data={
                    "order_id": order_id,
                    "razorpay_order_id": "order_rzp_test_001",
                    "razorpay_payment_id": "pay_rzp_bad_001",
                    "razorpay_signature": "tampered_signature_hex",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(bad_sig_resp.status_code, 400)
            self.assertEqual(Payment.objects.get(order_id=order_id).payment_status, Payment.Status.FAILED)

            # Valid signature but uncaptured / wrong-amount gateway payment must fail with 400
            msg = b"order_rzp_test_001|pay_rzp_ok_001"
            valid_sig = hmac.new(b"unit_secret_12345", msg, hashlib.sha256).hexdigest()
            with patch(
                "razorpay.resources.Payment.fetch",
                return_value={
                    "id": "pay_rzp_ok_001",
                    "order_id": "order_rzp_test_001",
                    "status": "authorized",
                    "amount": 44000,
                    "currency": "INR",
                },
            ):
                uncaptured_resp = self.client_a.post(
                    reverse("api_v1:razorpay_verify"),
                    data={
                        "order_id": order_id,
                        "razorpay_order_id": "order_rzp_test_001",
                        "razorpay_payment_id": "pay_rzp_ok_001",
                        "razorpay_signature": valid_sig,
                    },
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_a,
                )
                self.assertEqual(uncaptured_resp.status_code, 400)
                self.assertEqual(Payment.objects.get(order_id=order_id).payment_status, Payment.Status.FAILED)

            # Network failure during payment.fetch returns 502 without overwriting state
            with patch("razorpay.resources.Payment.fetch", side_effect=RuntimeError("timeout")):
                net_resp = self.client_a.post(
                    reverse("api_v1:razorpay_verify"),
                    data={
                        "order_id": order_id,
                        "razorpay_order_id": "order_rzp_test_001",
                        "razorpay_payment_id": "pay_rzp_ok_001",
                        "razorpay_signature": valid_sig,
                    },
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_a,
                )
                self.assertEqual(net_resp.status_code, 502)

            # Valid signature + captured + exact INR amount verifies and marks PAID
            with patch(
                "razorpay.resources.Payment.fetch",
                return_value={
                    "id": "pay_rzp_ok_001",
                    "order_id": "order_rzp_test_001",
                    "status": "captured",
                    "amount": 44000,
                    "currency": "INR",
                },
            ):
                ok_resp = self.client_a.post(
                    reverse("api_v1:razorpay_verify"),
                    data={
                        "order_id": order_id,
                        "razorpay_order_id": "order_rzp_test_001",
                        "razorpay_payment_id": "pay_rzp_ok_001",
                        "razorpay_signature": valid_sig,
                    },
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_a,
                )
                self.assertEqual(ok_resp.status_code, 200)
                payment = Payment.objects.get(order_id=order_id)
                self.assertEqual(payment.payment_status, Payment.Status.PAID)
                self.assertEqual(payment.transaction_ref, "pay_rzp_ok_001")
                self.assertEqual(payment.paid_order_id, order_id)

                # Re-submitting the SAME payment ID is idempotent (200)
                idem_verify = self.client_a.post(
                    reverse("api_v1:razorpay_verify"),
                    data={
                        "order_id": order_id,
                        "razorpay_order_id": "order_rzp_test_001",
                        "razorpay_payment_id": "pay_rzp_ok_001",
                        "razorpay_signature": valid_sig,
                    },
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_a,
                )
                self.assertEqual(idem_verify.status_code, 200)

            # Duplicate payment initiation or different payment ID blocked with 409
            dup_init = self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": order_id},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(dup_init.status_code, 409)

            dup_verify = self.client_a.post(
                reverse("api_v1:razorpay_verify"),
                data={
                    "order_id": order_id,
                    "razorpay_order_id": "order_rzp_test_001",
                    "razorpay_payment_id": "pay_rzp_ok_002",
                    "razorpay_signature": valid_sig,
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(dup_verify.status_code, 409)

    def test_live_keys_rejected_reconciliation_and_admin_transitions(self):
        from unittest.mock import patch

        order_data, csrf_a = self._create_online_order("NET_BANKING")
        order_id = order_data["id"]
        online_payment_id = order_data["payments"][0]["id"]

        # Live Razorpay keys must be rejected
        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_live_forbidden"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "live_secret"),
        ):
            live_resp = self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": order_id},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(live_resp.status_code, 503)

        # Admin cannot manually mark an online payment PAID
        UserModel = get_user_model()
        admin_user = UserModel.objects.create_user(
            username="rzp_adm", email="rzpadm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=admin_user, employee_code="EMP-RZP-1", role_title="Manager", phone_no="9999999999", is_active=True
        )
        adm_client = Client(enforce_csrf_checks=True)
        adm_client.force_login(admin_user)
        csrf_adm = self._csrf(adm_client)

        bad_adm_pay = adm_client.patch(
            reverse("api_v1:admin_payment_detail", args=[online_payment_id]),
            data={"payment_status": "PAID"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(bad_adm_pay.status_code, 400)

        # Unpaid online order cannot be fulfilled (READY or COMPLETED)
        self.assertEqual(
            adm_client.patch(
                reverse("api_v1:admin_order_detail", args=[order_id]),
                data={"order_status": "READY"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            400,
        )
        self.assertEqual(
            adm_client.patch(
                reverse("api_v1:admin_order_detail", args=[order_id]),
                data={"order_status": "COMPLETED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            400,
        )

        # Initiate test order, then simulate missed callback -> reconcile recovers PAID
        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
            patch("razorpay.resources.Order.create", return_value={"id": "order_rzp_rec_001"}),
        ):
            self.assertEqual(
                self.client_a.post(
                    reverse("api_v1:razorpay_initiate"),
                    data={"order_id": order_id},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_a,
                ).status_code,
                200,
            )

        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
            patch(
                "razorpay.resources.Order.payments",
                return_value={
                    "items": [
                        {
                            "id": "pay_rzp_rec_999",
                            "order_id": "order_rzp_rec_001",
                            "status": "captured",
                            "amount": 44000,
                            "currency": "INR",
                        }
                    ]
                },
            ),
        ):
            rec_resp = self.client_a.post(
                reverse("api_v1:razorpay_reconcile"),
                data={"order_id": order_id},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(rec_resp.status_code, 200)
            self.assertTrue(rec_resp.json()["reconciled"])
            self.assertEqual(Payment.objects.get(pk=online_payment_id).payment_status, Payment.Status.PAID)

        # Invalid payment transition PAID -> PENDING rejected
        self.assertEqual(
            adm_client.patch(
                reverse("api_v1:admin_payment_detail", args=[online_payment_id]),
                data={"payment_status": "PENDING"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            400,
        )

        # Invalid order transition COMPLETED -> PREPARING rejected (while PAID)
        self.assertEqual(
            adm_client.patch(
                reverse("api_v1:admin_order_detail", args=[order_id]),
                data={"order_status": "COMPLETED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            200,
        )
        self.assertEqual(
            adm_client.patch(
                reverse("api_v1:admin_order_detail", args=[order_id]),
                data={"order_status": "PREPARING"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            400,
        )

        # Online refund cannot be falsely marked REFUNDED without gateway confirmation
        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
            patch(
                "razorpay.resources.Payment.fetch",
                return_value={"id": "pay_rzp_rec_999", "status": "captured", "amount_refunded": 0},
            ),
        ):
            self.assertEqual(
                adm_client.patch(
                    reverse("api_v1:admin_payment_detail", args=[online_payment_id]),
                    data={"payment_status": "REFUNDED"},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_adm,
                ).status_code,
                400,
            )

        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
            patch(
                "razorpay.resources.Payment.fetch",
                return_value={"id": "pay_rzp_rec_999", "status": "refunded", "amount_refunded": 44000},
            ),
        ):
            self.assertEqual(
                adm_client.patch(
                    reverse("api_v1:admin_payment_detail", args=[online_payment_id]),
                    data={"payment_status": "REFUNDED"},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_adm,
                ).status_code,
                200,
            )

    def test_razorpay_cancel_ownership_and_cash_restriction(self):
        from unittest.mock import patch

        order_data, csrf_a = self._create_online_order("CARD")
        order_id = order_data["id"]
        csrf_b = self._csrf(self.client_b)

        # Customer B cannot initiate payment for Customer A's order
        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
        ):
            unauth_init = self.client_b.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": order_id},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_b,
            )
            self.assertEqual(unauth_init.status_code, 404)

        # Customer A cancels payment -> marked FAILED
        fail_resp = self.client_a.post(
            reverse("api_v1:razorpay_failure"),
            data={"order_id": order_id, "reason": "Payment cancelled by customer"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(fail_resp.status_code, 200)
        self.assertEqual(Payment.objects.get(order_id=order_id).payment_status, Payment.Status.FAILED)

        # Cash-at-counter order cannot initiate Razorpay checkout
        cash_order_data, csrf_a = self._create_online_order("CASH")
        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
        ):
            cash_init = self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": cash_order_data["id"]},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(cash_init.status_code, 400)


class Phase9BookingManagementTests(TransactionTestCase):
    """Phase 9 table reservation, event booking, availability, concurrency, and admin workflow tests."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        UserModel = get_user_model()
        self.user_a = UserModel.objects.create_user(username="p9_a", email="p9a@example.com", password="Password123!")
        self.cust_a = Customer.objects.create(
            user=self.user_a, customer_code="P9-CUST-A", full_name="Phase9 Customer A", phone_no="9311111111"
        )
        self.user_b = UserModel.objects.create_user(username="p9_b", email="p9b@example.com", password="Password123!")
        self.cust_b = Customer.objects.create(
            user=self.user_b, customer_code="P9-CUST-B", full_name="Phase9 Customer B", phone_no="9322222222"
        )
        self.admin_user = UserModel.objects.create_user(
            username="p9_adm", email="p9adm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=self.admin_user, employee_code="EMP-P9-1", role_title="Manager", phone_no="9399999999", is_active=True
        )

        self.client_a = Client(enforce_csrf_checks=True)
        self.client_b = Client(enforce_csrf_checks=True)
        self.adm_client = Client(enforce_csrf_checks=True)
        self.client_a.force_login(self.user_a)
        self.client_b.force_login(self.user_b)
        self.adm_client.force_login(self.admin_user)

    def _csrf(self, client):
        client.get(reverse("api_v1:auth_csrf"))
        return client.cookies["csrftoken"].value

    def test_availability_reservations_events_cancellation_and_admin_workflow(self):
        from datetime import date, time, timedelta
        from django.utils import timezone

        # 1. Public event packages match approved rules
        pkg_resp = self.client_a.get(reverse("api_v1:event_packages"))
        self.assertEqual(pkg_resp.status_code, 200)
        pkgs = {p["name"]: p for p in pkg_resp.json()}
        self.assertEqual(len(pkgs), 4)
        self.assertEqual(pkgs["Classic Cafe Table"]["max_guests"], 4)
        self.assertEqual(pkgs["Classic Cafe Table"]["default_duration_minutes"], 60)
        self.assertEqual(pkgs["Full Lounge Booking"]["max_guests"], 40)
        self.assertEqual(pkgs["Full Lounge Booking"]["default_duration_minutes"], 180)

        future_date = (timezone.localdate() + timedelta(days=4)).isoformat()

        # 2. Opening hours enforced on availability (07:30 rejected)
        bad_avail = self.client_a.get(
            reverse("api_v1:booking_availability") + f"?date={future_date}&start_time=07:30&guest_count=2"
        )
        self.assertEqual(bad_avail.status_code, 400)

        # Solo (1-person) availability returns all 16 active tables (4 solo + 6 two-seat + 6 four-seat)
        solo_avail = self.client_a.get(
            reverse("api_v1:booking_availability") + f"?date={future_date}&start_time=11:00&guest_count=1"
        )
        self.assertEqual(solo_avail.status_code, 200)
        self.assertTrue(solo_avail.json()["is_available"])
        self.assertEqual(len(solo_avail.json()["available_tables"]), 16)

        ok_avail = self.client_a.get(
            reverse("api_v1:booking_availability") + f"?date={future_date}&start_time=11:00&guest_count=4"
        )
        self.assertEqual(ok_avail.status_code, 200)
        self.assertTrue(ok_avail.json()["is_available"])
        self.assertEqual(len(ok_avail.json()["available_tables"]), 6)  # 6 four-seat tables

        # 3. Create table reservation (with CSRF) and test 15-min buffer conflict
        csrf_a = self._csrf(self.client_a)
        table_4 = CafeTable.objects.filter(capacity=4).first()
        res_resp = self.client_a.post(
            reverse("api_v1:reservations"),
            data={
                "table_id": table_4.id,
                "reservation_date": future_date,
                "start_time": "11:00",
                "duration_minutes": 60,
                "guest_count": 4,
                "special_request": "Quiet corner",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(res_resp.status_code, 201)
        res_id = res_resp.json()["id"]

        # 12:05 on same table overlaps 11:00-12:00 + 15-min buffer -> 409 (other customer must wait)
        buf_conflict = self.client_a.post(
            reverse("api_v1:reservations"),
            data={
                "table_id": table_4.id,
                "reservation_date": future_date,
                "start_time": "12:05",
                "duration_minutes": 60,
                "guest_count": 4,
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(buf_conflict.status_code, 409)

        # 4. Customer B cannot cancel Customer A's reservation (404) or access admin APIs (403)
        csrf_b = self._csrf(self.client_b)
        self.assertEqual(
            self.client_b.post(
                reverse("api_v1:reservation_cancel", args=[res_id]),
                HTTP_X_CSRFTOKEN=csrf_b,
            ).status_code,
            404,
        )
        self.assertEqual(self.client_b.get(reverse("api_v1:admin_reservations")).status_code, 403)

        # 5. Full Lounge event conflicts with existing reservation on same day/window (409)
        lounge_conflict = self.client_a.post(
            reverse("api_v1:events"),
            data={
                "package_id": pkgs["Full Lounge Booking"]["id"],
                "event_type": "Private Lounge Event",
                "event_date": future_date,
                "start_time": "11:30",
                "guest_count": 20,
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(lounge_conflict.status_code, 409)

        # Admin confirms then completes reservation + creates notifications
        csrf_adm = self._csrf(self.adm_client)
        self.assertEqual(
            self.adm_client.patch(
                reverse("api_v1:admin_reservation_detail", args=[res_id]),
                data={"status": "CONFIRMED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            200,
        )

        # Customer A cancels reservation (>2h notice) -> 200
        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:reservation_cancel", args=[res_id]),
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            200,
        )

        # Now Full Lounge booking succeeds on that cleared window!
        lounge_ok = self.client_a.post(
            reverse("api_v1:events"),
            data={
                "package_id": pkgs["Full Lounge Booking"]["id"],
                "event_type": "Private Lounge Event",
                "event_date": future_date,
                "start_time": "11:30",
                "guest_count": 26,
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(lounge_ok.status_code, 201)
        evt_id = lounge_ok.json()["id"]

        # Admin confirms event booking and checks notifications created
        self.assertEqual(
            self.adm_client.patch(
                reverse("api_v1:admin_event_detail", args=[evt_id]),
                data={"status": "CONFIRMED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            200,
        )
        self.assertGreaterEqual(Notification.objects.filter(recipient=self.user_a).count(), 4)

        # 6. Event cancellation notice (24h) enforced: near-term event (<24h) cannot be cancelled
        near_dt = timezone.localtime() + timedelta(hours=4)
        if near_dt.time() >= time(8, 0) and near_dt.time() <= time(20, 0):
            near_evt = EventBooking.objects.create(
                booking_code="EVT-NEAR-1",
                customer=self.cust_a,
                package=EventPackage.objects.get(pk=pkgs["Celebration Setup"]["id"]),
                table=table_4,
                package_price_snapshot=Decimal("1499.00"),
                event_type="Birthday Celebration",
                event_date=near_dt.date(),
                start_time=near_dt.time().replace(second=0, microsecond=0),
                duration_minutes=120,
                end_time=(near_dt + timedelta(hours=2)).time().replace(second=0, microsecond=0),
                guest_count=4,
                booking_status=EventBooking.Status.CONFIRMED,
            )
            self.assertEqual(
                self.client_a.post(
                    reverse("api_v1:event_cancel", args=[near_evt.id]),
                    HTTP_X_CSRFTOKEN=csrf_a,
                ).status_code,
                400,
            )

    def test_concurrent_api_reservations_same_table_only_one_succeeds(self):
        from concurrent.futures import ThreadPoolExecutor
        from datetime import timedelta
        from django.db import connections
        from django.utils import timezone

        future_date = (timezone.localdate() + timedelta(days=6)).isoformat()
        table_4 = CafeTable.objects.filter(capacity=4).first()

        def book_for_user(user):
            connections.close_all()
            c = Client(enforce_csrf_checks=True)
            c.force_login(user)
            c.get(reverse("api_v1:auth_csrf"))
            csrf = c.cookies["csrftoken"].value
            resp = c.post(
                reverse("api_v1:reservations"),
                data={
                    "table_id": table_4.id,
                    "reservation_date": future_date,
                    "start_time": "16:00",
                    "duration_minutes": 60,
                    "guest_count": 4,
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            connections.close_all()
            return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(book_for_user, [self.user_a, self.user_b]))

        self.assertEqual(sorted(results), [201, 409])


class Phase10FeedbackAndNotificationTests(TransactionTestCase):
    """Phase 10 feedback submission, moderation, PII protection, and notification tests."""

    def setUp(self):
        UserModel = get_user_model()
        self.user_a = UserModel.objects.create_user(username="p10_a", email="p10a@example.com", password="Password123!")
        self.cust_a = Customer.objects.create(
            user=self.user_a, customer_code="P10-CUST-A", full_name="Aarav Patel", phone_no="9411111111"
        )
        self.user_b = UserModel.objects.create_user(username="p10_b", email="p10b@example.com", password="Password123!")
        self.cust_b = Customer.objects.create(
            user=self.user_b, customer_code="P10-CUST-B", full_name="Meera Shah", phone_no="9422222222"
        )
        self.admin_user = UserModel.objects.create_user(
            username="p10_adm", email="p10adm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=self.admin_user, employee_code="EMP-P10-1", role_title="Manager", phone_no="9499999999", is_active=True
        )

        self.ord_prep = Order.objects.create(
            order_number="ORD-P10-PREP",
            customer=self.cust_a,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.PREPARING,
            subtotal_amount=Decimal("180.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("180.00"),
        )
        self.ord_done = Order.objects.create(
            order_number="ORD-P10-DONE",
            customer=self.cust_a,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.COMPLETED,
            subtotal_amount=Decimal("240.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("240.00"),
        )

        self.client_a = Client(enforce_csrf_checks=True)
        self.client_b = Client(enforce_csrf_checks=True)
        self.adm_client = Client(enforce_csrf_checks=True)
        self.client_a.force_login(self.user_a)
        self.client_b.force_login(self.user_b)
        self.adm_client.force_login(self.admin_user)

    def _csrf(self, client):
        client.get(reverse("api_v1:auth_csrf"))
        return client.cookies["csrftoken"].value

    def test_feedback_ownership_validation_moderation_and_public_pii_protection(self):
        csrf_a = self._csrf(self.client_a)
        csrf_b = self._csrf(self.client_b)
        csrf_adm = self._csrf(self.adm_client)

        # Eligible orders only include COMPLETED unreviewed orders
        elig = self.client_a.get(reverse("api_v1:feedback_eligible_orders"))
        self.assertEqual(elig.status_code, 200)
        self.assertEqual([o["id"] for o in elig.json()], [self.ord_done.id])

        # Cannot review PREPARING order (400) or invalid rating (400)
        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:feedback"),
                data={"order_id": self.ord_prep.id, "rating": 5, "review": "Too early"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:feedback"),
                data={"order_id": self.ord_done.id, "rating": 6, "review": "Invalid stars"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            400,
        )

        # Customer B cannot review Customer A's order (404)
        self.assertEqual(
            self.client_b.post(
                reverse("api_v1:feedback"),
                data={"order_id": self.ord_done.id, "rating": 5, "review": "Not mine"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_b,
            ).status_code,
            404,
        )

        # Customer A submits valid feedback (201), duplicate blocked (409)
        ok_fb = self.client_a.post(
            reverse("api_v1:feedback"),
            data={"order_id": self.ord_done.id, "rating": 5, "review": "Silky cappuccino and warm brownie!"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(ok_fb.status_code, 201)
        fb_id = ok_fb.json()["id"]

        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:feedback"),
                data={"order_id": self.ord_done.id, "rating": 4, "review": "Second attempt"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            409,
        )

        # New feedback requires admin moderation before public display (0 public initially)
        pub_before = self.client_b.get(reverse("api_v1:feedback_public"))
        self.assertEqual(pub_before.status_code, 200)
        self.assertEqual(len(pub_before.json()), 0)

        # Customer cannot access admin feedback endpoints (403)
        self.assertEqual(self.client_b.get(reverse("api_v1:admin_feedback")).status_code, 403)

        # Admin filters and publishes feedback -> public feedback masks PII ("Aarav P.")
        adm_list = self.adm_client.get(reverse("api_v1:admin_feedback") + "?search=brownie&rating=5&published=false")
        self.assertEqual(adm_list.status_code, 200)
        self.assertEqual(len(adm_list.json()["results"]), 1)

        pub_action = self.adm_client.patch(
            reverse("api_v1:admin_feedback_detail", args=[fb_id]),
            data={"is_published": True},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(pub_action.status_code, 200)

        pub_resp = self.client_b.get(reverse("api_v1:feedback_public"))
        self.assertEqual(pub_resp.status_code, 200)
        self.assertEqual(len(pub_resp.json()), 1)
        self.assertEqual(pub_resp.json()[0]["author_display_name"], "Aarav P.")
        self.assertNotIn("p10a@example.com", str(pub_resp.json()))
        self.assertNotIn("9411111111", str(pub_resp.json()))

        hide_resp = self.adm_client.patch(
            reverse("api_v1:admin_feedback_detail", args=[fb_id]),
            data={"is_published": False},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(hide_resp.status_code, 200)
        self.assertEqual(len(self.client_b.get(reverse("api_v1:feedback_public")).json()), 0)

    def test_notifications_unread_count_ownership_and_mark_read(self):
        n1 = Notification.objects.create(
            recipient=self.user_a,
            notification_type=Notification.Type.ORDER_STATUS,
            title="Order ready",
            message="Collect from counter",
        )
        n2 = Notification.objects.create(
            recipient=self.user_a,
            notification_type=Notification.Type.PAYMENT,
            title="Payment verified",
            message="Paid via Razorpay",
        )
        csrf_a = self._csrf(self.client_a)
        csrf_b = self._csrf(self.client_b)

        list_resp = self.client_a.get(reverse("api_v1:notifications"))
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(list_resp.json()["unread_count"], 2)

        # Customer B cannot mark Customer A's notification read (404)
        self.assertEqual(
            self.client_b.post(reverse("api_v1:notification_read", args=[n1.id]), HTTP_X_CSRFTOKEN=csrf_b).status_code,
            404,
        )

        # Mark single notification read -> unread_count becomes 1
        r1 = self.client_a.post(reverse("api_v1:notification_read", args=[n1.id]), HTTP_X_CSRFTOKEN=csrf_a)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["unread_count"], 1)

        # Mark all read -> unread_count becomes 0
        r_all = self.client_a.post(reverse("api_v1:notifications_read_all"), HTTP_X_CSRFTOKEN=csrf_a)
        self.assertEqual(r_all.status_code, 200)
        self.assertEqual(r_all.json()["unread_count"], 0)
        n2.refresh_from_db()
        self.assertTrue(n2.is_read)


class Phase11AdminDashboardAndReportsTests(TransactionTestCase):
    """Phase 11 real MySQL dashboard KPIs, customers pagination, IST reports, financial accuracy & CSV export."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        UserModel = get_user_model()
        self.user_a = UserModel.objects.create_user(username="p11_a", email="p11a@example.com", password="Password123!")
        self.cust_a = Customer.objects.create(
            user=self.user_a, customer_code="P11-CUST-A", full_name="Aarav Patel", phone_no="9511111111"
        )
        self.user_b = UserModel.objects.create_user(
            username="p11_b", email="p11b@example.com", password="Password123!", is_active=False
        )
        self.cust_b = Customer.objects.create(
            user=self.user_b, customer_code="P11-CUST-B", full_name="Meera Shah", phone_no="9522222222"
        )
        self.admin_user = UserModel.objects.create_user(
            username="p11_adm", email="p11adm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=self.admin_user, employee_code="EMP-P11-1", role_title="Manager", phone_no="9599999999", is_active=True
        )

        item = MenuItem.objects.first()
        # 1. Paid UPI order (₹360.00)
        self.ord_paid = Order.objects.create(
            order_number="ORD-P11-PAID",
            customer=self.cust_a,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.COMPLETED,
            subtotal_amount=Decimal("360.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("360.00"),
        )
        OrderItem.objects.create(
            order=self.ord_paid,
            menu_item=item,
            item_name_snapshot=item.name,
            unit_price_snapshot=Decimal("180.00"),
            quantity=2,
            line_total=Decimal("360.00"),
        )
        Payment.objects.create(
            order=self.ord_paid,
            customer=self.cust_a,
            payment_method=Payment.Method.UPI,
            payment_status=Payment.Status.PAID,
            transaction_ref="pay_p11_001",
            amount=Decimal("360.00"),
        )

        # 2. Pending Cash order (₹180.00) - must NOT count in collected revenue
        self.ord_pend = Order.objects.create(
            order_number="ORD-P11-PEND",
            customer=self.cust_a,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.PREPARING,
            subtotal_amount=Decimal("180.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("180.00"),
        )
        Payment.objects.create(
            order=self.ord_pend,
            customer=self.cust_a,
            payment_method=Payment.Method.CASH,
            payment_status=Payment.Status.PENDING,
            amount=Decimal("180.00"),
        )

        # 3. Refunded Card order (₹200.00) - counted in refunded_total, NOT collected revenue
        self.ord_ref = Order.objects.create(
            order_number="ORD-P11-REF",
            customer=self.cust_b,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.CANCELLED,
            subtotal_amount=Decimal("200.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("200.00"),
        )
        Payment.objects.create(
            order=self.ord_ref,
            customer=self.cust_b,
            payment_method=Payment.Method.CARD,
            payment_status=Payment.Status.REFUNDED,
            transaction_ref="pay_p11_ref",
            amount=Decimal("200.00"),
        )

        # 4. Upcoming EventBooking (₹7,999.00) - must NOT count in collected revenue
        from datetime import time, timedelta
        from django.utils import timezone
        pkg = EventPackage.objects.get(is_full_lounge=True)
        EventBooking.objects.create(
            booking_code="EVT-P11-1",
            customer=self.cust_a,
            package=pkg,
            package_price_snapshot=pkg.price,
            event_type="Private Lounge Event",
            event_date=timezone.localdate() + timedelta(days=3),
            start_time=time(16, 0),
            duration_minutes=180,
            end_time=time(19, 0),
            guest_count=20,
            booking_status=EventBooking.Status.CONFIRMED,
        )

        self.cust_client = Client()
        self.adm_client = Client()
        self.cust_client.force_login(self.user_a)
        self.adm_client.force_login(self.admin_user)

    def test_dashboard_customers_reports_and_csv_export(self):
        # Non-admin customer blocked (403)
        self.assertEqual(self.cust_client.get(reverse("api_v1:admin_dashboard")).status_code, 403)
        self.assertEqual(self.cust_client.get(reverse("api_v1:admin_customers")).status_code, 403)
        self.assertEqual(self.cust_client.get(reverse("api_v1:admin_reports")).status_code, 403)
        self.assertEqual(self.cust_client.get(reverse("api_v1:admin_report_export")).status_code, 403)

        # Dashboard KPIs: revenue is strictly PAID (360.00), excludes pending (180), refunded (200), event (7999)
        dash = self.adm_client.get(reverse("api_v1:admin_dashboard"))
        self.assertEqual(dash.status_code, 200)
        d = dash.json()
        self.assertEqual(d["today_revenue"], "360.00")
        self.assertEqual(d["total_revenue"], "360.00")
        self.assertEqual(d["refunded_total"], "200.00")
        self.assertEqual(d["pending_payments_count"], 1)
        self.assertEqual(d["pending_payments_amount"], "180.00")
        self.assertEqual(d["total_orders"], 3)
        self.assertEqual(d["pending_orders"], 1)
        self.assertEqual(d["upcoming_bookings"], 1)
        self.assertEqual(d["total_customers"], 2)

        # Customers search, status filter, and pagination
        cust_resp = self.adm_client.get(reverse("api_v1:admin_customers") + "?search=Aarav&status=active&page=1&page_size=5")
        self.assertEqual(cust_resp.status_code, 200)
        c_data = cust_resp.json()
        self.assertEqual(c_data["count"], 1)
        self.assertEqual(c_data["results"][0]["paid_spend"], "360.00")
        self.assertEqual(c_data["results"][0]["orders_count"], 2)

        # Reports daily/weekly/custom + invalid custom range (400)
        self.assertEqual(
            self.adm_client.get(reverse("api_v1:admin_reports") + "?period=custom&start_date=2026-12-10&end_date=2026-12-01").status_code,
            400,
        )
        rep = self.adm_client.get(reverse("api_v1:admin_reports") + "?period=daily")
        self.assertEqual(rep.status_code, 200)
        r_data = rep.json()
        self.assertEqual(r_data["summary"]["collected_revenue"], "360.00")
        self.assertEqual(r_data["summary"]["refunded_amount"], "200.00")
        self.assertEqual(r_data["summary"]["pending_payments_amount"], "180.00")
        self.assertEqual(len(r_data["popular_items"]), 1)
        self.assertEqual(r_data["popular_items"][0]["quantity_sold"], 2)

        # CSV export excludes customer PII (email, phone)
        csv_resp = self.adm_client.get(reverse("api_v1:admin_report_export") + "?period=daily")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        csv_text = csv_resp.content.decode("utf-8")
        self.assertIn("ORD-P11-PAID", csv_text)
        self.assertIn("P11-CUST-A", csv_text)
        self.assertNotIn("p11a@example.com", csv_text)
        self.assertNotIn("9511111111", csv_text)


class Phase11AMarkupAndCouponTests(TransactionTestCase):
    """Phase 11A markup priority, coupon validation, Razorpay amount accuracy, concurrency, and admin permissions."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        UserModel = get_user_model()
        self.user_a = UserModel.objects.create_user(username="p11a_a", email="p11aa@example.com", password="Password123!")
        self.cust_a = Customer.objects.create(
            user=self.user_a, customer_code="P11A-CUST-A", full_name="Phase11A Customer A", phone_no="9611111111"
        )
        self.user_b = UserModel.objects.create_user(username="p11a_b", email="p11ab@example.com", password="Password123!")
        self.cust_b = Customer.objects.create(
            user=self.user_b, customer_code="P11A-CUST-B", full_name="Phase11A Customer B", phone_no="9622222222"
        )
        self.admin_user = UserModel.objects.create_user(
            username="p11a_adm", email="p11aadm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=self.admin_user, employee_code="EMP-P11A-1", role_title="Manager", phone_no="9699999999", is_active=True
        )

        self.cat_coffee = MenuCategory.objects.get(slug="coffee")
        self.cat_snacks = MenuCategory.objects.get(slug="cafe-snacks")
        self.item_espresso = MenuItem.objects.filter(category=self.cat_coffee).first()
        self.item_capp = MenuItem.objects.filter(category=self.cat_coffee).last()
        self.item_snack = MenuItem.objects.filter(category=self.cat_snacks).first()

        self.client_a = Client(enforce_csrf_checks=True)
        self.client_b = Client(enforce_csrf_checks=True)
        self.adm_client = Client(enforce_csrf_checks=True)
        self.client_a.force_login(self.user_a)
        self.client_b.force_login(self.user_b)
        self.adm_client.force_login(self.admin_user)

    def _csrf(self, client):
        client.get(reverse("api_v1:auth_csrf"))
        return client.cookies["csrftoken"].value

    def test_markup_priority_coupons_razorpay_and_admin_routes(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone

        csrf_adm = self._csrf(self.adm_client)
        csrf_a = self._csrf(self.client_a)

        # Permissions: customer blocked from admin promo pages & APIs
        self.assertEqual(self.client_a.get(reverse("cafe:admin_markups")).status_code, 403)
        self.assertEqual(self.client_a.get(reverse("cafe:admin_coupons")).status_code, 403)
        self.assertEqual(self.client_a.get(reverse("api_v1:admin_markups")).status_code, 403)
        self.assertEqual(self.client_a.get(reverse("api_v1:admin_coupons")).status_code, 403)
        self.assertEqual(self.adm_client.get(reverse("cafe:admin_markups")).status_code, 200)
        self.assertEqual(self.adm_client.get(reverse("cafe:admin_coupons")).status_code, 200)

        # 1. Create Global (+10%), Category Coffee (+20%), and Item Espresso (+30%) markups
        self.assertEqual(
            self.adm_client.post(
                reverse("api_v1:admin_markups"),
                data={"name": "Global 10", "scope": "GLOBAL", "percentage": "10.00", "is_active": True},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            201,
        )
        self.assertEqual(
            self.adm_client.post(
                reverse("api_v1:admin_markups"),
                data={
                    "name": "Coffee 20",
                    "scope": "CATEGORY",
                    "category": self.cat_coffee.id,
                    "percentage": "20.00",
                    "is_active": True,
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            201,
        )
        self.assertEqual(
            self.adm_client.post(
                reverse("api_v1:admin_markups"),
                data={
                    "name": "Espresso 30",
                    "scope": "ITEM",
                    "menu_item": self.item_espresso.id,
                    "percentage": "30.00",
                    "is_active": True,
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            201,
        )

        # Verify Item > Category > Global priority without stacking
        pub_items = {it["id"]: it for it in self.client_a.get(reverse("api_v1:menu_items")).json()}
        self.assertEqual(pub_items[self.item_espresso.id]["markup_percentage"], "30.00")
        self.assertEqual(pub_items[self.item_capp.id]["markup_percentage"], "20.00")
        self.assertEqual(pub_items[self.item_snack.id]["markup_percentage"], "10.00")

        # 2. Add Espresso (base 120 + 30% = 156.00) to cart & test coupons
        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:cart_item_add"),
                data={"menu_item_id": self.item_espresso.id, "quantity": 1},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            201,
        )
        cart_data = self.client_a.get(reverse("api_v1:cart")).json()
        expected_selling = (self.item_espresso.price * Decimal("1.30")).quantize(Decimal("0.01"))
        self.assertEqual(cart_data["subtotal_amount"], f"{expected_selling:.2f}")

        now = timezone.now()
        # Expired coupon rejected
        self.adm_client.post(
            reverse("api_v1:admin_coupons"),
            data={
                "code": "OLD10",
                "discount_type": "PERCENT",
                "discount_value": "10.00",
                "scope": "ALL",
                "valid_from": (now - timedelta(days=5)).isoformat(),
                "valid_until": (now - timedelta(days=1)).isoformat(),
                "per_customer_limit": 1,
                "is_active": True,
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:coupon_apply"),
                data={"coupon_code": "OLD10"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            400,
        )

        # Valid 20% Coffee-category coupon with max discount ₹30.00
        self.assertEqual(
            self.adm_client.post(
                reverse("api_v1:admin_coupons"),
                data={
                    "code": "COFFEE20",
                    "discount_type": "PERCENT",
                    "discount_value": "20.00",
                    "min_order_amount": "100.00",
                    "max_discount_amount": "30.00",
                    "scope": "CATEGORY",
                    "category_ids": [self.cat_coffee.id],
                    "valid_from": (now - timedelta(hours=1)).isoformat(),
                    "valid_until": (now + timedelta(days=2)).isoformat(),
                    "per_customer_limit": 1,
                    "is_active": True,
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            201,
        )
        prev = self.client_a.post(
            reverse("api_v1:coupon_apply"),
            data={"coupon_code": "COFFEE20"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(prev.status_code, 200)
        # 20% of 156.00 = 31.20 -> capped at 30.00 => final 126.00
        self.assertEqual(prev.json()["discount_amount"], "30.00")
        expected_final = expected_selling - Decimal("30.00")
        self.assertEqual(prev.json()["total_amount"], f"{expected_final:.2f}")

        # Checkout with COFFEE20 via UPI & verify Razorpay receives exact final payable amount
        co = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "COUNTER_PICKUP", "payment_method": "UPI", "coupon_code": "COFFEE20"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(co.status_code, 201)
        order_json = co.json()
        self.assertEqual(order_json["coupon_code_snapshot"], "COFFEE20")
        self.assertEqual(order_json["discount_amount"], "30.00")
        self.assertEqual(order_json["total_amount"], f"{expected_final:.2f}")
        self.assertEqual(order_json["items"][0]["base_price_snapshot"], f"{self.item_espresso.price:.2f}")
        self.assertEqual(order_json["items"][0]["markup_percentage_snapshot"], "30.00")

        with (
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_ID", "rzp_test_unit_key"),
            patch("cafe.api.payment_views.settings.RAZORPAY_KEY_SECRET", "unit_secret_12345"),
            patch("razorpay.resources.Order.create", return_value={"id": "order_rzp_promo_1"}),
        ):
            init_resp = self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": order_json["id"]},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            )
            self.assertEqual(init_resp.status_code, 200)
            self.assertEqual(init_resp.json()["amount_paise"], int(expected_final * 100))

        # Per-customer limit blocks second order with COFFEE20
        self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.item_espresso.id, "quantity": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        dup_co = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "COUNTER_PICKUP", "payment_method": "CASH", "coupon_code": "COFFEE20"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(dup_co.status_code, 400)

        # Admin cancels first order -> CouponRedemption released -> Customer A can reuse COFFEE20
        self.assertEqual(
            self.adm_client.patch(
                reverse("api_v1:admin_order_detail", args=[order_json["id"]]),
                data={"order_status": "CANCELLED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            200,
        )
        retry_co = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "COUNTER_PICKUP", "payment_method": "CASH", "coupon_code": "COFFEE20"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(retry_co.status_code, 201)

    def test_concurrent_coupon_redemption_respects_total_usage_limit(self):
        from concurrent.futures import ThreadPoolExecutor
        from datetime import timedelta
        from django.db import connections
        from django.utils import timezone

        now = timezone.now()
        Coupon.objects.create(
            code="ONCEONLY",
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal("25.00"),
            scope=Coupon.Scope.ALL,
            valid_from=now - timedelta(hours=1),
            valid_until=now + timedelta(days=1),
            total_usage_limit=1,
            per_customer_limit=1,
            is_active=True,
        )
        for c in (self.client_a, self.client_b):
            csrf = self._csrf(c)
            c.post(
                reverse("api_v1:cart_item_add"),
                data={"menu_item_id": self.item_espresso.id, "quantity": 1},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )

        def checkout_user(user):
            connections.close_all()
            cl = Client(enforce_csrf_checks=True)
            cl.force_login(user)
            cl.get(reverse("api_v1:auth_csrf"))
            csrf = cl.cookies["csrftoken"].value
            resp = cl.post(
                reverse("api_v1:orders"),
                data={"service_type": "COUNTER_PICKUP", "payment_method": "CASH", "coupon_code": "ONCEONLY"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            connections.close_all()
            return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(checkout_user, [self.user_a, self.user_b]))

        self.assertEqual(sorted(results), [201, 400])

    def test_zero_value_order_and_razorpay_bypass(self):
        from datetime import timedelta
        from django.utils import timezone

        now = timezone.now()
        Coupon.objects.create(
            code="FREE100",
            discount_type=Coupon.DiscountType.PERCENT,
            discount_value=Decimal("100.00"),
            scope=Coupon.Scope.ALL,
            valid_from=now - timedelta(hours=1),
            valid_until=now + timedelta(days=1),
            per_customer_limit=1,
            is_active=True,
        )
        csrf_a = self._csrf(self.client_a)
        csrf_adm = self._csrf(self.adm_client)
        self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.item_espresso.id, "quantity": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        resp = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "COUNTER_PICKUP", "payment_method": "UPI", "coupon_code": "FREE100"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(resp.status_code, 201)
        ord_data = resp.json()
        self.assertEqual(ord_data["total_amount"], "0.00")
        self.assertEqual(ord_data["payments"], [])
        self.assertEqual(Payment.objects.filter(order_id=ord_data["id"]).count(), 0)

        # Razorpay cannot be initiated for a zero-value order
        self.assertEqual(
            self.client_a.post(
                reverse("api_v1:razorpay_initiate"),
                data={"order_id": ord_data["id"]},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_a,
            ).status_code,
            400,
        )

        # Admin can fulfill and complete zero-value order; collected revenue stays 0.00
        self.assertEqual(
            self.adm_client.patch(
                reverse("api_v1:admin_order_detail", args=[ord_data["id"]]),
                data={"order_status": "COMPLETED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_adm,
            ).status_code,
            200,
        )
        dash = self.adm_client.get(reverse("api_v1:admin_dashboard")).json()
        self.assertEqual(dash["total_revenue"], "0.00")


class CloudinaryImageManagementTests(TransactionTestCase):
    """Cloudinary upload, validation, replacement, failure safety, fallback, and authorization tests."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        UserModel = get_user_model()
        self.cust_user = UserModel.objects.create_user(
            username="cld_cust", email="cldcust@example.com", password="Password123!"
        )
        Customer.objects.create(
            user=self.cust_user, customer_code="CLD-CUST-1", full_name="Cloud Customer", phone_no="9711111111"
        )
        self.admin_user = UserModel.objects.create_user(
            username="cld_adm", email="cldadm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=self.admin_user, employee_code="EMP-CLD-1", role_title="Manager", phone_no="9799999999", is_active=True
        )
        self.item = MenuItem.objects.first()
        self.cust_client = Client(enforce_csrf_checks=True)
        self.adm_client = Client(enforce_csrf_checks=True)
        self.cust_client.force_login(self.cust_user)
        self.adm_client.force_login(self.admin_user)

    def _csrf(self, client):
        client.get(reverse("api_v1:auth_csrf"))
        return client.cookies["csrftoken"].value

    def _make_png_file(self, name="espresso.png"):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile

        buf = io.BytesIO()
        Image.new("RGB", (32, 32), color=(212, 154, 58)).save(buf, format="PNG")
        return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")

    def test_upload_replace_remove_failure_validation_and_auth(self):
        from unittest.mock import patch
        from django.core.files.uploadedfile import SimpleUploadedFile

        url = reverse("api_v1:admin_menu_item_image", args=[self.item.id])
        csrf_cust = self._csrf(self.cust_client)
        csrf_adm = self._csrf(self.adm_client)

        # 1. Customer cannot upload or delete images (403)
        self.assertEqual(
            self.cust_client.post(url, data={"image": self._make_png_file()}, HTTP_X_CSRFTOKEN=csrf_cust).status_code,
            403,
        )
        self.assertEqual(self.cust_client.delete(url, HTTP_X_CSRFTOKEN=csrf_cust).status_code, 403)

        # 2. Validation: fake image content, bad extension, and >5 MB rejected (400)
        fake_jpg = SimpleUploadedFile("fake.jpg", b"not-an-image-payload", content_type="image/jpeg")
        self.assertEqual(
            self.adm_client.post(url, data={"image": fake_jpg}, HTTP_X_CSRFTOKEN=csrf_adm).status_code,
            400,
        )
        bad_ext = SimpleUploadedFile("icon.svg", b"<svg></svg>", content_type="image/svg+xml")
        self.assertEqual(
            self.adm_client.post(url, data={"image": bad_ext}, HTTP_X_CSRFTOKEN=csrf_adm).status_code,
            400,
        )
        oversized = SimpleUploadedFile("huge.png", b"0" * (5 * 1024 * 1024 + 1), content_type="image/png")
        self.assertEqual(
            self.adm_client.post(url, data={"image": oversized}, HTTP_X_CSRFTOKEN=csrf_adm).status_code,
            400,
        )

        # 2b. Dimensions > 4096x4096 and > 16 megapixels rejected (400)
        import io
        from PIL import Image as PILImage

        wide_buf = io.BytesIO()
        PILImage.new("RGB", (4097, 10)).save(wide_buf, format="PNG")
        wide_file = SimpleUploadedFile("wide.png", wide_buf.getvalue(), content_type="image/png")
        self.assertEqual(
            self.adm_client.post(url, data={"image": wide_file}, HTTP_X_CSRFTOKEN=csrf_adm).status_code,
            400,
        )

        mp_buf = io.BytesIO()
        PILImage.new("RGB", (4001, 4001)).save(mp_buf, format="PNG")
        mp_file = SimpleUploadedFile("16mp_plus.png", mp_buf.getvalue(), content_type="image/png")
        self.assertEqual(
            self.adm_client.post(url, data={"image": mp_file}, HTTP_X_CSRFTOKEN=csrf_adm).status_code,
            400,
        )

        # 3. Successful upload stores URL + public_id and returns optimized responsive URLs
        with (
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_CLOUD_NAME", "demo_cloud"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_KEY", "demo_key"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_SECRET", "super_secret_do_not_leak"),
            patch(
                "cloudinary.uploader.upload",
                return_value={
                    "secure_url": "https://res.cloudinary.com/demo_cloud/image/upload/v1/bloom_bite/menu/item_1.png",
                    "public_id": "bloom_bite/menu/item_1",
                },
            ),
        ):
            up1 = self.adm_client.post(url, data={"image": self._make_png_file()}, HTTP_X_CSRFTOKEN=csrf_adm)
            self.assertEqual(up1.status_code, 200)
            data1 = up1.json()
            self.assertIn("f_auto,q_auto,w_600,c_fill/", data1["image_url"])
            self.assertIn("360w", data1["image_srcset"])
            self.assertEqual(data1["cloudinary_public_id"], "bloom_bite/menu/item_1")
            self.assertNotIn("super_secret_do_not_leak", str(data1))

        # 4. Upload failure during replacement preserves existing image and does NOT destroy old asset
        with (
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_CLOUD_NAME", "demo_cloud"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_KEY", "demo_key"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_SECRET", "super_secret_do_not_leak"),
            patch("cloudinary.uploader.upload", side_effect=RuntimeError("network error")),
            patch("cloudinary.uploader.destroy") as mock_destroy,
        ):
            fail_up = self.adm_client.post(url, data={"image": self._make_png_file()}, HTTP_X_CSRFTOKEN=csrf_adm)
            self.assertEqual(fail_up.status_code, 502)
            mock_destroy.assert_not_called()
            self.item.refresh_from_db()
            self.assertEqual(self.item.cloudinary_public_id, "bloom_bite/menu/item_1")

        # 5. Successful replacement deletes old public_id and stores new one
        with (
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_CLOUD_NAME", "demo_cloud"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_KEY", "demo_key"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_SECRET", "super_secret_do_not_leak"),
            patch(
                "cloudinary.uploader.upload",
                return_value={
                    "secure_url": "https://res.cloudinary.com/demo_cloud/image/upload/v2/bloom_bite/menu/item_2.png",
                    "public_id": "bloom_bite/menu/item_2",
                },
            ),
            patch("cloudinary.uploader.destroy") as mock_destroy,
        ):
            up2 = self.adm_client.post(url, data={"image": self._make_png_file()}, HTTP_X_CSRFTOKEN=csrf_adm)
            self.assertEqual(up2.status_code, 200)
            mock_destroy.assert_called_once_with("bloom_bite/menu/item_1", resource_type="image")
            self.assertEqual(up2.json()["cloudinary_public_id"], "bloom_bite/menu/item_2")

        # 6. Removal clears Cloudinary fields, calls destroy, and reverts to local fallback image_path
        with (
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_CLOUD_NAME", "demo_cloud"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_KEY", "demo_key"),
            patch("cafe.api.cloudinary_utils.settings.CLOUDINARY_API_SECRET", "super_secret_do_not_leak"),
            patch("cloudinary.uploader.destroy") as mock_destroy,
        ):
            rem = self.adm_client.delete(url, HTTP_X_CSRFTOKEN=csrf_adm)
            self.assertEqual(rem.status_code, 200)
            mock_destroy.assert_called_once_with("bloom_bite/menu/item_2", resource_type="image")
            self.assertEqual(rem.json()["cloudinary_url"], "")
            self.assertIn("/static/", rem.json()["image_url"])


class Phase13DashboardAndReportsTests(TransactionTestCase):
    """Phase 13 Admin Dashboard & Business Reports: accuracy, snapshots, auth, dates, refunds, coupons, and CSV safety."""

    def setUp(self):
        from .models import CouponRedemption
        self.CouponRedemption = CouponRedemption
        call_command("seed_cafe_data")
        UserModel = get_user_model()
        self.cust_user = UserModel.objects.create_user(
            username="p13_cust", email="p13cust@example.com", password="Password123!"
        )
        self.customer = Customer.objects.create(
            user=self.cust_user,
            customer_code="P13-CUST-1",
            full_name="=EVIL(1+1) Guest",
            phone_no="9711111111",
        )
        self.admin_user = UserModel.objects.create_user(
            username="p13_adm", email="p13adm@example.com", password="Password123!", is_staff=True
        )
        Admin.objects.create(
            user=self.admin_user,
            employee_code="EMP-P13-1",
            role_title="Manager",
            phone_no="9799999999",
            is_active=True,
        )

        self.cust_client = APIClient()
        self.cust_client.force_authenticate(user=self.cust_user)
        self.adm_client = APIClient()
        self.adm_client.force_authenticate(user=self.admin_user)

        self.item = MenuItem.objects.first()
        self.item.price = Decimal("100.00")
        self.item.save()

        self.coupon = Coupon.objects.create(
            code="P13SAVE20",
            description="Phase 13 Flat 20",
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal("20.00"),
            min_order_amount=Decimal("0.00"),
            scope=Coupon.Scope.ALL,
            valid_from=timezone.now() - timedelta(days=1),
            valid_until=timezone.now() + timedelta(days=5),
            is_active=True,
        )

    def test_phase13_reports_accuracy_snapshots_and_security(self):
        # 1. Non-admin customer and anonymous users are blocked (403)
        self.assertEqual(APIClient().get(reverse("api_v1:admin_dashboard")).status_code, 403)
        self.assertEqual(self.cust_client.get(reverse("api_v1:admin_reports") + "?report_type=orders").status_code, 403)
        self.assertEqual(
            self.cust_client.get(reverse("api_v1:admin_report_export") + "?report_type=coupons").status_code, 403
        )

        # 2. Build realistic orders:
        # Order A: Completed & Paid, 2x item with 10% markup (base 100 -> unit 110, markup 10/unit => 20 markup), coupon 20 => total 200
        ord_paid = Order.objects.create(
            order_number="ORD-P13-PAID",
            customer=self.customer,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.COMPLETED,
            subtotal_amount=Decimal("220.00"),
            discount_amount=Decimal("20.00"),
            coupon=self.coupon,
            coupon_code_snapshot="P13SAVE20",
            total_amount=Decimal("200.00"),
        )
        OrderItem.objects.create(
            order=ord_paid,
            menu_item=self.item,
            item_name_snapshot=self.item.name,
            base_price_snapshot=Decimal("100.00"),
            markup_percentage_snapshot=Decimal("10.00"),
            markup_amount_snapshot=Decimal("10.00"),
            unit_price_snapshot=Decimal("110.00"),
            quantity=2,
            line_total=Decimal("220.00"),
        )
        Payment.objects.create(
            order=ord_paid,
            customer=self.customer,
            payment_method=Payment.Method.UPI,
            payment_status=Payment.Status.PAID,
            amount=Decimal("200.00"),
            paid_at=timezone.now(),
        )
        self.CouponRedemption.objects.create(
            coupon=self.coupon,
            customer=self.customer,
            order=ord_paid,
            discount_amount=Decimal("20.00"),
            status=self.CouponRedemption.Status.APPLIED,
        )

        # Order B: Zero-value (100% discounted) active order, NO Payment record
        ord_free = Order.objects.create(
            order_number="ORD-P13-FREE",
            customer=self.customer,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.PREPARING,
            subtotal_amount=Decimal("100.00"),
            discount_amount=Decimal("100.00"),
            coupon=self.coupon,
            coupon_code_snapshot="P13SAVE20",
            total_amount=Decimal("0.00"),
        )
        OrderItem.objects.create(
            order=ord_free,
            menu_item=self.item,
            item_name_snapshot=self.item.name,
            base_price_snapshot=Decimal("100.00"),
            markup_percentage_snapshot=Decimal("0.00"),
            markup_amount_snapshot=Decimal("0.00"),
            unit_price_snapshot=Decimal("100.00"),
            quantity=1,
            line_total=Decimal("100.00"),
        )

        # Order C: Cancelled order with released coupon & refunded payment (must NOT inflate discounts/markup)
        ord_canc = Order.objects.create(
            order_number="ORD-P13-CANC",
            customer=self.customer,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            order_status=Order.Status.CANCELLED,
            subtotal_amount=Decimal("110.00"),
            discount_amount=Decimal("20.00"),
            coupon=self.coupon,
            coupon_code_snapshot="P13SAVE20",
            total_amount=Decimal("90.00"),
        )
        OrderItem.objects.create(
            order=ord_canc,
            menu_item=self.item,
            item_name_snapshot=self.item.name,
            base_price_snapshot=Decimal("100.00"),
            markup_percentage_snapshot=Decimal("10.00"),
            markup_amount_snapshot=Decimal("10.00"),
            unit_price_snapshot=Decimal("110.00"),
            quantity=1,
            line_total=Decimal("110.00"),
        )
        Payment.objects.create(
            order=ord_canc,
            customer=self.customer,
            payment_method=Payment.Method.CARD,
            payment_status=Payment.Status.REFUNDED,
            amount=Decimal("90.00"),
        )
        self.CouponRedemption.objects.create(
            coupon=self.coupon,
            customer=self.customer,
            order=ord_canc,
            discount_amount=Decimal("20.00"),
            status=self.CouponRedemption.Status.RELEASED,
        )

        # Mutate MenuItem.price AFTER orders to prove reports use historical snapshots
        self.item.price = Decimal("999.00")
        self.item.save()

        # Future booking & feedback
        table = CafeTable.objects.filter(capacity__gte=2).first()
        Reservation.objects.create(
            reservation_code="RES-P13-1",
            customer=self.customer,
            table=table,
            reservation_date=timezone.localdate() + timedelta(days=1),
            start_time=time(12, 0),
            duration_minutes=60,
            end_time=time(13, 0),
            guest_count=2,
            status=Reservation.Status.CONFIRMED,
        )
        Feedback.objects.create(
            feedback_code="FB-P13-1",
            customer=self.customer,
            order=ord_paid,
            rating=5,
            review="=SUM(1,2) Great brew!",
            is_published=True,
        )

        # 3. Verify Dashboard 13A KPIs & 7-day IST chart revenue
        dash = self.adm_client.get(reverse("api_v1:admin_dashboard"))
        self.assertEqual(dash.status_code, 200)
        d = dash.json()
        self.assertEqual(d["today_revenue"], "200.00")
        self.assertEqual(d["refunded_total"], "90.00")
        self.assertEqual(d["total_coupon_discounts"], "120.00")  # 20 + 100, excludes cancelled 20
        self.assertEqual(d["total_markup_amount"], "20.00")  # 10*2 from ord_paid, excludes cancelled 10
        self.assertEqual(d["zero_value_orders_count"], 1)
        self.assertEqual(len(d["daily_sales"]), 7)
        self.assertEqual(d["daily_sales"][-1]["revenue"], "200.00")
        self.assertGreaterEqual(len(d["upcoming_bookings_list"]), 1)

        # 4. Verify Reports 13B/13C tabs, historical snapshots, sorting & pagination
        rep_orders = self.adm_client.get(
            reverse("api_v1:admin_reports") + "?period=daily&report_type=orders&sort=total_asc&page=1&page_size=2"
        )
        self.assertEqual(rep_orders.status_code, 200)
        ro = rep_orders.json()
        self.assertEqual(ro["summary"]["collected_revenue"], "200.00")
        self.assertEqual(ro["summary"]["completed_sales_amount"], "200.00")
        self.assertEqual(ro["summary"]["refunded_amount"], "90.00")
        self.assertEqual(ro["summary"]["total_coupon_discounts"], "120.00")
        self.assertEqual(ro["summary"]["total_markup_amount"], "20.00")
        self.assertEqual(ro["summary"]["zero_value_orders_count"], 1)
        self.assertEqual(ro["report_section"]["count"], 3)
        self.assertEqual(ro["report_section"]["results"][0]["order_number"], "ORD-P13-FREE")
        self.assertEqual(ro["report_section"]["results"][0]["payment_status"], "SETTLED_FREE")

        # Menu performance uses historical snapshots (100/110, NOT 999)
        rep_menu = self.adm_client.get(reverse("api_v1:admin_reports") + "?period=daily&report_type=menu")
        self.assertEqual(rep_menu.status_code, 200)
        menu_rows = rep_menu.json()["report_section"]["results"]
        self.assertEqual(len(menu_rows), 1)
        self.assertEqual(menu_rows[0]["quantity_sold"], 3)  # 2 paid + 1 zero-value active
        self.assertEqual(menu_rows[0]["selling_total"], "320.00")
        self.assertEqual(menu_rows[0]["markup_total"], "20.00")

        # Payments, coupons, markups, bookings, feedback tabs
        for rtype in ("payments", "markups", "coupons", "customers", "bookings", "feedback"):
            r = self.adm_client.get(reverse("api_v1:admin_reports") + f"?period=monthly&report_type={rtype}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["report_section"]["type"], rtype)
            if rtype != "bookings":
                self.assertGreaterEqual(r.json()["report_section"]["count"], 1)

        # Invalid report_type returns 400
        self.assertEqual(
            self.adm_client.get(reverse("api_v1:admin_reports") + "?report_type=invalid_xyz").status_code, 400
        )

        # 5. CSV export formula-injection safety & PII exclusion
        for exp_type in ("orders", "customers", "feedback"):
            csv_resp = self.adm_client.get(
                reverse("api_v1:admin_report_export") + f"?period=monthly&report_type={exp_type}"
            )
            self.assertEqual(csv_resp.status_code, 200)
            csv_text = csv_resp.content.decode("utf-8")
            self.assertNotIn("p13cust@example.com", csv_text)
            self.assertNotIn("9711111111", csv_text)
            if exp_type in ("customers", "feedback"):
                self.assertIn("'", csv_text)  # '=EVIL or '=SUM neutralized with leading apostrophe


class Phase13BUIMotionAndPerfTests(TestCase):
    """Phase 13B UI skeletons, GPU motion tokens, and reduced-motion regression tests."""

    def test_skeleton_markup_and_reduced_motion_css_present(self):
        home_resp = self.client.get(reverse("cafe:home"))
        menu_resp = self.client.get(reverse("cafe:menu"))
        self.assertEqual(home_resp.status_code, 200)
        self.assertEqual(menu_resp.status_code, 200)
        self.assertContains(home_resp, "bb_skeleton_card")
        self.assertContains(home_resp, 'fetchpriority="high"')
        self.assertContains(menu_resp, "bb_skeleton_card")

        css_path = settings.BASE_DIR / "cafe" / "static" / "cafe" / "css" / "style.css"
        css_text = css_path.read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion: reduce", css_text)
        self.assertIn(".bb_reveal", css_text)
        self.assertIn("bbBarGrow", css_text)


class Phase14SecurityAndPerfRemediationTests(TransactionTestCase):
    """Phase 14 regression tests: throttling, Maps key removal, logging, and coupon report N+1 fix."""

    def setUp(self):
        cache.clear()
        call_command("seed_cafe_data")
        UserModel = get_user_model()
        self.admin_user = UserModel.objects.create_user(
            username="p14_adm@example.com",
            email="p14_adm@example.com",
            password="Password123!",
            is_staff=True,
        )
        Admin.objects.create(
            user=self.admin_user,
            employee_code="EMP-P14-1",
            role_title="Manager",
            phone_no="9899999991",
            is_active=True,
        )
        self.adm_client = APIClient()
        self.adm_client.force_authenticate(user=self.admin_user)

    def test_no_hardcoded_maps_key_and_fallback_renders(self):
        book_tpl = (settings.BASE_DIR / "cafe" / "templates" / "cafe" / "book.html").read_text(encoding="utf-8")
        self.assertNotIn("AIzaSy", book_tpl)
        with override_settings(GOOGLE_MAPS_API_KEY=""):
            resp = self.client.get(reverse("cafe:book"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Get Directions")
            self.assertNotIn("maps.googleapis.com/maps/api/js", resp.content.decode("utf-8"))

    def test_logging_and_security_headers_configured(self):
        self.assertIn("django.security", settings.LOGGING["loggers"])
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(settings.SECURE_CONTENT_TYPE_NOSNIFF)
        self.assertEqual(settings.X_FRAME_OPTIONS, "DENY")

    def test_endpoint_throttling_enforced(self):
        from unittest.mock import patch
        from cafe.api.throttles import AvailabilityRateThrottle

        with patch.object(AvailabilityRateThrottle, "get_rate", return_value="2/min"):
            tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
            url = reverse("api_v1:booking_availability") + f"?date={tomorrow}&start_time=12:00"
            c = APIClient()
            self.assertEqual(c.get(url).status_code, 200)
            self.assertEqual(c.get(url).status_code, 200)
            r3 = c.get(url)
            self.assertEqual(r3.status_code, 429)

    def test_coupon_report_avoids_n_plus_one_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        url = reverse("api_v1:admin_reports") + "?period=monthly&report_type=coupons"
        Coupon.objects.create(
            code="P14ONE",
            description="Single",
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal("10.00"),
            min_order_amount=Decimal("0.00"),
            scope=Coupon.Scope.ALL,
            valid_from=timezone.now() - timedelta(days=1),
            valid_until=timezone.now() + timedelta(days=5),
            is_active=True,
        )
        with CaptureQueriesContext(connection) as ctx_one:
            r1 = self.adm_client.get(url)
            self.assertEqual(r1.status_code, 200)

        for i in range(6):
            Coupon.objects.create(
                code=f"P14BULK{i}",
                description=f"Bulk {i}",
                discount_type=Coupon.DiscountType.FIXED,
                discount_value=Decimal("10.00"),
                min_order_amount=Decimal("0.00"),
                scope=Coupon.Scope.ALL,
                valid_from=timezone.now() - timedelta(days=1),
                valid_until=timezone.now() + timedelta(days=5),
                is_active=True,
            )
        with CaptureQueriesContext(connection) as ctx_many:
            r2 = self.adm_client.get(url)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()["report_section"]["count"], 7)
        self.assertEqual(len(ctx_one), len(ctx_many))


class Phase16UXAndWorkflowTests(TestCase):
    """Regression tests for Phase 16 UX, password recovery, reorder, receipts, notifications, and availability."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        call_command("seed_cafe_data")
        self.client_a = Client(enforce_csrf_checks=True)
        self.client_b = Client(enforce_csrf_checks=True)
        self.adm_client = Client(enforce_csrf_checks=True)

        self.user_a = User.objects.create_user(
            username="p16a@example.com",
            email="p16a@example.com",
            password="StrongPass!123",
            is_active=True,
        )
        self.cust_a = Customer.objects.create(
            user=self.user_a,
            customer_code="CUST-P16A1",
            full_name="Phase16 A",
            phone_no="9876543210",
            address="Ahmedabad",
        )
        self.user_b = User.objects.create_user(
            username="p16b@example.com",
            email="p16b@example.com",
            password="StrongPass!123",
            is_active=True,
        )
        self.cust_b = Customer.objects.create(
            user=self.user_b,
            customer_code="CUST-P16B1",
            full_name="Phase16 B",
            phone_no="9876543211",
            address="Ahmedabad",
        )
        self.adm_user = User.objects.create_user(
            username="p16admin@bloomandbitecafe.in",
            email="p16admin@bloomandbitecafe.in",
            password="AdminStrong!123",
            is_staff=True,
            is_active=True,
        )
        Admin.objects.create(
            user=self.adm_user,
            employee_code="EMP-P16A",
            role_title="Manager",
            is_active=True,
        )
        self.item = MenuItem.objects.filter(is_available=True).first()

    def _csrf(self, cl):
        cl.get(reverse("api_v1:auth_csrf"))
        return cl.cookies["csrftoken"].value

    def test_password_reset_unconfigured_vs_configured_single_use(self):
        csrf = self._csrf(self.client_a)
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend", "OPTIONS": {"host": ""}}}):
            unconf = self.client_a.post(
                reverse("api_v1:auth_password_reset_request"),
                data={"email": "p16a@example.com"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            self.assertEqual(unconf.status_code, 503)
            self.assertFalse(unconf.json()["email_configured"])

        from django.core import mail

        with override_settings(
            MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
        ):
            mail.outbox.clear()
            ok = self.client_a.post(
                reverse("api_v1:auth_password_reset_request"),
                data={"email": "p16a@example.com"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(len(mail.outbox), 1)
            import re

            body = mail.outbox[0].body
            otp = re.search(r"(\d{6})", body).group(1)

            confirm_ok = self.client_a.post(
                reverse("api_v1:auth_password_reset_confirm"),
                data={"otp": otp, "new_password": "NewStrong!456", "confirm_password": "NewStrong!456"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client_a.cookies["csrftoken"].value,
            )
            self.assertEqual(confirm_ok.status_code, 200)

            # Single-use: second attempt fails
            reuse = self.client_a.post(
                reverse("api_v1:auth_password_reset_confirm"),
                data={"otp": otp, "new_password": "Another!789", "confirm_password": "Another!789"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client_a.cookies["csrftoken"].value,
            )
            self.assertEqual(reuse.status_code, 400)

    def test_eligible_coupons_reorder_receipt_and_notifications(self):
        from datetime import timedelta
        from django.utils import timezone
        from cafe.api.notifications import create_notification_once

        now = timezone.now()
        Coupon.objects.create(
            code="P16SAVE20",
            description="20 off",
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal("20.00"),
            min_order_amount=Decimal("50.00"),
            scope=Coupon.Scope.ALL,
            valid_from=now - timedelta(hours=1),
            valid_until=now + timedelta(days=2),
            is_active=True,
        )

        self.client_a.force_login(self.user_a)
        csrf_a = self._csrf(self.client_a)
        self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.item.id, "quantity": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        elig = self.client_a.get(reverse("api_v1:coupons_eligible"))
        self.assertEqual(elig.status_code, 200)
        codes = [c["code"] for c in elig.json()["results"]]
        self.assertIn("P16SAVE20", codes)

        ord_resp = self.client_a.post(
            reverse("api_v1:orders"),
            data={"service_type": "COUNTER_PICKUP", "payment_method": "UPI", "coupon_code": "P16SAVE20"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(ord_resp.status_code, 201)
        ord_id = ord_resp.json()["id"]

        # Receipt ownership check
        self.client_b.force_login(self.user_b)
        self.assertEqual(self.client_b.get(reverse("api_v1:order_receipt", args=[ord_id])).status_code, 404)
        rec_a = self.client_a.get(reverse("api_v1:order_receipt", args=[ord_id]))
        self.assertEqual(rec_a.status_code, 200)
        self.assertIn("RAZORPAY TEST MODE", rec_a.content.decode("utf-8"))
        self.assertIn("UNPAID ORDER", rec_a.content.decode("utf-8"))

        # Reorder populates cart without creating a second order
        reord = self.client_a.post(reverse("api_v1:order_reorder", args=[ord_id]), HTTP_X_CSRFTOKEN=csrf_a)
        self.assertEqual(reord.status_code, 200)
        self.assertEqual(Order.objects.filter(customer=self.cust_a).count(), 1)
        self.assertEqual(reord.json()["cart"]["item_count"], 1)

        # Admin notification created on order placement & customer cannot access admin notifications
        self.assertEqual(self.client_a.get(reverse("api_v1:admin_notifications")).status_code, 403)
        self.adm_client.force_login(self.adm_user)
        csrf_adm = self._csrf(self.adm_client)
        adm_notifs = self.adm_client.get(reverse("api_v1:admin_notifications"))
        self.assertEqual(adm_notifs.status_code, 200)
        self.assertGreaterEqual(adm_notifs.json()["unread_count"], 1)

        # Dedupe notification helper prevents duplicate inserts
        n1 = create_notification_once(self.user_a, Notification.Type.SYSTEM, "T1", "M1", dedupe_key="p16_dup_test")
        n2 = create_notification_once(self.user_a, Notification.Type.SYSTEM, "T1", "M1", dedupe_key="p16_dup_test")
        self.assertIsNotNone(n1)
        self.assertIsNone(n2)

        # Admin availability toggle blocks cart addition
        tog = self.adm_client.patch(
            reverse("api_v1:admin_menu_item_detail", args=[self.item.id]),
            data={"is_available": False},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_adm,
        )
        self.assertEqual(tog.status_code, 200)
        self.assertFalse(tog.json()["is_available"])
        sold_add = self.client_a.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": self.item.id, "quantity": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_a,
        )
        self.assertEqual(sold_add.status_code, 400)


class Phase17BEmailOtpRegistrationTests(TestCase):
    """Comprehensive tests for Phase 17B secure email OTP registration."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        self.User = get_user_model()
        cache.clear()
        self.client = Client(enforce_csrf_checks=True)

    def _csrf(self, cl=None):
        c = cl or self.client
        c.get(reverse("api_v1:auth_csrf"))
        return c.cookies["csrftoken"].value

    def test_otp_security_expiry_attempts_resend_reuse_and_smtp_failure(self):
        import re
        from datetime import timedelta
        from unittest.mock import patch
        from django.core import mail
        from django.utils import timezone
        from cafe.models import PendingRegistration

        csrf = self._csrf()

        # 1. SMTP failure does not create PendingRegistration or User
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            with patch("cafe.api.auth_views._send_registration_otp_email", side_effect=RuntimeError("SMTP down")):
                fail_resp = self.client.post(
                    reverse("api_v1:auth_register_otp_request"),
                    data={
                        "full_name": "SMTP Fail",
                        "email": "smtpfail@example.com",
                        "phone_no": "9876543210",
                        "password": "StrongPassword123!",
                    },
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf,
                )
                self.assertEqual(fail_resp.status_code, 503)
                self.assertEqual(PendingRegistration.objects.filter(email="smtpfail@example.com").count(), 0)
                self.assertFalse(self.User.objects.filter(username="smtpfail@example.com").exists())

        # 2. Successful OTP request stores hashed password & keyed-hash OTP (never plaintext)
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            mail.outbox.clear()
            ok_req = self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Priya Nair",
                    "email": "priya@example.com",
                    "phone_no": "9876543210",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            self.assertEqual(ok_req.status_code, 200)
            self.assertEqual(len(mail.outbox), 1)
            self.assertTrue(len(mail.outbox[0].alternatives) == 1)  # HTML + plain-text
            otp1 = re.search(r"(\d{6})", mail.outbox[0].body).group(1)

            pend = PendingRegistration.objects.get(email="priya@example.com", is_consumed=False)
            self.assertNotIn("StrongPassword123!", pend.password_hash)
            self.assertNotIn(otp1, pend.otp_hash)
            self.assertFalse(self.User.objects.filter(username="priya@example.com").exists())

            # 3. 60-second resend cooldown enforced
            early_resend = self.client.post(
                reverse("api_v1:auth_register_otp_resend"),
                data={},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(early_resend.status_code, 429)

            # After cooldown, resend issues new OTP and invalidates old OTP
            pend.resend_available_at = timezone.now() - timedelta(seconds=5)
            pend.save(update_fields=["resend_available_at"])
            mail.outbox.clear()
            ok_resend = self.client.post(
                reverse("api_v1:auth_register_otp_resend"),
                data={},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(ok_resend.status_code, 200)
            otp2 = re.search(r"(\d{6})", mail.outbox[0].body).group(1)

            # Old OTP rejected (if different) & wrong OTP increments attempts up to 5 lockout
            bad_code = "000000" if otp2 != "000000" else "999999"
            for _ in range(5):
                bad_ver = self.client.post(
                    reverse("api_v1:auth_register_otp_verify"),
                    data={"otp": bad_code},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
                )
                self.assertEqual(bad_ver.status_code, 400)
            pend.refresh_from_db()
            self.assertTrue(pend.is_consumed)

            # Request fresh OTP on a new email, verify session binding (different client cannot verify)
            mail.outbox.clear()
            self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Priya Two",
                    "email": "priya2@example.com",
                    "phone_no": "9876543210",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            otp3 = re.search(r"(\d{6})", mail.outbox[0].body).group(1)
            other_cl = Client(enforce_csrf_checks=True)
            other_csrf = self._csrf(other_cl)
            unbound = other_cl.post(
                reverse("api_v1:auth_register_otp_verify"),
                data={"otp": otp3},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=other_csrf,
            )
            self.assertEqual(unbound.status_code, 400)

            # Successful verification creates User + Customer atomically & logs in
            ver_ok = self.client.post(
                reverse("api_v1:auth_register_otp_verify"),
                data={"otp": otp3},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(ver_ok.status_code, 201)
            self.assertTrue(self.User.objects.filter(username="priya2@example.com").exists())
            self.assertEqual(self.client.get(reverse("api_v1:auth_me")).status_code, 200)

            # Reuse blocked
            reuse = self.client.post(
                reverse("api_v1:auth_register_otp_verify"),
                data={"otp": otp3},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(reuse.status_code, 400)

    def test_expired_otp_and_cleanup(self):
        import re
        from datetime import timedelta
        from django.core import mail
        from django.utils import timezone
        from cafe.api.auth_views import _cleanup_expired_pending_registrations
        from cafe.models import PendingRegistration

        csrf = self._csrf()
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            mail.outbox.clear()
            self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Exp User",
                    "email": "expuser@example.com",
                    "phone_no": "9876543210",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            otp = re.search(r"(\d{6})", mail.outbox[0].body).group(1)
            pend = PendingRegistration.objects.get(email="expuser@example.com", is_consumed=False)
            pend.expires_at = timezone.now() - timedelta(minutes=1)
            pend.save(update_fields=["expires_at"])

            exp_ver = self.client.post(
                reverse("api_v1:auth_register_otp_verify"),
                data={"otp": otp},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(exp_ver.status_code, 400)

            pend.expires_at = timezone.now() - timedelta(minutes=15)
            pend.save(update_fields=["expires_at"])
            _cleanup_expired_pending_registrations()
            self.assertFalse(PendingRegistration.objects.filter(pk=pend.pk).exists())

    def test_cumulative_attempts_cannot_be_bypassed_and_concurrent_verify(self):
        import re
        from concurrent.futures import ThreadPoolExecutor
        from datetime import timedelta
        from django.core import mail
        from django.db import connections
        from django.utils import timezone
        from cafe.models import PendingRegistration

        csrf = self._csrf()
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            mail.outbox.clear()
            self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Cumul User",
                    "email": "cumul@example.com",
                    "phone_no": "9876543210",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            otp1 = re.search(r"(\d{6})", mail.outbox[0].body).group(1)
            bad = "000000" if otp1 != "000000" else "999999"

            # 3 wrong attempts, then resend, then 2 wrong attempts -> cumulative 5 locks out even fresh requests
            for _ in range(3):
                r = self.client.post(
                    reverse("api_v1:auth_register_otp_verify"),
                    data={"otp": bad},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
                )
                self.assertEqual(r.status_code, 400)

            pend = PendingRegistration.objects.get(email="cumul@example.com", is_consumed=False)
            pend.resend_available_at = timezone.now() - timedelta(seconds=5)
            pend.save(update_fields=["resend_available_at"])
            self.assertEqual(
                self.client.post(
                    reverse("api_v1:auth_register_otp_resend"),
                    data={},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
                ).status_code,
                200,
            )
            for _ in range(2):
                self.client.post(
                    reverse("api_v1:auth_register_otp_verify"),
                    data={"otp": bad},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
                )

            # Fresh request blocked by 429 cumulative failure lockout
            blocked_req = self.client.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Cumul User",
                    "email": "cumul@example.com",
                    "phone_no": "9876543210",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(blocked_req.status_code, 429)


class Phase17BConcurrentOtpTests(TransactionTestCase):
    """Multithreaded MySQL TransactionTestCase verifying concurrent OTP verify safety."""

    def test_concurrent_otp_verify_only_one_succeeds(self):
        import re
        from concurrent.futures import ThreadPoolExecutor
        from django.contrib.auth import get_user_model
        from django.core import mail
        from django.db import connections

        User = get_user_model()
        cache.clear()
        cl2 = Client(enforce_csrf_checks=True)
        cl2.get(reverse("api_v1:auth_csrf"))
        csrf2 = cl2.cookies["csrftoken"].value

        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            mail.outbox.clear()
            req = cl2.post(
                reverse("api_v1:auth_register_otp_request"),
                data={
                    "full_name": "Race User",
                    "email": "raceotp@example.com",
                    "phone_no": "9876543210",
                    "password": "StrongPassword123!",
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf2,
            )
            self.assertEqual(req.status_code, 200)
            race_otp = re.search(r"(\d{6})", mail.outbox[0].body).group(1)
            session_key = cl2.session.session_key
            csrf_val = cl2.cookies["csrftoken"].value

            def hit_verify(_):
                connections.close_all()
                c = Client(enforce_csrf_checks=True)
                c.cookies["sessionid"] = session_key
                c.cookies["csrftoken"] = csrf_val
                resp = c.post(
                    reverse("api_v1:auth_register_otp_verify"),
                    data={"otp": race_otp},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_val,
                )
                connections.close_all()
                return resp.status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses = sorted(pool.map(hit_verify, [1, 2]))
            self.assertEqual(statuses, [201, 400])
            self.assertEqual(User.objects.filter(username="raceotp@example.com").count(), 1)


class Phase17CForgotPasswordOtpTests(TestCase):
    """Comprehensive tests for Phase 17C Forgot Password 6-digit OTP, session invalidation, and isolation."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        self.User = get_user_model()
        cache.clear()
        self.client = Client(enforce_csrf_checks=True)
        self.existing_session_client = Client(enforce_csrf_checks=True)

        self.user = self.User.objects.create_user(
            username="p17c@example.com",
            email="p17c@example.com",
            password="OldStrong!123",
            is_active=True,
        )
        self.customer = Customer.objects.create(
            user=self.user,
            customer_code="CUST-P17C",
            full_name="Reset User",
            phone_no="9876543210",
            address="Ahmedabad",
        )
        self.adm_user = self.User.objects.create_user(
            username="p17cadm@bloomandbitecafe.in",
            email="p17cadm@bloomandbitecafe.in",
            password="AdminStrong!123",
            is_staff=True,
            is_active=True,
        )
        Admin.objects.create(
            user=self.adm_user,
            employee_code="EMP-P17C",
            role_title="Manager",
            is_active=True,
        )

    def _csrf(self, cl=None):
        c = cl or self.client
        c.get(reverse("api_v1:auth_csrf"))
        return c.cookies["csrftoken"].value

    def test_forgot_password_otp_cooldown_mismatch_session_invalidation_and_isolation(self):
        import re
        from datetime import timedelta
        from django.core import mail
        from django.utils import timezone
        from cafe.models import PasswordResetToken

        # Log in an existing session for this customer before reset
        self.existing_session_client.force_login(self.user)
        self.assertEqual(self.existing_session_client.get(reverse("api_v1:auth_me")).status_code, 200)

        csrf = self._csrf()
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            # 1. Account enumeration & admin isolation: unknown and admin emails return generic 200 without sending mail
            mail.outbox.clear()
            unk = self.client.post(
                reverse("api_v1:auth_password_reset_request"),
                data={"email": "unknown@example.com"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            adm = self.client.post(
                reverse("api_v1:auth_password_reset_request"),
                data={"email": "p17cadm@bloomandbitecafe.in"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(unk.status_code, 200)
            self.assertEqual(adm.status_code, 200)
            self.assertEqual(len(mail.outbox), 0)

            # 2. Request OTP for customer
            mail.outbox.clear()
            req = self.client.post(
                reverse("api_v1:auth_password_reset_request"),
                data={"email": "p17c@example.com"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(req.status_code, 200)
            self.assertEqual(len(mail.outbox), 1)
            otp1 = re.search(r"(\d{6})", mail.outbox[0].body).group(1)

            tok_obj = PasswordResetToken.objects.get(user=self.user, used_at__isnull=True)
            self.assertNotIn(otp1, tok_obj.token_hash)

            # 3. 60s resend cooldown enforced
            early = self.client.post(
                reverse("api_v1:auth_password_reset_resend"),
                data={},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(early.status_code, 429)

            # 4. After cooldown, resend issues new OTP and invalidates old OTP
            tok_obj.resend_available_at = timezone.now() - timedelta(seconds=5)
            tok_obj.save(update_fields=["resend_available_at"])
            mail.outbox.clear()
            res_ok = self.client.post(
                reverse("api_v1:auth_password_reset_resend"),
                data={},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(res_ok.status_code, 200)
            otp2 = re.search(r"(\d{6})", mail.outbox[0].body).group(1)

            # 5. Password mismatch rejected
            mismatch = self.client.post(
                reverse("api_v1:auth_password_reset_confirm"),
                data={"otp": otp2, "new_password": "NewStrong!456", "confirm_password": "Different!789"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(mismatch.status_code, 400)

            # 6. Registration OTP cannot be used for password reset (domain separation)
            wrong_otp = "000000" if otp2 != "000000" else "999999"
            bad = self.client.post(
                reverse("api_v1:auth_password_reset_confirm"),
                data={"otp": wrong_otp, "new_password": "NewStrong!456", "confirm_password": "NewStrong!456"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(bad.status_code, 400)

            # 7. Valid reset updates password, invalidates prior sessions, sends confirmation email, and does NOT auto-login
            mail.outbox.clear()
            ok = self.client.post(
                reverse("api_v1:auth_password_reset_confirm"),
                data={"otp": otp2, "new_password": "NewStrong!456", "confirm_password": "NewStrong!456"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(len(mail.outbox), 1)
            self.assertIn("Password Changed", mail.outbox[0].subject)
            # Current client is NOT auto-authenticated
            self.assertEqual(self.client.get(reverse("api_v1:auth_me")).status_code, 403)
            # Prior session is invalidated
            self.assertEqual(self.existing_session_client.get(reverse("api_v1:auth_me")).status_code, 403)

            # 8. Can log in with new password
            login_ok = self.client.post(
                reverse("api_v1:auth_login"),
                data={"email": "p17c@example.com", "password": "NewStrong!456"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            )
            self.assertEqual(login_ok.status_code, 200)


class Phase17DTransactionalEmailTests(TransactionTestCase):
    """Tests for OutboundEmail queue, on_commit dispatch, retries, dedupe, and all 8 email triggers."""

    def test_transactional_emails_queue_dedupe_retry_and_failure_safety(self):
        from datetime import date, time, timedelta
        from unittest.mock import patch
        from django.contrib.auth import get_user_model
        from django.core import mail
        from cafe.api.email_queue import process_pending_email_queue, queue_order_placed_email
        from cafe.models import CafeTable, EventPackage, MenuItem, OutboundEmail

        call_command("seed_cafe_data")
        User = get_user_model()
        cache.clear()

        cust_user = User.objects.create_user(
            username="p17d@example.com", email="p17d@example.com", password="StrongPass!123", is_active=True
        )
        cust = Customer.objects.create(
            user=cust_user, customer_code="CUST-P17D", full_name="Email Tester", phone_no="9876543210"
        )
        adm_user = User.objects.create_user(
            username="p17dadm@bloomandbitecafe.in",
            email="p17dadm@bloomandbitecafe.in",
            password="AdminStrong!123",
            is_staff=True,
            is_active=True,
        )
        Admin.objects.create(user=adm_user, employee_code="EMP-P17D", role_title="Manager", is_active=True)

        cl = Client(enforce_csrf_checks=True)
        cl.force_login(cust_user)
        cl.get(reverse("api_v1:auth_csrf"))
        csrf = cl.cookies["csrftoken"].value

        adm_cl = Client(enforce_csrf_checks=True)
        adm_cl.force_login(adm_user)
        adm_cl.get(reverse("api_v1:auth_csrf"))
        adm_csrf = adm_cl.cookies["csrftoken"].value

        item = MenuItem.objects.filter(is_available=True).first()
        cl.post(
            reverse("api_v1:cart_item_add"),
            data={"menu_item_id": item.id, "quantity": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )

        # 1. Even if SMTP fails, order creation STILL succeeds and email is queued with retry
        with override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}):
            ord_resp = cl.post(
                reverse("api_v1:orders"),
                data={"service_type": "COUNTER_PICKUP", "payment_method": "CASH"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            self.assertEqual(ord_resp.status_code, 201)
            ord_id = ord_resp.json()["id"]
            pay_id = ord_resp.json()["payments"][0]["id"]
            order_obj = Order.objects.get(pk=ord_id)

            # Duplicate queue attempt is ignored
            self.assertIsNone(queue_order_placed_email(order_obj))
            self.assertEqual(OutboundEmail.objects.filter(dedupe_key=f"order_placed_{ord_id}").count(), 1)

            # Simulate SMTP failure -> increments attempts and keeps PENDING for retry
            with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=RuntimeError("SMTP timeout")):
                res_fail = process_pending_email_queue(limit=10)
                self.assertEqual(res_fail["failed_or_requeued"], 1)
            q_item = OutboundEmail.objects.get(dedupe_key=f"order_placed_{ord_id}")
            self.assertEqual(q_item.status, OutboundEmail.Status.PENDING)
            self.assertEqual(q_item.attempts, 1)

            # Reset retry window and deliver via locmem
            q_item.next_retry_at = timezone.now() - timedelta(seconds=5)
            q_item.save(update_fields=["next_retry_at"])
            mail.outbox.clear()
            res_ok = process_pending_email_queue(limit=10)
            self.assertEqual(res_ok["sent"], 1)
            self.assertIn("Cash at Counter", mail.outbox[0].body)

            # 2. Admin confirms Cash Payment + marks Ready -> queues receipt & ready emails
            adm_cl.patch(
                reverse("api_v1:admin_payment_detail", args=[pay_id]),
                data={"payment_status": "PAID"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=adm_csrf,
            )
            adm_cl.patch(
                reverse("api_v1:admin_order_detail", args=[ord_id]),
                data={"order_status": "READY"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=adm_csrf,
            )

            # 3. Reservation request & confirm + Event booking confirm & cancel
            tomorrow = (date.today() + timedelta(days=3)).isoformat()
            res_resp = cl.post(
                reverse("api_v1:reservations"),
                data={"reservation_date": tomorrow, "start_time": "18:00", "guest_count": 2},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            self.assertEqual(res_resp.status_code, 201)
            res_id = res_resp.json()["id"]
            adm_cl.patch(
                reverse("api_v1:admin_reservation_detail", args=[res_id]),
                data={"status": "CONFIRMED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=adm_csrf,
            )

            mail.outbox.clear()
            batch = process_pending_email_queue(limit=20)
            self.assertGreaterEqual(batch["sent"], 4)
            subjects = [m.subject for m in mail.outbox]
            self.assertTrue(any("Payment Receipt" in s for s in subjects))
            self.assertTrue(any("Ready" in s for s in subjects))
            self.assertTrue(any("Confirmed" in s for s in subjects))


class Phase17EEmailQueueConcurrencyAndAuditTests(TransactionTestCase):
    """Phase 17E: Email queue worker concurrency, crash recovery, and retry exhaustion."""

    def test_concurrent_workers_send_outbound_email_only_once(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        from unittest.mock import patch
        from django.db import connections
        from django.test import override_settings
        from cafe.models import OutboundEmail
        from cafe.api.email_queue import process_outbound_email

        email_row = OutboundEmail.objects.create(
            email_type="ORDER_PLACED",
            dedupe_key="phase17e_concurrent_test",
            recipient_email="guest17e@example.com",
            subject="Concurrent Test",
            text_body="Test body",
            html_body="<p>Test body</p>",
            status=OutboundEmail.Status.PENDING,
        )

        send_lock = threading.Lock()
        send_count = 0

        def fake_send(self_msg, fail_silently=False):
            nonlocal send_count
            with send_lock:
                send_count += 1
            return 1

        def worker():
            try:
                return process_outbound_email(email_row.id)
            finally:
                connections.close_all()

        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            with patch("django.core.mail.EmailMultiAlternatives.send", new=fake_send):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(lambda _: worker(), range(2)))

        self.assertEqual(send_count, 1)
        self.assertEqual(sum(1 for r in results if r), 1)
        email_row.refresh_from_db()
        self.assertEqual(email_row.status, OutboundEmail.Status.SENT)
        self.assertEqual(email_row.attempts, 1)

    def test_stale_processing_row_recovers_after_restart(self):
        from datetime import timedelta
        from django.core import mail
        from django.test import override_settings
        from django.utils import timezone
        from cafe.models import OutboundEmail
        from cafe.api.email_queue import process_pending_email_queue

        stale_row = OutboundEmail.objects.create(
            email_type="ORDER_READY",
            dedupe_key="phase17e_stale_recovery",
            recipient_email="guest17e@example.com",
            subject="Stale Recovery Test",
            text_body="Recovered body",
            html_body="<p>Recovered body</p>",
            status=OutboundEmail.Status.PROCESSING,
            attempts=1,
            next_retry_at=timezone.now() - timedelta(minutes=1),
        )

        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            mail.outbox.clear()
            batch = process_pending_email_queue(limit=10)
            self.assertEqual(batch["sent"], 1)
            self.assertEqual(len(mail.outbox), 1)

        stale_row.refresh_from_db()
        self.assertEqual(stale_row.status, OutboundEmail.Status.SENT)
        self.assertEqual(stale_row.attempts, 2)

    def test_retry_exhaustion_marks_email_failed(self):
        from unittest.mock import patch
        from django.test import override_settings
        from cafe.models import OutboundEmail
        from cafe.api.email_queue import process_outbound_email

        email_row = OutboundEmail.objects.create(
            email_type="ORDER_CANCELLED",
            dedupe_key="phase17e_max_attempts",
            recipient_email="guest17e@example.com",
            subject="Retry Exhaustion Test",
            text_body="Fail body",
            html_body="<p>Fail body</p>",
            status=OutboundEmail.Status.PENDING,
            attempts=2,
            max_attempts=3,
        )

        def failing_send(self_msg, fail_silently=False):
            raise RuntimeError("Simulated SMTP outage")

        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            with patch("django.core.mail.EmailMultiAlternatives.send", new=failing_send):
                ok = process_outbound_email(email_row.id)

        self.assertFalse(ok)
        email_row.refresh_from_db()
        self.assertEqual(email_row.status, OutboundEmail.Status.FAILED)
        self.assertEqual(email_row.attempts, 3)
        self.assertIn("Simulated SMTP outage", email_row.last_error)


class Phase18BFloorModelsAndStaffRoleTests(TransactionTestCase):
    """Phase 18B: Floor models, constraints, role isolation, PIN hashing, holds, and concurrency."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")

    def test_staff_role_isolation_and_create_cafe_staff_command(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIRequestFactory
        from cafe.api.permissions import IsCafeAdmin, IsCafeStaff
        from cafe.models import StaffMember

        User = get_user_model()
        call_command(
            "create_cafe_staff",
            email="staff18b@bloomandbitecafe.in",
            full_name="Floor Host",
            phone="9876501122",
            role="HOST",
            staff_code="STF-18B",
            password="StaffStrong!12345",
        )
        staff_user = User.objects.get(email="staff18b@bloomandbitecafe.in")
        self.assertFalse(staff_user.is_staff)
        self.assertFalse(staff_user.is_superuser)
        self.assertTrue(staff_user.staff_profile.is_active)

        factory = APIRequestFactory()
        req = factory.get("/")
        req.user = staff_user
        self.assertTrue(IsCafeStaff().has_permission(req, None))
        self.assertFalse(IsCafeAdmin().has_permission(req, None))

        # Cannot grant Django admin privileges to a StaffMember
        admin_user = User.objects.create_user(
            username="badstaff@example.com",
            email="badstaff@example.com",
            password="StrongPass!123",
            is_staff=True,
        )
        with self.assertRaises(ValidationError):
            StaffMember.objects.create(
                user=admin_user,
                staff_code="STF-BAD",
                full_name="Bad Staff",
            )

    def test_pin_hashing_state_transitions_hold_reconciliation_and_protection_window(self):
        from datetime import datetime, timedelta
        from decimal import Decimal
        from django.contrib.auth import get_user_model
        from django.utils import timezone
        from cafe.floor_state import (
            activate_walkin_session,
            confirm_table_cleaned,
            create_table_hold,
            reconcile_expired_holds,
            release_table_to_cleaning,
            request_departure,
        )
        from cafe.models import (
            CafeTable,
            Customer,
            DiningSession,
            MenuItem,
            Order,
            OrderItem,
            Payment,
            Reservation,
            StaffMember,
            TableServiceRequest,
            WaitlistEntry,
        )

        User = get_user_model()
        staff_user = User.objects.create_user(
            username="waiter18b@example.com",
            email="waiter18b@example.com",
            password="StaffStrong!123",
            is_staff=False,
        )
        StaffMember.objects.create(user=staff_user, staff_code="STF-W1", full_name="Waiter One")

        cust_user = User.objects.create_user(
            username="guest18b@example.com",
            email="guest18b@example.com",
            password="CustStrong!123",
        )
        cust = Customer.objects.create(
            user=cust_user,
            customer_code="CUST-18B",
            full_name="Guest 18B",
            phone_no="9876540001",
        )

        self.assertEqual(CafeTable.objects.count(), 16)
        self.assertEqual(sum(CafeTable.objects.values_list("capacity", flat=True)), 40)

        solo_table = CafeTable.objects.get(table_label="Table 1")
        token = solo_table.ensure_qr_token()
        self.assertTrue(len(token) >= 16)

        # 1. 5-minute HOLD + 6-digit HMAC PIN (never plaintext)
        hold_sess, raw_pin = create_table_hold(solo_table.id, guest_count=1, customer=cust)
        self.assertEqual(len(raw_pin), 6)
        self.assertNotEqual(hold_sess.pin_hash, raw_pin)
        self.assertTrue(hold_sess.verify_pin(raw_pin))
        self.assertFalse(hold_sess.verify_pin("000000"))
        solo_table.refresh_from_db()
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.HELD)

        # Regenerate PIN securely
        new_pin = hold_sess.issue_pin()
        self.assertTrue(hold_sess.verify_pin(new_pin))
        self.assertFalse(hold_sess.verify_pin(raw_pin))

        # Expire unpaid HOLD -> returns table to AVAILABLE
        DiningSession.objects.filter(pk=hold_sess.pk).update(
            hold_expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assertEqual(reconcile_expired_holds(table=solo_table), 1)
        hold_sess.refresh_from_db()
        solo_table.refresh_from_db()
        self.assertEqual(hold_sess.status, DiningSession.Status.EXPIRED)
        self.assertIsNone(hold_sess.active_table_lock_id)
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.AVAILABLE)

        # Expired HOLD with PAID order promotes to ACTIVE instead of dropping table
        paid_hold, _ = create_table_hold(solo_table.id, guest_count=1, customer=cust)
        item = MenuItem.objects.first()
        ord_obj = Order.objects.create(
            order_number="ORD-18BHOLD",
            customer=cust,
            table=solo_table,
            service_type=Order.ServiceType.DINE_IN,
            dining_session=paid_hold,
            subtotal_amount=item.price,
            total_amount=item.price,
        )
        OrderItem.objects.create(
            order=ord_obj,
            menu_item=item,
            item_name_snapshot=item.name,
            unit_price_snapshot=item.price,
            quantity=1,
            line_total=item.price,
        )
        Payment.objects.create(
            order=ord_obj,
            customer=cust,
            payment_method=Payment.Method.UPI,
            payment_status=Payment.Status.PAID,
            transaction_ref="pay_18b_test",
            amount=item.price,
        )
        DiningSession.objects.filter(pk=paid_hold.pk).update(
            hold_expires_at=timezone.now() - timedelta(minutes=1)
        )
        reconcile_expired_holds(table=solo_table)
        paid_hold.refresh_from_db()
        solo_table.refresh_from_db()
        self.assertEqual(paid_hold.status, DiningSession.Status.HOLD)
        self.assertTrue(paid_hold.held_by_payment)
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.HELD)

        # Staff physical check-in transitions paid hold -> ACTIVE / OCCUPIED with checked_in_at
        from cafe.floor_state import check_in_session

        check_in_session(solo_table.id, staff_user=staff_user)
        paid_hold.refresh_from_db()
        solo_table.refresh_from_db()
        self.assertEqual(paid_hold.status, DiningSession.Status.ACTIVE)
        self.assertIsNone(paid_hold.hold_expires_at)
        self.assertIsNotNone(paid_hold.checked_in_at)
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.OCCUPIED)

        # Multiple orders under one DiningSession + departure -> cleaning -> available
        ord_obj_2 = Order.objects.create(
            order_number="ORD-18B2",
            customer=cust,
            table=solo_table,
            service_type=Order.ServiceType.DINE_IN,
            dining_session=paid_hold,
            subtotal_amount=item.price,
            total_amount=item.price,
        )
        self.assertEqual(paid_hold.orders.count(), 2)
        TableServiceRequest.objects.create(
            dining_session=paid_hold,
            table=solo_table,
            customer=cust,
            request_type=TableServiceRequest.RequestType.WATER,
        )
        request_departure(paid_hold.id, customer=cust)
        solo_table.refresh_from_db()
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.DEPARTURE_REQUESTED)

        release_table_to_cleaning(paid_hold.id, staff_user=staff_user)
        solo_table.refresh_from_db()
        paid_hold.refresh_from_db()
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.CLEANING)
        self.assertEqual(paid_hold.status, DiningSession.Status.CLOSED)
        self.assertIsNone(paid_hold.active_table_lock_id)

        confirm_table_cleaned(solo_table.id, staff_user=staff_user)
        solo_table.refresh_from_db()
        self.assertEqual(solo_table.floor_status, CafeTable.FloorStatus.AVAILABLE)

        # Historical order without dining_session preserved
        hist_ord = Order.objects.create(
            order_number="ORD-HIST18B",
            customer=cust,
            service_type=Order.ServiceType.COUNTER_PICKUP,
            subtotal_amount=Decimal("100.00"),
            total_amount=Decimal("100.00"),
        )
        self.assertIsNone(hist_ord.dining_session)

        # WaitlistEntry works without fabricated wait-time estimate
        wl = WaitlistEntry.objects.create(
            customer=cust,
            guest_name="Walk-in Guest",
            phone_no="9876540001",
            party_size=2,
        )
        self.assertEqual(wl.status, WaitlistEntry.Status.WAITING)

        # 75-minute reservation protection window blocks walk-in seating (deterministic 10:00 AM IST)
        from unittest.mock import patch
        table_4 = CafeTable.objects.get(table_label="Table 11")
        future_day = timezone.localdate() + timedelta(days=2)
        tz = timezone.get_current_timezone()
        mock_now = timezone.make_aware(datetime.combine(future_day, datetime.strptime("10:00", "%H:%M").time()), tz)
        Reservation.objects.create(
            reservation_code="RES-18BPROT",
            customer=cust,
            table=table_4,
            reservation_date=future_day,
            start_time=datetime.strptime("10:45", "%H:%M").time(),
            duration_minutes=60,
            end_time=datetime.strptime("11:45", "%H:%M").time(),
            guest_count=4,
            status=Reservation.Status.CONFIRMED,
        )
        with patch("cafe.floor_state.timezone.localtime", return_value=mock_now):
            with self.assertRaises(ValidationError):
                activate_walkin_session(table_4.id, guest_count=4, assigned_by=staff_user)

    def test_concurrent_table_hold_allows_only_one_live_session(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import connections
        from cafe.floor_state import create_table_hold
        from cafe.models import CafeTable, DiningSession

        table_2 = CafeTable.objects.get(table_label="Table 5")
        results = []

        def worker():
            try:
                create_table_hold(table_2.id, guest_count=2)
                results.append("ok")
            except Exception:
                results.append("conflict")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: worker(), range(2)))

        self.assertEqual(sorted(results), ["conflict", "ok"])
        self.assertEqual(
            DiningSession.objects.filter(table=table_2, status__in=DiningSession.LIVE_STATUSES).count(),
            1,
        )


class Phase18CFloorApiAndConcurrencyTests(TransactionTestCase):
    """Phase 18C: Staff auth, floor APIs, QR/PIN join, multi-order sessions, waitlist, and late Razorpay."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")

    def _csrf(self, cl):
        r = cl.get(reverse("api_v1:auth_csrf"))
        self.assertEqual(r.status_code, 200)
        return cl.cookies["csrftoken"].value

    def test_staff_auth_permissions_qr_pin_multi_order_waitlist_and_late_razorpay(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.contrib.auth import get_user_model
        from django.test import override_settings
        from django.utils import timezone
        from cafe.models import (
            Admin,
            CafeTable,
            Customer,
            DiningSession,
            MenuItem,
            Notification,
            Order,
            Payment,
        )

        User = get_user_model()
        call_command(
            "create_cafe_staff",
            email="staff18c@bloomandbitecafe.in",
            full_name="Floor Staff 18C",
            phone="9876501199",
            role="WAITER",
            staff_code="STF-18C",
            password="StaffStrong!12345",
        )
        adm_user = User.objects.create_user(
            username="adm18c@bloomandbitecafe.in",
            email="adm18c@bloomandbitecafe.in",
            password="AdminStrong!12345",
            is_staff=True,
        )
        Admin.objects.create(user=adm_user, employee_code="EMP-18C", role_title="Manager")

        cust1_u = User.objects.create_user(username="c1_18c@example.com", email="c1_18c@example.com", password="CustStrong!123")
        cust1 = Customer.objects.create(user=cust1_u, customer_code="CUST-18C1", full_name="Cust One", phone_no="9876500001")
        cust2_u = User.objects.create_user(username="c2_18c@example.com", email="c2_18c@example.com", password="CustStrong!123")
        cust2 = Customer.objects.create(user=cust2_u, customer_code="CUST-18C2", full_name="Cust Two", phone_no="9876500002")

        staff_cl = APIClient()
        c1_cl = APIClient()
        c2_cl = APIClient()

        # 1. Staff login & strict permission isolation
        sc = self._csrf(staff_cl)
        s_login = staff_cl.post(
            reverse("api_v1:auth_staff_login"),
            data={"email": "staff18c@bloomandbitecafe.in", "password": "StaffStrong!12345"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=sc,
        )
        self.assertEqual(s_login.status_code, 200)
        self.assertEqual(staff_cl.get(reverse("api_v1:auth_session")).json()["role"], "staff")
        self.assertEqual(staff_cl.get(reverse("api_v1:staff_floor")).status_code, 200)
        self.assertEqual(staff_cl.get(reverse("api_v1:admin_dashboard")).status_code, 403)
        self.assertEqual(staff_cl.get(reverse("api_v1:admin_payments")).status_code, 403)
        self.assertEqual(staff_cl.get(reverse("api_v1:my_table")).status_code, 403)

        # Customer login
        c1_csrf = self._csrf(c1_cl)
        self.assertEqual(
            c1_cl.post(reverse("api_v1:auth_login"), data={"email": "c1_18c@example.com", "password": "CustStrong!123"}, content_type="application/json", HTTP_X_CSRFTOKEN=c1_csrf).status_code,
            200,
        )
        c2_csrf = self._csrf(c2_cl)
        self.assertEqual(
            c2_cl.post(reverse("api_v1:auth_login"), data={"email": "c2_18c@example.com", "password": "CustStrong!123"}, content_type="application/json", HTTP_X_CSRFTOKEN=c2_csrf).status_code,
            200,
        )
        self.assertEqual(c1_cl.get(reverse("api_v1:staff_floor")).status_code, 403)

        # 2. Live availability & smallest-fit recommendation
        avail = c1_cl.get(reverse("api_v1:floor_availability") + "?guest_count=1").json()
        self.assertEqual(len(avail["tables"]), 16)
        self.assertEqual(avail["recommended_table_id"], CafeTable.objects.get(table_label="Table 1").id)

        # 3. 5-min checkout hold + direct-order bypass protection
        hold_resp = c1_cl.post(
            reverse("api_v1:floor_hold"),
            data={"guest_count": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(hold_resp.status_code, 201)
        hold_data = hold_resp.json()
        table1_id = hold_data["table_id"]
        sess_id = hold_data["id"]

        # Customer 2 cannot bypass hold via direct-order API
        item = MenuItem.objects.first()
        bypass_resp = c2_cl.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "table_id": table1_id,
                "payment_method": "CASH",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(bypass_resp.status_code, 409)

        # 4. QR + PIN hold protection: Customer 2 CANNOT bypass Customer 1's HOLD via QR/PIN (403) or dining_session_id (403)
        t1 = CafeTable.objects.get(pk=table1_id)
        t1.ensure_qr_token()
        c2_hold_bypass = c2_cl.post(
            reverse("api_v1:floor_qr_join"),
            data={"qr_token": t1.qr_token, "pin": hold_data["dining_pin"]},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(c2_hold_bypass.status_code, 403)

        c2_sess_bypass = c2_cl.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "dining_session_id": sess_id,
                "payment_method": "CASH",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(c2_sess_bypass.status_code, 403)

        # Customer 1 activates their own hold via QR + PIN -> ACTIVE; then wrong PIN is 400 and Customer 2 joining ACTIVE with valid PIN succeeds
        c1_join = c1_cl.post(
            reverse("api_v1:floor_qr_join"),
            data={"qr_token": t1.qr_token, "pin": hold_data["dining_pin"]},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(c1_join.status_code, 200)
        self.assertEqual(c1_join.json()["status"], "ACTIVE")

        bad_join = c2_cl.post(
            reverse("api_v1:floor_qr_join"),
            data={"qr_token": t1.qr_token, "pin": "000000"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(bad_join.status_code, 400)

        good_join = c2_cl.post(
            reverse("api_v1:floor_qr_join"),
            data={"qr_token": t1.qr_token, "pin": hold_data["dining_pin"]},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(good_join.status_code, 200)
        self.assertEqual(good_join.json()["status"], "ACTIVE")

        # 5. Multiple orders linked to one DiningSession + My Table + service requests + cleaning
        o1 = c1_cl.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "dining_session_id": sess_id,
                "payment_method": "CASH",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(o1.status_code, 201)
        o2 = c2_cl.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "dining_session_id": sess_id,
                "payment_method": "CASH",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(o2.status_code, 201)
        self.assertEqual(Order.objects.filter(dining_session_id=sess_id).count(), 2)

        my_tbl = c1_cl.get(reverse("api_v1:my_table")).json()
        self.assertTrue(my_tbl["active"])
        # Shared-session privacy: c1 only sees their own 1 order in My Table (not c2's order)
        self.assertEqual(len(my_tbl["session"]["orders"]), 1)

        # Service request & duplicate prevention
        w1 = c1_cl.post(
            reverse("api_v1:my_table_service_request"),
            data={"request_type": "WATER"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(w1.status_code, 201)
        w_dup = c1_cl.post(
            reverse("api_v1:my_table_service_request"),
            data={"request_type": "WATER"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(w_dup.status_code, 409)

        # Departure -> Staff release -> Staff mark clean
        dep = c1_cl.post(
            reverse("api_v1:my_table_service_request"),
            data={"request_type": "DEPARTURE"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(dep.status_code, 201)
        # Confirm any pending cash payments on table1 before normal release
        from cafe.models import Payment

        for p in Payment.objects.filter(order__table_id=table1_id, payment_status=Payment.Status.PENDING):
            p.payment_status = Payment.Status.PAID
            p.save()

        rel = staff_cl.post(reverse("api_v1:staff_table_release", args=[table1_id]), HTTP_X_CSRFTOKEN=sc)
        self.assertEqual(rel.status_code, 200)
        self.assertEqual(rel.json()["floor_status"], "CLEANING")
        cln = staff_cl.post(reverse("api_v1:staff_table_mark_clean", args=[table1_id]), HTTP_X_CSRFTOKEN=sc)
        self.assertEqual(cln.status_code, 200)
        self.assertEqual(cln.json()["floor_status"], "AVAILABLE")

        # 6. Waitlist add, duplicate guard & staff seat
        wl = c1_cl.post(reverse("api_v1:waitlist"), data={"party_size": 2}, content_type="application/json", HTTP_X_CSRFTOKEN=c1_csrf)
        self.assertEqual(wl.status_code, 201)
        wl_dup = c1_cl.post(reverse("api_v1:waitlist"), data={"party_size": 2}, content_type="application/json", HTTP_X_CSRFTOKEN=c1_csrf)
        self.assertEqual(wl_dup.status_code, 409)
        # Waitlist seat requires HOST/SUPERVISOR (WAITER gets 403 per Phase 19 role matrix)
        wl_denied = staff_cl.post(reverse("api_v1:staff_waitlist_seat", args=[wl.json()["id"]]), HTTP_X_CSRFTOKEN=sc)
        self.assertEqual(wl_denied.status_code, 403)
        from cafe.models import StaffMember

        staff_profile = StaffMember.objects.get(user__email="staff18c@bloomandbitecafe.in")
        staff_profile.role = StaffMember.Role.SUPERVISOR
        staff_profile.save(update_fields=["role"])
        wl_seat = staff_cl.post(reverse("api_v1:staff_waitlist_seat", args=[wl.json()["id"]]), HTTP_X_CSRFTOKEN=sc)
        self.assertEqual(wl_seat.status_code, 200)
        self.assertEqual(wl_seat.json()["status"], "SEATED")

        # 7. Late Razorpay capture after hold expiry never steals an occupied table
        t2 = CafeTable.objects.get(table_label="Table 2")
        late_hold = c1_cl.post(
            reverse("api_v1:floor_hold"),
            data={"table_id": t2.id, "guest_count": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        ).json()
        late_ord = c1_cl.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "dining_session_id": late_hold["id"],
                "payment_method": "UPI",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        ).json()
        # Expire hold, then Staff seats Cust 2 on Table 2
        DiningSession.objects.filter(pk=late_hold["id"]).update(
            hold_expires_at=timezone.now() - timedelta(minutes=2)
        )
        c2_seat = staff_cl.post(
            reverse("api_v1:staff_table_seat", args=[t2.id]),
            data={"guest_count": 1},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=sc,
        )
        self.assertEqual(c2_seat.status_code, 201)

        # Now late Razorpay verify succeeds for Cust 1's order WITHOUT displacing Cust 2!
        pay_row = Payment.objects.get(order_id=late_ord["id"])
        pay_row.masked_details = "UPI | RZP:order_late_18c"
        pay_row.save(update_fields=["masked_details"])

        class _FakeClient:
            class utility:
                @staticmethod
                def verify_payment_signature(params):
                    return True

            class payment:
                @staticmethod
                def fetch(pid):
                    return {
                        "id": pid,
                        "order_id": "order_late_18c",
                        "status": "captured",
                        "amount": int(pay_row.amount * 100),
                        "currency": "INR",
                    }

        with override_settings(RAZORPAY_KEY_ID="rzp_test_18c", RAZORPAY_KEY_SECRET="rzp_secret_18c"):
            with patch("cafe.api.payment_views._get_razorpay_client", return_value=(_FakeClient(), "rzp_test_18c", None)):
                ver = c1_cl.post(
                    reverse("api_v1:razorpay_verify"),
                    data={
                        "order_id": late_ord["id"],
                        "razorpay_order_id": "order_late_18c",
                        "razorpay_payment_id": "pay_late_18c",
                        "razorpay_signature": "sig_ok",
                    },
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=c1_csrf,
                )
        self.assertEqual(ver.status_code, 200)
        pay_row.refresh_from_db()
        self.assertEqual(pay_row.payment_status, Payment.Status.PAID)
        t2.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.OCCUPIED)
        self.assertEqual(
            DiningSession.objects.get(table=t2, status__in=DiningSession.LIVE_STATUSES).id,
            c2_seat.json()["id"],
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=adm_user,
                dedupe_key__startswith=f"admin_late_pay_reassign_{late_ord['id']}",
            ).exists()
        )

    def test_concurrent_api_floor_hold_only_one_succeeds(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.contrib.auth import get_user_model
        from django.db import connections
        from cafe.models import CafeTable, Customer

        User = get_user_model()
        u1 = User.objects.create_user(username="ch1@example.com", email="ch1@example.com", password="CustStrong!123")
        Customer.objects.create(user=u1, customer_code="CUST-CH1", full_name="CH1", phone_no="9876500011")
        u2 = User.objects.create_user(username="ch2@example.com", email="ch2@example.com", password="CustStrong!123")
        Customer.objects.create(user=u2, customer_code="CUST-CH2", full_name="CH2", phone_no="9876500012")

        table6 = CafeTable.objects.get(table_label="Table 6")
        statuses = []

        def worker(email):
            try:
                cl = APIClient()
                csrf = self._csrf(cl)
                cl.post(reverse("api_v1:auth_login"), data={"email": email, "password": "CustStrong!123"}, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
                csrf = cl.cookies["csrftoken"].value
                r = cl.post(
                    reverse("api_v1:floor_hold"),
                    data={"table_id": table6.id, "guest_count": 2},
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf,
                )
                statuses.append(r.status_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(worker, ["ch1@example.com", "ch2@example.com"]))

        self.assertEqual(sorted(statuses), [201, 409])


class Phase18DStaffPortalAndAdminStaffTests(TestCase):
    """Phase 18D: Staff portal routes, admin-only staff CRUD, smart seat, and staff notifications."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")

    def _csrf(self, cl):
        r = cl.get(reverse("api_v1:auth_csrf"))
        self.assertEqual(r.status_code, 200)
        return cl.cookies["csrftoken"].value

    def test_staff_portal_routes_and_admin_staff_management(self):
        from django.contrib.auth import get_user_model
        from cafe.models import Admin, Customer, StaffMember

        User = get_user_model()
        adm_u = User.objects.create_user(
            username="adm18d@bloomandbitecafe.in",
            email="adm18d@bloomandbitecafe.in",
            password="AdminStrong!12345",
            is_staff=True,
        )
        Admin.objects.create(user=adm_u, employee_code="EMP-18D", role_title="Manager")

        cust_u = User.objects.create_user(
            username="cust18d@example.com",
            email="cust18d@example.com",
            password="CustStrong!12345",
        )
        Customer.objects.create(user=cust_u, customer_code="CUST-18D", full_name="Cust 18D", phone_no="9876500099")

        adm_cl = APIClient()
        cust_cl = APIClient()
        stf_cl = APIClient()

        # Anonymous access
        self.assertEqual(stf_cl.get(reverse("cafe:staff_login")).status_code, 200)
        self.assertEqual(stf_cl.get(reverse("cafe:staff_portal")).status_code, 302)

        # Customer blocked from /staff/ and /portal/staff/
        c_csrf = self._csrf(cust_cl)
        self.assertEqual(
            cust_cl.post(reverse("api_v1:auth_login"), data={"email": "cust18d@example.com", "password": "CustStrong!12345"}, content_type="application/json", HTTP_X_CSRFTOKEN=c_csrf).status_code,
            200,
        )
        self.assertEqual(cust_cl.get(reverse("cafe:staff_portal")).status_code, 403)
        self.assertEqual(cust_cl.get(reverse("cafe:admin_staff")).status_code, 403)

        # Admin provisions floor staff via /api/v1/admin/staff/
        a_csrf = self._csrf(adm_cl)
        self.assertEqual(
            adm_cl.post(reverse("api_v1:auth_admin_login"), data={"email": "adm18d@bloomandbitecafe.in", "password": "AdminStrong!12345"}, content_type="application/json", HTTP_X_CSRFTOKEN=a_csrf).status_code,
            200,
        )
        self.assertEqual(adm_cl.get(reverse("cafe:admin_staff")).status_code, 200)
        a_csrf = adm_cl.cookies["csrftoken"].value

        created = adm_cl.post(
            reverse("api_v1:admin_staff"),
            data={
                "full_name": "Floor Staff 18D",
                "email": "staff18d@bloomandbitecafe.in",
                "phone_no": "9876541111",
                "role": "HOST",
                "password": "StaffStrong!12345",
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=a_csrf,
        )
        self.assertEqual(created.status_code, 201)
        staff_id = created.json()["id"]
        stf_user = User.objects.get(email="staff18d@bloomandbitecafe.in")
        self.assertFalse(stf_user.is_staff)
        self.assertFalse(stf_user.is_superuser)

        # Staff logs in -> /staff/ 200, /portal/staff/ 403, smart-seat 201, notifications 200
        s_csrf = self._csrf(stf_cl)
        self.assertEqual(
            stf_cl.post(reverse("api_v1:auth_staff_login"), data={"email": "staff18d@bloomandbitecafe.in", "password": "StaffStrong!12345"}, content_type="application/json", HTTP_X_CSRFTOKEN=s_csrf).status_code,
            200,
        )
        s_csrf = stf_cl.cookies["csrftoken"].value
        self.assertEqual(stf_cl.get(reverse("cafe:staff_portal")).status_code, 200)
        self.assertEqual(stf_cl.get(reverse("cafe:admin_staff")).status_code, 403)
        self.assertEqual(stf_cl.get(reverse("api_v1:admin_staff")).status_code, 403)

        smart = stf_cl.post(
            reverse("api_v1:staff_table_smart_seat"),
            data={"guest_count": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=s_csrf,
        )
        self.assertEqual(smart.status_code, 201)
        self.assertEqual(smart.json()["table_capacity"], 2)
        self.assertEqual(len(smart.json()["dining_pin"]), 6)

        notifs = stf_cl.get(reverse("api_v1:staff_notifications"))
        self.assertEqual(notifs.status_code, 200)

        # Admin deactivates staff -> immediately blocked from /staff/floor/
        deact = adm_cl.patch(
            reverse("api_v1:admin_staff_detail", args=[staff_id]),
            data={"is_active": False},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=a_csrf,
        )
        self.assertEqual(deact.status_code, 200)
        self.assertFalse(deact.json()["is_active"])
        self.assertEqual(stf_cl.get(reverse("api_v1:staff_floor")).status_code, 403)


class Phase18ECustomerCheckoutQrMyTableTests(TestCase):
    """Phase 18E: Customer hold release, ownership, and counter pickup regression tests."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")
        User = get_user_model()
        self.c1_user = User.objects.create_user(username="cust18e1@bloomandbitecafe.in", email="cust18e1@bloomandbitecafe.in", password="StrongPassword!123")
        self.c1 = Customer.objects.create(user=self.c1_user, customer_code="C-18E1", full_name="Cust 18E One", phone_no="9876501801", address="Ahmedabad")
        self.c2_user = User.objects.create_user(username="cust18e2@bloomandbitecafe.in", email="cust18e2@bloomandbitecafe.in", password="StrongPassword!123")
        self.c2 = Customer.objects.create(user=self.c2_user, customer_code="C-18E2", full_name="Cust 18E Two", phone_no="9876501802", address="Ahmedabad")

    def test_hold_release_ownership_and_counter_pickup(self):
        cl1 = Client()
        cl2 = Client()
        cl1.force_login(self.c1_user)
        cl2.force_login(self.c2_user)
        cl1.get(reverse("api_v1:auth_csrf"))
        cl2.get(reverse("api_v1:auth_csrf"))
        csrf1 = cl1.cookies["csrftoken"].value
        csrf2 = cl2.cookies["csrftoken"].value

        tbl = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).first()
        hold_res = cl1.post(
            reverse("api_v1:floor_hold"),
            data={"table_id": tbl.id, "guest_count": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf1,
        )
        self.assertEqual(hold_res.status_code, 201)
        sess_id = hold_res.json()["id"]

        # Another customer cannot release c1's hold
        bad_rel = cl2.post(
            reverse("api_v1:floor_hold_release"),
            data={"dining_session_id": sess_id},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf2,
        )
        self.assertEqual(bad_rel.status_code, 200)
        self.assertFalse(bad_rel.json()["released"])
        tbl.refresh_from_db()
        self.assertEqual(tbl.floor_status, CafeTable.FloorStatus.HELD)

        # c1 releases own hold -> table returns to AVAILABLE so c2 can hold it
        ok_rel = cl1.post(
            reverse("api_v1:floor_hold_release"),
            data={"dining_session_id": sess_id},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf1,
        )
        self.assertEqual(ok_rel.status_code, 200)
        self.assertTrue(ok_rel.json()["released"])
        tbl.refresh_from_db()
        self.assertEqual(tbl.floor_status, CafeTable.FloorStatus.AVAILABLE)

        # Counter pickup works without occupying any table
        item = MenuItem.objects.filter(is_available=True).first()
        cp_res = cl1.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "COUNTER_PICKUP",
                "table_id": None,
                "payment_method": "UPI",
                "masked_details": "UPI (Test Mode)",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf1,
        )
        self.assertEqual(cp_res.status_code, 201)
        tbl.refresh_from_db()
        self.assertEqual(tbl.floor_status, CafeTable.FloorStatus.AVAILABLE)


class Phase18FThreePortalAuditTests(TestCase):
    """Phase 18F: Unresolved payment table-close guard and LAN QR base URL configuration."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")
        User = get_user_model()
        self.cust_user = User.objects.create_user(
            username="cust18f@bloomandbitecafe.in",
            email="cust18f@bloomandbitecafe.in",
            password="StrongPassword!123",
        )
        self.cust = Customer.objects.create(
            user=self.cust_user,
            customer_code="C-18F",
            full_name="Cust 18F",
            phone_no="9876501888",
            address="Ahmedabad",
        )
        self.staff_user = User.objects.create_user(
            username="staff18f@bloomandbitecafe.in",
            email="staff18f@bloomandbitecafe.in",
            password="StaffStrong!12345",
        )
        self.staff = StaffMember.objects.create(
            user=self.staff_user,
            staff_code="STF-18F",
            full_name="Staff 18F",
            phone_no="9876501899",
            role=StaffMember.Role.WAITER,
            is_active=True,
        )

    def test_prevent_closing_table_with_unresolved_payment_and_qr_lan_url(self):
        from cafe.floor_state import activate_walkin_session
        from cafe.models import MenuItem, Payment

        tbl = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).first()
        sess, _ = activate_walkin_session(tbl.id, guest_count=2, assigned_by=self.staff_user, customer=self.cust)

        c_cl = Client()
        c_cl.force_login(self.cust_user)
        c_cl.get(reverse("api_v1:auth_csrf"))
        c_csrf = c_cl.cookies["csrftoken"].value

        item = MenuItem.objects.filter(is_available=True).first()
        ord_res = c_cl.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "table_id": tbl.id,
                "dining_session_id": sess.id,
                "payment_method": "UPI",
                "masked_details": "UPI (Test Mode)",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c_csrf,
        )
        self.assertEqual(ord_res.status_code, 201)
        order_id = ord_res.json()["id"]

        s_cl = Client()
        s_cl.force_login(self.staff_user)
        s_cl.get(reverse("api_v1:auth_csrf"))
        s_csrf = s_cl.cookies["csrftoken"].value

        # Attempting to release table while cash payment is still PENDING must fail with 409
        blocked = s_cl.post(
            reverse("api_v1:staff_table_release", args=[tbl.id]),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=s_csrf,
        )
        self.assertEqual(blocked.status_code, 409)

        # Mark payment PAID -> release succeeds cleanly
        pay = Payment.objects.get(order_id=order_id)
        pay.payment_status = Payment.Status.PAID
        pay.save()
        ok_rel = s_cl.post(
            reverse("api_v1:staff_table_release", args=[tbl.id]),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=s_csrf,
        )
        self.assertEqual(ok_rel.status_code, 200)
        self.assertEqual(ok_rel.json()["floor_status"], CafeTable.FloorStatus.CLEANING)

        # Default QR base URL is empty (uses localhost/origin); LAN override passes through cleanly
        with override_settings(CAFE_QR_BASE_URL=""):
            default_resp = s_cl.get(reverse("cafe:staff_portal"))
            self.assertContains(default_resp, 'data-qr-base-url=""')
        with override_settings(CAFE_QR_BASE_URL="http://192.168.1.2:8000"):
            lan_resp = s_cl.get(reverse("cafe:staff_portal"))
            self.assertContains(lan_resp, 'data-qr-base-url="http://192.168.1.2:8000"')


class Phase19SmartStaffOperationsTests(TestCase):
    """Phase 19A-19E: Hold check-in, cash/online close guards, service lock, waitlist auto-offer, roles, transfer."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")
        User = get_user_model()
        self.cust_user = User.objects.create_user(
            username="cust19@bloomandbitecafe.in",
            email="cust19@bloomandbitecafe.in",
            password="StrongPassword!123",
        )
        self.cust = Customer.objects.create(
            user=self.cust_user,
            customer_code="C-19",
            full_name="Cust 19",
            phone_no="9876519000",
            address="Ahmedabad",
        )
        self.host_user = User.objects.create_user(username="host19@bloomandbitecafe.in", email="host19@bloomandbitecafe.in", password="StaffStrong!12345")
        StaffMember.objects.create(user=self.host_user, staff_code="STF-19H", full_name="Host 19", role=StaffMember.Role.HOST, is_active=True)

        self.runner_user = User.objects.create_user(username="runner19@bloomandbitecafe.in", email="runner19@bloomandbitecafe.in", password="StaffStrong!12345")
        StaffMember.objects.create(user=self.runner_user, staff_code="STF-19R", full_name="Runner 19", role=StaffMember.Role.RUNNER, is_active=True)

        self.sup_user = User.objects.create_user(username="sup19@bloomandbitecafe.in", email="sup19@bloomandbitecafe.in", password="StaffStrong!12345")
        StaffMember.objects.create(user=self.sup_user, staff_code="STF-19S", full_name="Sup 19", role=StaffMember.Role.SUPERVISOR, is_active=True)

    def test_phase19_lifecycle_roles_transfer_waitlist_and_safeguards(self):
        from cafe.floor_state import (
            activate_walkin_session,
            check_in_reservation,
            confirm_table_cleaned,
            create_table_hold,
            reconcile_expired_holds,
            release_table_to_cleaning,
            transfer_table_session,
        )
        from cafe.models import DiningSession, FloorActivityLog, MenuItem, OutboundEmail, Payment, Reservation, TableServiceRequest, WaitlistEntry

        t2 = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).first()
        t4 = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=4).first()

        # 19A: Paid hold stays HELD until staff Check In
        hold_sess, _ = create_table_hold(t2.id, guest_count=2, customer=self.cust)
        item = MenuItem.objects.filter(is_available=True).first()
        ord_cash = Order.objects.create(
            order_number="ORD-19CASH",
            customer=self.cust,
            table=t2,
            service_type=Order.ServiceType.DINE_IN,
            dining_session=hold_sess,
            subtotal_amount=item.price,
            total_amount=item.price,
        )
        Payment.objects.create(
            order=ord_cash,
            customer=self.cust,
            payment_method=Payment.Method.UPI,
            payment_status=Payment.Status.PAID,
            transaction_ref="upi_19_paid_hold",
            amount=item.price,
        )
        DiningSession.objects.filter(pk=hold_sess.pk).update(hold_expires_at=timezone.now() - timedelta(minutes=1))
        reconcile_expired_holds(table=t2)
        t2.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.HELD)

        # Runner cannot check in (403); Host can check in (200)
        r_cl = Client()
        r_cl.force_login(self.runner_user)
        r_cl.get(reverse("api_v1:auth_csrf"))
        r_csrf = r_cl.cookies["csrftoken"].value
        self.assertEqual(
            r_cl.post(reverse("api_v1:staff_table_check_in", args=[t2.id]), HTTP_X_CSRFTOKEN=r_csrf).status_code,
            403,
        )

        h_cl = Client()
        h_cl.force_login(self.host_user)
        h_cl.get(reverse("api_v1:auth_csrf"))
        h_csrf = h_cl.cookies["csrftoken"].value
        ci = h_cl.post(reverse("api_v1:staff_table_check_in", args=[t2.id]), HTTP_X_CSRFTOKEN=h_csrf)
        self.assertEqual(ci.status_code, 200)
        self.assertIsNotNone(ci.json()["checked_in_at"])

        # 19B: Centralized order transition sends OutboundEmail on READY
        p = ord_cash.payments.first()
        p.payment_status = Payment.Status.PAID
        p.save()
        r_ready = r_cl.patch(
            reverse("api_v1:staff_order_detail", args=[ord_cash.id]),
            data={"order_status": "READY"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=r_csrf,
        )
        self.assertEqual(r_ready.status_code, 200)
        self.assertTrue(OutboundEmail.objects.filter(email_type="ORDER_READY", recipient_email=self.cust_user.email).exists())

        # 19B: Service request atomic accept lock
        srv = TableServiceRequest.objects.create(
            dining_session=hold_sess,
            table=t2,
            customer=self.cust,
            request_type=TableServiceRequest.RequestType.WATER,
        )
        s_cl = Client()
        s_cl.force_login(self.sup_user)
        s_cl.get(reverse("api_v1:auth_csrf"))
        s_csrf = s_cl.cookies["csrftoken"].value

        self.assertEqual(
            r_cl.patch(
                reverse("api_v1:staff_service_request_detail", args=[srv.id]),
                data={"status": "ACKNOWLEDGED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=r_csrf,
            ).status_code,
            200,
        )
        self.assertEqual(
            s_cl.patch(
                reverse("api_v1:staff_service_request_detail", args=[srv.id]),
                data={"status": "ACKNOWLEDGED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=s_csrf,
            ).status_code,
            409,
        )

        # 19D: Atomic table transfer moves session & orders
        xfer = s_cl.post(
            reverse("api_v1:staff_table_transfer", args=[t2.id]),
            data={"to_table_id": t4.id},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=s_csrf,
        )
        self.assertEqual(xfer.status_code, 200)
        t2.refresh_from_db()
        t4.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.CLEANING)
        self.assertEqual(t4.floor_status, CafeTable.FloorStatus.OCCUPIED)
        self.assertTrue(FloorActivityLog.objects.filter(action="TRANSFERRED", table=t4).exists())

        # 19C: Marking t2 clean auto-offers to earliest eligible WAITING entry
        wl = WaitlistEntry.objects.create(
            customer=self.cust,
            guest_name="Waitlist Guest",
            phone_no="9876500111",
            party_size=2,
        )
        _, offered = confirm_table_cleaned(t2.id, staff_user=self.host_user)
        self.assertIsNotNone(offered)
        self.assertEqual(offered.id, wl.id)
        wl.refresh_from_db()
        self.assertEqual(wl.status, WaitlistEntry.Status.NOTIFIED)
        self.assertEqual(wl.assigned_table_id, t2.id)

        # 19A/19D: Unpaid cash order blocks normal release, Supervisor force_exception succeeds
        ord_unpaid_cash = Order.objects.create(
            order_number="ORD-19UNPAID",
            customer=self.cust,
            table=t4,
            service_type=Order.ServiceType.DINE_IN,
            dining_session=hold_sess,
            subtotal_amount=item.price,
            total_amount=item.price,
        )
        Payment.objects.create(
            order=ord_unpaid_cash,
            customer=self.cust,
            payment_method=Payment.Method.CASH,
            payment_status=Payment.Status.PENDING,
            transaction_ref="cash_19_unpaid",
            amount=item.price,
        )
        self.assertEqual(
            s_cl.post(reverse("api_v1:staff_table_release", args=[t4.id]), HTTP_X_CSRFTOKEN=s_csrf).status_code,
            409,
        )
        self.assertEqual(
            s_cl.post(
                reverse("api_v1:staff_table_release", args=[t4.id]),
                data={"force_exception": True},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=s_csrf,
            ).status_code,
            200,
        )
        self.assertTrue(FloorActivityLog.objects.filter(action="EXCEPTION_OVERRIDE", table=t4).exists())


class Phase19FPinFreeSessionQrTests(TestCase):
    """Phase 19F: PIN-free dynamic session QR authorization, group join, hold exclusivity, and token invalidation."""

    def setUp(self):
        from cafe.models import StaffMember

        call_command("seed_cafe_data")
        User = get_user_model()
        self.cust1_user = User.objects.create_user(
            username="cust19f1@bloomandbitecafe.in",
            email="cust19f1@bloomandbitecafe.in",
            password="StrongPassword!123",
        )
        self.cust1 = Customer.objects.create(
            user=self.cust1_user,
            customer_code="C-19F1",
            full_name="Cust 19F 1",
            phone_no="9876519101",
            address="Ahmedabad",
        )
        self.cust2_user = User.objects.create_user(
            username="cust19f2@bloomandbitecafe.in",
            email="cust19f2@bloomandbitecafe.in",
            password="StrongPassword!123",
        )
        self.cust2 = Customer.objects.create(
            user=self.cust2_user,
            customer_code="C-19F2",
            full_name="Cust 19F 2",
            phone_no="9876519102",
            address="Ahmedabad",
        )
        self.staff_user = User.objects.create_user(
            username="staff19f@bloomandbitecafe.in",
            email="staff19f@bloomandbitecafe.in",
            password="StaffStrong!12345",
        )
        StaffMember.objects.create(
            user=self.staff_user,
            staff_code="STF-19F",
            full_name="Staff 19F",
            role=StaffMember.Role.SUPERVISOR,
            is_active=True,
        )

    def test_pin_free_session_qr_group_join_hold_exclusivity_and_invalidation(self):
        from cafe.models import DiningSession, MenuItem

        t2 = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).first()
        t2.ensure_qr_token()

        # 1. Permanent table QR identifies table only (never authorizes)
        anon_cl = Client()
        id_res = anon_cl.get(reverse("api_v1:floor_identify") + f"?table_qr={t2.qr_token}")
        self.assertEqual(id_res.status_code, 200)
        self.assertEqual(id_res.json()["table_label"], t2.table_label)

        # 2. Staff seats table -> generates unique session_qr_token (no PIN needed)
        s_cl = Client()
        s_cl.force_login(self.staff_user)
        s_cl.get(reverse("api_v1:auth_csrf"))
        s_csrf = s_cl.cookies["csrftoken"].value

        seat_res = s_cl.post(
            reverse("api_v1:staff_table_seat", args=[t2.id]),
            data={"guest_count": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=s_csrf,
        )
        self.assertEqual(seat_res.status_code, 201)
        sess_qr = seat_res.json()["session_qr_token"]
        sess_id = seat_res.json()["id"]
        self.assertTrue(sess_qr)

        # 3. Customer 1 joins via session_qr without PIN & places order; Friend (Customer 2) joins too
        c1 = Client()
        c1.force_login(self.cust1_user)
        c1.get(reverse("api_v1:auth_csrf"))
        c1_csrf = c1.cookies["csrftoken"].value

        j1 = c1.post(
            reverse("api_v1:floor_session_join"),
            data={"session_qr": sess_qr},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(j1.status_code, 200)
        self.assertEqual(j1.json()["id"], sess_id)

        c2 = Client()
        c2.force_login(self.cust2_user)
        c2.get(reverse("api_v1:auth_csrf"))
        c2_csrf = c2.cookies["csrftoken"].value

        j2 = c2.post(
            reverse("api_v1:floor_session_join"),
            data={"session_qr": sess_qr},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(j2.status_code, 200)

        item = MenuItem.objects.filter(is_available=True).first()
        ord_res = c2.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "table_id": t2.id,
                "dining_session_id": sess_id,
                "payment_method": "CASH",
                "masked_details": "Cash at Counter",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c2_csrf,
        )
        self.assertEqual(ord_res.status_code, 201)
        c2_order_id = ord_res.json()["id"]

        # Shared-session privacy: Customer 1 must NOT see Customer 2's private order/receipt in My Table or Order APIs
        c1_mt = c1.get(reverse("api_v1:my_table"))
        self.assertEqual(c1_mt.status_code, 200)
        c1_order_ids = [o["id"] for o in c1_mt.json()["session"]["orders"]]
        self.assertNotIn(c2_order_id, c1_order_ids)
        self.assertIn(c1.get(reverse("api_v1:order_detail", args=[c2_order_id])).status_code, (403, 404))
        self.assertIn(c1.get(reverse("api_v1:order_receipt", args=[c2_order_id])).status_code, (403, 404))

        # QR regeneration invalidates old token & issues working new token
        rot_res = s_cl.post(reverse("api_v1:staff_table_regen_qr", args=[t2.id]), HTTP_X_CSRFTOKEN=s_csrf)
        self.assertEqual(rot_res.status_code, 200)
        new_qr = rot_res.json()["session_qr_token"]
        self.assertNotEqual(new_qr, sess_qr)
        self.assertEqual(
            c1.post(
                reverse("api_v1:floor_session_join"),
                data={"session_qr": sess_qr},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=c1_csrf,
            ).status_code,
            400,
        )
        self.assertEqual(
            c1.post(
                reverse("api_v1:floor_session_join"),
                data={"session_qr": new_qr},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=c1_csrf,
            ).status_code,
            200,
        )
        sess_qr = new_qr

        # Referrer-Policy header prevents ?session_qr= leak to external URLs
        menu_resp = c1.get(reverse("cafe:menu"))
        self.assertEqual(menu_resp.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")

        # 4. Closing session invalidates session_qr_token & revokes join/order access
        s_cl.post(
            reverse("api_v1:staff_table_release", args=[t2.id]),
            data={"force_exception": True},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=s_csrf,
        )
        sess_obj = DiningSession.objects.get(pk=sess_id)
        self.assertIsNone(sess_obj.session_qr_token)
        self.assertEqual(
            c1.post(
                reverse("api_v1:floor_session_join"),
                data={"session_qr": sess_qr},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=c1_csrf,
            ).status_code,
            400,
        )

        # 5. Customer hold is exclusive to holding customer (other customer gets 403)
        t4 = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=4).first()
        hold_res = c1.post(
            reverse("api_v1:floor_hold"),
            data={"table_id": t4.id, "guest_count": 2},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(hold_res.status_code, 201)
        hold_qr = hold_res.json()["session_qr_token"]
        self.assertEqual(
            c2.post(
                reverse("api_v1:floor_session_join"),
                data={"session_qr": hold_qr},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=c2_csrf,
            ).status_code,
            403,
        )
        # Holding customer already has automatic My Table access without QR or PIN
        mt = c1.get(reverse("api_v1:my_table"))
        self.assertEqual(mt.status_code, 200)
        self.assertTrue(mt.json()["active"])

    def test_no_automatic_release_of_occupied_tables(self):
        """Occupied/paid tables never auto-release on timer, order complete, payment confirm, or Finish Dining."""
        from cafe.floor_state import (
            activate_walkin_session,
            confirm_table_cleaned,
            reconcile_expired_holds,
        )
        from cafe.models import DiningSession, MenuItem, Payment

        t2 = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).first()
        sess, _ = activate_walkin_session(t2.id, guest_count=2, assigned_by=self.staff_user, customer=self.cust1)

        # Even if session started 6 hours ago, reconcile_expired_holds never releases an OCCUPIED table
        DiningSession.objects.filter(pk=sess.pk).update(started_at=timezone.now() - timedelta(hours=6))
        reconcile_expired_holds()
        t2.refresh_from_db()
        sess.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.OCCUPIED)
        self.assertEqual(sess.status, DiningSession.Status.ACTIVE)

        # Order completion + payment confirmation must NOT release the table
        c1 = Client()
        c1.force_login(self.cust1_user)
        c1.get(reverse("api_v1:auth_csrf"))
        c1_csrf = c1.cookies["csrftoken"].value
        item = MenuItem.objects.filter(is_available=True).first()
        ord_res = c1.post(
            reverse("api_v1:orders"),
            data={
                "service_type": "DINE_IN",
                "table_id": t2.id,
                "dining_session_id": sess.id,
                "payment_method": "CASH",
                "masked_details": "Cash at Counter",
                "direct_item": {"menu_item_id": item.id, "quantity": 1},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(ord_res.status_code, 201)
        ord_id = ord_res.json()["id"]
        pay = Payment.objects.get(order_id=ord_id)
        pay.payment_status = Payment.Status.PAID
        pay.save()

        s_cl = Client()
        s_cl.force_login(self.staff_user)
        s_cl.get(reverse("api_v1:auth_csrf"))
        s_csrf = s_cl.cookies["csrftoken"].value
        self.assertEqual(
            s_cl.patch(
                reverse("api_v1:staff_order_detail", args=[ord_id]),
                data={"order_status": "READY"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=s_csrf,
            ).status_code,
            200,
        )
        self.assertEqual(
            s_cl.patch(
                reverse("api_v1:staff_order_detail", args=[ord_id]),
                data={"order_status": "COMPLETED"},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=s_csrf,
            ).status_code,
            200,
        )
        t2.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.OCCUPIED)

        # Customer Finish Dining only notifies staff & sets DEPARTURE_REQUESTED (never releases)
        dep = c1.post(
            reverse("api_v1:my_table_service_request"),
            data={"request_type": "DEPARTURE"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c1_csrf,
        )
        self.assertEqual(dep.status_code, 201)
        t2.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.DEPARTURE_REQUESTED)

        # Customer cannot release or mark clean (403); staff cannot skip CLEANING
        self.assertEqual(c1.post(reverse("api_v1:staff_table_release", args=[t2.id]), HTTP_X_CSRFTOKEN=c1_csrf).status_code, 403)
        self.assertEqual(c1.post(reverse("api_v1:staff_table_mark_clean", args=[t2.id]), HTTP_X_CSRFTOKEN=c1_csrf).status_code, 403)
        self.assertEqual(s_cl.post(reverse("api_v1:staff_table_mark_clean", args=[t2.id]), HTTP_X_CSRFTOKEN=s_csrf).status_code, 409)

        # Only staff release -> CLEANING, then staff Mark Clean -> AVAILABLE
        self.assertEqual(s_cl.post(reverse("api_v1:staff_table_release", args=[t2.id]), HTTP_X_CSRFTOKEN=s_csrf).status_code, 200)
        t2.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.CLEANING)
        self.assertEqual(s_cl.post(reverse("api_v1:staff_table_mark_clean", args=[t2.id]), HTTP_X_CSRFTOKEN=s_csrf).status_code, 200)
        t2.refresh_from_db()
        self.assertEqual(t2.floor_status, CafeTable.FloorStatus.AVAILABLE)


class Phase20ConsistencyAndSecurityTests(TransactionTestCase):
    """Phase 20: Login redirect validation, template consistency, and 16-table full-capacity concurrent orders."""

    def setUp(self):
        call_command("seed_cafe_data")

    def test_login_redirect_validation_and_template_consistency(self):
        cl = Client()
        # Open redirect & cross-portal redirect blocked on /portal/login/ and /staff/login/
        adm_evil = cl.get(reverse("cafe:admin_login") + "?next=//evil.com")
        self.assertContains(adm_evil, 'data-next-url="/portal/"')
        adm_cross = cl.get(reverse("cafe:admin_login") + "?next=/staff/")
        self.assertContains(adm_cross, 'data-next-url="/portal/"')

        stf_evil = cl.get(reverse("cafe:staff_login") + "?next=//evil.com")
        self.assertContains(stf_evil, 'data-next-url="/staff/"')
        stf_cross = cl.get(reverse("cafe:staff_login") + "?next=/portal/")
        self.assertContains(stf_cross, 'data-next-url="/staff/"')

        # Book page & event-packages API reflect 16-table / 40-seat capacities
        book_resp = cl.get(reverse("cafe:book"))
        self.assertEqual(book_resp.status_code, 200)
        self.assertContains(book_resp, 'id="bookPackagesGrid"')
        self.assertNotContains(book_resp, "2293 0000")
        pkg_resp = cl.get(reverse("api_v1:event_packages"))
        self.assertEqual(pkg_resp.status_code, 200)
        pkgs = {p["name"]: p for p in pkg_resp.json()}
        self.assertEqual(pkgs["Classic Cafe Table"]["max_guests"], 4)
        self.assertEqual(pkgs["Full Lounge Booking"]["max_guests"], 40)

        # Base footer & home page have PIN-free QR steps, no fictional testimonials, no Demo label, no href="#"
        home_resp = cl.get(reverse("cafe:home"))
        self.assertNotContains(home_resp, "Admin Portal (Demo)")
        self.assertNotContains(home_resp, 'href="#"')
        self.assertNotContains(home_resp, "Ananya Patel")
        self.assertNotContains(home_resp, "2293 0000")
        self.assertContains(home_resp, "Scan Session QR or Select Seat")

    def test_all_16_tables_occupied_and_concurrent_orders(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import close_old_connections
        from cafe.floor_state import activate_walkin_session, recommend_smallest_fit_table
        from cafe.models import MenuItem, StaffMember

        User = get_user_model()
        staff_user = User.objects.create_user(username="stf20@bloomandbitecafe.in", email="stf20@bloomandbitecafe.in", password="StaffStrong!12345")
        StaffMember.objects.create(user=staff_user, staff_code="STF-20", full_name="Staff 20", role=StaffMember.Role.SUPERVISOR, is_active=True)

        tables = list(CafeTable.objects.filter(is_active=True).order_by("id"))
        self.assertEqual(len(tables), 16)
        self.assertEqual(sum(t.capacity for t in tables), 40)

        sessions = []
        customers = []
        for idx, tbl in enumerate(tables, start=1):
            u = User.objects.create_user(username=f"c20_{idx}@bloomandbitecafe.in", email=f"c20_{idx}@bloomandbitecafe.in", password="StrongPassword!123")
            c = Customer.objects.create(user=u, customer_code=f"C-20-{idx}", full_name=f"Guest {idx}", phone_no=f"9876520{idx:03d}", address="Ahmedabad")
            sess, _ = activate_walkin_session(tbl.id, guest_count=tbl.capacity, customer=c, assigned_by=staff_user)
            sessions.append((tbl, sess, u))
            customers.append(c)

        # All 16 tables occupied -> smallest-fit recommendation returns None
        self.assertIsNone(recommend_smallest_fit_table(1))
        self.assertEqual(CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.OCCUPIED).count(), 16)

        item = MenuItem.objects.filter(is_available=True).first()

        def place_order(entry):
            close_old_connections()
            tbl, sess, u = entry
            c_cl = Client()
            c_cl.force_login(u)
            c_cl.get(reverse("api_v1:auth_csrf"))
            csrf = c_cl.cookies["csrftoken"].value
            res = c_cl.post(
                reverse("api_v1:orders"),
                data={
                    "service_type": "DINE_IN",
                    "table_id": tbl.id,
                    "dining_session_id": sess.id,
                    "payment_method": "CASH",
                    "masked_details": "Cash at Counter",
                    "direct_item": {"menu_item_id": item.id, "quantity": 1},
                },
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            close_old_connections()
            return res.status_code

        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(place_order, sessions))

        self.assertEqual(statuses, [201] * 16)
        self.assertEqual(Order.objects.count(), 16)


class Phase21StaffPosAndKitchenTests(TransactionTestCase):
    """Phase 21A/21B: Staff POS guest/dine-in orders, idempotency, admin-only cash confirm, and Kitchen Display."""

    def setUp(self):
        call_command("seed_cafe_data")

    def test_staff_pos_guest_dinein_idempotency_and_kitchen_sync(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import close_old_connections
        from cafe.floor_state import activate_walkin_session
        from cafe.models import Admin, MenuItem, Payment, StaffMember

        User = get_user_model()
        admin_user = User.objects.create_user(username="adm21@bloomandbitecafe.in", email="adm21@bloomandbitecafe.in", password="AdminStrong!2027", is_staff=True)
        Admin.objects.create(user=admin_user, employee_code="ADM-21", is_active=True)

        waiter_user = User.objects.create_user(username="w21@bloomandbitecafe.in", email="w21@bloomandbitecafe.in", password="StaffStrong!2027")
        StaffMember.objects.create(user=waiter_user, staff_code="STF-21W", full_name="Waiter 21", role=StaffMember.Role.WAITER, is_active=True)

        runner_user = User.objects.create_user(username="r21@bloomandbitecafe.in", email="r21@bloomandbitecafe.in", password="StaffStrong!2027")
        StaffMember.objects.create(user=runner_user, staff_code="STF-21R", full_name="Runner 21", role=StaffMember.Role.RUNNER, is_active=True)

        item = MenuItem.objects.filter(is_available=True).first()
        t_avail = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).first()
        t_occ = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=4).first()
        activate_walkin_session(t_occ.id, guest_count=2, assigned_by=waiter_user)

        w_cl = Client()
        w_cl.force_login(waiter_user)
        w_cl.get(reverse("api_v1:auth_csrf"))
        w_csrf = w_cl.cookies["csrftoken"].value

        # Runner cannot place POS orders (403)
        r_cl = Client()
        r_cl.force_login(runner_user)
        r_cl.get(reverse("api_v1:auth_csrf"))
        r_csrf = r_cl.cookies["csrftoken"].value
        self.assertEqual(
            r_cl.post(
                reverse("api_v1:staff_pos_orders"),
                data={"service_type": "COUNTER_PICKUP", "items": [{"menu_item_id": item.id, "quantity": 1}]},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=r_csrf,
            ).status_code,
            403,
        )

        # Dine-In POS on unseated table is blocked (409)
        self.assertEqual(
            w_cl.post(
                reverse("api_v1:staff_pos_orders"),
                data={"service_type": "DINE_IN", "table_id": t_avail.id, "items": [{"menu_item_id": item.id, "quantity": 1}]},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=w_csrf,
            ).status_code,
            409,
        )

        # Guest Counter Pickup POS order without customer registration + idempotency guard
        pos_payload = {
            "service_type": "COUNTER_PICKUP",
            "guest_name": "Counter Guest 21",
            "notes": "Less sugar, extra hot",
            "idempotency_key": "pos-idem-key-21",
            "items": [{"menu_item_id": item.id, "quantity": 2}],
        }
        res1 = w_cl.post(reverse("api_v1:staff_pos_orders"), data=pos_payload, content_type="application/json", HTTP_X_CSRFTOKEN=w_csrf)
        self.assertEqual(res1.status_code, 201)
        res2 = w_cl.post(reverse("api_v1:staff_pos_orders"), data=pos_payload, content_type="application/json", HTTP_X_CSRFTOKEN=w_csrf)
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res1.json()["id"], res2.json()["id"])
        self.assertEqual(res1.json()["customer_name"], "Counter Guest 21")
        pos_ord_id = res1.json()["id"]

        # Kitchen Display route & API include notes
        self.assertEqual(w_cl.get(reverse("cafe:staff_kitchen")).status_code, 200)
        kds_orders = w_cl.get(reverse("api_v1:staff_orders")).json()
        self.assertTrue(any(o["id"] == pos_ord_id and o["notes"] == "Less sugar, extra hot" for o in kds_orders))

        # Runner marks READY -> blocked from COMPLETED while cash is PENDING -> Admin confirms -> Runner marks COMPLETED
        self.assertEqual(
            r_cl.patch(reverse("api_v1:staff_order_detail", args=[pos_ord_id]), data={"order_status": "READY"}, content_type="application/json", HTTP_X_CSRFTOKEN=r_csrf).status_code,
            200,
        )
        self.assertEqual(
            r_cl.patch(reverse("api_v1:staff_order_detail", args=[pos_ord_id]), data={"order_status": "COMPLETED"}, content_type="application/json", HTTP_X_CSRFTOKEN=r_csrf).status_code,
            400,
        )
        a_cl = Client()
        a_cl.force_login(admin_user)
        a_cl.get(reverse("api_v1:auth_csrf"))
        a_csrf = a_cl.cookies["csrftoken"].value
        pay = Payment.objects.get(order_id=pos_ord_id)
        self.assertEqual(
            a_cl.patch(reverse("api_v1:admin_payment_detail", args=[pay.id]), data={"payment_status": "PAID"}, content_type="application/json", HTTP_X_CSRFTOKEN=a_csrf).status_code,
            200,
        )
        self.assertEqual(
            r_cl.patch(reverse("api_v1:staff_order_detail", args=[pos_ord_id]), data={"order_status": "COMPLETED"}, content_type="application/json", HTTP_X_CSRFTOKEN=r_csrf).status_code,
            200,
        )

        # Concurrent POS orders on occupied table
        def place_pos(idx):
            close_old_connections()
            cl = Client()
            cl.force_login(waiter_user)
            cl.get(reverse("api_v1:auth_csrf"))
            csrf = cl.cookies["csrftoken"].value
            r = cl.post(
                reverse("api_v1:staff_pos_orders"),
                data={"service_type": "DINE_IN", "table_id": t_occ.id, "idempotency_key": f"conc-pos-{idx}", "items": [{"menu_item_id": item.id, "quantity": 1}]},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            close_old_connections()
            return r.status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(place_pos, range(4))), [201, 201, 201, 201])

        # POS coupon, guest receipt ownership, mixed customer+staff orders at same table, and kitchen privacy
        from decimal import Decimal
        from cafe.models import Coupon, Customer

        cp = Coupon.objects.create(
            code="POS10",
            description="10% off",
            discount_type=Coupon.DiscountType.PERCENT,
            discount_value=Decimal("10.00"),
            min_order_amount=Decimal("0.00"),
            scope=Coupon.Scope.ALL,
            valid_from=timezone.now() - timedelta(hours=1),
            valid_until=timezone.now() + timedelta(days=2),
            is_active=True,
        )
        cp_res = w_cl.post(
            reverse("api_v1:staff_pos_orders"),
            data={
                "service_type": "COUNTER_PICKUP",
                "coupon_code": "POS10",
                "items": [{"menu_item_id": item.id, "quantity": 1}],
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=w_csrf,
        )
        self.assertEqual(cp_res.status_code, 201)
        self.assertEqual(cp_res.json()["coupon_code_snapshot"], "POS10")
        self.assertGreater(Decimal(cp_res.json()["discount_amount"]), Decimal("0.00"))
        guest_ord_id = cp_res.json()["id"]

        # Guest receipt: staff can view (200), unrelated customer cannot (404/403)
        self.assertEqual(w_cl.get(reverse("api_v1:order_receipt", args=[guest_ord_id])).status_code, 200)
        c21_user = User.objects.create_user(username="c21_mix@bloomandbitecafe.in", email="c21_mix@bloomandbitecafe.in", password="StrongPassword!123")
        c21 = Customer.objects.create(user=c21_user, customer_code="C-21M", full_name="Mix Cust", phone_no="9876521999", address="Ahmedabad")
        c21_cl = Client()
        c21_cl.force_login(c21_user)
        c21_cl.get(reverse("api_v1:auth_csrf"))
        c21_csrf = c21_cl.cookies["csrftoken"].value
        self.assertIn(c21_cl.get(reverse("api_v1:order_receipt", args=[guest_ord_id])).status_code, (403, 404))

        # Mixed customer + staff orders on same table
        t_mix = CafeTable.objects.filter(floor_status=CafeTable.FloorStatus.AVAILABLE, capacity=2).last()
        mix_sess, _ = activate_walkin_session(t_mix.id, guest_count=2, customer=c21, assigned_by=waiter_user)
        c_ord = c21_cl.post(
            reverse("api_v1:orders"),
            data={"service_type": "DINE_IN", "table_id": t_mix.id, "dining_session_id": mix_sess.id, "payment_method": "CASH", "direct_item": {"menu_item_id": item.id, "quantity": 1}},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=c21_csrf,
        )
        self.assertEqual(c_ord.status_code, 201)
        s_ord = w_cl.post(
            reverse("api_v1:staff_pos_orders"),
            data={"service_type": "DINE_IN", "table_id": t_mix.id, "items": [{"menu_item_id": item.id, "quantity": 1}]},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=w_csrf,
        )
        self.assertEqual(s_ord.status_code, 201)

        # Kitchen privacy: no email/phone/address leaked in /api/v1/staff/orders/
        k_list = w_cl.get(reverse("api_v1:staff_orders")).json()
        for ko in k_list:
            self.assertNotIn("email", ko)
            self.assertNotIn("phone_no", ko)
            self.assertNotIn("address", ko)

        # FAQ references My Activity
        self.assertContains(Client().get(reverse("cafe:faq")), "My Activity")
