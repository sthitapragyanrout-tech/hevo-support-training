"""
Read models for the Admin Console's results screens: who has done what, with
which scores. Pure queries — no writes, no permission checks (the console
views authorise first).

The attempt rows are the source of truth for scores; `ActivityProgress` holds
each learner's current state per activity.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import Count, Max, OuterRef, Q
from django.db.models.functions import Lower

from apps.activities import quiz, video
from apps.activities.registry import ACTIVITY_TYPES, is_completable
from apps.catalog.models import Activity, ContentNode, CourseVersion
from apps.enrollment import access
from apps.enrollment.models import Enrollment, ModuleExclusion
from apps.manual_sim.models import QuizReview

from . import runs, schedules, watching
from .models import ActivityAttempt, ActivityProgress, LessonCompletion, VideoWatch

User = get_user_model()

SCORED_TYPES = [key for key, d in ACTIVITY_TYPES.items() if d.score is not None]

LEARNER_ORDERING = {
    "name": "sort_name",
    "-name": "-sort_name",
    "lessons": "lessons_completed",
    "-lessons": "-lessons_completed",
    "attempts": "quiz_attempts",
    "-attempts": "-quiz_attempts",
}


def display_name(user) -> str:
    full = f"{user.first_name} {user.last_name}".strip()
    return full or user.email or user.username


def _live_versions() -> Q:
    """The versions that have results to see: published ones, and any that someone is still
    enrolled on (a superseded version stays live for as long as a learner is on it)."""
    return Q(state=CourseVersion.State.PUBLISHED) | (
        Q(state=CourseVersion.State.ARCHIVED)
        & Q(pk__in=Enrollment.objects.filter(state=Enrollment.State.ACTIVE).values("version"))
    )


def course_options() -> list[dict[str, Any]]:
    """Courses with results to see: a published version, or learners still enrolled on one."""
    versions = (
        CourseVersion.objects.filter(_live_versions(), root_node__isnull=False)
        .select_related("root_node", "course")
        .order_by("course_id", "-version")
    )
    seen: set[int] = set()
    options = []
    for v in versions:
        if v.course_id in seen:
            continue
        seen.add(v.course_id)
        options.append(
            {"id": v.course_id, "title": v.root_node.title if v.root_node else v.course.slug}
        )
    return sorted(options, key=lambda o: o["title"].lower())


def learners_queryset(search: str = "", course_id: int | None = None, ordering: str = "name"):
    """Learners = people holding the learner role, anyone enrolled on a course, plus anyone
    who has done something (so a trainer who tried a quiz still shows up)."""
    active = (
        Q(role_assignments__role__name="learner")
        | Q(enrollments__state=Enrollment.State.ACTIVE)
        | Q(activity_progress__isnull=False)
        | Q(lesson_completions__isnull=False)
        | Q(activity_attempts__isnull=False)
    )
    ids = User.objects.filter(active).values("pk")
    qs = User.objects.filter(pk__in=ids)
    if search:
        qs = qs.filter(
            Q(username__icontains=search)
            | Q(email__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(employee_id__icontains=search)
        )
    if course_id is not None:
        started = (
            Q(
                pk__in=Enrollment.objects.filter(
                    course_id=course_id, state=Enrollment.State.ACTIVE
                ).values("user")
            )
            | Q(
                pk__in=ActivityProgress.objects.filter(
                    activity__content_node__course_version__course_id=course_id
                ).values("user")
            )
            | Q(
                pk__in=LessonCompletion.objects.filter(
                    node__course_version__course_id=course_id
                ).values("user")
            )
        )
        qs = qs.filter(started)
    qs = qs.annotate(
        lessons_completed=Count(
            "lesson_completions",
            filter=Q(lesson_completions__provisional=False)
            # A lesson switched off for them, or in a module that is, isn't part of their course.
            & ~Q(
                lesson_completions__node__parent__in=ModuleExclusion.objects.filter(
                    enrollment__user=OuterRef("pk")
                ).values("node")
            )
            & ~Q(
                lesson_completions__node__in=ModuleExclusion.objects.filter(
                    enrollment__user=OuterRef("pk")
                ).values("node")
            )
            & (
                Q(lesson_completions__node__course_version__course_id=course_id)
                if course_id is not None
                else Q()
            ),
            distinct=True,
        ),
        # Quizzes only: a practice ticket is not a quiz, and has its own rows.
        quiz_attempts=Count(
            "activity_attempts",
            filter=Q(activity_attempts__activity__activity_type="mcq")
            & (
                Q(activity_attempts__activity__content_node__course_version__course_id=course_id)
                if course_id is not None
                else Q()
            ),
            distinct=True,
        ),
    )
    qs = qs.annotate(sort_name=Lower("email"))
    return qs.order_by(LEARNER_ORDERING.get(ordering, "sort_name"), "pk")


def learner_row(user, last_activity) -> dict[str, Any]:
    return {
        "id": user.pk,
        "name": display_name(user),
        "email": user.email,
        "employee_id": user.employee_id,
        "lessons_completed": user.lessons_completed,
        "quiz_attempts": user.quiz_attempts,
        "last_activity": last_activity.isoformat() if last_activity else None,
    }


def last_activity_for(user_ids: list[int]) -> dict[int, Any]:
    """Most recent thing each learner did, across attempts, lessons, activities."""
    latest: dict[int, Any] = {}

    def fold(rows):
        for uid, when in rows:
            if when and (uid not in latest or when > latest[uid]):
                latest[uid] = when

    fold(
        ActivityAttempt.objects.filter(user_id__in=user_ids)
        .values("user_id")
        .annotate(t=Max("submitted_at"))
        .values_list("user_id", "t")
    )
    fold(
        LessonCompletion.objects.filter(user_id__in=user_ids)
        .values("user_id")
        .annotate(t=Max("completed_at"))
        .values_list("user_id", "t")
    )
    fold(
        ActivityProgress.objects.filter(user_id__in=user_ids)
        .values("user_id")
        .annotate(t=Max("started_at"))
        .values_list("user_id", "t")
    )
    return latest


def _lesson_title(activity: Activity) -> str:
    node = activity.content_node
    if node.kind == ContentNode.Kind.SUBTOPIC and node.parent is not None:
        return node.parent.title
    return node.title


def _module_title(activity: Activity) -> str:
    """The module (segment) an activity sits in, by name."""
    node: ContentNode | None = activity.content_node
    while node is not None and node.kind != ContentNode.Kind.SEGMENT:
        node = node.parent
    return node.title if node is not None else ""


def _lesson_id(activity: Activity) -> int:
    node = activity.content_node
    if node.kind == ContentNode.Kind.SUBTOPIC and node.parent_id is not None:
        return node.parent_id
    return node.pk


def _course_title(version: CourseVersion) -> str:
    return version.root_node.title if version.root_node else version.course.slug


def integrity_of(row) -> dict[str, Any] | None:
    """The exam-mode record of an attempt or waiting review, or None when it wasn't in exam mode.
    Only for callers holding `progress.view_integrity`: never put this in a learner's or mentor's
    payload."""
    if not row.exam_mode:
        return None
    reopens = getattr(row, "reopen_count", None)
    if row.left_count is None:  # in exam mode, but the browser didn't report
        return {
            "left_count": None,
            "away_seconds": None,
            "tab_switches": None,
            "window_switches": None,
            "trips": [],
            "reopens": reopens,
        }
    trips = [t for t in (row.away_trips or []) if isinstance(t, dict)]
    return {
        "left_count": row.left_count,
        "away_seconds": row.away_seconds,
        "tab_switches": sum(1 for t in trips if t.get("kind") == "tab"),
        "window_switches": sum(1 for t in trips if t.get("kind") == "window"),
        "trips": trips,
        # A scheduled quiz: times the learner reopened it while it ran (reloads included).
        "reopens": reopens,
    }


def attempt_rows(
    user, activity: Activity, *, include_integrity: bool = False
) -> list[dict[str, Any]]:
    rows = []
    # A marked written attempt: its marking, which shows the per-question marks and feedback.
    reviews = dict(
        QuizReview.objects.filter(
            user=user, activity=activity, state=QuizReview.State.RATED, attempt__isnull=False
        ).values_list("attempt_id", "pk")
    )
    for a in ActivityAttempt.objects.filter(user=user, activity=activity).order_by("number"):
        # Points, not questions, once a quiz has written ones (a bool is one point).
        earned, possible = quiz.tally(a.details)
        item: dict[str, Any] = {
            "number": a.number,
            "score": a.score,
            "correct": earned,
            "total": possible,
            "passed": a.passed,
            "submitted_at": a.submitted_at.isoformat(),
            "review_id": reviews.get(a.pk),
        }
        record = integrity_of(a) if include_integrity else None
        if record is not None:
            item["integrity"] = record
        rows.append(item)
    return rows


def sim_rows(user) -> dict[int, dict[str, Any]]:
    """A learner's practice tickets by activity: each session with its score, so a
    trainer can see how it went and open the transcript."""
    from apps.bot_sim.models import SimSession

    out: dict[int, dict[str, Any]] = {}
    for s in SimSession.objects.filter(user=user, preview=False).order_by("started_at", "id"):
        entry = out.setdefault(s.activity_id, {"sessions": [], "best_raw": None})
        result = s.result or {}
        raw = (result.get("score") or {}).get("raw")
        entry["sessions"].append(
            {
                "id": s.id,
                "state": s.state,
                "started_at": s.started_at.isoformat(),
                "raw": raw,
                "passed": result.get("passed"),
                "needs_review": bool(result.get("needs_review")),
                "reasons": result.get("review_reasons", []),
                "repeated": s.repeated,
                "abandon_reason": s.abandon_reason,
                "skip_reason": s.skip_reason,
            }
        )
        if raw is not None and (entry["best_raw"] is None or raw > entry["best_raw"]):
            entry["best_raw"] = raw
    for entry in out.values():
        scored = [t["raw"] for t in entry["sessions"] if t["state"] == "finished" and t["raw"]]
        entry["finished"] = len(scored)
        entry["average_raw"] = round(sum(scored) / len(scored), 2) if scored else None
        entry["skips"] = sum(1 for t in entry["sessions"] if t["abandon_reason"] == "skipped")
    return out


def rated_rows(user) -> dict[int, dict[str, Any]]:
    """A learner's mentor-rated simulations by activity (trainer's view)."""
    from apps.manual_sim import reporting as manual

    return manual.for_trainer(user)


def _sim_for(sims: dict[int, dict[str, Any]], activity: Activity) -> dict[str, Any] | None:
    """The practice tickets of a learner for one activity, with the quota they are working to."""
    if activity.activity_type != "bot_sim":
        return None
    from apps.activities import bot_sim as cfg

    mine = sims.get(activity.id) or {
        "sessions": [], "best_raw": None, "finished": 0, "average_raw": None, "skips": 0,
    }  # fmt: skip
    return {**mine, "required": cfg.required_tickets(activity.config)}


def watch_row(watch: VideoWatch | None, activity: Activity) -> dict[str, Any] | None:
    """How much of a video was watched, and anything a trainer should look at.
    `None` for every other kind of activity."""
    if activity.activity_type != "video":
        return None
    if video.is_self_reported(activity.config):
        # Nothing to measure: the learner said so (the activity's state tells whether).
        return {
            "watched_fraction": None,
            "needs_review": False,
            "reasons": [],
            "fidelity": "self_reported",
        }
    if watch is None:
        return {"watched_fraction": 0.0, "needs_review": False, "reasons": [], "fidelity": None}
    return {
        "watched_fraction": (
            round(min(watch.credited_seconds / watch.duration, 1.0), 4) if watch.duration else 0.0
        ),
        "needs_review": watch.needs_review,
        "reasons": watching.review_text(watch.review_reasons),
        "fidelity": watch.fidelity,
    }


def learner_detail(user, *, include_integrity: bool = False) -> dict[str, Any]:
    """One learner: for each course they've touched, lessons done and every
    completable activity with its state and (for quizzes) every attempt."""
    # A scheduled-quiz attempt whose time ran out is submitted before it is reported.
    runs.finalize_expired(user=user)
    progress_by_activity = {
        p.activity_id: p
        for p in ActivityProgress.objects.filter(user=user).select_related("activity", "marked_by")
    }
    version_ids = set(
        ActivityProgress.objects.filter(user=user).values_list(
            "activity__content_node__course_version_id", flat=True
        )
    ) | set(
        LessonCompletion.objects.filter(user=user).values_list("node__course_version_id", flat=True)
    )
    versions = CourseVersion.objects.filter(pk__in=version_ids).select_related(
        "root_node", "course"
    )
    # A lesson awaiting a mentor's rating is not counted as done.
    done_lessons = set(
        LessonCompletion.objects.filter(user=user, provisional=False).values_list(
            "node_id", flat=True
        )
    )
    watches = {w.activity_id: w for w in VideoWatch.objects.filter(user=user)}
    # Quiz attempts whose written answers are waiting for marks.
    waiting_reviews = {
        r.activity_id: r
        for r in QuizReview.objects.filter(user=user, state=QuizReview.State.SUBMITTED)
    }
    waiting_marks = set(waiting_reviews)
    sims = sim_rows(user)
    rated = rated_rows(user)
    from apps.debug_lab import services as debug_lab

    lab_results = debug_lab.results_for(user)
    courses = []
    for version in versions.order_by("course_id", "-version"):
        # Modules and lessons switched off for this learner are not part of their course: they
        # don't count towards the totals and aren't listed (what they did there is kept).
        off = access.disabled_node_ids(user, version)
        lessons = ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.TOPIC)
        if off:
            lessons = lessons.exclude(Q(parent_id__in=off) | Q(pk__in=off))
        lessons_total = lessons.count()
        lessons_done = lessons.filter(pk__in=done_lessons).count()
        activities = []
        earlier: list[dict[str, Any]] = []
        for activity in (
            Activity.objects.filter(content_node__course_version=version)
            .select_related("content_node__parent__parent")
            # Module, then lesson, then the activity's place in it (sections sit in lessons).
            .order_by(
                "content_node__parent__order",
                "content_node__parent_id",
                "content_node__order",
                "order",
                "id",
            )
        ):
            if not is_completable(activity.activity_type, activity.config):
                continue
            switched_off = access.is_in(activity.content_node, off)
            row = progress_by_activity.get(activity.id)
            # Work in a switched-off module or lesson is kept, and shown apart (it no longer counts)
            # so an admin can still see it, for example a first assessment set before the other one.
            if switched_off and row is None and activity.id not in waiting_marks:
                continue
            scored = activity.activity_type in SCORED_TYPES
            attempts = (
                attempt_rows(user, activity, include_integrity=include_integrity) if scored else []
            )
            entry: dict[str, Any] = {
                "id": activity.id,
                "title": activity.title,
                "type": activity.activity_type,
                "lesson": _lesson_title(activity),
                "lesson_id": _lesson_id(activity),
                "required": activity.is_required,
                "state": row.state if row else "not_started",
                # An admin marked it complete for them (`progress.marking`), not watched or read.
                "marked_by": (
                    {"name": display_name(row.marked_by), "at": row.completed_at}
                    if row is not None and row.marked_by is not None
                    else None
                ),
                "scored": scored,
                "awaiting_review": activity.id in waiting_marks,
                "best_score": max((a["score"] for a in attempts), default=None),
                "attempts": attempts,
                "max_attempts": activity.max_attempts,
                "watch": watch_row(watches.get(activity.id), activity),
                "sim": _sim_for(sims, activity),
                "rated": rated.get(activity.id) if activity.activity_type == "manual_sim" else None,
            }
            if activity.activity_type == "debug_lab":
                config = activity.config or {}
                entry["debug_lab"] = debug_lab.item(
                    lab_results.get(debug_lab.key_of(config)),
                    config,
                    row.state if row else None,
                )
            if schedules.is_scheduled(activity):
                entry["schedule"] = schedules.effective(activity).payload()
                entry["run"] = runs.status(row)
            waiting = waiting_reviews.get(activity.id)
            if include_integrity and waiting is not None:
                record = integrity_of(waiting)
                if record is not None:
                    entry["awaiting_integrity"] = {"number": waiting.attempt_no, **record}
            if switched_off:
                entry["module"] = _module_title(activity)
                earlier.append(entry)
            else:
                activities.append(entry)
        courses.append(
            {
                "course_id": version.course_id,
                "version_id": version.pk,
                "title": _course_title(version),
                "version": version.version,
                "state": version.state,
                "lessons_total": lessons_total,
                "lessons_completed": lessons_done,
                "activities": activities,
                # What they did in modules since switched off for them: not part of the course
                # any more, but kept and shown to admins.
                "switched_off": earlier,
            }
        )
    return {
        "id": user.pk,
        "name": display_name(user),
        "email": user.email,
        "employee_id": user.employee_id,
        "courses": courses,
    }


def _quiz_related(qs):
    return qs.select_related(
        "content_node__parent",
        "content_node__course_version__root_node",
        "content_node__course_version__course",
    )


def _newest_first(group: list[Activity]) -> list[Activity]:
    return sorted(group, key=lambda a: (-a.content_node.course_version.version, -a.pk))


def copies(activity: Activity) -> list[Activity]:
    """This quiz as it is in every live version of its course, newest version first.

    Publishing a course copies each quiz into the new version (`Activity.origin` points back), and
    learners stay on the version they enrolled on, so one quiz can have learners on several copies.
    The admin sees, runs and publishes them as one quiz. The quiz asked about is always included."""
    course_id = activity.content_node.course_version.course_id
    candidates = list(
        _quiz_related(
            Activity.objects.filter(
                Q(content_node__course_version__in=CourseVersion.objects.filter(_live_versions()))
                | Q(pk=activity.pk),
                activity_type=activity.activity_type,
                content_node__course_version__course_id=course_id,
            )
        )
    )
    root_of = schedules.roots([c.pk for c in candidates])
    mine = root_of[activity.pk]
    return _newest_first([c for c in candidates if root_of[c.pk] == mine])


def quiz_rows(course_id: int | None = None) -> list[dict[str, Any]]:
    """Every scored activity in a live version (see `_live_versions`), with how learners did. A
    quiz's copies in several live versions (see `copies`) make one row, named after the newest."""
    activities = _quiz_related(
        Activity.objects.filter(
            activity_type__in=SCORED_TYPES,
            content_node__course_version__in=CourseVersion.objects.filter(_live_versions()),
        )
    ).order_by("content_node__course_version__course_id", "id")
    if course_id is not None:
        activities = activities.filter(content_node__course_version__course_id=course_id)
    found = list(activities)
    ids = [a.id for a in found]
    root_of = schedules.roots(ids)
    groups: dict[int, list[Activity]] = defaultdict(list)
    for a in found:
        groups[root_of[a.id]].append(a)
    # Scores are per learner across the copies: their best on whichever copy they took.
    best: dict[int, dict[int, float]] = defaultdict(dict)
    for activity_id, user_id, score in ActivityAttempt.objects.filter(
        activity_id__in=ids
    ).values_list("activity_id", "user_id", "score"):
        root = root_of[activity_id]
        best[root][user_id] = max(score, best[root].get(user_id, 0.0))
    states: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for activity_id, state in ActivityProgress.objects.filter(activity_id__in=ids).values_list(
        "activity_id", "state"
    ):
        states[root_of[activity_id]][state] += 1
    waiting: dict[int, int] = defaultdict(int)
    for activity_id in QuizReview.objects.filter(
        activity_id__in=ids, state=QuizReview.State.SUBMITTED
    ).values_list("activity_id", flat=True):
        waiting[root_of[activity_id]] += 1
    from . import visibility

    seen = visibility.of_roots(groups)
    rows = []
    for root, group in groups.items():
        a = _newest_first(group)[0]
        scores = list(best[root].values())
        version = a.content_node.course_version
        rows.append(
            {
                "id": a.id,
                "title": a.title,
                "course": _course_title(version),
                "course_id": version.course_id,
                "version": version.version,
                "versions": len(group),
                "lesson": _lesson_title(a),
                "required": a.is_required,
                "learners": len(scores),
                "passed": states[root]["completed"],
                "not_passed": states[root]["exhausted"],
                "in_progress": states[root]["started"],
                "awaiting_review": waiting[root],
                "average_best_score": sum(scores) / len(scores) if scores else None,
                "visibility": seen[root].mode if root in seen else "shown",
            }
        )
    return rows


