"""Admin Console API for live sessions (`/api/v1/admin/live/...`).

Every route needs `live.manage_sessions`; each session route also needs `access.can_manage`
(an admin, or the session's trainer), checked here and again under the session lock in writes.
A session's children are only ever loaded through it, so a foreign id is a 404.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rbac import can
from apps.catalog.models import ContentNode, Course, CourseVersion
from apps.console.base import ConsoleView
from apps.enrollment import impact, rules
from apps.enrollment.models import Enrollment, Program, ProgramCourse
from apps.media_pipeline import services as media
from apps.media_pipeline.errors import MediaError, TooLarge
from apps.media_pipeline.views import _MULTIPART_OVERHEAD as MULTIPART_OVERHEAD
from apps.media_pipeline.views import LimitedUploadHandler

from . import access, services, shape
from .errors import LiveError
from .models import LiveSession, SessionGroup

User = get_user_model()


def _body(request: Request) -> dict[str, Any]:
    return request.data if isinstance(request.data, dict) else {}


class _View(ConsoleView):
    required_action = access.MANAGE

    def handle_exception(self, exc):
        if isinstance(exc, impact.Stale):
            return Response({"detail": str(exc), "preview": exc.preview}, status=409)
        if isinstance(exc, LiveError):
            return Response({"detail": exc.message}, status=exc.status_code)
        if isinstance(exc, MediaError):
            return Response({"detail": exc.message}, status=exc.status_code)
        return super().handle_exception(exc)

    def _session(self, request: Request, pk: int) -> LiveSession:
        session = (
            LiveSession.objects.filter(pk=pk)
            .select_related("course", "module", "trainer")
            .prefetch_related("materials__media_asset", "materials__activity")
            .first()
        )
        if session is None or not access.can_manage(request.user, session):
            raise LiveError("Not found.", 404)
        return session


def _groups(sessions: list[LiveSession]) -> dict[int, list[dict[str, Any]]]:
    links = list(
        SessionGroup.objects.filter(session__in=sessions).select_related("program", "session")
    )
    linked = set(
        ProgramCourse.objects.filter(
            program_id__in={g.program_id for g in links},
            course_id__in={s.course_id for s in sessions},
        ).values_list("program_id", "course_id")
    )
    out: dict[int, list[dict[str, Any]]] = {s.pk: [] for s in sessions}
    for g in sorted(links, key=lambda g: (g.program.name, g.program_id)):
        out[g.session_id].append(
            {
                "id": g.program_id,
                "name": g.program.name,
                "linked": (g.program_id, g.session.course_id) in linked,
            }
        )
    return out


def _shaped(request: Request, sessions: list[LiveSession], *, detail: bool = False):
    now = timezone.now()
    groups = _groups(sessions)
    titles = shape.course_titles(s.course_id for s in sessions)
    return [
        shape.for_manager(
            s, groups[s.pk], now, titles.get(s.course_id, ""), user=request.user, detail=detail
        )
        for s in sessions
    ]


class SessionsView(_View):
    def get(self, request: Request) -> Response:
        rows = LiveSession.objects.select_related("course", "module", "trainer").prefetch_related(
            "materials"
        )
        if not access.is_admin(request.user):
            rows = rows.filter(trainer_id=request.user.pk)
        course = request.query_params.get("course")
        if course and course.isdigit():
            rows = rows.filter(course_id=int(course))
        group = request.query_params.get("group")
        if group and group.isdigit():
            rows = rows.filter(group_links__program_id=int(group))
        when = request.query_params.get("when")
        now = timezone.now()
        if when == "upcoming":
            rows = rows.filter(ends_at__gt=now)
        elif when == "past":
            rows = rows.filter(ends_at__lte=now).order_by("-starts_at", "-id")
        return Response({"results": _shaped(request, list(rows[:500])), "now": now})

    def post(self, request: Request) -> Response:
        session = services.create_session(request, _body(request))
        fresh = self._session(request, session.pk)
        return Response(_shaped(request, [fresh], detail=True)[0], status=status.HTTP_201_CREATED)


class SessionDetailView(_View):
    def get(self, request: Request, pk: int) -> Response:
        return Response(_shaped(request, [self._session(request, pk)], detail=True)[0])

    def patch(self, request: Request, pk: int) -> Response:
        self._session(request, pk)
        services.update_session(request, pk, _body(request))
        return Response(_shaped(request, [self._session(request, pk)], detail=True)[0])

    def delete(self, request: Request, pk: int) -> Response:
        self._session(request, pk)
        services.delete_session(request, pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SessionGroupsView(_View):
    def put(self, request: Request, pk: int) -> Response:
        self._session(request, pk)
        result = services.change_groups(
            request, pk, _body(request).get("group_ids"), _body(request).get("impact_token")
        )
        if result.get("saved"):
            result["session"] = _shaped(request, [self._session(request, pk)], detail=True)[0]
        return Response(result)


class MaterialsView(_View):
    def post(self, request: Request, pk: int) -> Response:
        self._session(request, pk)
        services.add_material(request, pk, _body(request))
        return Response(
            _shaped(request, [self._session(request, pk)], detail=True)[0],
            status=status.HTTP_201_CREATED,
        )


class LinkableView(_View):
    """What this session can link to under After (its course's quizzes and mentor-rated
    activities), for the "Add a quiz or activity" dialog."""

    def get(self, request: Request, pk: int) -> Response:
        return Response(services.linkable(self._session(request, pk)))


class MaterialDetailView(_View):
    def patch(self, request: Request, pk: int, material_id: int) -> Response:
        self._session(request, pk)
        services.update_material(request, pk, material_id, _body(request))
        return Response(_shaped(request, [self._session(request, pk)], detail=True)[0])

    def delete(self, request: Request, pk: int, material_id: int) -> Response:
        self._session(request, pk)
        services.remove_material(request, pk, material_id)
        return Response(_shaped(request, [self._session(request, pk)], detail=True)[0])


class MaterialOrderView(_View):
    def put(self, request: Request, pk: int) -> Response:
        self._session(request, pk)
        services.reorder(request, pk, _body(request).get("when"), _body(request).get("ids"))
        return Response(_shaped(request, [self._session(request, pk)], detail=True)[0])


class RecordingUploadView(_View):
    parser_classes = [MultiPartParser]

    def initial(self, request, *args, **kwargs):
        # In place before anything reads the body (authentication does), as for lesson videos.
        self.limiter = LimitedUploadHandler(request._request, media.max_upload_bytes())
        request._request.upload_handlers = [self.limiter]
        super().initial(request, *args, **kwargs)

    def post(self, request: Request, pk: int) -> Response:
        self._session(request, pk)  # before reading the file: not found / not theirs
        declared = int(request.META.get("CONTENT_LENGTH") or 0)
        if declared > media.max_upload_bytes() + MULTIPART_OVERHEAD:
            raise _too_large()
        try:
            upload = request.FILES.get("file")
        except Exception:
            upload = None
        if self.limiter.exceeded:
            raise _too_large()
        if upload is None:
            raise LiveError("Choose a video file to upload.")
        services.upload_recording(request, pk, upload, _body(request).get("title"))
        return Response(
            _shaped(request, [self._session(request, pk)], detail=True)[0],
            status=status.HTTP_201_CREATED,
        )


def _too_large() -> TooLarge:
    return TooLarge(f"That file is larger than the {settings.MEDIA_MAX_UPLOAD_MB:g} MB limit.")


class RecordingRetryView(_View):
    def post(self, request: Request, pk: int, material_id: int) -> Response:
        self._session(request, pk)
        services.retry_recording(request, pk, material_id)
        return Response(_shaped(request, [self._session(request, pk)], detail=True)[0])


class OptionsView(_View):
    """What the session form offers: courses; for one course its modules and groups; trainers."""

    def get(self, request: Request) -> Response:
        courses = list(Course.objects.filter(archived_at__isnull=True).order_by("slug"))
        titles = shape.course_titles(c.pk for c in courses)
        out: dict[str, Any] = {
            "courses": [{"id": c.pk, "title": titles.get(c.pk, c.slug)} for c in courses],
            "is_admin": access.is_admin(request.user),
        }
        course_id = request.query_params.get("course")
        if course_id and course_id.isdigit():
            newest = (
                CourseVersion.objects.filter(course_id=int(course_id)).order_by("-version").first()
            )
            nodes = (
                list(
                    ContentNode.objects.filter(
                        course_version=newest, kind=ContentNode.Kind.SEGMENT
                    ).order_by("order", "id")
                )
                if newest
                else []
            )
            first = rules.roots(n.pk for n in nodes)
            out["modules"] = [{"id": first[n.pk], "title": n.title} for n in nodes]
            out["groups"] = [
                {"id": p.pk, "name": p.name}
                for p in Program.objects.filter(
                    items__course_id=int(course_id), archived_at__isnull=True
                ).order_by("name")
            ]
        if out["is_admin"]:
            out["trainers"] = [
                {"id": u.pk, "name": services._name(u)}
                for u in User.objects.filter(is_active=True).order_by("first_name", "email")
                if can(u, access.MANAGE)
            ][:500]
        return Response(out)


class EnrollmentSessionsView(ConsoleView):
    """One person's sessions on their course, and switching sessions off just for them."""

    required_action = "enrollment.manage_enrollments"

    def handle_exception(self, exc):
        if isinstance(exc, LiveError):
            return Response({"detail": exc.message}, status=exc.status_code)
        return super().handle_exception(exc)

    def get(self, request: Request, pk: int) -> Response:
        enrollment = Enrollment.objects.filter(pk=pk).first()
        if enrollment is None:
            raise LiveError("Not found.", 404)
        return Response({"sessions": services.person_sessions(enrollment)})

    def post(self, request: Request, pk: int) -> Response:
        enrollment = services.set_switched_off(request, pk, _body(request).get("off_session_ids"))
        return Response({"sessions": services.person_sessions(enrollment)})
