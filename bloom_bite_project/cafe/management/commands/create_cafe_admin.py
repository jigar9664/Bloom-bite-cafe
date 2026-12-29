import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction

from cafe.models import Admin

User = get_user_model()


class Command(BaseCommand):
    help = "Interactively create an active Bloom & Bite Cafe administrator account."

    def handle(self, *args, **options):
        email_raw = input("Admin email: ").strip().lower()
        try:
            validate_email(email_raw)
        except ValidationError as exc:
            raise CommandError("Invalid email address.") from exc

        if User.objects.filter(username=email_raw).exists() or User.objects.filter(email__iexact=email_raw).exists():
            raise CommandError("An account with this email already exists.")

        employee_code = input("Employee code (e.g. EMP-101): ").strip().upper()
        if not employee_code or Admin.objects.filter(employee_code=employee_code).exists():
            raise CommandError("Employee code is required and must be unique.")

        role_title = input("Role title [Cafe Manager]: ").strip() or "Cafe Manager"
        phone_no = input("Phone number (optional): ").strip()

        password = getpass.getpass("Password: ")
        password_confirm = getpass.getpass("Password (again): ")
        if password != password_confirm:
            raise CommandError("Passwords do not match.")

        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc

        with transaction.atomic():
            user = User.objects.create_user(
                username=email_raw,
                email=email_raw,
                password=password,
                is_staff=True,
                is_active=True,
            )
            admin_profile = Admin.objects.create(
                user=user,
                employee_code=employee_code,
                role_title=role_title,
                phone_no=phone_no,
                is_active=True,
            )

        self.stdout.write(
            self.style.SUCCESS(f"Created administrator {admin_profile.employee_code} ({user.email}).")
        )