def _copy_learner_rows(activity: Activity, is_held: bool) -> list[dict[str, Any]]:
    """The learner rows of one copy of a quiz (see `quiz_detail`)."""
    rows = []
    progress = {
        p.user_id: p
        for p in ActivityProgress.objects.filter(activity=activity).select_related("user")
    }
    attempts_by_user: dict[int, list[ActivityAttempt]] = defaultdict(list)
    for a in (
        ActivityAttempt.objects.filter(activity=activity).select_related("user").order_by("number")
    ):
        attempts_by_user[a.user_id].append(a)
    users = {a[0].user_id: a[0].user for a in attempts_by_user.values()}
    users.update({uid: p.user for uid, p in progress.items()})
    waiting_users = {
        r.user_id: r
        for r in QuizReview.objects.filter(
            activity=activity, state=QuizReview.State.SUBMITTED
        ).select_related("user")
    }
    users.update({uid: r.user for uid, r in waiting_users.items()})
    marked: dict[int, list[dict[str, int]]] = defaultdict(list)
    for uid, number, pk in (
        QuizReview.objects.filter(
            activity=activity, state=QuizReview.State.RATED, attempt__isnull=False
        )
        .order_by("attempt__number")
        .values_list("user_id", "attempt__number", "pk")
    ):
        marked[uid].append({"number": number, "review_id": pk})
    if is_held:
        # A scheduled quiz's page is where an admin runs the exam, so it lists everyone who can
        # take it (enrolled on this version with its module and lesson on), not only those who
        # started.
        node = activity.content_node
        within = {i for i in (access.module_id_of(node), access.lesson_id_of(node)) if i}
        enrolled = Enrollment.objects.filter(
            version=activity.content_node.course_version, state=Enrollment.State.ACTIVE
        ).select_related("user")
        enrolled = enrolled.exclude(
            pk__in=ModuleExclusion.objects.filter(node_id__in=within).values("enrollment_id")
        )
        for e in enrolled:
            users.setdefault(e.user_id, e.user)
    version = activity.content_node.course_version.version
    for uid, user in users.items():
        tries = attempts_by_user.get(uid, [])
        extra: dict[str, Any] = {}
        if is_held:
            # Where each learner stands on the way to published results.
            running = uid in progress and progress[uid].run_started_at is not None
            published = bool(tries and tries[-1].results_published_at)
            extra["run"] = runs.status(progress.get(uid))
            extra["release_status"] = (
                "in_progress"
                if running
                else "awaiting_marks"
                if uid in waiting_users
                else "published"
                if published
                else "ready"
                if tries
                else "not_started"
            )
        rows.append(
            {
                **extra,
                "user_id": uid,
                # The copy this learner is on: the one an admin action for them acts on.
                "activity_id": activity.id,
                "version": version,
                "name": display_name(user),
                "email": user.email,
                "state": progress[uid].state if uid in progress else "not_started",
                "awaiting_review": uid in waiting_users,
                "attempts": len(tries) + (1 if uid in waiting_users else 0),
                "best_score": max((t.score for t in tries), default=None),
                "last_score": tries[-1].score if tries else None,
                "last_attempt_at": tries[-1].submitted_at.isoformat() if tries else None,
                # Each marked written attempt, to open its per-question marks and feedback.
                "marked": marked.get(uid, []),
            }
        )
    return rows


