"""
Recording what a learner has done. Every rule lives here; the views only
translate to HTTP.

  * A learner records against, and sees, only the course version they are *enrolled* on
    (`enrollment.access.can_use`): drafts are the author's workspace, an unenrolled learner has
    no courses, and a version that was since superseded stays theirs until they are moved.
  * Only activity types the platform can complete today are recordable
    (`registry.is_completable`); others render as "coming later" and never
    block a lesson.
  * Scored types (a quiz) are completed by *passing*: `submit_attempt` judges
    the answers on the server, records the attempt, and completes the
    activity on a pass. Self-attested completion is refused for them.
  * A lesson can be completed once every *required, completable* activity in
    it — its own and its sections' — is finished: passed, or (for a scored
    activity) out of attempts. A learner is never trapped by a failed quiz;
    every attempt and score stays on record.
  * Everything is idempotent and undoable.
"""

from __future__ import annotations

from contextlib import nullcontext
from functools import partial
from types import SimpleNamespace
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps import lockorder
from apps.activities import quiz, video
from apps.activities.registry import get_type, is_completable
from apps.catalog.models import Activity, ContentNode, CourseVersion
from apps.enrollment import access

from . import concealed, release, schedules, sequencing, weeks
from . import locks as locks_
from .models import ActivityAttempt, ActivityProgress, LessonCompletion


class ProgressError(Exception):
    status_code = 400
    # More for the response body, beside `detail` (e.g. the deadline for `NotDue`).
    extra: dict = {}

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(ProgressError):
    status_code = 404


class NotCompletable(ProgressError):
    status_code = 400


class BadAnswers(ProgressError):
    status_code = 400


class AttemptNotAllowed(ProgressError):
    """Already passed, or out of attempts."""

    status_code = 409


class Paused(ProgressError):
    """An admin paused the attempt: nothing can be saved or submitted until it is resumed."""

    status_code = 423

    def __init__(self):
        super().__init__("An administrator has paused your attempt. Your answers so far are saved.")
        self.extra = {"paused": True}


class NotDue(ProgressError):
    """The browser's countdown reached zero but the deadline kept on the server hasn't (an admin
    gave more time): the attempt carries on, with the deadline as it is now."""

    status_code = 409

    def __init__(self, deadline, now):
        super().__init__("You have more time.")
        self.extra = {
            "not_due": True,
            "deadline": deadline.isoformat(),
            "server_now": now.isoformat(),
        }


def refuse_if_held(user, node: ContentNode) -> None:
    """A learner's write in a module their group switched off while they had a practice ticket
    open in it: the module stays theirs to read until that ticket ends, but nothing new is
    recorded in it (`enrollment.rules`). Refused like a module that is off."""
    from apps.enrollment import rules

    if rules.is_node_held(user, node):
        raise NotFound("That activity isn’t available.")


class QuizLocked(ProgressError):
    """An admin hid this quiz; the learner, who has attempted it, still sees it and their results
    but can't start, carry on with, save, submit or reset an attempt until it is shown again.
    Said neutrally: the learner isn't told it was hidden."""

    status_code = 409

    def __init__(self):
        super().__init__("This quiz is paused. You can come back to it later.")
        self.extra = {"quiz_paused": True}


def refuse_if_hidden(user, activity: Activity) -> None:
    """A learner's write to their attempt at this quiz, checked under the quiz's shared lock
    (`locks.learner_quiz`) so an admin hiding it can't slip in between the check and the write."""
    if activity.activity_type != "mcq":
        return
    hidden = concealed.for_learner(user, activity.content_node.course_version)
    if activity.pk in hidden.activities:
        raise NotFound("That activity isn’t available.")
    if activity.pk in hidden.locked:
        raise QuizLocked()


class ResetNotAllowed(ProgressError):
    status_code = 403


class LessonLocked(ProgressError):
    """The course goes in order and an earlier lesson isn't finished yet."""

    status_code = 409

    def __init__(self, blocked_by_title: str | None, blocked_by_id: int | None):
        # Behind a quiz hidden until it opens: say only that it opens later, never its name.
        super().__init__(
            f"Finish “{blocked_by_title}” first."
            if blocked_by_title
            else f"This opens after {concealed.LATER}."
        )
        self.blocked_by = blocked_by_id


class LessonWaiting(LessonLocked):
    """The lesson's week of the course's weekly schedule hasn't opened for the learner yet."""

    def __init__(self, opens_on):
        ProgressError.__init__(self, f"This lesson opens on {opens_on:%a %-d %b}.")
        self.blocked_by = None
        self.opens_on = opens_on


class LessonBlocked(ProgressError):
    """The lesson still has required activities to finish."""

    status_code = 409

    def __init__(self, pending: list[int], *, more_later: bool = False):
        n = len(pending)
        noun = "activity" if n == 1 else "activities"
        super().__init__(
            # Only a quiz hidden until it opens is left: no count, nothing to name.
            "This lesson can’t be completed yet: there is more to come in it."
            if more_later and not n
            else f"Finish the {n} required {noun} in this lesson first."
        )
        self.pending = pending


def _activity(activity_id: int, user) -> Activity:
    try:
        # `parent__parent` so a section's module is known without another query.
        activity = Activity.objects.select_related(
            "content_node__course_version__course", "content_node__parent__parent"
        ).get(pk=activity_id)
    except Activity.DoesNotExist as exc:
        raise NotFound("That activity doesn’t exist.") from exc
    if not access.can_use(user, activity.content_node.course_version):
        raise NotFound("That activity isn’t available.")
    # A module or lesson switched off for this learner is refused like a course they aren't on.
    if access.is_node_disabled(user, activity.content_node):
        raise NotFound("That activity isn’t available.")
    # A quiz hidden until it opens is refused as if it didn't exist (see `concealed`).
    if activity.activity_type == "mcq" and activity.pk in _concealed(user, activity).activities:
        raise NotFound("That activity isn’t available.")
    if not is_completable(activity.activity_type, activity.config):
        raise NotCompletable("This kind of activity can’t be completed yet.")
    return activity


def _concealed(user, activity: Activity) -> concealed.Hidden:
    return concealed.for_learner(user, activity.content_node.course_version)


def _is_scored(activity: Activity) -> bool:
    descriptor = get_type(activity.activity_type)
    return descriptor is not None and descriptor.score is not None


def _is_tracked(activity: Activity) -> bool:
    descriptor = get_type(activity.activity_type)
    return descriptor is not None and descriptor.completion == "tracked"


def _self_attested(activity_id: int, user) -> Activity:
    activity = _activity(activity_id, user)
    refuse_if_held(user, activity.content_node)
    if _is_scored(activity):
        raise NotCompletable("This activity is completed by passing it.")
    # A Drive video can't be measured, so the learner confirms it, like a reading.
    if _is_tracked(activity) and not video.is_self_reported(activity.config):
        raise NotCompletable("This activity is completed by watching it.")
    descriptor = get_type(activity.activity_type)
    if descriptor is not None and descriptor.completion == "external":
        if activity.activity_type == "manual_sim":
            raise NotCompletable("This activity is completed when a mentor passes your work.")
        if activity.activity_type == "debug_lab":
            raise NotCompletable("This activity completes in Debug Lab.")
        raise NotCompletable("This activity is completed by finishing the practice ticket.")
    return activity


def _lesson_of(activity: Activity) -> ContentNode | None:
    node = activity.content_node
    if node.kind == ContentNode.Kind.TOPIC:
        return node
    if node.kind == ContentNode.Kind.SUBTOPIC:
        return node.parent
    return None


# ----------------------------------------------------------------- sequencing


