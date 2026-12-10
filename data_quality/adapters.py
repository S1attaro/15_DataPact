"""
allauth adapter: registration follows settings.DATAPACT_SIGNUP_OPEN.

allauth asks is_open_for_signup() before it creates any account: in its own
signup view and, through the social adapter's default, before a first-time
Google sign-in would mint one. Answering from the setting closes both paths
without touching the Google OAuth client. Sign-ins for accounts that already
exist never reach this check, so they keep working.
"""

from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings


class DataPactAccountAdapter(DefaultAccountAdapter):

    def is_open_for_signup(self, request):
        return settings.DATAPACT_SIGNUP_OPEN