def quiz_detail(activity: Activity) -> dict[str, Any]:
    """One quiz's results, across its copies in every live version (see `copies`): one list of
    learners, each row naming the copy they are on. Asked for by any copy's id, it answers the same,
    named after the newest copy."""
    from . import release

    group = copies(activity)
    newest = group[0]
    held_copies = [c for c in group if release.held(c)]
    schedulable = held_copies or [
        c for c in group if c.activity_type == "mcq" and schedules.may_schedule(c.config)
    ]
    if held_copies:
        runs.finalize_expired()  # so the counts below are up to date
    rows = []
    for c in group:
        rows.extend(_copy_learner_rows(c, release.held(c)))
    rows.sort(key=lambda r: (str(r["name"]).lower(), r["user_id"], -r["version"]))
    version = newest.content_node.course_version
    return {
        "id": newest.id,
        "title": newest.title,
        "course": _course_title(version),
        "version": version.version,
        "versions": sorted({c.content_node.course_version.version for c in group}, reverse=True),
        "lesson": _lesson_title(newest),
        "max_attempts": newest.max_attempts,
        "learners": rows,
        "visibility": _visibility(newest),
        # Times and the Results box for a quiz with times; for an exam-mode quiz without any yet,
        # only the schedule, so an admin can give it some here (every version at once).
        **({"release": release.readiness(held_copies[0])} if held_copies else {}),
        **({"schedule": schedules.describe(schedulable[0])} if schedulable else {}),
    }


