from django.db import IntegrityError

from cafe.models import Admin, Notification


def create_notification_once(
    recipient,
    notification_type: str,
    title: str,
    message: str,
    related_object_id: str = "",
    dedupe_key: str | None = None,
):
    """Create a notification idempotently; skip if dedupe_key already exists."""
    if dedupe_key and Notification.objects.filter(dedupe_key=dedupe_key).exists():
        return None
    try:
        return Notification.objects.create(
            recipient=recipient,
            notification_type=notification_type,
            title=title[:120],
            message=message,
            related_object_id=(related_object_id or "")[:32],
            dedupe_key=dedupe_key,
        )
    except IntegrityError:
        return None


def notify_active_admins(
    notification_type: str,
    title: str,
    message: str,
    related_object_id: str = "",
    dedupe_prefix: str | None = None,
):
    """Send an in-app notification to all active cafe administrators."""
    admins = Admin.objects.filter(is_active=True, user__is_active=True).select_related("user")
    for admin in admins:
        dkey = f"{dedupe_prefix}:u{admin.user_id}" if dedupe_prefix else None
        create_notification_once(
            recipient=admin.user,
            notification_type=notification_type,
            title=title,
            message=message,
            related_object_id=related_object_id,
            dedupe_key=dkey,
        )
