"""Admin Console API for enrollment: who is on which course, programs, mentors.

Everything here needs `enrollment.manage_enrollments`. The services own the rules; these views
parse input, call them, write the audit trail and shape the response.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response

from apps.audit import services as audit
from apps.catalog.models import ContentNode, Course, CourseVersion
from apps.console.base import ConsoleError, ConsoleView, optional_int, paginate
from apps.manual_sim import assignments, eligibility
from apps.manual_sim.errors import SimError
from apps.manual_sim.models import MentorAssignment
from apps.progress import marking

from . import impact, migration, rules, services
from . import modules as modules_
from .errors import Conflict, EnrollmentError
from .models import Enrollment, Program

User = get_user_model()

MANAGE = "enrollment.manage_enrollments"
MARK_COMPLETE = "progress.mark_complete"
MAX_PEOPLE = 200


# ------------------------------------------------------------------------- shaping


def _name(user) -> str:
    return services._name(user)


def _who(user) -> dict[str, Any] | None:
    return None if user is None else {"id": user.pk, "name": _name(user), "email": user.email}


def _title(version: CourseVersion) -> str:
    return version.root_node.title if version.root_node else version.course.slug


def _latest_published(course_ids) -> dict[int, int]:
    """{course id: number of its newest published version}."""
    out: dict[int, int] = {}
    for course_id, number in (
        CourseVersion.objects.filter(course_id__in=course_ids, state=CourseVersion.State.PUBLISHED)
        .order_by("course_id", "version")
        .values_list("course_id", "version")
    ):
        out[course_id] = number  # ascending, so the last one wins
    return out


def _mentors(rows) -> dict[tuple[int, int], Any]:
    pairs = {(e.user_id, e.course_id) for e in rows}
    if not pairs:
        return {}
    found = MentorAssignment.objects.filter(
        learner_id__in={p[0] for p in pairs}, course_id__in={p[1] for p in pairs}
    ).select_related("mentor")
    return {
        (a.learner_id, a.course_id): a.mentor
        for a in found
        if assignments.is_eligible_mentor(a.mentor, a.learner)
    }


def _part_counts(rows: list[Enrollment]) -> dict[int, dict[str, dict[str, int]]]:
    """{enrollment id: how many modules and lessons its course has and how many are on for them}:
    two queries for the whole page. A lesson is counted by its own setting."""
    totals = {
        (version, kind): n
        for version, kind, n in ContentNode.objects.filter(
            course_version_id__in={e.version_id for e in rows}, kind__in=rules.SWITCHABLE
        )
        .values_list("course_version_id", "kind")
        .annotate(n=Count("id"))
        .order_by()
    }
    off = {
        (pk, kind): n
        for pk, kind, n in Enrollment.objects.filter(
            pk__in=[e.pk for e in rows], excluded_modules__isnull=False
        )
        .values_list("pk", "excluded_modules__node__kind")
        .annotate(n=Count("excluded_modules"))
        .order_by()
    }

    def count(row: Enrollment, kind: str) -> dict[str, int]:
        total = totals.get((row.version_id, kind), 0)
        return {"enabled": total - off.get((row.pk, kind), 0), "total": total}

    return {
        e.pk: {
            "modules": count(e, ContentNode.Kind.SEGMENT),
            "lessons": count(e, ContentNode.Kind.TOPIC),
        }
        for e in rows
    }


def enrollment_rows(rows: list[Enrollment]) -> list[dict[str, Any]]:
    latest = _latest_published({e.course_id for e in rows})
    mentors = _mentors(rows)
    counts = _part_counts(rows)
    return [
        {
            "id": e.pk,
            "user": _who(e.user),
            "course": {
                "id": e.course_id,
                "title": _title(e.version),
                "archived": e.course.archived_at is not None,
            },
            "version": {
                "id": e.version_id,
                "number": e.version.version,
                "latest_number": latest.get(e.course_id),
                "older": e.course_id in latest and latest[e.course_id] != e.version.version,
            },
            "program": {"id": e.program.pk, "name": e.program.name} if e.program else None,
            "mentor": _who(mentors.get((e.user_id, e.course_id))),
            **counts[e.pk],  # modules, lessons
            "state": e.state,
            "source": e.source,
            "enrolled_at": e.enrolled_at.isoformat(),
            "starts_on": e.starts_on.isoformat() if e.starts_on else None,
            "withdrawn_at": e.withdrawn_at.isoformat() if e.withdrawn_at else None,
            "withdrawn_reason": e.withdrawn_reason,
        }
        for e in rows
    ]


def _one(pk: int) -> dict[str, Any]:
    row = _queryset().get(pk=pk)
    return enrollment_rows([row])[0]


def _queryset():
    return Enrollment.objects.select_related(
        "user", "course", "version__root_node", "version__course", "program"
    )


def _label(e: Enrollment) -> str:
    return f"{e.user.email} → {_title(e.version)}"


# ------------------------------------------------------------------------- base view


class _View(ConsoleView):
    required_action = MANAGE

    def handle_exception(self, exc):
        if isinstance(exc, impact.Stale):
            return Response(
                {"detail": exc.message, "preview": exc.preview}, status=status.HTTP_409_CONFLICT
            )
        if isinstance(exc, EnrollmentError | SimError):
            return Response({"detail": exc.message}, status=exc.status_code)
        return super().handle_exception(exc)


def _body(request: Request) -> dict[str, Any]:
    return request.data if isinstance(request.data, dict) else {}


def _int(body: dict[str, Any], key: str, *, required: bool = True) -> int | None:
    value = body.get(key)
    if value is None:
        if required:
            raise ConsoleError(f"{key.replace('_', ' ').capitalize()} is required.")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConsoleError(f"{key.replace('_', ' ').capitalize()} must be a number.")
    return value


def _target(body: dict[str, Any]) -> tuple[Course | None, Program | None]:
    course_id = _int(body, "course_id", required=False)
    program_id = _int(body, "program_id", required=False)
    if (course_id is None) == (program_id is None):
        raise ConsoleError("Choose a course or a group to enroll them on.")
    if course_id is not None:
        return get_object_or_404(Course, pk=course_id), None
    return None, get_object_or_404(Program, pk=program_id)


def _module_ids(body: dict[str, Any]) -> list[int] | None:
    """The modules to give (the ticked ones). Absent = every module."""
    raw = body.get("module_ids")
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in raw
    ):
        raise ConsoleError("Module choices must be a list of module ids.")
    return raw


def _ids(body: dict[str, Any], key: str) -> list[int] | None:
    """A list of ids, or None when it wasn't sent."""
    raw = body.get(key)
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in raw
    ):
        raise ConsoleError("Lesson choices must be a list of lesson ids.")
    return raw