def _lessons_in_order(
    version: CourseVersion, off: frozenset[int] = frozenset()
) -> list[sequencing.LessonRef]:
    """The course's lessons, modules in order and lessons within them. Lessons
    switched off for this learner (or in a module that is) are left out, so the order never waits
    on one they can't open."""
    from . import batch

    def load() -> list[sequencing.LessonRef]:
        nodes = ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.TOPIC)
        if off:
            nodes = nodes.exclude(Q(parent_id__in=off) | Q(pk__in=off))
        nodes = nodes.order_by("parent__order", "parent_id", "order", "id")
        return [sequencing.LessonRef(n.id, n.title, n.is_required) for n in nodes]

    return list(batch.shared("lessons_in_order", (version.pk, frozenset(off)), load))


def _assert_lesson_open(user, lesson: ContentNode | None) -> None:
    """Refuse to record anything against a lesson the learner can't open yet."""
    locked = lock_of(user, lesson)
    if locked is not None:
        raise locked


def lock_of(user, lesson: ContentNode | None) -> LessonLocked | None:
    """Why this lesson isn't open to the learner yet (None = it is open). The
    single place sequencing is applied; recording progress and serving a
    lesson's media both ask it."""
    if lesson is None:
        return None
    version = lesson.course_version
    disabled = access.disabled_node_ids(user, version)
    # A weekly schedule: is the lesson's week open for them yet? (Any course, in order or not.)
    waiting = weeks.waiting_lessons(version, weeks.for_learner(user, version, disabled=disabled))
    if version.learning_order != sequencing.SEQUENTIAL and lesson.pk not in waiting:
        return None
    lessons = _lessons_in_order(version, disabled)
    completed = set(
        LessonCompletion.objects.filter(user=user, node__course_version=version).values_list(
            "node_id", flat=True
        )
    )
    state = sequencing.lesson_availability(lessons, completed, version.learning_order, waiting).get(
        lesson.pk
    )
    if state is not None and state.locked and state.opens_on is not None:
        return LessonWaiting(state.opens_on)
    if state is not None and state.locked and state.blocked_by is not None:
        if state.blocked_by in concealed.for_learner(user, version).lessons:
            return LessonLocked(None, None)
        title = next(lesson_.title for lesson_ in lessons if lesson_.id == state.blocked_by)
        return LessonLocked(title, state.blocked_by)
    return None


def lesson_of(activity: Activity) -> ContentNode | None:
    return _lesson_of(activity)


# ------------------------------------------------------------------ activities


def start_activity(user, activity_id: int, *, attempt: bool = False) -> str:
    """Mark the activity started. With `attempt`, the learner is beginning a quiz attempt: note
    when, and whether the quiz is in exam mode, so that setting holds until they submit. (A
    scheduled quiz's attempt goes through `start_run` instead.)"""
    from . import locks

    activity = _activity(activity_id, user)
    refuse_if_held(user, activity.content_node)
    _assert_lesson_open(user, _lesson_of(activity))
    with transaction.atomic():
        locks.learner_quiz(activity)
        refuse_if_hidden(user, activity)
        now = timezone.now()
        row, _ = ActivityProgress.objects.get_or_create(
            user=user, activity=activity, defaults={"started_at": now}
        )
        if attempt and activity.activity_type == "mcq":
            row.run_started_at = now
            row.run_exam_mode = quiz.exam_mode(activity.config)
            row.save(update_fields=["run_started_at", "run_exam_mode"])
        return row.state


def start_attempt(user, activity_id: int) -> dict:
    """The learner pressed Start on a quiz. A scheduled quiz starts (or carries on with) its run
    and hands out the questions (`runs.start`); any other quiz just notes the start, as before."""
    from . import runs

    activity = _activity(activity_id, user)
    refuse_if_held(user, activity.content_node)
    if schedules.is_scheduled(activity):
        _assert_lesson_open(user, _lesson_of(activity))
        return {"state": ActivityProgress.State.STARTED, "run": runs.start(user, activity)}
    return {"state": start_activity(user, activity_id, attempt=True)}


def resume_run(user, activity_id: int) -> dict:
    from . import runs

    activity = _scheduled(activity_id, user)
    refuse_if_held(user, activity.content_node)
    return runs.resume(user, activity)


def autosave_run(user, activity_id: int, answers, session) -> dict:
    from . import runs

    activity = _scheduled(activity_id, user)
    refuse_if_held(user, activity.content_node)
    return runs.autosave(user, activity, answers, session)


def run_state(user, activity_id: int) -> dict:
    """The open attempt's state for the learner's screen to check (see `runs.state`). A run whose
    time ran out is submitted first, so the answer is up to date."""
    from . import runs

    activity = _scheduled(activity_id, user)
    runs._finalize_if_expired(user, activity)
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    return runs.state(row, timezone.now())


def _scheduled(activity_id: int, user) -> Activity:
    activity = _activity(activity_id, user)
    _assert_lesson_open(user, _lesson_of(activity))
    if not schedules.is_scheduled(activity):
        raise NotCompletable("This quiz has no schedule.")
    return activity


@transaction.atomic
def complete_activity(user, activity_id: int) -> str:
    activity = _self_attested(activity_id, user)
    _assert_lesson_open(user, _lesson_of(activity))
    now = timezone.now()
    row, _ = ActivityProgress.objects.get_or_create(
        user=user, activity=activity, defaults={"started_at": now}
    )
    if row.state != ActivityProgress.State.COMPLETED:
        row.state = ActivityProgress.State.COMPLETED
        row.completed_at = now
        row.save(update_fields=["state", "completed_at"])
    return row.state


@transaction.atomic
def uncomplete_activity(user, activity_id: int) -> str | None:
    """Back to "started". If that activity was needed for an already
    completed lesson, the lesson is reopened too (it is no longer true)."""
    activity = _self_attested(activity_id, user)
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    if row is None:
        return None
    if row.state == ActivityProgress.State.COMPLETED:
        row.state = ActivityProgress.State.STARTED
        row.completed_at = None
        row.marked_by = None
        row.save(update_fields=["state", "completed_at", "marked_by"])
        lesson = _lesson_of(activity)
        if lesson is not None and activity.is_required:
            LessonCompletion.objects.filter(user=user, node=lesson).delete()
    return row.state


# -------------------------------------------------------------------- attempts


# A scheduled quiz with results held: the same refusal whether it was passed or the tries are
# used up, so the reason never gives the result away.
HELD_NO_MORE_TRIES = "You’ve already submitted this quiz. Ask your trainer if you need another try."


def lock_attempts(
    user, activity: Activity, *, extra_try: bool = False, held: bool = False
) -> tuple[ActivityProgress, int, int]:
    """Lock the learner's progress row for this activity and return it with the
    number of tries taken and the limit (0 = unlimited). Raises
    `AttemptNotAllowed` if it is already passed or the tries are used up. Call
    inside a transaction; every scored kind of activity (quiz, practice ticket)
    takes its attempts through here so they share one set of rules.

    `extra_try`: an admin's unlock of a scheduled quiz, which allows one more attempt past the
    limit. `held`: a scheduled quiz, whose refusals mustn't say whether it was passed."""
    now = timezone.now()
    from . import locks

    locks.learner_quiz(activity)  # the lock order: the quiz, then the row
    lockorder.take(lockorder.PROGRESS)
    row, _ = ActivityProgress.objects.select_for_update().get_or_create(
        user=user, activity=activity, defaults={"started_at": now}
    )
    if row.state == ActivityProgress.State.COMPLETED:
        raise AttemptNotAllowed(HELD_NO_MORE_TRIES if held else "You’ve already passed this one.")
    if _awaiting_marks(user, activity):
        raise AttemptNotAllowed(
            "Your last attempt is still waiting for its written answers to be marked."
        )
    taken = ActivityAttempt.objects.filter(user=user, activity=activity).count()
    limit = activity.max_attempts  # 0 = unlimited
    if limit and taken >= limit and not extra_try:
        raise AttemptNotAllowed(
            HELD_NO_MORE_TRIES
            if held
            else "You’ve used all your attempts. Ask your trainer for another try."
        )
    return row, taken, limit


