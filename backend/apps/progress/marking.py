"""An admin marks one or more lessons complete for some learners on one course, for example when a
video in it can't play in the tool (its owner turned off playback on other sites).

What it marks, for each learner: the lesson's required **videos and readings** (as complete, with
who marked them), and the lesson itself, so the next lesson opens. Quizzes, mentor-rated
simulations, practice tickets and Debug Lab are left alone: their results stay the learner's own
and they can still do them. While one of those is unfinished the lesson is recorded as
`provisional`, which opens the next lesson but isn't counted as complete anywhere until it is done
(the same rule as work waiting for a mentor's rating).

A lesson is chosen by its first copy (`ContentNode.origin`), so one choice finds "the same lesson"
in whichever version each learner is on.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.activities.registry import is_completable
from apps.catalog.models import Activity, ContentNode, Course
from apps.enrollment import access, rules
from apps.enrollment.models import Enrollment

from . import services
from .models import ActivityProgress, LessonCompletion

# The kinds of activity an admin may mark complete. Everything else is assessed (a score, a
# mentor's rating, a finished ticket) and is left for the learner.
MARKABLE = ("video", "reading")

DONE = (ActivityProgress.State.COMPLETED, ActivityProgress.State.EXHAUSTED)


class MarkingError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def course_lessons(course: Course) -> list[dict[str, Any]]:
    """Every module of the course with its lessons, each by its first copy's id and titled as in
    the newest version that has it, in the newest version's order."""
    nodes = list(
        ContentNode.objects.filter(
            course_version__course=course,
            kind__in=[ContentNode.Kind.SEGMENT, ContentNode.Kind.TOPIC],
        )
        .select_related("course_version")
        .order_by("-course_version__version", "order", "id")
    )
    root_of = rules.roots(n.pk for n in nodes)
    newest: dict[int, ContentNode] = {}
    for n in nodes:
        newest.setdefault(root_of[n.pk], n)
    modules = [n for n in newest.values() if n.kind == ContentNode.Kind.SEGMENT]
    lessons_of: dict[int, list[ContentNode]] = defaultdict(list)
    for n in newest.values():
        if n.kind == ContentNode.Kind.TOPIC and n.parent_id is not None:
            lessons_of[root_of.get(n.parent_id, n.parent_id)].append(n)
    order = {n.pk: i for i, n in enumerate(nodes)}
    out = []
    for module in sorted(modules, key=lambda m: (-m.course_version.version, m.order, m.pk)):
        root = root_of[module.pk]
        lessons = sorted(lessons_of.get(root, []), key=lambda n: (n.order, order[n.pk]))
        if lessons:
            out.append(
                {
                    "id": root,
                    "title": module.title,
                    "lessons": [{"id": root_of[n.pk], "title": n.title} for n in lessons],
                }
            )
    return out


def _lesson_in(rows: list[Enrollment], lesson_root: int) -> dict[int, ContentNode]:
    """{version id: that version's copy of the lesson} for the versions these people are on."""
    version_ids = {r.version_id for r in rows}
    lessons = list(
        ContentNode.objects.filter(
            course_version_id__in=version_ids, kind=ContentNode.Kind.TOPIC
        ).select_related("course_version")
    )
    root_of = rules.roots(n.pk for n in lessons)
    return {n.course_version_id: n for n in lessons if root_of[n.pk] == lesson_root}


def _known_lesson(course: Course, lesson_root: Any) -> ContentNode:
    if not isinstance(lesson_root, int) or isinstance(lesson_root, bool):
        raise MarkingError("Choose a lesson.")
    node = ContentNode.objects.filter(
        pk=lesson_root, course_version__course=course, kind=ContentNode.Kind.TOPIC
    ).first()
    if node is None or node.origin_id is not None:
        raise MarkingError("That lesson isn’t in this course.", 404)
    return node


# Enough for a week's lessons at once, small enough that one save stays quick.
MAX_LESSONS = 30


def known_lessons(course: Course, raw: Any) -> list[ContentNode]:
    """The chosen lessons (first-copy ids), each once, in the course's order."""
    if not isinstance(raw, list) or not raw:
        raise MarkingError("Choose at least one lesson.")
    if len(raw) > MAX_LESSONS:
        raise MarkingError(f"Choose at most {MAX_LESSONS} lessons at a time.")
    found = {n.pk: n for n in (_known_lesson(course, i) for i in raw)}
    order = [lesson["id"] for module in course_lessons(course) for lesson in module["lessons"]]
    position = {pk: i for i, pk in enumerate(order)}
    return sorted(found.values(), key=lambda n: (position.get(n.pk, len(order)), n.pk))


def _required_markable(lesson: ContentNode) -> list[Activity]:
    return [
        a
        for a in Activity.objects.filter(
            content_node__in=[lesson, *lesson.children.all()],
            is_required=True,
            activity_type__in=MARKABLE,
        ).order_by("content_node__order", "order", "id")
        if is_completable(a.activity_type, a.config)
    ]