def _module_choices(version: CourseVersion) -> list[dict[str, Any]]:
    """A version's modules and their lessons, to choose from."""
    lessons = modules_.lessons_in(version)
    return [
        {
            "id": m.pk,
            "title": m.title,
            "lessons": [{"id": n.pk, "title": n.title} for n in lessons.get(m.pk, [])],
        }
        for m in modules_.modules_of(version)
    ]


def _mentor(body: dict[str, Any]):
    mentor_id = _int(body, "mentor_id", required=False)
    return None if mentor_id is None else get_object_or_404(User, pk=mentor_id)


# --------------------------------------------------------------------------- lists


class OptionsView(_View):
    """What the Enroll dialogs offer: courses that can be enrolled on, programs, mentors."""

    def get(self, request: Request) -> Response:
        latest = _latest_published(Course.objects.values("pk"))
        courses = []
        for course in Course.objects.filter(archived_at__isnull=True, pk__in=list(latest)):
            version = (
                course.versions.filter(state=CourseVersion.State.PUBLISHED)
                .select_related("root_node")
                .order_by("-version")
                .first()
            )
            if version is not None and version.root_node is not None:
                courses.append(
                    {
                        "id": course.pk,
                        "title": version.root_node.title,
                        "modules": _module_choices(version),
                    }
                )
        courses.sort(key=lambda c: str(c["title"]).lower())
        programs = [
            {
                "id": p.pk,
                "name": p.name,
                "course_ids": [i.course_id for i in p.items.all()],
            }
            for p in Program.objects.filter(archived_at__isnull=True).prefetch_related("items")
        ]
        mentors = [
            {"id": u.pk, "name": _name(u), "email": u.email}
            for u in eligibility.raters().order_by(Lower("email"))
        ]
        return Response({"courses": courses, "programs": programs, "mentors": mentors})


class PeopleView(_View):
    """The learner picker: `?search=` over name, email and employee id; `?course=` marks who is
    already on that course."""

    def get(self, request: Request) -> Response:
        search = request.query_params.get("search", "").strip()
        qs = User.objects.filter(is_active=True)
        if search:
            qs = qs.filter(
                Q(email__icontains=search)
                | Q(username__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(employee_id__icontains=search)
            )
        course_id = optional_int(request.query_params.get("course"))
        if course_id is not None:
            qs = qs.annotate(
                on_course=Exists(
                    Enrollment.objects.filter(
                        user=OuterRef("pk"), course_id=course_id, state=Enrollment.State.ACTIVE
                    )
                )
            )
        qs = qs.filter(role_assignments__role__name="learner").distinct().order_by(Lower("email"))
        people = list(qs[:20])
        return Response(
            {
                "results": [
                    {**_who(u), "on_course": bool(getattr(u, "on_course", False))}  # type: ignore[dict-item]
                    for u in people
                ]
            }
        )


class EnrollmentListView(_View):
    def get(self, request: Request) -> Response:
        params = request.query_params
        qs = _queryset()
        state = params.get("state", "active")
        if state in (Enrollment.State.ACTIVE, Enrollment.State.WITHDRAWN):
            qs = qs.filter(state=state)
        course_id = optional_int(params.get("course"))
        if course_id is not None:
            qs = qs.filter(course_id=course_id)
        program_id = optional_int(params.get("program"))
        if program_id is not None:
            qs = qs.filter(program_id=program_id)
        search = params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(user__email__icontains=search)
                | Q(user__first_name__icontains=search)
                | Q(user__last_name__icontains=search)
                | Q(user__employee_id__icontains=search)
            )
        if params.get("older") in ("1", "true"):
            newest = CourseVersion.objects.filter(
                course=OuterRef("course"), state=CourseVersion.State.PUBLISHED
            ).order_by("-version")
            qs = (
                qs.annotate(newest_id=Subquery(newest.values("pk")[:1]))
                .filter(newest_id__isnull=False)
                .exclude(version_id=F("newest_id"))
            )
        mentor_id = optional_int(params.get("mentor"))
        if mentor_id is not None:
            qs = qs.filter(
                Exists(
                    MentorAssignment.objects.filter(
                        learner=OuterRef("user"), course=OuterRef("course"), mentor_id=mentor_id
                    )
                )
            )
        qs = qs.order_by(Lower("user__email"), "course_id")
        page, meta = paginate(self.request, qs)
        return Response({"results": enrollment_rows(page), **meta})

    def post(self, request: Request) -> Response:
        """Enroll chosen people on a course, or on every course of a program."""
        body = _body(request)
        course, program = _target(body)
        ids = body.get("user_ids")
        if (
            not isinstance(ids, list)
            or not ids
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
        ):
            raise ConsoleError("Choose at least one person to enroll.")
        if len(ids) > MAX_PEOPLE:
            raise ConsoleError(
                f"Choose at most {MAX_PEOPLE} people at a time. Use a list for more."
            )
        mentor = _mentor(body)
        starts_on = _date(body, "starts_on")
        module_ids = _module_ids(body)
        lessons_off = _ids(body, "off_lesson_ids")
        if (module_ids is not None or lessons_off is not None) and program is not None:
            raise ConsoleError(
                "Choosing modules works for one course at a time. Enroll the group with "
                "every module, then trim individual learners."
            )
        if course is not None:
            try:  # a bad choice is the request's fault, not each person's: refuse it whole
                if module_ids is not None or lessons_off is not None:
                    offered = services.enrollable_version(course)
                    modules_.excluded_ids(offered, module_ids)
                    modules_.check_lessons(offered, lessons_off or [])
            except Conflict:
                pass  # nothing published to enroll on: each person is told so below
        people = {u.pk: u for u in User.objects.filter(pk__in=ids)}
        if set(people) != set(ids):
            raise ConsoleError("One of those people doesn’t exist.", 404)
        results = []
        for uid in dict.fromkeys(ids):
            user = people[uid]
            if program is not None:
                steps = services.enroll_program(
                    user, program, mentor=mentor, by=request.user, starts_on=starts_on
                )
                results.append(_program_result(request, user, program, steps))
            else:
                assert course is not None
                try:
                    row, outcome = services.enroll(
                        user,
                        course,
                        mentor=mentor,
                        modules=module_ids,
                        lessons_off=lessons_off,
                        by=request.user,
                        starts_on=starts_on,
                    )
                except (EnrollmentError, SimError) as exc:
                    results.append({"user": _who(user), "outcome": "failed", "detail": exc.message})
                    continue
                _audit_enroll(request, row, outcome)
                results.append({"user": _who(user), "outcome": outcome, "enrollment": _one(row.pk)})
        return Response({"results": results}, status=status.HTTP_200_OK)


