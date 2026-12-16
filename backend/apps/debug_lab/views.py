"""Two endpoints:

* GET  /api/v1/debug-lab/launch/?activity=<id>  → 302 into Debug Lab, signed in. Or ?as=trainer,
  or ?page=guide|destination|helper|logs (a reading lesson that opens that Debug Lab page).
  The person's own session; a plain link from the lesson and from the top navigation.
* POST /api/v1/debug-lab/results/  ← Debug Lab's server. No session and no CSRF: the body is
  signed with the shared secret instead (`signing.check_body`), and anything unsigned is refused.
* GET  /api/v1/debug-lab/scorecards/  ← Debug Lab's server: each learner's course points, so
  Debug Lab's trainer pages show the same course + Debug Lab total as here. Signed the same way
  (over an empty body).
"""

from __future__ import annotations

import json

from django.http import HttpResponseRedirect
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from . import services, signing


class _Errors(APIView):
    def handle_exception(self, exc):
        if isinstance(exc, services.DebugLabError):
            return Response({"detail": exc.message}, status=exc.status_code)
        return super().handle_exception(exc)


class LaunchView(_Errors):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request):
        raw = request.query_params.get("activity")
        try:
            activity_id = int(raw) if raw else None
        except ValueError:
            raise services.NotFound("That activity doesn’t exist.") from None
        url = services.launch_url(
            request.user,
            activity_id=activity_id,
            as_trainer=request.query_params.get("as") == "trainer",
            page=request.query_params.get("page") or None,
        )
        response = HttpResponseRedirect(url)
        # The link carries a one-time sign-in token: keep it out of caches and referrers.
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response


class ResultsThrottle(AnonRateThrottle):
    scope = "debug_lab_results"


class ResultsView(_Errors):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ResultsThrottle]

    def post(self, request: Request) -> Response:
        body = request.body
        if not signing.check_body(
            body,
            request.headers.get("X-DebugLab-Timestamp"),
            request.headers.get("X-DebugLab-Signature"),
        ):
            return Response({"detail": "Not signed."}, status=401)
        try:
            payload = json.loads(body)
        except ValueError:
            raise services.DebugLabError("The report isn’t valid JSON.") from None
        return Response(services.record(payload))


class ScorecardsView(_Errors):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ResultsThrottle]

    def get(self, request: Request) -> Response:
        if not signing.check_body(
            b"",
            request.headers.get("X-DebugLab-Timestamp"),
            request.headers.get("X-DebugLab-Signature"),
        ):
            return Response({"detail": "Not signed."}, status=401)
        return Response({"scorecards": services.scorecards()})