def _awaiting_marks(user, activity: Activity) -> bool:
    """Does this learner have a quiz attempt with written answers still waiting for marks?"""
    if activity.activity_type != "mcq":
        return False
    from apps.manual_sim.models import QuizReview

    return QuizReview.objects.filter(
        user=user, activity=activity, state=QuizReview.State.SUBMITTED
    ).exists()


def record_attempt(
    user,
    activity: Activity,
    row: ActivityProgress,
    *,
    taken: int,
    limit: int,
    answers,
    details,
    score: float,
    passed: bool,
    now,
    completes: bool | None = None,
    integrity: dict | None = None,
) -> int | None:
    """Write one try and move the progress row: a pass completes the activity
    (permanently); using the last try without a pass finishes it as exhausted.
    `completes` lets a kind of activity decide completion by its own rule (a practice
    ticket completes after enough finished tickets, whatever each one scored); `passed`
    is still what is recorded on the attempt. `integrity` is the exam-mode record
    (`exam_mode`, `left_count`, `away_seconds`; see `exam_integrity`). Returns the tries left
    (None when unlimited)."""
    number = taken + 1
    ActivityAttempt.objects.create(
        user=user,
        activity=activity,
        number=number,
        answers=answers,
        details=details,
        score=score,
        passed=passed,
        submitted_at=now,
        **(integrity or {}),
    )
    attempts_left = max(limit - number, 0) if limit else None
    if passed if completes is None else completes:
        row.state = ActivityProgress.State.COMPLETED
        row.completed_at = now
        row.save(update_fields=["state", "completed_at"])
    elif attempts_left == 0:
        row.state = ActivityProgress.State.EXHAUSTED
        row.save(update_fields=["state"])
    return attempts_left


# Bounds on what a browser may report for an exam-mode attempt.
MAX_TRIPS = 500
MAX_AWAY_SECONDS = 24 * 60 * 60
# Shorter trips away (a notification, a stray click) are not counted.
MIN_TRIP_MS = 2000
TRIP_KINDS = ("tab", "window")


def _trip(raw, question_count: int) -> dict | None:
    """One trip away as the browser reported it, or None if it is malformed. `kind` is "tab" when
    the page was hidden during it (another tab, minimised, screen locked) and "window" when the page
    stayed visible but lost focus (another app or window, a notification)."""
    if not isinstance(raw, dict) or raw.get("kind") not in TRIP_KINDS:
        return None
    ms = raw.get("ms")
    if isinstance(ms, bool) or not isinstance(ms, int | float) or ms != ms or ms < 0:
        return None
    question = raw.get("question")
    if isinstance(question, bool) or not isinstance(question, int):
        question = None
    elif not 1 <= question <= question_count:
        question = None
    seconds = min(ms, MAX_AWAY_SECONDS * 1000) / 1000
    return {"kind": raw["kind"], "ms": ms, "seconds": round(seconds), "question": question}


def exam_integrity(row: ActivityProgress, activity: Activity, session) -> dict:
    """What to record about how the attempt was taken. Exam mode is the setting when the learner
    pressed Start (`row.run_*`), or the quiz's current setting if that is on (the stricter wins).

    The browser reports each trip away (`{"trips": [{"kind", "ms", "question"}]}`). It is kept only
    in exam mode; trips under `MIN_TRIP_MS` and malformed entries are dropped and the rest capped,
    and it never stops a submit. In exam mode with no usable report the counts stay null, which
    admins see as "not reported"."""
    exam = quiz.exam_mode(activity.config) or (row.run_started_at is not None and row.run_exam_mode)
    record: dict = {"exam_mode": exam, "left_count": None, "away_seconds": None, "away_trips": []}
    raw = session.get("trips") if exam and isinstance(session, dict) else None
    if not isinstance(raw, list):
        return record
    count = len(quiz.questions(activity.config))
    trips = [t for t in (_trip(item, count) for item in raw[: MAX_TRIPS * 4]) if t]
    kept = [
        {"kind": t["kind"], "seconds": t["seconds"], "question": t["question"]}
        for t in trips
        if t["ms"] >= MIN_TRIP_MS
    ][:MAX_TRIPS]
    record["away_trips"] = kept
    record["left_count"] = len(kept)
    record["away_seconds"] = min(sum(t["seconds"] for t in kept), MAX_AWAY_SECONDS)
    return record


def _end_run(row: ActivityProgress) -> None:
    if row.run_started_at is not None or row.run_exam_mode:
        row.run_started_at = None
        row.run_exam_mode = False
        row.save(update_fields=["run_started_at", "run_exam_mode"])


@transaction.atomic
def submit_attempt(user, activity_id: int, raw_answers, session=None, *, auto=False) -> dict:
    """Judge and record one try at a scored activity. The progress row is
    locked first, so two quick submits can't both take the last attempt or
    skip a number. A pass completes the activity (permanently). `session` is the
    browser's exam-mode report (see `exam_integrity`); nothing about it is returned."""
    activity = _activity(activity_id, user)
    refuse_if_held(user, activity.content_node)
    _assert_lesson_open(user, _lesson_of(activity))
    descriptor = get_type(activity.activity_type)
    if descriptor is None or descriptor.score is None or descriptor.review is None:
        raise NotCompletable("This activity isn’t scored.")

    now = timezone.now()
    scheduled = schedules.is_scheduled(activity)
    # A scheduled quiz's open attempt was allowed when it started (an unlock may have allowed a
    # retake past the limit), so submitting it is allowed too.
    running = (
        scheduled
        and ActivityProgress.objects.filter(
            user=user, activity=activity, run_started_at__isnull=False
        ).exists()
    )
    row, taken, limit = lock_attempts(user, activity, extra_try=running, held=scheduled)
    refuse_if_hidden(user, activity)  # under the quiz lock lock_attempts took
    if scheduled:
        # A scheduled quiz: only an attempt that was started may be submitted, partial answers
        # are allowed, and a late submit is finalised from the last autosave (see `runs`).
        from . import runs

        runs.submit(row, activity, raw_answers, session, now, auto=auto)
        return _held_submitted(user, activity)
    integrity = exam_integrity(row, activity, session) if activity.activity_type == "mcq" else None

    if activity.activity_type == "mcq" and quiz.has_written(activity.config):
        try:
            answers = quiz.validate_answers(activity.config, raw_answers)
        except quiz.InvalidAnswers as exc:
            raise BadAnswers(str(exc)) from exc
        return submit_written(user, activity, row, taken, limit, answers, now, integrity or {})

    try:
        result, answers = descriptor.score(activity.config, raw_answers)
    except ValueError as exc:
        raise BadAnswers(str(exc)) from exc
    return _record_scored(user, activity, row, taken, limit, answers, result, now, integrity)


def _held_submitted(user, activity: Activity) -> dict:
    """What a learner is told on submitting a scheduled quiz: that it was submitted. No score,
    no marks, no correctness, no answer key (see `release`)."""
    row = ActivityProgress.objects.get(user=user, activity=activity)
    taken = ActivityAttempt.objects.filter(user=user, activity=activity).count()
    if _open_review(user, activity) is not None:
        taken += 1
    limit = activity.max_attempts
    return {
        "state": release.mask_state(row.state),
        "held": True,
        "stage": release.SUBMITTED,
        "attempts_left": max(limit - taken, 0) if limit else None,
    }


