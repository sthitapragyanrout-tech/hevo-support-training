"""The learner's own progress report: every course they are enrolled on, at a glance.

Facts only. There is no overall score, no pass/fail for a course and no ranking, because how
results combine is not decided (see `docs/scoring-open-questions.md`). What it shows is what the
platform already records about *this* learner: lessons done, what is next, how each quiz went,
practice tickets, and mentor-rated work with the mentor's feedback.

It is built on `course_progress`, so it can never disagree with the course page, and it only ever
reads the caller's own rows (nothing about anyone else, no answer keys, no reference answers, no
rater-only notes). Courses are the ones the learner is **actively enrolled** on, at the version they
are pinned to, and modules a trainer switched off for them are left out, as everywhere else.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from apps.activities.quiz import total_points as quiz_points
from apps.activities.registry import is_completable
from apps.catalog.models import Activity, ContentNode
from apps.enrollment import access
from apps.enrollment.models import Enrollment
from apps.manual_sim.models import SimSubmission

from . import concealed, services
from .models import ActivityAttempt


def learner_summary(user) -> dict[str, Any]:
    enrollments = list(
        Enrollment.objects.filter(
            user=user,
            state=Enrollment.State.ACTIVE,
            course__archived_at__isnull=True,
            version__state__in=access.RELEASED,
        )
        .select_related("course", "version__root_node")
        .order_by("-enrolled_at", "-id")
    )
    return {"courses": [public(_snapshot_course(user, e)) for e in enrollments]}


def _snapshot_course(user, enrollment: Enrollment) -> dict[str, Any]:
    """One course of the learner's summary, read under its quizzes' shared lock (see
    `locks.visibility_snapshot`), so a quiz being hidden is either all in or all out."""
    from . import locks

    with locks.visibility_snapshot(enrollment.version):
        return _course(user, enrollment, learner=True)


# Internal keys a learner never receives: the mentor's score is used to work out the course score
# but is not shown on My progress.
_INTERNAL_RATED = ("last_score",)


def public(course: dict[str, Any]) -> dict[str, Any]:
    """The learner's copy of a course summary: without the mentor scores, and without the
    per-kind breakdown of the course score (one of its parts is the mentor's average)."""
    from apps.debug_lab.services import public_item

    out = {
        **course,
        "rated": [
            {k: v for k, v in r.items() if k not in _INTERNAL_RATED} for r in course["rated"]
        ],
        # The trainer's Debug Lab scores, only where Debug Lab lets interns see them.
        "debug_lab": [public_item(d) for d in course.get("debug_lab", [])],
        "certification": {k: v for k, v in course["certification"].items() if k != "parts"},
    }
    out.pop("scorecard", None)  # the points scorecard includes mentor scores: staff only
    return out


def course_summary(user, enrollment: Enrollment) -> dict[str, Any]:
    """The full internal summary of one enrollment (mentor scores included): for staff views and
    for working out certificates. Never send this to the learner; use `public`."""
    return _course(user, enrollment)


def _schedule(payload: dict[str, Any], ordered) -> dict[str, Any]:
    plan = payload.get("schedule")
    if plan is None:
        return {}
    waiting = {lesson for lesson, why in payload["locked"].items() if why.get("opens_on")}
    return {
        "schedule": plan,
        "lessons_so_far": sum(1 for lesson in ordered if lesson.id not in waiting),
    }


def _quiz_status(state: str | None, pending: bool, count: int) -> str:
    if pending:
        return "awaiting_review"
    if state == "completed":
        return "passed"
    if state == "exhausted":
        return "not_passed"
    if state == "submitted":  # a held quiz (see `progress.release`): neither passed nor not
        return "submitted"
    return "in_progress" if count or state == "started" else "not_started"


def _course(user, enrollment: Enrollment, *, learner: bool = False) -> dict[str, Any]:
    """With `learner`, the learner's own view: quizzes hidden until they open (and lessons holding
    only those) are left out of every list and count. Without it (staff views, certificates),
    they count: the course isn't complete without them."""
    version = enrollment.version
    payload = services.course_progress(user, version.pk)
    disabled = access.disabled_node_ids(user, version)
    hidden = concealed.for_learner(user, version) if learner else concealed.NOTHING
    ordered = [
        lesson
        for lesson in services._lessons_in_order(version, disabled)
        if lesson.id not in hidden.lessons
    ]
    position = {lesson.id: i for i, lesson in enumerate(ordered)}
    titles = {lesson.id: lesson.title for lesson in ordered}
    completed = set(payload["completed_lessons"])
    next_id = payload["next_lesson_id"]

    from . import batch

    activities = batch.shared(
        "completable_activities",
        version.pk,
        lambda: [
            a
            for a in Activity.objects.filter(content_node__course_version=version).select_related(
                "content_node__parent"
            )
            if is_completable(a.activity_type, a.config)
        ],
    )
    placed: list[tuple[Activity, Any]] = []
    for activity in activities:
        lesson = services._lesson_of(activity)
        if activity.pk in hidden.activities:
            continue
        if lesson is not None and lesson.pk in position:  # in a module they have
            placed.append((activity, lesson))
    placed.sort(key=lambda pair: (position[pair[1].pk], pair[0].order, pair[0].pk))

    quizzes, practice, rated, debug_lab = [], [], [], []
    lab_results = (
        _debug_lab_results(user) if any(a.activity_type == "debug_lab" for a, _ in placed) else {}
    )
    ticket_ids = [a.pk for a, _ in placed if a.activity_type == "bot_sim"]
    tries = _tickets(user, ticket_ids, version)
    notes = _feedback(user, [a.pk for a, _ in placed if a.activity_type == "manual_sim"], version)

    for activity, lesson in placed:
        where = {
            "activity_id": activity.pk,
            "lesson_id": lesson.pk,
            "lesson_title": lesson.title,
            "title": activity.title,
        }
        if activity.activity_type == "mcq":
            s = payload["attempts"].get(activity.pk)
            count = s["count"] if s else 0
            pending = bool(s and s.get("pending"))
            state = payload["activities"].get(activity.pk)
            quizzes.append(
                {
                    **where,
                    "status": _quiz_status(state, pending, count),
                    "attempts_used": count + (1 if pending else 0),
                    "max_attempts": activity.max_attempts,
                    "best": s["best_score"] if s and count else None,
                    "latest": s["last_score"] if s and count else None,
                    # What the quiz is worth in points (for the scorecard's points total).
                    "points": quiz_points(activity.config),
                    "required": activity.is_required,
                }
            )
        elif activity.activity_type == "bot_sim":
            sim = payload["sim"].get(activity.pk) or {}
            done = tries.get(activity.pk, [])
            practice.append(
                {
                    **where,
                    "finished": len(done),
                    # Out of 5, like everywhere practice tickets are scored; never a percentage.
                    "average": round(sim["average"] * 5, 2)
                    if sim.get("average") is not None
                    else None,
                    "recent": [
                        {"at": at.isoformat(), "score": round(score * 5, 2)}
                        for at, score in done[-3:][::-1]
                    ],
                    "in_progress": bool(sim.get("live")),
                    "required": activity.is_required,
                }
            )
        elif activity.activity_type == "manual_sim":
            r = payload["rated"].get(activity.pk) or {}
            note = notes.get(activity.pk)
            rated.append(
                {
                    **where,
                    "status": r.get("status", "not_submitted"),
                    "revisions": r.get("revisions", 0),
                    # Internal only (see `public`): learners see the status and the mentor's words.
                    "last_score": r.get("last_score"),
                    "due_at": r.get("due_at"),  # already an ISO string
                    "overdue": bool(r.get("overdue")),
                    "feedback": note["comment"] if note else None,
                    "rated_at": note["at"] if note else None,
                    "required": activity.is_required,
                }
            )
        elif activity.activity_type == "debug_lab":
            from apps.debug_lab.services import item, key_of

            config = activity.config or {}
            result = lab_results.get(key_of(config))
            debug_lab.append(
                {
                    **where,
                    **item(result, config, payload["activities"].get(activity.pk)),
                    "required": activity.is_required,
                }
            )

    required_left = sum(1 for lesson in ordered if lesson.required and lesson.id not in completed)
    # Lessons where they have done something (opened a reading, started or submitted a quiz...).
    # A course or module with any is "in progress", even before a lesson is complete: a quiz
    # waiting for marks, failed with a try left, or with results held doesn't complete its lesson.
    touched = {lesson.pk for activity, lesson in placed if activity.pk in payload["activities"]}
    awaiting_lessons = set(payload["awaiting_review_lessons"])
    retake_lessons = set(payload.get("retake_lessons", []))
    course = {
        "course_id": version.course_id,
        "enrollment_id": enrollment.pk,
        "version_id": version.pk,
        "title": version.root_node.title if version.root_node else version.course.slug,
        "lessons_total": len(ordered),
        "lessons_done": len(completed),
        "lessons_awaiting_review": len(payload["awaiting_review_lessons"]),
        "started": bool(completed or awaiting_lessons or touched),
        "next_lesson": {"id": next_id, "title": titles[next_id]} if next_id in titles else None,
        "caught_up": bool(payload.get("caught_up")),
        # A weekly schedule: their weeks, and how many lessons have opened so far.
        **_schedule(payload, ordered),
        "modules": _modules(
            version,
            disabled,
            completed,
            awaiting_lessons,
            next_id,
            titles,
            touched,
            skip=hidden.lessons,
            retake=retake_lessons,
        ),
        "required_lessons_left": required_left,
        "quizzes": quizzes,
        "practice": practice,
        "rated": rated,
        "debug_lab": debug_lab,
    }
    from apps.certification import services as certification
    from apps.debug_lab.scorecard import scorecard

    course["certification"] = certification.standing(user, enrollment, course)
    # Points scored in the course and in Debug Lab, added up (staff only: see `public`).
    course["scorecard"] = scorecard(user, course)
    return course


def _modules(
    version,
    disabled,
    completed: set[int],
    awaiting: set[int],
    next_id,
    titles,
    touched: frozenset[int] | set[int] = frozenset(),
    *,
    skip: frozenset[int] = frozenset(),
    retake: set[int] | frozenset[int] = frozenset(),
) -> list[dict[str, Any]]:
    """The course's modules in order, each with how many of its lessons are done and every lesson
    with its state. A lesson waiting for marks is not done (as on the course page); switched-off
    modules and lessons are left out."""
    from . import batch

    lesson_rows, module_rows = batch.shared("module_index", version.pk, lambda: _index(version))
    lessons_by_module: dict[int, list[int]] = defaultdict(list)
    info: dict[int, tuple[str, bool]] = {}
    for module_id, lesson_id, title, required in lesson_rows:
        if lesson_id in skip or lesson_id in disabled:
            continue
        lessons_by_module[module_id].append(lesson_id)
        info[lesson_id] = (title, required)
    out = []
    for module in module_rows:
        if module.pk in disabled:
            continue
        lessons = lessons_by_module.get(module.pk, [])
        if not lessons:  # an empty module has nothing to finish; leave it out of the index
            continue
        done = sum(1 for lesson_id in lessons if lesson_id in completed)
        started = done or any(i in awaiting or i in touched for i in lessons)
        state = "done" if done == len(lessons) else "in_progress" if started else "not_started"
        nxt = next_id if next_id in lessons else None
        out.append(
            {
                "id": module.pk,
                "title": module.title,
                "lessons_total": len(lessons),
                "lessons_done": done,
                "lessons_awaiting_review": sum(1 for i in lessons if i in awaiting),
                "state": state,
                "next_lesson": {"id": nxt, "title": titles[nxt]} if nxt in titles else None,
                "lessons": [
                    {
                        "id": i,
                        "title": info[i][0],
                        "required": info[i][1],
                        "state": _lesson_state(i, completed, awaiting, next_id, retake),
                    }
                    for i in lessons
                ],
            }
        )
    return out


def _index(version) -> tuple[list[tuple], list[ContentNode]]:
    """(lesson rows (module, id, title, required), modules), each in course order."""
    lessons = list(
        ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.TOPIC)
        .order_by("order", "id")
        .values_list("parent_id", "id", "title", "is_required")
    )
    modules = list(
        ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.SEGMENT).order_by(
            "order", "id"
        )
    )
    return lessons, modules