def _audit_enroll(request, row: Enrollment, outcome: str, **extra) -> None:
    if outcome == services.ALREADY:
        return
    off = modules_.titles(modules_.excluded_of(row))
    if off:
        extra = {**extra, "modules_off": off}
    audit.record(
        request,
        "enrollments.enroll" if outcome == services.ENROLLED else "enrollments.reenroll",
        target_type="enrollment",
        target_id=row.pk,
        target_label=_label(row),
        changes={
            "version": row.version.version,
            "source": row.source,
            "program": row.program.name if row.program else None,
            **extra,
        },
    )


def _program_result(request, user, program, steps) -> dict[str, Any]:
    out = []
    for step in steps:
        if step.outcome != "skipped":
            row = Enrollment.objects.select_related("version", "user", "program").get(
                user=user, course=step.course
            )
            _audit_enroll(request, row, step.outcome)
        out.append(
            {
                "course_id": step.course.pk,
                "outcome": step.outcome,
                "detail": step.detail,
                "group": step.group,
            }
        )
    return {"user": _who(user), "outcome": "program", "courses": out}


# --------------------------------------------------------------------------- bulk


class BulkView(_View):
    """Paste a list: `apply` false → preview only; true → do exactly what the preview lists."""

    def post(self, request: Request) -> Response:
        body = _body(request)
        course, program = _target(body)
        apply = body.get("apply") is True
        text = body.get("text")
        if not isinstance(text, str):
            raise ConsoleError("Paste a list of email addresses, one per line.")
        rows = services.bulk(
            text,
            course=course,
            program=program,
            default_mentor=_mentor(body),
            modules=_module_ids(body),
            lessons_off=_ids(body, "off_lesson_ids"),
            by=request.user,
            apply=apply,
            starts_on=_date(body, "starts_on"),
        )
        if apply:
            for row in rows:
                for step in row.courses:
                    if step["state"] != "done":
                        continue
                    enrollment = Enrollment.objects.select_related(
                        "version", "user", "program"
                    ).get(user=row.user, course_id=step["id"])
                    _audit_enroll(request, enrollment, step["outcome"], via="list")
        return Response(
            {
                "applied": apply,
                "summary": services.summarise(rows),
                "rows": [
                    {
                        "line": r.line,
                        "email": r.email,
                        "mentor_email": r.mentor_email,
                        "status": r.status,
                        "label": services.STATUSES.get(r.status, r.status),
                        "detail": r.detail,
                        "user": _who(r.user),
                        "courses": r.courses,
                    }
                    for r in rows
                ],
            }
        )


# ---------------------------------------------------------------------- one row


def _enrollment(pk: int) -> Enrollment:
    return get_object_or_404(_queryset(), pk=pk)


class WithdrawView(_View):
    def post(self, request: Request, pk: int) -> Response:
        row = services.withdraw(
            _enrollment(pk), str(_body(request).get("reason") or ""), by=request.user
        )
        row = _enrollment(row.pk)
        audit.record(
            request,
            "enrollments.withdraw",
            target_type="enrollment",
            target_id=row.pk,
            target_label=_label(row),
            changes={"reason": row.withdrawn_reason},
        )
        return Response(_one(row.pk))


class ReenrollView(_View):
    def post(self, request: Request, pk: int) -> Response:
        old = _enrollment(pk)
        row, outcome = services.enroll(old.user, old.course, by=request.user)
        _audit_enroll(request, _enrollment(row.pk), outcome)
        return Response(_one(row.pk))