def submit_choices(
    user, activity: Activity, row: ActivityProgress, taken: int, limit: int, answers, now, integrity
) -> dict:
    """Score already-normalised answers to a quiz of choice questions and record the try (a
    scheduled quiz's submit or time-up; unanswered questions count as wrong)."""
    result = quiz.score(activity.config, answers)
    return _record_scored(user, activity, row, taken, limit, answers, result, now, integrity)


def _record_scored(
    user, activity: Activity, row: ActivityProgress, taken, limit, answers, result, now, integrity
) -> dict:
    descriptor = get_type(activity.activity_type)
    assert descriptor is not None and descriptor.review is not None
    _end_run(row)

    attempts_left = record_attempt(
        user,
        activity,
        row,
        taken=taken,
        limit=limit,
        answers=answers,
        details=result.results,
        score=result.score,
        passed=result.passed,
        now=now,
        integrity=integrity,
    )

    # The answer key is revealed only when trying again can no longer be gamed
    # by it: once passed, or once the last attempt is spent.
    reveal = result.passed or attempts_left == 0
    return {
        "state": row.state,
        "passed": result.passed,
        "score": result.score,
        "correct": result.correct,
        "total": result.total,
        "needed": result.needed,
        "attempts_left": attempts_left,
        "picks": answers,
        "review": descriptor.review(activity.config, result, reveal=reveal),
        "history": _history(user, activity),
    }


def submit_written(
    user,
    activity: Activity,
    row: ActivityProgress,
    taken: int,
    limit: int,
    answers: list,
    now,
    integrity: dict,
) -> dict:
    """A quiz with written questions (answers already normalised): score the choice part now and
    park the written answers for marking. No attempt is recorded until they are marked (see
    `manual_sim.quiz_reviews`); the learner is told so, and the next lesson isn't held up."""
    from apps.manual_sim import quiz_reviews

    config = activity.config
    earned, possible, results = quiz.choice_part(config, answers)
    _end_run(row)
    quiz_reviews.submit(
        user,
        activity,
        attempt_no=taken + 1,
        answers=answers,
        auto_earned=earned,
        auto_possible=possible,
        choice_results=results,
        now=now,
        integrity=integrity,
    )
    return {
        "state": row.state,
        "pending": True,
        "passed": False,
        "score": None,
        # No partial score: the choice part is scored now but shown only with the final result.
        "correct": None,
        "total": None,
        "needed": None,
        "attempts_left": max(limit - taken - 1, 0) if limit else None,
        "picks": answers,
        # Nothing is revealed while it is being marked: the reference answers could be shared.
        "review": quiz.review_attempt(config, answers, results, reveal=False, pending=True),
        "history": _history(user, activity),
    }


def _history(user, activity: Activity) -> list[dict]:
    """Every try, oldest first — what a learner sees as "Your attempts"."""
    out = []
    for a in ActivityAttempt.objects.filter(user=user, activity=activity).order_by("number"):
        earned, possible = quiz.tally(a.details)
        out.append(
            {
                "number": a.number,
                "score": a.score,
                "correct": earned,
                "total": possible,
                "passed": a.passed,
                "submitted_at": a.submitted_at.isoformat(),
            }
        )
    return out


def attempts_report(user, activity_id: int) -> dict:
    """The learner's own attempt history and their latest try, reviewed. The
    answer key appears only under the same rule as when they submitted. A scheduled quiz's
    latest try carries its questions, since the course page doesn't."""
    activity = _activity(activity_id, user)
    if release.held(activity):
        return _held_report(user, activity)
    return _attempts_report(user, activity)


def _held_report(user, activity: Activity) -> dict:
    """A scheduled quiz's results, as far as its stage allows (see `release`): nothing but
    "submitted"; then the questions and the learner's own answers; then, once an admin has
    published them, the full result as for any other quiz."""
    attempts = ActivityAttempt.objects.filter(user=user, activity=activity)
    waiting = _open_review(user, activity)
    if not attempts.exists() and waiting is None:
        return {"history": [], "latest": None}
    current = release.learner_stage(user, activity)
    if current == release.PUBLISHED:
        report = _attempts_report(user, activity)
        report["latest"]["questions"] = quiz.learner_questions(activity.config)
        report["latest"]["stage"] = release.PUBLISHED
        return report
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    latest: dict[str, Any] = {
        "state": release.mask_state(row.state if row else None),
        "held": True,
        "stage": current,
        "attempts_left": None,
    }
    if current == release.REVIEW:
        last = attempts.order_by("-number").first()
        answers = waiting.answers if waiting is not None else (last.answers if last else [])
        latest["picks"] = answers
        latest["questions"] = quiz.learner_questions(activity.config)
    # No history either: its rows carry scores.
    return {"history": [], "latest": latest}


def _attempts_report(user, activity: Activity) -> dict:
    descriptor = get_type(activity.activity_type)
    if descriptor is None or descriptor.review is None:
        raise NotCompletable("This activity isn’t scored.")
    history = _history(user, activity)
    last = ActivityAttempt.objects.filter(user=user, activity=activity).order_by("-number").first()
    row = ActivityProgress.objects.filter(user=user, activity=activity).first()
    state = row.state if row else ActivityProgress.State.STARTED
    limit = activity.max_attempts

    waiting = _open_review(user, activity)
    if waiting is not None:
        # A written attempt is being marked: it is the latest try, and nothing is revealed yet.
        taken = last.number if last else 0
        return {
            "history": history,
            "latest": {
                "state": state,
                "pending": True,
                "passed": False,
                "score": None,
                "correct": None,  # no partial score while it is being marked
                "total": None,
                "needed": None,
                "attempts_left": max(limit - taken - 1, 0) if limit else None,
                "picks": waiting.answers,
                "review": quiz.review_attempt(
                    activity.config,
                    waiting.answers,
                    waiting.choice_results,
                    reveal=False,
                    pending=True,
                ),
                "history": history,
            },
        }
    if last is None:
        return {"history": [], "latest": None}
    finished = state in (ActivityProgress.State.COMPLETED, ActivityProgress.State.EXHAUSTED)
    earned, possible = quiz.tally(last.details)
    if quiz.has_written(activity.config):
        review = quiz.review_attempt(activity.config, last.answers, last.details, reveal=finished)
    else:
        review = descriptor.review(
            activity.config, SimpleNamespace(results=last.details), reveal=finished
        )
    return {
        "history": history,
        "latest": {
            "state": state,
            "passed": last.passed,
            "score": last.score,
            "correct": earned,
            "total": possible,
            "needed": None,
            "attempts_left": max(limit - last.number, 0) if limit else None,
            "picks": last.answers,
            "review": review,
            "history": history,
        },
    }


def _open_review(user, activity: Activity):
    """The learner's quiz attempt that is waiting for written marks, if any."""
    if activity.activity_type != "mcq":
        return None
    from apps.manual_sim.models import QuizReview

    return QuizReview.objects.filter(
        user=user, activity=activity, state=QuizReview.State.SUBMITTED
    ).first()


@transaction.atomic
def reset_attempts(user, activity_id: int) -> None:
    """Forget the learner's own tries at a scored activity so it can be taken
    again (for testing). It defeats the attempt limit, so it exists only where
    `ALLOW_ATTEMPT_RESET` is on; trainers get a proper screen later."""
    if not settings.ALLOW_ATTEMPT_RESET:
        raise ResetNotAllowed("Resetting attempts isn’t available here.")
    activity = _activity(activity_id, user)
    refuse_if_held(user, activity.content_node)
    if not _is_scored(activity):
        raise NotCompletable("This activity has no attempts to reset.")
    if _awaiting_marks(user, activity):
        raise ResetNotAllowed("Your written answers are being marked, so this can’t be reset now.")
    from . import locks

    locks.learner_quiz(activity)
    refuse_if_hidden(user, activity)
    _wipe_attempts(user, activity)


