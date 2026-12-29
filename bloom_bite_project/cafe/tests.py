from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory, TestCase, override_settings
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
        self.client = Client(HTTP_HOST="localhost")

    def test_all_customer_routes_return_200(self):
        for name in ("cafe:home", "cafe:menu", "cafe:about", "cafe:book", "cafe:faq"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, f"Expected 200 for {name}")

    @override_settings(DEBUG=True)
    def test_all_admin_routes_return_200_in_local_dev(self):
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

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["localhost", "example.com"])
    def test_admin_routes_return_404_when_debug_false(self):
        response = self.client.get(reverse("cafe:admin_portal"))
        self.assertEqual(response.status_code, 404)

    @override_settings(DEBUG=True, ALLOWED_HOSTS=["localhost", "example.com"])
    def test_admin_routes_return_404_for_non_local_host(self):
        ext_client = Client(HTTP_HOST="example.com")
        response = ext_client.get(reverse("cafe:admin_portal"))
        self.assertEqual(response.status_code, 404)
