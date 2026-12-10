"""Template context shared by every page."""

from django.conf import settings


def registration(request):
    """signup_open: whether pages may offer "Sign up" / "Create an account"."""
    return {"signup_open": settings.DATAPACT_SIGNUP_OPEN}