def _wipe_attempts(user, activity: Activity) -> dict:
    """Delete one learner's tries at one activity, and everything that rested
    on them. Returns what was removed (for the audit trail)."""
    from . import locks

    locks.learner_quiz(activity)
    previous = ActivityProgress.objects.filter(user=user, activity=activity).first()
    if activity.activity_type == "bot_sim":
        # A practice ticket still in progress is part of what is being reset.
        from apps.bot_sim.models import SimSession

        SimSession.objects.filter(
            user=user, activity=activity, preview=False, state__in=["open", "finishing"]
        ).update(state="abandoned", abandon_reason="reset")
    if activity.activity_type == "mcq":
        # Written answers waiting for marks, and the marks given, rested on these tries too.
        from apps.manual_sim.models import QuizReview

        QuizReview.objects.filter(user=user, activity=activity).delete()
    removed, _ = ActivityAttempt.objects.filter(user=user, activity=activity).delete()
    ActivityProgress.objects.filter(user=user, activity=activity).delete()
    lesson = _lesson_of(activity)
    if lesson is not None and activity.is_required:
        # The lesson was finished with this activity behind it; no longer true.
        LessonCompletion.objects.filter(user=user, node=lesson).delete()
    return {"attempts_deleted": removed, "previous_state": previous.state if previous else None}


@transaction.atomic
def reset_attempts_for(learner, activity_id: int) -> dict:
    """The trainer/admin reset: any learner's attempts at any scored activity.
    Authorised by the caller (`progress.manage_attempts`); not behind the
    learner-facing `ALLOW_ATTEMPT_RESET` switch."""
    try:
        activity = Activity.objects.select_related("content_node__course_version__course").get(
            pk=activity_id
        )
    except Activity.DoesNotExist as exc:
        raise NotFound("That activity doesn’t exist.") from exc
    descriptor = get_type(activity.activity_type)
    external = descriptor is not None and descriptor.completion == "external"
    if not (_is_scored(activity) or external):
        raise NotCompletable("This activity has no attempts to reset.")
    if activity.activity_type == "manual_sim":
        # Every submission, rating and file is kept as the record of the learner's work, so
        # nothing may erase it. A trainer can extend, waive, close or reopen the case instead.
        raise NotCompletable(
            "A mentor-rated simulation keeps its history, so it can’t be reset. "
            "Extend, waive, close or reopen the case instead."
        )
    if activity.activity_type == "debug_lab":
        # Debug Lab holds the work and the grading; nothing here to wipe.
        raise NotCompletable(
            "Debug Lab work is recorded in Debug Lab, so it can’t be reset here. "
            "A trainer can reopen incidents in Debug Lab."
        )
    return _wipe_attempts(learner, activity)


# --------------------------------------------------------------------- lessons


def _lesson(node_id: int, user) -> ContentNode:
    try:
        node = ContentNode.objects.select_related("course_version__course").get(pk=node_id)
    except ContentNode.DoesNotExist as exc:
        raise NotFound("That lesson doesn’t exist.") from exc
    if node.kind != ContentNode.Kind.TOPIC or not access.can_use(user, node.course_version):
        raise NotFound("That lesson isn’t available.")
    if access.is_node_disabled(user, node):
        raise NotFound("That lesson isn’t available.")
    if node.pk in concealed.for_learner(user, node.course_version).lessons:
        raise NotFound("That lesson isn’t available.")
    return node


def _required_activities(lesson: ContentNode) -> list[Activity]:
    return [
        a
        for a in Activity.objects.filter(
            content_node__in=[lesson, *lesson.children.all()], is_required=True
        )
        if is_completable(a.activity_type, a.config)
    ]


def _handed_in(user, activities: list[Activity]) -> set[int]:
    """Of the mentor-rated simulations here that only need handing in to open the next lesson,
    those the learner has handed work in for (a withdrawn submission doesn't count)."""
    from apps.activities import manual_sim

    gated = [
        a.id
        for a in activities
        if a.activity_type == "manual_sim" and manual_sim.holds_next(a.config) == "submit"
    ]
    handed: set[int] = set()
    if gated:
        from apps.manual_sim.models import SimSubmission

        handed |= set(
            SimSubmission.objects.filter(case__user=user, case__activity_id__in=gated)
            .exclude(state=SimSubmission.State.WITHDRAWN)
            .values_list("case__activity_id", flat=True)
        )
    # A quiz attempt whose written answers wait for marks also only awaits: it never holds the
    # next lesson up (the lesson is provisional until it is marked).
    quizzes = [a.id for a in activities if a.activity_type == "mcq"]
    if quizzes:
        from apps.manual_sim.models import QuizReview

        handed |= set(
            QuizReview.objects.filter(
                user=user, activity_id__in=quizzes, state=QuizReview.State.SUBMITTED
            ).values_list("activity_id", flat=True)
        )
    return handed


def _unfinished(user, lesson: ContentNode) -> tuple[list[int], list[int]]:
    """(pending, awaiting): the required activities not finished, split into those still to do
    and those handed in and waiting for a rating (which don't hold the next lesson up)."""
    required = _required_activities(lesson)
    done = set(
        ActivityProgress.objects.filter(
            user=user,
            activity__in=required,
            state__in=[ActivityProgress.State.COMPLETED, ActivityProgress.State.EXHAUSTED],
        ).values_list("activity_id", flat=True)
    )
    unfinished = [a for a in required if a.id not in done]
    handed = _handed_in(user, unfinished)
    return (
        [a.id for a in unfinished if a.id not in handed],
        [a.id for a in unfinished if a.id in handed],
    )


def pending_activities(user, lesson: ContentNode) -> list[int]:
    """Required, completable activities in the lesson the learner hasn't finished, and that
    still stand between them and the next lesson (work handed in for a rating doesn't)."""
    return _unfinished(user, lesson)[0]


@transaction.atomic
def complete_lesson(user, node_id: int) -> None:
    lesson = _lesson(node_id, user)
    refuse_if_held(user, lesson)
    _assert_lesson_open(user, lesson)
    pending, awaiting = _unfinished(user, lesson)
    if pending:
        hidden = concealed.for_learner(user, lesson.course_version).activities
        raise LessonBlocked(
            [a for a in pending if a not in hidden], more_later=any(a in hidden for a in pending)
        )
    row, created = LessonCompletion.objects.get_or_create(
        user=user,
        node=lesson,
        defaults={"completed_at": timezone.now(), "provisional": bool(awaiting)},
    )
    if not created and row.provisional != bool(awaiting):
        row.provisional = bool(awaiting)
        row.save(update_fields=["provisional"])


def settle_lesson(user, lesson: ContentNode | None, *, reopen: bool = False) -> None:
    """Bring a completed lesson's `provisional` flag back in line with its activities: it is
    provisional while any required activity is unfinished, and settled once none is. With
    `reopen`, a lesson that now has something still to do (not merely awaiting a rating) stops
    being complete."""
    if lesson is None:
        return
    row = LessonCompletion.objects.filter(user=user, node=lesson).first()
    if row is None:
        return
    pending, awaiting = _unfinished(user, lesson)
    if reopen and pending:
        row.delete()
        return
    outstanding = bool(pending or awaiting)
    if row.provisional != outstanding:
        row.provisional = outstanding
        row.save(update_fields=["provisional"])


def uncomplete_lesson(user, node_id: int) -> None:
    lesson = _lesson(node_id, user)
    refuse_if_held(user, lesson)
    LessonCompletion.objects.filter(user=user, node=lesson).delete()


# ------------------------------------------------------------------- read side


