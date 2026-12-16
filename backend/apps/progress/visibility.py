"""Whether learners see a quiz, set by an admin on the quiz's page (`QuizVisibility`).

Three modes, for every version of the quiz at once (the row hangs off its first copy):

* shown (no row): as before.
* until open: a surprise test. Hidden until `show_hours_before` hours before it opens; with no
  opening time, until one is set. A learner who has opened it, been let in early or attempted it
  sees it all along (`OPENED` and up).
* manual ("hidden by admin"): hidden until an admin shows it again. A learner who has attempted
  it (`ATTEMPTED`) still sees it as it was, with their results, but can't start, carry on with,
  save, submit or reset an attempt: the quiz is *locked* for them. Attempts in progress are
  paused when it is hidden and carry on, with the time they had left, when it is shown.

`concealed.for_learner` applies these to a learner; `set_mode` is the admin's change. A change
locks the quiz exclusively (`locks.quiz_exclusive`); a learner's attempt takes the same lock
shared, so a change and an attempt never interleave: whichever comes second sees the other.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps import lockorder
from apps.catalog.models import Activity

from . import locks, schedules
from .models import ActivityAttempt, ActivityProgress, QuizSchedule, QuizVisibility

Mode = QuizVisibility.Mode
MODES = {m.value for m in Mode}

# How far a learner has engaged with a quiz. Each level includes the ones below it.
NONE, OPENED, UNLOCKED, ATTEMPTED = 0, 1, 2, 3


def engagement(user, activity_ids) -> dict[int, int]:
    """For each of these quizzes, how far `user` has got with it (three queries).

    * attempted: a try on record, written answers handed in (marked or not), or an attempt in
      progress, running or paused (every way an attempt ends clears `run_started_at`);
    * unlocked: an admin let them in early;
    * opened: they have opened it (any progress row; a withdrawn attempt leaves just this).
    """
    ids = set(activity_ids)
    out = dict.fromkeys(ids, NONE)
    if getattr(user, "pk", None) is None or not ids:
        return out
    for activity_id, started, unlocked in ActivityProgress.objects.filter(
        user=user, activity_id__in=ids
    ).values_list("activity_id", "run_started_at", "unlocked_until"):
        level = OPENED
        if unlocked is not None:
            level = UNLOCKED
        if started is not None:
            level = ATTEMPTED
        out[activity_id] = max(out[activity_id], level)
    from apps.manual_sim.models import QuizReview

    tried = set(
        ActivityAttempt.objects.filter(user=user, activity_id__in=ids).values_list(
            "activity_id", flat=True
        )
    ) | set(
        QuizReview.objects.filter(user=user, activity_id__in=ids).values_list(
            "activity_id", flat=True
        )
    )
    for activity_id in tried:
        out[activity_id] = ATTEMPTED
    return out


def of_roots(root_ids) -> dict[int, QuizVisibility]:
    """The visibility rows of these first copies (no row: shown)."""
    return {v.quiz_id: v for v in QuizVisibility.objects.filter(quiz_id__in=set(root_ids))}


def copies_of(root_id: int) -> list[int]:
    """Every copy of a quiz across its course's versions (the first copy included)."""
    try:
        first = Activity.objects.select_related("content_node__course_version").get(pk=root_id)
    except Activity.DoesNotExist:
        return []
    course_id = first.content_node.course_version.course_id
    candidates = list(
        Activity.objects.filter(
            content_node__course_version__course_id=course_id, activity_type="mcq"
        ).values_list("pk", flat=True)
    )
    found = schedules.roots(candidates)
    return sorted(a for a, root in found.items() if root == root_id)


def opens_at(activity: Activity):
    """When the quiz opens, as it stands now (an admin's schedule, else its settings)."""
    return schedules.effective(activity).opens_at


def shown_from(found: QuizVisibility | None, activity: Activity):
    """When a quiz hidden until it opens appears (None: not hidden that way, or no time yet)."""
    if found is None or found.mode != Mode.UNTIL_OPEN:
        return None
    opening = opens_at(activity)
    if opening is None:
        return None
    return opening - timedelta(hours=found.show_hours_before)


def describe(activity: Activity) -> dict[str, Any]:
    root = schedules.roots([activity.pk])[activity.pk]
    found = of_roots([root]).get(root)
    mode = found.mode if found else Mode.SHOWN
    appears = shown_from(found, activity)
    return {
        "mode": mode,
        "show_hours_before": found.show_hours_before if found and mode == Mode.UNTIL_OPEN else 0,
        "shown_from": appears.isoformat() if appears else None,
        "has_opening_time": opens_at(activity) is not None,
    }