class MentorView(_View):
    def post(self, request: Request, pk: int) -> Response:
        row = _enrollment(pk)
        mentor = _mentor(_body(request))
        before = services.mentor_of(row)
        services.change_mentor(row, mentor, by=request.user)
        audit.record(
            request,
            "enrollments.mentor",
            target_type="enrollment",
            target_id=row.pk,
            target_label=_label(row),
            changes={
                "from": _name(before) if before else "shared pool",
                "to": _name(mentor) if mentor else "shared pool",
            },
        )
        return Response(_one(row.pk))


#: The most rows a bulk action takes at once: one page of the list.
MAX_BULK = 100


def new_batch_id() -> str:
    return uuid.uuid4().hex


def _bulk_ids(body: dict[str, Any]) -> list[int]:
    ids = body.get("enrollment_ids")
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        raise ConsoleError("Choose at least one enrollment.")
    if len(ids) > MAX_BULK:
        raise ConsoleError(f"Choose at most {MAX_BULK} at a time.")
    if len(set(ids)) != len(ids):
        raise ConsoleError("An enrollment is listed twice.")
    return ids


def _locked_active(ids: list[int]) -> list[Enrollment]:
    """Lock the courses, then the enrollments (each in primary-key order: the one lock order),
    and refuse unless every one exists and is active. Inside a transaction."""
    from . import locks

    course_ids = list(
        Enrollment.objects.filter(pk__in=ids).values_list("course_id", flat=True).distinct()
    )
    locks.courses(course_ids)
    rows = locks.enrollments(ids)
    if len(rows) != len(ids):
        raise ConsoleError("Some of those enrollments don’t exist.", 404)
    gone = [r for r in rows if r.state != Enrollment.State.ACTIVE]
    if gone:
        names = ", ".join(_name(r.user) for r in gone)
        raise ConsoleError(
            f"Nothing was changed: {names} {'is' if len(gone) == 1 else 'are'} withdrawn.", 409
        )
    return rows


class BulkMentorView(_View):
    """One mentor (or none: the shared pool) for several enrollments at once, all or nothing:
    `{"enrollment_ids": [...], "mentor_id": id | null}`. Each one goes through the same change
    as one person's (eligibility, clearing, re-routing waiting work)."""

    def post(self, request: Request) -> Response:
        body = _body(request)
        ids = _bulk_ids(body)
        mentor = _mentor(body)
        batch = new_batch_id()
        with transaction.atomic():
            rows = _locked_active(ids)
            # Everyone's waiting work at once, in the one order (see `lock_open_work`).
            assignments.lock_open_work([(r.user_id, r.course_id) for r in rows])
            for row in rows:
                before = services.mentor_of(row)
                try:
                    services.change_mentor(row, mentor, by=request.user)
                except (EnrollmentError, SimError) as exc:
                    raise ConsoleError(
                        f"Nothing was changed. {_name(row.user)}: {exc.message}", exc.status_code
                    ) from exc
                audit.record(
                    request,
                    "enrollments.mentor",
                    target_type="enrollment",
                    target_id=row.pk,
                    target_label=_label(row),
                    changes={
                        "from": _name(before) if before else "shared pool",
                        "to": _name(mentor) if mentor else "shared pool",
                        "batch": batch,
                    },
                )
        return Response({"enrollments": enrollment_rows(list(_queryset().filter(pk__in=ids)))})


class BulkModulesView(_View):
    """Module access for several people on one course at once. GET `?ids=1,2,3`: per module,
    how they stand (on / off / held / not in their version, own settings, groups saying off).
    POST `{"enrollment_ids": [...], "changes": {module or lesson id: "on" | "off"},
    "impact_token"?}`: without a token the preview; with it, the change (each person's Always on
    or Always off on those), all or nothing, one audit row per person with a shared batch id."""

    def get(self, request: Request) -> Response:
        raw = request.query_params.get("ids", "")
        try:
            ids = [int(i) for i in raw.split(",") if i.strip()]
        except ValueError as exc:
            raise ConsoleError("Choose at least one enrollment.") from exc
        return Response(impact.bulk_module_states(_bulk_ids({"enrollment_ids": ids})))

    def post(self, request: Request) -> Response:
        body = _body(request)
        ids = _bulk_ids(body)
        batch = new_batch_id()
        # The change and its audit rows in one transaction: neither is saved without the other.
        with transaction.atomic():
            result = impact.change_own_bulk(
                ids, body.get("changes"), body.get("impact_token"), request.user
            )
            if not result["saved"]:
                return Response({"preview": result["preview"]})
            for row, changes in result["audit"]:
                audit.record(
                    request,
                    "module.override",
                    target_type="enrollment",
                    target_id=row.pk,
                    target_label=_label(row),
                    changes={**changes, "batch": batch},
                )
        return Response(
            {
                "saved": True,
                "changed": len(result["audit"]),
                "enrollments": enrollment_rows(list(_queryset().filter(pk__in=ids))),
            }
        )