def course_progress(user, version_id: int) -> dict:
    """{"completed_lessons": [node ids], "activities": {activity id: state}}."""
    from . import batch, runs

    try:
        version = batch.shared(
            "version",
            version_id,
            lambda: CourseVersion.objects.select_related("course").get(pk=version_id),
        )
    except CourseVersion.DoesNotExist as exc:
        raise NotFound("That course doesn’t exist.") from exc
    # In a batch (the Dashboard) everyone is actively enrolled on the version they are read on.
    many = batch.current()
    enrolled = many is not None and many.enrollment(user.pk, version.pk) is not None
    if not enrolled and not access.can_use(user, version):
        raise NotFound("That course isn’t available.")
    with locks_.visibility_snapshot(version):
        disabled = access.disabled_node_ids(user, version)
        hidden_lessons, hidden_activities = _hidden_in(version, disabled)
        # Quizzes hidden until they open (and lessons holding only those) aren't shown either, but
        # unlike switched-off modules they still count: the order below keeps them.
        concealed_now = concealed.for_learner(user, version)
        hidden_lessons |= concealed_now.lessons
        hidden_activities |= concealed_now.activities
        done_rows = batch.preloaded("completions", (user.pk, version.pk))
        if done_rows is batch.MISSING:
            done_rows = LessonCompletion.objects.filter(
                user=user, node__course_version=version
            ).values_list("node_id", "provisional")
        completions = [
            (node_id, provisional)
            for node_id, provisional in done_rows
            if node_id not in hidden_lessons
        ]
        lessons = [node_id for node_id, provisional in completions if not provisional]
        provisional_ids = [node_id for node_id, provisional in completions if provisional]
        # A lesson left open while a quiz in it needs another try (it was marked and not passed,
        # with tries left) says so; the others are waiting for marks.
        with batch.fallback("retake") if provisional_ids else nullcontext():
            retake = _needing_retake(user, provisional_ids)
        awaiting = [node_id for node_id in provisional_ids if node_id not in retake]
        rows = _progress_rows(user, version)
        # A scheduled quiz whose time ran out while nobody was looking is submitted first, so
        # what follows is up to date even if the background job hasn't run yet (no extra query
        # otherwise).
        now = timezone.now()
        if any(
            r[3] is not None and r[2] is not None and r[5] is None and now > r[3] + runs.GRACE
            for r in rows
        ):
            with batch.fallback("expired_attempt"):
                runs.finalize_expired(user=user, now=now)
                rows = _progress_rows(user, version, fresh=True)
        attempts = _without(_attempt_summaries(user, version), hidden_activities)
        activities = {
            # A held quiz's finished state would say passed or not: show only that it was submitted.
            activity_id: release.mask_state(state)
            if attempts.get(activity_id, {}).get("held")
            else state
            for activity_id, state, *_ in rows
            if activity_id not in hidden_activities
        }
        # Scheduled quizzes: an attempt in progress (its deadline) and any unlock, so the page can
        # offer Continue and say until when they may start. Never the answers or questions.
        # An attempt an admin withdrew is said so until the learner starts again.
        quiz_runs = {
            activity_id: {
                "in_progress": started is not None,
                "deadline": deadline.isoformat() if started is not None and deadline else None,
                "unlocked_until": unlocked.isoformat() if unlocked else None,
                "paused": started is not None and paused_at is not None,
                "withdrawn": started is None and _withdrawn(ended),
            }
            for activity_id, _state, started, deadline, unlocked, paused_at, ended in rows
            if (started is not None or unlocked is not None or _withdrawn(ended))
            and activity_id not in hidden_activities
        }
        ordered = _lessons_in_order(version, disabled)
        # A lesson awaiting a rating has opened what follows it, but isn't complete.
        done = {node_id for node_id, _ in completions}
        # Live sessions they see (one query when the course has none); they also keep weeks.
        from apps.live import access as live_access

        sessions = live_access.visible_for(user, version)
        spots = [(x.pk, x.module_id, x.starts_at) for x in sessions]
        # A weekly schedule: lessons whose week hasn't opened for them are locked until it does.
        plan = weeks.for_learner(user, version, disabled=disabled, sessions=spots)
        waiting = weeks.waiting_lessons(version, plan)
        availability = sequencing.lesson_availability(
            ordered, done, version.learning_order, waiting
        )
        titles = {lesson.id: lesson.title for lesson in ordered}
        next_id = sequencing.next_lesson_id(ordered, done, version.learning_order, waiting)
        # Caught up: what comes next is hidden, or everything open is done and more opens later.
        caught_up = next_id in concealed_now.lessons or (
            next_id is None
            and any(lesson.id not in done for lesson in ordered if lesson.id in waiting)
        )
        debug_lab = _debug_lab_items(user, version, hidden_activities, activities)
        return {
            "completed_lessons": lessons,
            "awaiting_review_lessons": awaiting,
            "activities": activities,
            "attempts": attempts,
            "watch": _without(_watch_summaries(user, version), hidden_activities),
            "sim": _without(_sim_summaries(user, version), hidden_activities),
            "rated": _without(_rated_summaries(user, version), hidden_activities),
            "can_reset_attempts": bool(settings.ALLOW_ATTEMPT_RESET),
            "learning_order": version.learning_order,
            # Only the locked lessons, each with what to finish first: nothing named when that is a
            # hidden quiz's lesson.
            "locked": {
                lesson_id: _lock_payload(a, titles, concealed_now.lessons)
                for lesson_id, a in availability.items()
                if a.locked
                and (a.blocked_by is not None or a.opens_on is not None)
                and lesson_id not in hidden_lessons
            },
            # What's next is hidden: they have done everything they can for now.
            "next_lesson_id": None if caught_up else next_id,
            **({"caught_up": True} if caught_up else {}),
            **({"retake_lessons": sorted(retake)} if retake else {}),
            # The learner's weeks, when the course has a weekly schedule.
            **({"schedule": plan.payload()} if plan is not None else {}),
            # Live sessions, each with where it goes on the course page.
            **(
                {
                    "live_sessions": _live_sessions(
                        version,
                        sessions,
                        plan,
                        disabled,
                        now,
                        _session_links(
                            user,
                            version,
                            sessions,
                            hidden_activities=hidden_activities,
                            hidden_lessons=hidden_lessons,
                            availability=availability,
                            done=done,
                            titles=titles,
                            concealed_now=concealed_now,
                            rows=rows,
                            now=now,
                        ),
                    )
                }
                if sessions
                else {}
            ),
            # Only when there is something to say, so an ordinary course's payload is unchanged.
            **({"quiz_runs": quiz_runs} if quiz_runs else {}),
            # Debug Lab activities: incidents submitted of total, from what Debug Lab last reported.
            **({"debug_lab": debug_lab} if debug_lab else {}),
        }


def _debug_lab_items(user, version: CourseVersion, hidden: set[int], states: dict) -> dict:
    from apps.activities.debug_lab import is_connected

    if not is_connected():  # nothing reported until Debug Lab is connected; no query
        return {}
    from . import batch

    in_version = batch.shared(
        "debug_lab_activities",
        version.pk,
        lambda: list(
            Activity.objects.filter(content_node__course_version=version, activity_type="debug_lab")
        ),
    )
    activities = [a for a in in_version if a.pk not in hidden]
    if not activities:
        return {}
    from apps.debug_lab import services as debug_lab

    return debug_lab.progress_items(user, activities, states)


