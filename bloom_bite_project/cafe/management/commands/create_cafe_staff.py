"""Interactive or flag-driven command to create an operational floor staff account without Django admin privileges."""

import getpass
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cafe.models import StaffMember

User = get_user_model()


class Command(BaseCommand):
    help = "Create a Bloom & Bite Cafe floor staff user (non-admin) with StaffMember profile."

    def add_arguments(self, parser):
        parser.add_argument("--email", type=str, help="Staff email address")
        parser.add_argument("--full-name", type=str, help="Staff full name")
        parser.add_argument("--phone", type=str, default="", help="Staff phone number")
        parser.add_argument(
            "--role",
            type=str,
            choices=[c[0] for c in StaffMember.Role.choices],
            default=StaffMember.Role.WAITER,
            help="Operational staff role (HOST, WAITER, RUNNER, SUPERVISOR)",
        )
        parser.add_argument("--staff-code", type=str, help="Unique staff code (e.g. STF-101)")
        parser.add_argument("--password", type=str, help="Password (prompts interactively if omitted)")

    @transaction.atomic
    def handle(self, *args, **options):
        email = (options.get("email") or "").strip().lower()
        if not email:
            email = input("Staff email: ").strip().lower()
        if not email or "@" not in email:
            raise CommandError("A valid staff email is required.")

        full_name = (options.get("full_name") or "").strip()
        if not full_name:
            full_name = input("Full name: ").strip()
        if not full_name:
            raise CommandError("Full name is required.")

        phone = (options.get("phone") or "").strip()
        role = options.get("role") or StaffMember.Role.WAITER
        staff_code = (options.get("staff_code") or "").strip().upper() or f"STF-{secrets.token_hex(3).upper()}"

        password = options.get("password")
        if not password:
            password = getpass.getpass("Password: ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                raise CommandError("Passwords do not match.")

        if User.objects.filter(email__iexact=email).exists() or User.objects.filter(username__iexact=email).exists():
            raise CommandError(f"A user with email {email} already exists.")

        user = User(username=email, email=email, is_staff=False, is_superuser=False, is_active=True)
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc

        user.set_password(password)
        user.save()

        staff = StaffMember.objects.create(
            user=user,
            staff_code=staff_code,
            full_name=full_name,
            phone_no=phone,
            role=role,
            is_active=True,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Created floor staff account {email} ({staff.staff_code}, role={staff.role}, is_staff=False)."
            )
        )