def _lesson_state(
    lesson_id: int,
    completed: set[int],
    awaiting: set[int],
    next_id,
    retake: set[int] | frozenset[int] = frozenset(),
) -> str:
    if lesson_id in completed:
        return "done"
    if lesson_id in retake:
        return "retake"
    if lesson_id in awaiting:
        return "awaiting_review"
    return "next" if lesson_id == next_id else "not_started"


def _tickets(user, activity_ids: list[int], version=None) -> dict[int, list[tuple[Any, float]]]:
    """{activity id: [(when, scaled score)] oldest first} for finished practice tickets."""
    from . import batch

    out: dict[int, list[tuple[Any, float]]] = defaultdict(list)
    if not activity_ids:
        return out
    pre = (
        batch.preloaded("attempts", (user.pk, version.pk)) if version is not None else batch.MISSING
    )
    if pre is not batch.MISSING:
        wanted = set(activity_ids)
        # (activity, score, ..., submitted_at, id): oldest first, as below
        for r in sorted((r for r in pre if r[0] in wanted), key=lambda r: (r[6], r[7])):
            out[r[0]].append((r[6], r[1]))
        return out
    for activity_id, at, score in (
        ActivityAttempt.objects.filter(user=user, activity_id__in=activity_ids)
        .order_by("submitted_at", "id")
        .values_list("activity_id", "submitted_at", "score")
    ):
        out[activity_id].append((at, score))
    return out


def _feedback(user, activity_ids: list[int], version=None) -> dict[int, dict[str, Any]]:
    """The latest mentor comment on each simulation: only the comment and when it was given."""
    from . import batch

    out: dict[int, dict[str, Any]] = {}
    if not activity_ids:
        return out
    rows = (
        batch.preloaded("feedback", (user.pk, version.pk)) if version is not None else batch.MISSING
    )
    if rows is batch.MISSING:
        rows = (
            SimSubmission.objects.filter(
                case__user=user,
                case__activity_id__in=activity_ids,
                state=SimSubmission.State.RATED,
            )
            .order_by("case__activity_id", "revision")
            .values_list("case__activity_id", "overall_comment", "rated_at")
        )
    else:
        wanted = set(activity_ids)
        rows = [r for r in rows if r[0] in wanted]
    for activity_id, comment, at in rows:
        out[activity_id] = {"comment": comment or None, "at": at.isoformat() if at else None}
    return out


def _debug_lab_results(user):
    from apps.debug_lab.services import results_for

    return results_for(user)