def _live_sessions(version, sessions, plan, disabled, now, links=None) -> list[dict[str, Any]]:
    """The learner's sessions, each placed: after its module (`module_id`, when they have that
    module), in a week of their schedule (`week`), or neither (the separate list). `links`: the
    activity links under After that they can see (`_session_links`), put in their places."""
    from apps.live import shape as live_shape

    if plan is not None:
        placed = {s: (m, w) for s, m, w in plan.placed}
    else:
        from . import batch

        all_modules = batch.shared(
            "module_ids",
            version.pk,
            lambda: list(
                ContentNode.objects.filter(
                    course_version=version, kind=ContentNode.Kind.SEGMENT
                ).values_list("pk", flat=True)
            ),
        )
        modules = [pk for pk in all_modules if pk not in disabled]
        by_root = {root: m for m, root in weeks.node_roots(modules).items()}
        placed = {x.pk: (by_root.get(x.module_id), None) for x in sessions}
    out = []
    for x in sessions:
        module, week = placed.get(x.pk, (None, None))
        shaped = live_shape.for_learner(x, now)
        if links:
            shaped["after"] = _with_links(x, shaped["after"], links)
        out.append({**shaped, "module_id": module, "week": week})
    return out


def _with_links(session, after: list[dict[str, Any]], links: dict[int, dict[str, Any]]):
    """The After list in the admin's order, with the activity links they can see in place."""
    shaped = {item["id"]: item for item in after}
    out = []
    for m in sorted(session.materials.all(), key=lambda m: (m.order, m.pk)):
        if m.when != "after":
            continue
        item = links.get(m.pk) if m.kind == "activity" else shaped.get(m.pk)
        if item is not None:
            out.append(item)
    return out


def _session_links(
    user,
    version,
    sessions,
    *,
    hidden_activities,
    hidden_lessons,
    availability,
    done,
    titles,
    concealed_now,
    rows,
    now,
) -> dict[int, dict[str, Any]]:
    """{material id: the link as this learner sees it} for the sessions' quiz and mentor-rated
    links. A link stores the activity's first copy; the learner is linked to the copy in their
    own version, and the link is left out when their version has none, or when the activity or
    its lesson is hidden from them (module off, quiz hidden). Otherwise it says where they stand,
    with the course page's own rules (nothing is decided here that the course page doesn't):
    `open`, `read_only` (module held by a practice ticket), `locked` (the lesson isn't open yet:
    `lock` says why, as on the course page), `results_only` (a quiz paused after they tried it),
    `not_open` / `closed` (a scheduled quiz's window). The activity's own pages still decide."""
    wanted = {m.activity_id for x in sessions for m in x.materials.all() if m.kind == "activity"}
    if not wanted:
        return {}
    from apps.activities import quiz
    from apps.enrollment import rules
    from apps.enrollment.models import GroupModuleSetting
    from apps.live.services import LINKABLE_TYPES

    from . import batch, schedules

    # The same for everyone on the version: loaded once on the Dashboard (`batch.shared`).
    mine = batch.shared(
        "session_link_activities",
        version.pk,
        lambda: list(
            Activity.objects.filter(
                content_node__course_version=version, activity_type__in=LINKABLE_TYPES
            ).select_related("content_node__parent")
        ),
    )
    root_of = batch.shared(
        "session_link_roots", version.pk, lambda: schedules.roots([a.pk for a in mine])
    )
    configs = batch.shared(
        "session_link_configs",
        version.pk,
        lambda: schedules.effective_configs(
            {a.pk: a.config for a in mine if a.activity_type == "mcq"}
        ),
    )
    by_root = {root_of[a.pk]: a for a in mine if root_of[a.pk] in wanted}
    # Held modules exist only where a group switches a module off on this course (one check per
    # course); only then is it worked out for this learner (counted on the Dashboard).
    held: frozenset[int] = frozenset()
    if by_root and batch.shared(
        "group_switch_offs",
        version.course_id,
        lambda: GroupModuleSetting.objects.filter(
            available=False, module__course_version__course_id=version.course_id
        ).exists(),
    ):
        with batch.fallback("session_links_held"):
            held = rules.held_node_ids(user, version)
    runs = {r[0]: (r[2], r[4]) for r in rows}  # activity: (attempt started, unlocked until)
    out: dict[int, dict[str, Any]] = {}
    for x in sessions:
        for m in x.materials.all():
            if m.kind != "activity":
                continue
            a = by_root.get(m.activity_id)
            if a is None or a.pk in hidden_activities:
                continue  # not in their version, or hidden from them
            node = a.content_node
            sub = node.kind == ContentNode.Kind.SUBTOPIC
            lesson_id = node.parent_id if sub else node.pk
            module_id = node.parent.parent_id if sub and node.parent else node.parent_id
            if lesson_id in hidden_lessons:
                continue
            item: dict[str, Any] = {
                "id": m.pk,
                "kind": "activity",
                "when": "after",
                "title": m.title,
                "activity_id": a.pk,
                "activity_type": a.activity_type,
                "lesson_id": lesson_id,
                "state": "open",
            }
            gate = availability.get(lesson_id)
            if module_id in held or lesson_id in held:
                item["state"] = "read_only"
            elif gate is not None and gate.locked and lesson_id not in done:
                item["state"] = "locked"
                item["lock"] = _lock_payload(gate, titles, concealed_now.lessons)
            elif a.pk in concealed_now.locked:
                item["state"] = "results_only"
            elif a.activity_type == "mcq" and quiz.is_scheduled(configs[a.pk]):
                started, unlocked = runs.get(a.pk, (None, None))
                plan = quiz.schedule(configs[a.pk])
                if started is not None or (unlocked is not None and unlocked > now):
                    pass
                elif plan.opens_at is not None and now < plan.opens_at:
                    item["state"] = "not_open"
                    item["opens_at"] = plan.opens_at.isoformat()
                elif plan.closes_at is not None and now >= plan.closes_at:
                    item["state"] = "closed"
                    item["closes_at"] = plan.closes_at.isoformat()
            out[m.pk] = item
    return out


def _lock_payload(a: sequencing.Availability, titles, hidden_lessons) -> dict[str, Any]:
    """Why a locked lesson is locked: its week opens later, or what to finish first (nothing
    named when that is a hidden quiz's lesson)."""
    if a.opens_on is not None:
        return {"blocked_by": None, "blocked_by_title": None, "opens_on": a.opens_on.isoformat()}
    if a.blocked_by in hidden_lessons:
        return {"blocked_by": None, "blocked_by_title": None}
    return {"blocked_by": a.blocked_by, "blocked_by_title": titles[a.blocked_by]}


def _needing_retake(user, lesson_ids: list[int]) -> set[int]:
    """Of these provisionally complete lessons, those with a quiz to try again: marked, not
    passed, tries left (rule: a failed try doesn't lock what follows, but the lesson isn't
    complete until the quiz is passed or out of tries). A held quiz whose result isn't published
    yet isn't one: the learner doesn't know the result."""
    if not lesson_ids:
        return set()
    out = set()
    for lesson in ContentNode.objects.filter(pk__in=lesson_ids):
        pending, _awaiting = _unfinished(user, lesson)
        for activity in Activity.objects.filter(pk__in=pending, activity_type="mcq"):
            if not ActivityAttempt.objects.filter(user=user, activity=activity).exists():
                continue
            if (
                release.held(activity)
                and not ActivityAttempt.objects.filter(
                    user=user, activity=activity, results_published_at__isnull=False
                ).exists()
            ):
                continue
            out.add(lesson.pk)
    return out


def _withdrawn(ended) -> bool:
    return isinstance(ended, dict) and ended.get("how") == "withdrawn"


