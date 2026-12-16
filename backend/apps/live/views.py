"""Learner API for live sessions (`/api/v1/live/...`): only what `access.can_see` allows."""

from __future__ import annotations

from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from . import access, shape
from .models import LiveSession


class CourseSessionsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request, course_id: int) -> Response:
        now = timezone.now()
        enrollment = access.active_enrollment(request.user, course_id)
        sessions = access.visible_sessions(enrollment)
        return Response({"results": [shape.for_learner(s, now) for s in sessions], "now": now})


class SessionView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request, pk: int) -> Response:
        session = (
            LiveSession.objects.filter(pk=pk)
            .select_related("trainer")
            .prefetch_related("materials__media_asset")
            .first()
        )
        if session is None or not access.can_see(request.user, session):
            raise NotFound()
        now = timezone.now()
        return Response({**shape.for_learner(session, now), "now": now})