class BulkMarkCompleteView(_View):
    """Mark one or more lessons complete for several people on one course: each lesson's required
    videos and readings, and the lesson, so the next one opens. GET `?ids=1,2,3`: the course's
    modules and lessons. POST `{"enrollment_ids": [...], "lesson_ids": [first copy ids]}` (or
    one `"lesson_id"`): what it would do, lesson by lesson, for each person (nothing changes);
    with `"confirm": true`, the change, all or nothing, one audit row per person and lesson
    marked, sharing a batch id."""

    required_action = MARK_COMPLETE

    def handle_exception(self, exc):
        if isinstance(exc, marking.MarkingError):
            return Response({"detail": exc.message}, status=exc.status_code)
        return super().handle_exception(exc)

    @staticmethod
    def _course(ids: list[int]) -> Course:
        found = list(Enrollment.objects.filter(pk__in=ids).values_list("course_id", flat=True))
        if len(found) != len(ids):
            raise ConsoleError("Some of those enrollments don’t exist.", 404)
        if len(set(found)) != 1:
            raise ConsoleError("Lessons can be marked complete together only for one course.")
        return Course.objects.get(pk=found[0])

    def get(self, request: Request) -> Response:
        raw = request.query_params.get("ids", "")
        try:
            ids = [int(i) for i in raw.split(",") if i.strip()]
        except ValueError as exc:
            raise ConsoleError("Choose at least one enrollment.") from exc
        course = self._course(_bulk_ids({"enrollment_ids": ids}))
        return Response(
            {
                "course": {"id": course.pk, "title": course.title},
                "modules": marking.course_lessons(course),
            }
        )

    def post(self, request: Request) -> Response:
        body = _body(request)
        ids = _bulk_ids(body)
        course = self._course(ids)
        lesson_ids = body.get("lesson_ids")
        if lesson_ids is None and "lesson_id" in body:
            lesson_ids = [body["lesson_id"]]
        if body.get("confirm") is not True:
            rows = list(_queryset().select_related("version").filter(pk__in=ids).order_by("pk"))
            return Response(marking.preview(rows, course, lesson_ids))
        batch = new_batch_id()
        # The change and its audit rows in one transaction: neither is saved without the other.
        with transaction.atomic():
            from . import locks

            locks.courses([course.pk])
            locks.enrollments(ids)
            rows = list(_queryset().select_related("version").filter(pk__in=ids).order_by("pk"))
            changed = marking.mark(rows, course, lesson_ids, request.user)
            for item in changed:
                row = item["row"]
                audit.record(
                    request,
                    "progress.mark_complete",
                    target_type="enrollment",
                    target_id=row.pk,
                    target_label=_label(row),
                    changes={
                        "lesson": item["lesson"],
                        "marked": item["marked"],
                        "left_for_them": item["left"],
                        "batch": batch,
                    },
                )
        people = {item["row"].pk for item in changed}
        return Response(
            {
                "saved": True,
                "marked": len(people),
                "lessons": len({item["lesson_id"] for item in changed}),
                "skipped": len(ids) - len(people),
            }
        )


class BulkMigrateView(_View):
    """Move several people to the newest published version of their course. POST
    `{"enrollment_ids": [...]}` shows, for each, what would happen (nothing changes). With
    `"targets": {enrollment id: version id}` (the versions the preview showed) it moves everyone
    who can be moved, with the same rules as one person's move; the rest are listed with why."""

    def post(self, request: Request) -> Response:
        body = _body(request)
        ids = _bulk_ids(body)
        rows = list(_queryset().filter(pk__in=ids).order_by("pk"))
        if len(rows) != len(ids):
            raise ConsoleError("Some of those enrollments don’t exist.", 404)
        targets = body.get("targets")
        if targets is None:
            people = []
            for row in rows:
                p = migration.preview(row)
                people.append(
                    {
                        "id": row.pk,
                        "name": _name(row.user),
                        "course": _title(row.version),
                        "from": p["from"]["number"],
                        "to": p["to"]["number"] if p.get("to") else None,
                        "to_version_id": p["to"]["id"] if p.get("to") else None,
                        "can_apply": p["can_apply"],
                        "blockers": p["blockers"],
                        "counts": p.get("counts"),
                        "losses": migration.losses(p),
                    }
                )
            return Response({"people": people})
        if not isinstance(targets, dict):
            raise ConsoleError("Targets must say which version each person moves to.")
        batch = new_batch_id()
        moved, skipped = 0, []
        for row in rows:
            try:
                to_id = int(targets[str(row.pk)])
            except (KeyError, TypeError, ValueError) as exc:
                raise ConsoleError("Open the preview again.") from exc
            try:
                result = migration.apply(row, to_version_id=to_id, by=request.user)
            except (EnrollmentError, SimError) as exc:
                skipped.append({"id": row.pk, "name": _name(row.user), "reason": exc.message})
                continue
            moved += 1
            audit.record(
                request,
                "enrollments.migrate",
                target_type="enrollment",
                target_id=row.pk,
                target_label=_label(row),
                changes={
                    "from": result["from"]["number"],
                    "to": result["to"]["number"],
                    **result["counts"],
                    "batch": batch,
                },
            )
        return Response(
            {
                "moved": moved,
                "skipped": skipped,
                "enrollments": enrollment_rows(list(_queryset().filter(pk__in=ids))),
            }
        )


class GroupView(_View):
    """Set or clear the group (program) an enrollment counts under: `{"program_id": id|null}`.
    PUT shows what changes first (modules, sessions; own settings kept) and saves with the
    preview's `impact_token`; POST saves at once (kept for the bulk tools)."""

    def put(self, request: Request, pk: int) -> Response:
        row = _enrollment(pk)
        body = _body(request)
        program_id = _int(body, "program_id", required=False)
        program = None if program_id is None else get_object_or_404(Program, pk=program_id)
        result = impact.change_group(row, program, body.get("impact_token"))
        if not result["saved"]:
            return Response({"preview": result["preview"]})
        audit.record(
            request,
            "enrollment.group",
            target_type="enrollment",
            target_id=row.pk,
            target_label=_label(row),
            changes=result["changes"],
        )
        return Response({**_one(row.pk), "saved": True})

    def post(self, request: Request, pk: int) -> Response:
        row = _enrollment(pk)
        program_id = _int(_body(request), "program_id", required=False)
        program = None if program_id is None else get_object_or_404(Program, pk=program_id)
        before = row.program.name if row.program else None
        services.set_group(row, program)
        audit.record(
            request,
            "enrollments.group",
            target_type="enrollment",
            target_id=row.pk,
            target_label=_label(row),
            changes={"from": before or "no group", "to": program.name if program else "no group"},
        )
        return Response(_one(row.pk))


