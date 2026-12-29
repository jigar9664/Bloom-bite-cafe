from django.conf import settings


def cafe_flags(request):
    """Expose safe frontend mode flags without leaking secrets."""
    return {
        "BB_DEMO_MODE": bool(settings.DEBUG),
    }
