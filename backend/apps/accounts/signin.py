"""Small pieces that keep signing in smooth.

- `client_ip`: the visitor's real address, for lockouts, the Sign-ins page and the audit log.
- `KeepSignedInMiddleware`: an active learner is never signed out mid-quiz by the fixed
  two-week session.
- `lockout_response`: a plain-language, JSON lockout message the sign-in page can show.
- `exception_handler`: marks "you are not signed in" errors so the app can send the person
  to sign in again instead of failing quietly.
"""

from __future__ import annotations

import ipaddress
import time

from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.http import JsonResponse
from rest_framework.exceptions import NotAuthenticated
from rest_framework.views import exception_handler as drf_exception_handler

# How often an active session's two weeks start again. Once an hour keeps the database
# writes to one per person per hour, not one per request.
REFRESH_EVERY_SECONDS = 60 * 60
_REFRESHED_KEY = "_refreshed_at"


def _ip(value: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def client_ip(request) -> str | None:
    """Where the request came from. In production every request reaches Django through nginx,
    so REMOTE_ADDR is nginx's own (private) container address; nginx puts the address it saw
    in X-Real-IP, replacing anything the browser sent. That header is believed only when the
    request came from a private address (the proxy), never from the open internet."""
    if request is None:
        return None
    remote = _ip(request.META.get("REMOTE_ADDR"))
    forwarded = _ip(request.META.get("HTTP_X_REAL_IP"))
    if forwarded and remote and ipaddress.ip_address(remote).is_private:
        return forwarded
    return remote


class KeepSignedInMiddleware:
    """Start a signed-in person's session period again (at most once an hour) whenever they use
    the site. Without this a session ends exactly `SESSION_COOKIE_AGE` after signing in, however
    active the person is, which can land in the middle of a quiz."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            now = int(time.time())
            last = request.session.get(_REFRESHED_KEY)
            if not isinstance(last, int) or now - last >= REFRESH_EVERY_SECONDS:
                # Changing the session makes SessionMiddleware save it with a fresh expiry
                # and send the cookie again.
                request.session[_REFRESHED_KEY] = now
        return self.get_response(request)


@receiver(user_logged_in, dispatch_uid="signin-stamp-refresh")
def _stamp_on_sign_in(sender, request, user, **kwargs):
    """Signing in starts the two weeks anyway: note it, so the first requests after signing in
    don't save the session again."""
    if request is not None and hasattr(request, "session"):
        request.session[_REFRESHED_KEY] = int(time.time())


def lockout_minutes() -> int:
    cooloff = settings.AXES_COOLOFF_TIME
    hours = float(cooloff) if isinstance(cooloff, (int, float)) else 0.25
    return max(1, round(hours * 60))


LOCKOUT_STATUS = 429


def lockout_body() -> dict[str, object]:
    """A sentence the sign-in page shows as it is, instead of a bare "Too Many Requests"."""
    minutes = lockout_minutes()
    return {
        "detail": (
            "Too many failed sign-in attempts. Try again in "
            f"{minutes} minute{'s' if minutes != 1 else ''}, "
            "or ask an admin to unlock your account."
        ),
        "locked_out": True,
    }


def lockout_response(request, original_response=None, credentials=None) -> JsonResponse:
    """What django-axes returns for a locked-out sign-in (`AXES_LOCKOUT_CALLABLE`)."""
    return JsonResponse(lockout_body(), status=LOCKOUT_STATUS)


def exception_handler(exc, context):
    """DRF's handler, plus `signed_out: true` when the request wasn't signed in, so the app can
    tell "your session ended" apart from "you may not do this" (both are 403 here)."""
    response = drf_exception_handler(exc, context)
    if response is not None and isinstance(exc, NotAuthenticated):
        response.data["signed_out"] = True
    return response