def _standing(row: Enrollment, lesson: ContentNode | None) -> dict[str, Any]:
    """Where one person stands for this lesson, and what marking it would change."""
    from apps.enrollment.services import _name

    out: dict[str, Any] = {
        "enrollment_id": row.pk,
        "user_id": row.user_id,
        "name": _name(row.user),
        "version": row.version.version,
        "to_mark": [],
        "left": [],
    }
    if row.state != Enrollment.State.ACTIVE:
        return {**out, "status": "withdrawn"}
    if lesson is None:
        return {**out, "status": "missing"}
    if access.module_id_of(lesson) in access.disabled_module_ids(row.user, row.version):
        return {**out, "status": "off"}
    markable = _required_markable(lesson)
    done = set(
        ActivityProgress.objects.filter(
            user_id=row.user_id, activity__in=markable, state__in=DONE
        ).values_list("activity_id", flat=True)
    )
    to_mark = [a for a in markable if a.pk not in done]
    pending, awaiting = services._unfinished(row.user, lesson)
    marked = {a.pk for a in markable}
    left_ids = [i for i in [*pending, *awaiting] if i not in marked]
    titles = dict(Activity.objects.filter(pk__in=left_ids).values_list("pk", "title"))
    out["to_mark"] = [a.title for a in to_mark]
    out["left"] = [titles[i] for i in left_ids if i in titles]
    completed = LessonCompletion.objects.filter(user_id=row.user_id, node=lesson).exists()
    out["status"] = "done" if completed and not to_mark else "mark"
    return out


def _preview_one(rows: list[Enrollment], lesson: ContentNode) -> dict[str, Any]:
    copies = _lesson_in(rows, lesson.pk)
    people = [_standing(r, copies.get(r.version_id)) for r in rows]
    return {
        "lesson": {"id": lesson.pk, "title": copies[max(copies)].title if copies else lesson.title},
        "people": people,
    }


def preview(rows: list[Enrollment], course: Course, lesson_roots: Any) -> dict[str, Any]:
    """What marking these lessons would do for each of these people, lesson by lesson in the
    course's order. Changes nothing."""
    return {"lessons": [_preview_one(rows, n) for n in known_lessons(course, lesson_roots)]}


BLOCKING = {
    "withdrawn": "is withdrawn",
    "missing": "is on a version without this lesson",
    "off": "has this lesson's module switched off",
}


@transaction.atomic
def mark(rows: list[Enrollment], course: Course, lesson_roots: Any, by) -> list[dict[str, Any]]:
    """Mark these lessons complete for every one of these people, all or nothing: if anyone
    can't be marked on any of the lessons, nothing changes. Lessons go in the course's order.
    Run inside the caller's locks on these enrollments. Returns, per person and lesson marked,
    what changed (for the audit trail); lessons already complete are left as they are."""
    lessons = known_lessons(course, lesson_roots)
    standings = []
    for lesson in lessons:
        copies = _lesson_in(rows, lesson.pk)
        standings += [
            (r, copies.get(r.version_id), _standing(r, copies.get(r.version_id))) for r in rows
        ]
    blocked = [(n, s) for _, n, s in standings if s["status"] in BLOCKING]
    if blocked:
        node, first = blocked[0]
        where = f" for “{node.title}”" if node is not None and len(lessons) > 1 else ""
        more = f" (and {len(blocked) - 1} more)" if len(blocked) > 1 else ""
        raise MarkingError(
            f"Nothing was changed: {first['name']} {BLOCKING[first['status']]}{where}{more}. "
            "Untick them and try again.",
            409,
        )
    now = timezone.now()
    changed = []
    for row, node, standing in standings:
        if standing["status"] != "mark" or node is None:
            continue
        for activity in _required_markable(node):
            progress, _ = ActivityProgress.objects.get_or_create(
                user_id=row.user_id, activity=activity, defaults={"started_at": now}
            )
            if progress.state not in DONE:
                progress.state = ActivityProgress.State.COMPLETED
                progress.completed_at = now
                progress.marked_by = by
                progress.save(update_fields=["state", "completed_at", "marked_by"])
        pending, awaiting = services._unfinished(row.user, node)
        outstanding = bool(pending or awaiting)
        completion, created = LessonCompletion.objects.get_or_create(
            user_id=row.user_id,
            node=node,
            defaults={"completed_at": now, "provisional": outstanding, "marked_by": by},
        )
        if not created and completion.provisional != outstanding:
            completion.provisional = outstanding
            completion.save(update_fields=["provisional"])
        changed.append(
            {
                "row": row,
                "lesson_id": node.pk,
                "lesson": node.title,
                "marked": standing["to_mark"],
                "left": standing["left"],
            }
        )
    return changed