class Problem(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _hours(raw: Any) -> int:
    if raw in (None, ""):
        return 0
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise Problem("Hours before it opens must be a whole number.")
    if not 0 <= raw <= schedules.MAX_SHOW_HOURS:
        raise Problem(f"Show it at most {schedules.MAX_SHOW_HOURS} hours before it opens.")
    return raw


def set_mode(activity: Activity, body: Any, by) -> dict[str, Any]:
    """Change who sees the quiz. Returns the change, for the audit entry.

    Hiding it (manual) pauses every attempt in progress on any copy; showing it again (or
    switching to until-open) resumes the attempts the hiding paused, their deadline moved on by
    the time paused, as an admin's resume does. Attempts an admin paused are left alone."""
    if activity.activity_type != "mcq":
        raise Problem("Only a quiz can be hidden from learners.")
    body = body if isinstance(body, dict) else {}
    mode = body.get("mode")
    if mode not in MODES:
        raise Problem("Choose shown, hidden until it opens, or hidden.")
    hours = _hours(body.get("show_hours_before")) if mode == Mode.UNTIL_OPEN else 0
    root = schedules.roots([activity.pk])[activity.pk]
    now = timezone.now()
    for tries in (1, 2):
        try:
            with transaction.atomic():
                return _apply(activity, root, mode, hours, by, now)
        except IntegrityError:
            if tries == 2:
                raise
    raise AssertionError("unreachable")


def _apply(activity, root, mode, hours, by, now) -> dict[str, Any]:
    locks.quiz_exclusive(root)  # learners' attempts in flight finish first; new ones wait
    if mode == Mode.UNTIL_OPEN and opens_at(activity) is None:
        raise Problem(
            "This quiz has no opening time, so it can't be hidden until it opens. "
            "Set one in its schedule, or hide it until you show it."
        )
    lockorder.take(lockorder.QUIZ_SETTINGS)
    found = QuizVisibility.objects.select_for_update().filter(quiz_id=root).first()
    before = {
        "mode": found.mode if found else Mode.SHOWN,
        "show_hours_before": found.show_hours_before if found else 0,
    }
    if found is None:
        found = QuizVisibility.objects.create(
            quiz_id=root, mode=mode, show_hours_before=hours, updated_by=by
        )
    else:
        found.mode, found.show_hours_before, found.updated_by = mode, hours, by
        found.save(update_fields=["mode", "show_hours_before", "updated_by", "updated_at"])
    _keep_legacy_columns(activity, root, mode, hours, by)

    paused = resumed = 0
    copies = copies_of(root)
    if mode == Mode.MANUAL and before["mode"] != Mode.MANUAL:
        paused = _pause_all(copies, now)
    elif mode != Mode.MANUAL and before["mode"] == Mode.MANUAL:
        resumed = _resume_hidden(copies, now)
    return {
        "before": before,
        "after": {"mode": mode, "show_hours_before": hours},
        "paused": paused,
        "resumed": resumed,
    }


def _keep_legacy_columns(activity, root, mode, hours, by) -> None:
    """`QuizSchedule.hidden_until_open` is kept in step, so rolling back this release keeps
    every surprise test hidden. Never creates a schedule with blank times: an admin's schedule
    replaces the quiz's own times, so one with blanks would wipe them."""
    lockorder.take(lockorder.QUIZ_SETTINGS)
    found = QuizSchedule.objects.select_for_update().filter(quiz_id=root).first()
    if found is not None:
        found.hidden_until_open = mode == Mode.UNTIL_OPEN
        found.show_hours_before = hours if mode == Mode.UNTIL_OPEN else 0
        found.save(update_fields=["hidden_until_open", "show_hours_before"])
        return
    if mode != Mode.UNTIL_OPEN:
        return
    plan = schedules.effective(activity)
    QuizSchedule.objects.create(
        quiz_id=root,
        opens_at=plan.opens_at,
        closes_at=plan.closes_at,
        time_limit_minutes=int(plan.time_limit.total_seconds() // 60) if plan.time_limit else None,
        hidden_until_open=True,
        show_hours_before=hours,
        updated_by=by,
    )


def _pause_all(copies: list[int], now) -> int:
    lockorder.take(lockorder.PROGRESS)
    rows = list(
        ActivityProgress.objects.select_for_update(of=("self",))
        .filter(activity_id__in=copies, run_started_at__isnull=False, run_paused_at__isnull=True)
        .order_by("pk")
    )
    for row in rows:
        row.run_paused_at = now
        row.run_pause_reason = "hidden"
        row.save(update_fields=["run_paused_at", "run_pause_reason"])
    return len(rows)


def _resume_hidden(copies: list[int], now) -> int:
    lockorder.take(lockorder.PROGRESS)
    rows = list(
        ActivityProgress.objects.select_for_update(of=("self",))
        .filter(
            activity_id__in=copies,
            run_started_at__isnull=False,
            run_paused_at__isnull=False,
            run_pause_reason="hidden",
        )
        .order_by("pk")
    )
    for row in rows:
        spell = max(now - row.run_paused_at, timedelta(0))
        if row.run_deadline is not None:
            row.run_deadline = row.run_deadline + spell
        row.run_paused_at = None
        row.run_pause_reason = ""
        row.save(update_fields=["run_deadline", "run_paused_at", "run_pause_reason"])
    return len(rows)


def is_manual(activity: Activity) -> bool:
    root = schedules.roots([activity.pk])[activity.pk]
    found = of_roots([root]).get(root)
    return found is not None and found.mode == Mode.MANUAL