MAX_START_CHANGES = 500


class StartDateView(_View):
    """Set the day these learners start, which a weekly schedule counts from:
    `{"enrollment_ids": [...], "starts_on": "2026-12-08"}`, or everyone active on a course and/or
    in a group (`course_id`, `program_id`), or one (at `enrollments/<pk>/start-date/`). Weeks
    already open for them stay open."""

    def post(self, request: Request, pk: int | None = None) -> Response:
        body = _body(request)
        starts_on = _date(body, "starts_on")
        if starts_on is None:
            raise ConsoleError("Choose the day they start.")
        ids: Any = [pk] if pk is not None else body.get("enrollment_ids")
        if pk is None and ids is None:
            course_id = _int(body, "course_id", required=False)
            program_id = _int(body, "program_id", required=False)
            if course_id is None and program_id is None:
                raise ConsoleError("Choose a course or a group.")
            matching = Enrollment.objects.filter(state=Enrollment.State.ACTIVE)
            if course_id is not None:
                matching = matching.filter(course_id=course_id)
            if program_id is not None:
                matching = matching.filter(program_id=program_id)
            ids = list(matching.values_list("pk", flat=True)[: MAX_START_CHANGES + 1])
            if not ids:
                raise ConsoleError("No one active matches that.")
        if pk is None:
            if (
                not isinstance(ids, list)
                or not ids
                or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
            ):
                raise ConsoleError("Choose at least one enrollment.")
            if len(ids) > MAX_START_CHANGES:
                raise ConsoleError(f"Choose at most {MAX_START_CHANGES} at a time.")
        rows = list(_queryset().filter(pk__in=ids, state=Enrollment.State.ACTIVE))
        if len(rows) != len(set(ids)):
            raise ConsoleError("Some of those enrollments don’t exist or are withdrawn.", 404)
        from apps.progress import weeks

        before = {r.pk: r.starts_on for r in rows}
        # Several at once share a batch id in their audit rows, so they read as one change.
        batch = {"batch": new_batch_id()} if pk is None else {}
        # The change and its audit rows together: neither is saved without the other.
        with transaction.atomic():
            weeks.set_start(rows, starts_on)
            for r in rows:
                if before[r.pk] != starts_on:
                    audit.record(
                        request,
                        "enrollments.start_date",
                        target_type="enrollment",
                        target_id=r.pk,
                        target_label=_label(r),
                        changes={
                            "from": before[r.pk].isoformat() if before[r.pk] else None,
                            "to": starts_on.isoformat(),
                            **batch,
                        },
                    )
        return Response({"enrollments": enrollment_rows(list(_queryset().filter(pk__in=ids)))})


class ModulesView(_View):
    """Which modules and lessons this learner gets: GET the course's modules (their lessons inside)
    with what is on; PUT their own settings; POST the ticked modules (`module_ids`)."""

    def get(self, request: Request, pk: int) -> Response:
        row = _enrollment(pk)
        off = modules_.excluded_of(row)
        found = rules.states([row]).get(row.pk, {})
        mods = modules_.modules_of(row.version)
        lessons = modules_.lessons_in(row.version)
        root_of = rules.roots([m.pk for m in mods] + [n.pk for ns in lessons.values() for n in ns])
        own = dict(
            row.module_overrides.values_list("module_id", "available")  # type: ignore[attr-defined]
        )
        group = (
            dict(
                row.program.module_settings.filter(  # type: ignore[union-attr]
                    module_id__in=set(root_of.values())
                ).values_list("module_id", "available")
            )
            if row.program_id
            else {}
        )

        def say(value: bool | None) -> str | None:
            return None if value is None else ("on" if value else "off")

        def standing(m: ContentNode) -> dict[str, Any]:
            return {
                "id": m.pk,
                "title": m.title,
                "enabled": m.pk not in off,
                # The group's setting (on with none), the intern's own (null: follows the
                # group), and what they get now (held: until their ticket ends). A lesson's is
                # its own, whatever its module's is.
                "group_says": say(group.get(root_of[m.pk], True)),
                "own": say(own.get(root_of[m.pk])),
                "state": found.get(m.pk, "off" if m.pk in off else "on"),
            }

        return Response(
            {
                "active": row.state == Enrollment.State.ACTIVE,
                "group": row.program.name if row.program else None,
                "modules": [
                    {**standing(m), "lessons": [standing(n) for n in lessons.get(m.pk, [])]}
                    for m in mods
                ],
            }
        )

    def put(self, request: Request, pk: int) -> Response:
        """`{"overrides": {module id: "on" | "off"}, "lesson_overrides"?: {lesson id: ...},
        "impact_token"?}`: the intern's own settings, exactly; one left out follows the group
        (without `lesson_overrides` at all, lessons stay as they are). Without a token: the
        preview."""
        row = _enrollment(pk)
        body = _body(request)
        result = impact.change_own(
            row,
            body.get("overrides"),
            body.get("impact_token"),
            request.user,
            body.get("lesson_overrides"),
        )
        if not result["saved"]:
            return Response({"preview": result["preview"]})
        audit.record(
            request,
            "module.override",
            target_type="enrollment",
            target_id=row.pk,
            target_label=_label(row),
            changes=result["changes"],
        )
        return Response({**_one(row.pk), "saved": True})

    def post(self, request: Request, pk: int) -> Response:
        row = _enrollment(pk)
        ids = _module_ids(_body(request))
        if ids is None:
            raise ConsoleError("Choose the modules to give them.")
        change = modules_.set_modules(row, ids, by=request.user)
        if change.before_off != change.after_off:
            audit.record(
                request,
                "enrollments.modules",
                target_type="enrollment",
                target_id=row.pk,
                target_label=_label(row),
                changes={
                    "off_before": modules_.titles(change.before_off),
                    "off_after": modules_.titles(change.after_off),
                },
            )
        return Response(_one(row.pk))