def _progress_rows(user, version: CourseVersion, *, fresh: bool = False) -> list[tuple]:
    """(activity id, state, run started, run deadline, unlocked until, run paused at, how the
    last run ended) — one query."""
    from . import batch

    found = batch.MISSING if fresh else batch.preloaded("progress_rows", (user.pk, version.pk))
    if found is not batch.MISSING:
        return list(found)
    return list(
        ActivityProgress.objects.filter(
            user=user, activity__content_node__course_version=version
        ).values_list(
            "activity_id",
            "state",
            "run_started_at",
            "run_deadline",
            "unlocked_until",
            "run_paused_at",
            "run_last_end",
        )
    )


def _hidden_in(version: CourseVersion, disabled: frozenset[int]) -> tuple[set[int], set[int]]:
    """(lesson ids, activity ids) inside the modules and lessons switched off for this learner.
    Nothing to look up (no queries) for the usual learner with everything on."""
    if not disabled:
        return set(), set()
    from . import batch

    lessons, activities = batch.shared(
        "hidden_in", (version.pk, disabled), lambda: _hidden_in_now(version, disabled)
    )
    return set(lessons), set(activities)


def _hidden_in_now(version: CourseVersion, disabled: frozenset[int]) -> tuple[set[int], set[int]]:
    lessons = set(
        ContentNode.objects.filter(
            Q(parent_id__in=disabled) | Q(pk__in=disabled),
            course_version=version,
            kind=ContentNode.Kind.TOPIC,
        ).values_list("id", flat=True)
    )
    activities = set(
        Activity.objects.filter(
            Q(content_node__in=lessons) | Q(content_node__parent__in=lessons)
        ).values_list("id", flat=True)
    )
    return lessons, activities


def _without(by_activity: dict[int, dict], hidden: set[int]) -> dict[int, dict]:
    return {k: v for k, v in by_activity.items() if k not in hidden} if hidden else by_activity


def _sim_summaries(user, version: CourseVersion) -> dict[int, dict]:
    """{activity id: {live, last_finished, skips_used, average (scaled 0–1 or None)}}
    for practice tickets the learner has opened (one query)."""
    from apps.bot_sim.models import SimSession

    from . import batch

    rows = batch.preloaded("sim_sessions", (user.pk, version.pk))
    if rows is batch.MISSING:
        rows = (
            SimSession.objects.filter(
                user=user, preview=False, activity__content_node__course_version=version
            )
            .order_by("started_at", "id")
            .values_list("activity_id", "id", "state", "abandon_reason")
        )
    out: dict[int, dict] = {}
    for activity_id, session_id, state, reason in rows:
        entry = out.setdefault(activity_id, {"live": None, "last_finished": None, "skips_used": 0})
        if state == "abandoned" and reason == "skipped":
            entry["skips_used"] += 1
        if state in ("open", "finishing"):
            entry["live"] = {"id": session_id, "state": state}
        elif state == "finished":
            entry["last_finished"] = session_id
    if out:  # how they are doing across the tickets they have finished
        scores: dict[int, list[float]] = {}
        tried = batch.preloaded("attempts", (user.pk, version.pk))
        tried_rows: Any
        if tried is batch.MISSING:
            tried_rows = ActivityAttempt.objects.filter(
                user=user, activity_id__in=out.keys()
            ).values_list("activity_id", "score")
        else:
            tried_rows = [(r[0], r[1]) for r in tried if r[0] in out]
        for activity_id, score in tried_rows:
            scores.setdefault(activity_id, []).append(score)
        for activity_id, entry in out.items():
            mine = scores.get(activity_id)
            entry["average"] = round(sum(mine) / len(mine), 4) if mine else None
    return out


def _rated_summaries(user, version: CourseVersion) -> dict[int, dict]:
    """{activity id: {status, revisions, due_at, overdue, last_score}} for mentor-rated
    simulations the learner has opened."""
    from apps.manual_sim import reporting

    return reporting.course_summaries(user, version)


def _watch_summaries(user, version: CourseVersion) -> dict[int, dict]:
    """{activity id: {watched_fraction, position}} for videos the learner has started."""
    from . import batch
    from .models import VideoWatch

    rows = batch.preloaded("watch", (user.pk, version.pk))
    if rows is batch.MISSING:
        rows = VideoWatch.objects.filter(
            user=user, activity__content_node__course_version=version
        ).values_list("activity_id", "credited_seconds", "duration", "last_position")
    return {
        activity_id: {
            "watched_fraction": round(min(credited / duration, 1.0), 4) if duration else 0.0,
            "position": round(position, 2),
        }
        for activity_id, credited, duration, position in rows
    }


def _attempt_summaries(user, version: CourseVersion) -> dict[int, dict]:
    """{activity id: {count, best_score, last_score, attempts_left}} — one query."""
    from . import batch

    pre = batch.preloaded("attempts", (user.pk, version.pk))
    if pre is batch.MISSING:
        rows = list(
            ActivityAttempt.objects.filter(
                user=user, activity__content_node__course_version=version
            )
            .order_by("activity_id", "number")
            .values_list(
                "activity_id",
                "score",
                "activity__max_attempts",
                "activity__activity_type",
                "activity__config",
                "results_published_at",
            )
        )
    else:  # already in (activity, number) order
        rows = [r[:6] for r in pre]
    summaries: dict[int, dict] = {}
    held: dict[int, Any] = {}  # scheduled quizzes: activity id -> config
    published: dict[int, bool] = {}  # their latest attempt's publication
    for activity_id, score, limit, kind, config, at in rows:
        entry = summaries.setdefault(
            activity_id,
            {"count": 0, "best_score": 0.0, "last_score": 0.0, "limit": limit},
        )
        entry["count"] += 1
        entry["best_score"] = max(entry["best_score"], score)
        entry["last_score"] = score
        if kind == "mcq" and schedules.may_schedule(config):
            held[activity_id] = config
            published[activity_id] = at is not None
    # A quiz attempt whose written answers are waiting to be marked: it is a try taken, but it
    # has no score yet, so it never counts toward best/last.
    from apps.manual_sim.models import QuizReview

    waiting_rows = batch.preloaded("reviews_waiting", (user.pk, version.pk))
    if waiting_rows is batch.MISSING:
        waiting_rows = QuizReview.objects.filter(
            user=user,
            activity__content_node__course_version=version,
            state=QuizReview.State.SUBMITTED,
        ).values_list("activity_id", "activity__max_attempts", "activity__config")
    waiting = {}
    for activity_id, limit, config in waiting_rows:
        waiting[activity_id] = limit
        summaries.setdefault(
            activity_id, {"count": 0, "best_score": 0.0, "last_score": 0.0, "limit": limit}
        )
        if schedules.may_schedule(config):
            held[activity_id] = config
            published[activity_id] = False  # still being marked
    # Their schedule as it applies now: an admin may have moved the closing time, or given an
    # exam-mode quiz times on its results page. Only a quiz with times holds its results.
    if held:
        candidates = held
        effective = batch.shared(
            "effective_configs",
            frozenset(candidates),
            lambda: schedules.effective_configs(candidates),
        )
        held = {a: c for a, c in effective.items() if quiz.is_scheduled(c)}
    out = {}
    for activity_id, e in summaries.items():
        taken = e["count"] + (1 if activity_id in waiting else 0)
        out[activity_id] = {
            "count": e["count"],
            "best_score": e["best_score"],
            "last_score": e["last_score"],
            "attempts_left": max(e["limit"] - taken, 0) if e["limit"] else None,
        }
        if activity_id in waiting:
            out[activity_id]["pending"] = True
        if activity_id in held and not published.get(activity_id):
            # Held: a try was taken, and that is all a learner may know (see `release`).
            out[activity_id].update(
                best_score=None,
                last_score=None,
                held=True,
                stage=release.stage(
                    False,
                    batch.shared(
                        "settled",
                        activity_id,
                        partial(release.settled, activity_id, held[activity_id]),
                    ),
                ),
            )
    return out