def _visibility(activity: Activity) -> dict[str, Any] | None:
    from . import visibility

    return visibility.describe(activity) if activity.activity_type == "mcq" else None


INTEGRITY_COLUMNS = 5


def _integrity_cells(row) -> list[Any]:
    """The exam-mode columns: tab switches, clicks into another window, minutes away, the
    questions open when the learner left, and (a scheduled quiz) times it was reopened. Blank
    when the attempt wasn't in exam mode; "Not reported" when it was but the browser sent
    nothing."""
    record = integrity_of(row)
    if record is None:
        return [""] * INTEGRITY_COLUMNS
    reopened = "" if record["reopens"] is None else record["reopens"]
    if record["left_count"] is None:
        return ["Not reported", "", "", "", reopened]
    questions = sorted({t["question"] for t in record["trips"] if t.get("question")})
    return [
        record["tab_switches"],
        record["window_switches"],
        round((record["away_seconds"] or 0) / 60, 1),
        ", ".join(f"Q{q}" for q in questions),
        reopened,
    ]


def export_rows(course_id: int | None = None, *, include_integrity: bool = False):
    """One row per attempt (quizzes, practice tickets, mentor ratings): the spreadsheet a manager
    asks for. `include_integrity` (callers holding `progress.view_integrity` only) adds the two
    exam-mode columns."""
    attempts = ActivityAttempt.objects.select_related(
        "user",
        "activity__content_node__course_version__root_node",
        "activity__content_node__course_version__course",
    ).order_by(
        "activity__content_node__course_version__course_id", "activity_id", "user_id", "number"
    )
    if course_id is not None:
        attempts = attempts.filter(activity__content_node__course_version__course_id=course_id)
    for a in attempts.iterator():
        version = a.activity.content_node.course_version
        kind = a.activity.activity_type
        scored_out_of_five = kind in ("bot_sim", "manual_sim")
        yield [
            a.user.email,
            display_name(a.user),
            a.user.employee_id or "",
            _course_title(version),
            version.version,
            a.activity.title,
            a.number,
            # Practice tickets and mentor ratings are scored out of 5, never as a percent.
            "" if scored_out_of_five else round(a.score * 100),
            "Passed" if a.passed else "Not passed",
            a.submitted_at.isoformat(),
            {"bot_sim": "Practice ticket", "manual_sim": "Mentor-rated"}.get(kind, "Quiz"),
            round(a.score * 5, 2) if scored_out_of_five else "",
            *(_integrity_cells(a) if include_integrity else []),
        ]
    # Quiz attempts whose written answers are still waiting for marks have no score yet; say so
    # rather than listing them as "Not passed".
    waiting = QuizReview.objects.filter(state=QuizReview.State.SUBMITTED).select_related(
        "user",
        "activity__content_node__course_version__root_node",
        "activity__content_node__course_version__course",
    )
    if course_id is not None:
        waiting = waiting.filter(activity__content_node__course_version__course_id=course_id)
    for r in waiting.order_by("submitted_at", "id"):
        version = r.activity.content_node.course_version
        yield [
            r.user.email,
            display_name(r.user),
            r.user.employee_id or "",
            _course_title(version),
            version.version,
            r.activity.title,
            r.attempt_no,
            "",
            "Awaiting review",
            r.submitted_at.isoformat(),
            "Quiz",
            "",
            *(_integrity_cells(r) if include_integrity else []),
        ]
    yield from _debug_lab_export(course_id, include_integrity)