def _carry(body: dict[str, Any]) -> set[int]:
    raw = body.get("carry", [])
    if not isinstance(raw, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in raw
    ):
        raise ConsoleError("Carry-over choices must be a list of activity ids.")
    return set(raw)


def _new_modules_off(body: dict[str, Any]) -> set[int]:
    raw = body.get("new_modules_off", [])
    if not isinstance(raw, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in raw
    ):
        raise ConsoleError("Module choices must be a list of module ids.")
    return set(raw)


class MigrationPreviewView(_View):
    """What moving this learner to the newest published version would do. Changes nothing."""

    def post(self, request: Request, pk: int) -> Response:
        body = _body(request)
        return Response(migration.preview(_enrollment(pk), _carry(body), _new_modules_off(body)))


class MigrateView(_View):
    """Move the learner to the newest published version (`to_version_id` is the one the preview
    showed; if a newer one has appeared, nothing happens)."""

    def post(self, request: Request, pk: int) -> Response:
        row = _enrollment(pk)
        body = _body(request)
        result = migration.apply(
            row,
            to_version_id=_int(body, "to_version_id"),
            carry=_carry(body),
            new_off=_new_modules_off(body),
            by=request.user,
        )
        audit.record(
            request,
            "enrollments.migrate",
            target_type="enrollment",
            target_id=row.pk,
            target_label=_label(row),
            changes={
                "from": result["from"]["number"],
                "to": result["to"]["number"],
                **result["counts"],
            },
        )
        return Response({"result": result, "enrollment": _one(row.pk)})


# ------------------------------------------------------------------------ programs


def _program(program: Program) -> dict[str, Any]:
    items = list(program.items.select_related("course").order_by("order", "id"))
    versions = {
        c.pk: c
        for c in CourseVersion.objects.filter(
            course_id__in=[i.course_id for i in items], state=CourseVersion.State.PUBLISHED
        )
        .select_related("root_node")
        .order_by("version")
    }
    by_course = {}
    for v in versions.values():
        by_course[v.course_id] = v
    members = (
        Enrollment.objects.filter(program=program, state=Enrollment.State.ACTIVE)
        .values("user")
        .distinct()
        .count()
    )
    return {
        "id": program.pk,
        "name": program.name,
        "description": program.description,
        "starts_on": program.starts_on.isoformat() if program.starts_on else None,
        "ends_on": program.ends_on.isoformat() if program.ends_on else None,
        "archived": program.archived_at is not None,
        "members": members,
        "courses": [
            {
                "course_id": i.course_id,
                "title": _title(by_course[i.course_id])
                if i.course_id in by_course
                else i.course.slug,
                "required": i.is_required,
                "published": i.course_id in by_course and i.course.archived_at is None,
                "archived": i.course.archived_at is not None,
            }
            for i in items
        ],
    }


def _date(body: dict[str, Any], key: str) -> datetime.date | None:
    raw = body.get(key)
    if raw in (None, ""):
        return None
    try:
        return datetime.date.fromisoformat(str(raw))
    except ValueError as exc:
        raise ConsoleError("Dates must look like 2026-03-31.") from exc


def _course_list(body: dict[str, Any]) -> list[tuple[int, bool]] | None:
    raw = body.get("courses")
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ConsoleError("Courses must be a list.")
    out = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("course_id"), int):
            raise ConsoleError("Each course needs a course_id.")
        out.append((item["course_id"], item.get("required", True) is not False))
    return out


class ProgramListView(_View):
    def get(self, request: Request) -> Response:
        archived = request.query_params.get("archived") in ("1", "true")
        qs = Program.objects.filter(archived_at__isnull=not archived).order_by(Lower("name"))
        return Response({"results": [_program(p) for p in qs]})

    def post(self, request: Request) -> Response:
        body = _body(request)
        program = services.save_program(
            None,
            name=body.get("name"),
            description=body.get("description", ""),
            starts_on=_date(body, "starts_on"),
            ends_on=_date(body, "ends_on"),
            courses=_course_list(body) or [],
            by=request.user,
        )
        audit.record(
            request,
            "programs.create",
            target_type="program",
            target_id=program.pk,
            target_label=program.name,
            changes={"courses": len(_course_list(body) or [])},
        )
        return Response(_program(program), status=status.HTTP_201_CREATED)


class ProgramDetailView(_View):
    def get(self, request: Request, pk: int) -> Response:
        return Response(_program(get_object_or_404(Program, pk=pk)))

    def put(self, request: Request, pk: int) -> Response:
        program = get_object_or_404(Program, pk=pk)
        before = _program(program)
        body = _body(request)
        services.save_program(
            program,
            name=body.get("name"),
            description=body.get("description", ""),
            starts_on=_date(body, "starts_on"),
            ends_on=_date(body, "ends_on"),
            courses=_course_list(body),
            by=request.user,
        )
        after = _program(program)
        audit.record(
            request,
            "programs.update",
            target_type="program",
            target_id=program.pk,
            target_label=program.name,
            changes={
                "before": [c["title"] for c in before["courses"]],
                "after": [c["title"] for c in after["courses"]],
            },
        )
        return Response(after)

    def delete(self, request: Request, pk: int) -> Response:
        program = get_object_or_404(Program, pk=pk)
        impact.delete_program(program)
        audit.record(
            request,
            "programs.delete",
            target_type="program",
            target_id=pk,
            target_label=program.name,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProgramMembersView(_View):
    """The people counting under a group, and what they are enrolled on through it. POST
    `{"user_ids": [...], "withdraw": bool}` takes them out of the group; with `withdraw`, their
    enrollments in it are withdrawn too."""

    def get(self, request: Request, pk: int) -> Response:
        program = get_object_or_404(Program, pk=pk)
        return Response({"results": impact.group_members(program)})

    def post(self, request: Request, pk: int) -> Response:
        program = get_object_or_404(Program, pk=pk)
        body = _body(request)
        raw = body.get("user_ids")
        if (
            not isinstance(raw, list)
            or not raw
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in raw)
        ):
            raise ConsoleError("Choose at least one person.")
        if len(raw) > MAX_BULK:
            raise ConsoleError(f"Choose at most {MAX_BULK} at a time.")
        withdraw = body.get("withdraw") is True
        result = impact.remove_members(program, list(set(raw)), withdraw=withdraw, by=request.user)
        audit.record(
            request,
            "programs.remove_members",
            target_type="program",
            target_id=program.pk,
            target_label=program.name,
            changes={**result, "withdrawn_too": withdraw, "batch": new_batch_id()},
        )
        return Response({**result, "program": _program(program)})


class ProgramArchiveView(_View):
    def post(self, request: Request, pk: int) -> Response:
        program = services.archive_program(get_object_or_404(Program, pk=pk))
        audit.record(
            request,
            "programs.archive",
            target_type="program",
            target_id=program.pk,
            target_label=program.name,
        )
        return Response(_program(program))


class ProgramRestoreView(_View):
    def post(self, request: Request, pk: int) -> Response:
        program = services.restore_program(get_object_or_404(Program, pk=pk))
        audit.record(
            request,
            "programs.restore",
            target_type="program",
            target_id=program.pk,
            target_label=program.name,
        )
        return Response(_program(program))


class ProgramCatchUpView(_View):
    """Enroll the program's existing members on any course added to it since."""

    def post(self, request: Request, pk: int) -> Response:
        program = get_object_or_404(Program, pk=pk)
        counts = services.enroll_missing(program, by=request.user)
        audit.record(
            request,
            "programs.enroll_missing",
            target_type="program",
            target_id=program.pk,
            target_label=program.name,
            changes=counts,
        )
        return Response({**counts, "program": _program(program)})


class CourseGroupModulesView(_View):
    """A group's modules and lessons on a course. GET: every module (its lessons inside) and what
    is off for each linked group; PUT `{"off_module_ids": [...], "off_lesson_ids"?: [...],
    "impact_token"?}`: exactly what is off for the group (without `off_lesson_ids`, lessons stay
    as they are). Without a token, the preview. Interns' own settings stay."""

    def get(self, request: Request, course_id: int, program_id: int | None = None) -> Response:
        course = get_object_or_404(Course, pk=course_id)
        tree = impact.course_tree(course)
        known = {p.root: p for module, lessons in tree for p in [module, *lessons]}
        linked = list(
            Program.objects.filter(items__course=course, archived_at__isnull=True).order_by("name")
        )
        with_settings = list(
            Program.objects.filter(module_settings__module_id__in=set(known))
            .exclude(pk__in=[p.pk for p in linked])
            .distinct()
            .order_by("name")
        )
        groups = []
        for program in [*linked, *with_settings]:
            settings = impact.group_settings(course, program)
            groups.append(
                {
                    "id": program.pk,
                    "name": program.name,
                    "linked": program in linked,
                    "off_module_ids": [
                        p.pk for r, p in known.items() if not p.module and settings.get(r) is False
                    ],
                    "off_lesson_ids": [
                        p.pk for r, p in known.items() if p.module and settings.get(r) is False
                    ],
                    "people": Enrollment.objects.filter(
                        course=course, program=program, state=Enrollment.State.ACTIVE
                    ).count(),
                }
            )
        return Response(
            {
                "modules": [
                    {
                        "id": module.pk,
                        "title": module.name,
                        "lessons": [{"id": p.pk, "title": p.name} for p in lessons],
                    }
                    for module, lessons in tree
                ],
                "groups": groups,
            }
        )

    def put(self, request: Request, course_id: int, program_id: int | None = None) -> Response:
        course = get_object_or_404(Course, pk=course_id)
        program = get_object_or_404(Program, pk=program_id)
        body = _body(request)
        result = impact.change_group_modules(
            course,
            program,
            body.get("off_module_ids"),
            body.get("impact_token"),
            request.user,
            body.get("off_lesson_ids"),
        )
        if not result["saved"]:
            return Response({"preview": result["preview"]})
        audit.record(
            request,
            "module.group_settings",
            target_type="course",
            target_id=course.pk,
            target_label=course.title,
            changes=result["changes"],
        )
        return Response({"saved": True, "preview": result["preview"]})