def _debug_lab_export(course_id: int | None, include_integrity: bool):
    """Debug Lab work has no attempts here: one row per enrolled person and Debug Lab activity
    that Debug Lab has reported on, with the trainer's score over the graded incidents."""
    from apps.debug_lab.models import DebugLabResult
    from apps.debug_lab.services import key_of

    found = Activity.objects.filter(activity_type="debug_lab").select_related(
        "content_node__course_version__root_node", "content_node__course_version__course"
    )
    if course_id is not None:
        found = found.filter(content_node__course_version__course_id=course_id)
    activities = list(found.order_by("content_node__course_version__course_id", "id"))
    if not activities:
        return
    version_ids = {a.content_node.course_version_id for a in activities}
    enrolled: dict[int, list] = {}
    for e in Enrollment.objects.filter(
        version_id__in=version_ids, state=Enrollment.State.ACTIVE
    ).select_related("user"):
        enrolled.setdefault(e.version_id, []).append(e.user)
    users = {u.pk for people in enrolled.values() for u in people}
    results = {
        (r.user_id, r.source, r.part): r for r in DebugLabResult.objects.filter(user_id__in=users)
    }
    done = set(
        ActivityProgress.objects.filter(
            activity__in=activities, state=ActivityProgress.State.COMPLETED
        ).values_list("user_id", "activity_id")
    )
    for activity in activities:
        version = activity.content_node.course_version
        config = activity.config or {}
        for user in sorted(enrolled.get(version.pk, []), key=lambda u: u.pk):
            result = results.get((user.pk, *key_of(config)))
            if result is None:
                continue
            score = result.score
            yield [
                user.email,
                display_name(user),
                user.employee_id or "",
                _course_title(version),
                version.version,
                activity.title,
                "",
                "" if score is None else round(score * 100),
                "Complete" if (user.pk, activity.pk) in done else "In progress",
                result.snapshot_at.isoformat(),
                "Debug Lab",
                "",
                *([""] * INTEGRITY_COLUMNS if include_integrity else []),
            ]
