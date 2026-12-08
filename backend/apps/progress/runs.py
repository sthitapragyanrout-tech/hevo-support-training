"""
Attempts at a **scheduled** quiz (one with an opening time, a closing time and/or a time limit;
see `activities.quiz.schedule`). Every rule is enforced here, on the server:

  * The questions are handed out only by `start` / `resume`, never in the course tree, so they
    can't be read before the quiz opens.
  * An attempt is a *run* on the learner's `ActivityProgress` row (locked while it changes): when
    it started, its deadline, and the answers autosaved so far. Starting again while a run is open
    returns the same run, so a refresh or another device never resets the timer.
  * The deadline is fixed at start (`deadline_for`). When it has passed (plus a short grace for
    the last request in flight), the run is finalised from its last autosave, by the next request
    that touches it or by the `progress.finalize_expired` beat task, whichever comes first.
  * In exam mode the browser reports the trips away from the quiz for the page it is on (with a
    random `page` id). Each reload or reopen is a new page, so the server keeps every earlier
    page's trips (`merge_session`) instead of letting the new page's shorter record replace them,
    and counts the reopens. Neither is ever sent back to the learner.
  * An admin may let one learner start outside the window (`unlock`) or give a running attempt
    more time (`extend`). The callers audit both.

Unscheduled quizzes never come here: they behave exactly as before.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.activities import quiz
from apps.catalog.models import Activity

from . import schedules
from .models import ActivityProgress

# The last autosave or submit may be in flight when the deadline passes.
GRACE = timedelta(seconds=30)
MAX_EXTENSION_MINUTES = 600
# How many trips one run keeps across all its pages (the attempt itself keeps fewer).
MAX_SESSION_TRIPS = 2000
MAX_PAGES = 200
# Ended-by values recorded on the attempt.
BY_LEARNER = "learner"
BY_TIME = "time_up"


def _services():
    from . import services

    return services


def _when(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


# --------------------------------------------------------------------- the rules


def deadline_for(
    plan: quiz.Schedule, now: datetime, unlocked_until: datetime | None
) -> datetime | None:
    """When an attempt starting `now` must end (None: an untimed attempt).

    Before the closing time: the earlier of start + limit and the closing time. After it (only
    possible through an unlock): start + limit, or with no limit the unlock's end, which acts as
    that learner's own closing time. Always later than `now`, because starting needs the quiz
    to be open or the unlock to still be running."""
    limit, closes = plan.time_limit, plan.closes_at
    if closes is None or now < closes:
        options = [m for m in (now + limit if limit else None, closes) if m is not None]
        return min(options) if options else None
    if limit:
        return now + limit
    return unlocked_until


def unlocked(row: ActivityProgress | None, now: datetime) -> bool:
    return bool(row and row.unlocked_until and row.unlocked_until > now)


def start_problem(plan: quiz.Schedule, now: datetime, is_unlocked: bool) -> str | None:
    """Why the learner can't start now (None: they can)."""
    if is_unlocked:
        return None
    if plan.opens_at and now < plan.opens_at:
        return "This quiz isn’t open yet."
    if plan.closes_at and now >= plan.closes_at:
        return "This quiz has closed."
    return None


def is_open(row: ActivityProgress | None) -> bool:
    return bool(row and row.run_started_at is not None)


def expired(row: ActivityProgress, now: datetime) -> bool:
    return bool(row.run_deadline and now > row.run_deadline + GRACE)


# --------------------------------------------------------------------- the exam-mode record


def _trips(value: Any) -> list:
    return value if isinstance(value, list) else []


def merge_session(stored: Any, incoming: Any) -> dict[str, Any]:
    """Fold the browser's report for its current page into the run's record.

    Stored: `{"page", "trips"}` for the page reporting now, `"earlier"` (the trips of every page
    before it), `"pages"` (those pages' ids) and `"reopens"`. When a report comes from a new page,
    the previous page's trips move into `earlier`. A late report from a page already left is
    ignored, so no trip is counted twice. A report without a page id (an older browser tab)
    replaces the current page's trips, as before."""
    record = dict(stored) if isinstance(stored, dict) else {}
    if not isinstance(incoming, dict):
        return record
    trips = _trips(incoming.get("trips"))[:MAX_SESSION_TRIPS]
    page = incoming.get("page")
    page = page[:64] if isinstance(page, str) else ""
    pages = [p for p in _trips(record.get("pages")) if isinstance(p, str)]
    if page and page in pages:
        return record
    current = record.get("page")
    if page and isinstance(current, str) and current and current != page:
        earlier = _trips(record.get("earlier")) + _trips(record.get("trips"))
        record["earlier"] = earlier[-MAX_SESSION_TRIPS:]
        record["pages"] = [*pages, current][-MAX_PAGES:]
    record["page"] = page
    record["trips"] = trips
    return record


def session_for_attempt(stored: Any) -> dict[str, Any]:
    """Every trip of the run, all pages together, as `services.exam_integrity` reads them."""
    record = stored if isinstance(stored, dict) else {}
    if "trips" not in record and "earlier" not in record:
        return {}
    return {"trips": (_trips(record.get("earlier")) + _trips(record.get("trips")))}


def reopens(stored: Any) -> int:
    value = stored.get("reopens") if isinstance(stored, dict) else None
    return value if isinstance(value, int) and value >= 0 else 0


def _note_reopen(row: ActivityProgress) -> None:
    """The learner opened the run again (a reload, another device, or Continue)."""
    record = dict(row.run_session) if isinstance(row.run_session, dict) else {}
    record["reopens"] = reopens(record) + 1
    row.run_session = record
    row.save(update_fields=["run_session"])


# --------------------------------------------------------------------- what is sent


def payload(row: ActivityProgress, activity: Activity, now: datetime) -> dict[str, Any]:
    """The open run as the learner sees it: the questions (never the key), their saved answers,
    and the deadline with the server's clock, so the countdown is right whatever theirs says."""
    return {
        "started_at": _when(row.run_started_at),
        "deadline": _when(row.run_deadline),
        "server_now": now.isoformat(),
        "questions": quiz.learner_questions(activity.config),
        "answers": quiz.partial_answers(activity.config, row.run_answers),
    }


def status(row: ActivityProgress | None) -> dict[str, Any] | None:
    """The run and unlock as staff see them (never the answers)."""
    if row is None or not (row.run_started_at or row.unlocked_until):
        return None
    return {
        "in_progress": is_open(row),
        "started_at": _when(row.run_started_at),
        "deadline": _when(row.run_deadline),
        "saved_at": _when(row.run_saved_at),
        "unlocked_until": _when(row.unlocked_until),
        "reopens": reopens(row.run_session) if is_open(row) else None,
    }


# --------------------------------------------------------------------- the learner's side


class Ended(Exception):
    """The run had run out of time and was finalised just now; `outcome` is the attempt."""

    def __init__(self, outcome: dict):
        super().__init__("time up")
        self.outcome = outcome


def start(user, activity: Activity) -> dict[str, Any]:
    """Begin an attempt, or carry on with the open one. Raises `services.AttemptNotAllowed`
    (with a sentence for the learner) when it can't start."""
    s = _services()
    plan = schedules.effective(activity)
    # A run that has run out of time is submitted and committed first; only then is the learner
    # told (raising inside the transaction would undo the submission).
    if _finalize_if_expired(user, activity):
        raise s.AttemptNotAllowed("Your time ran out, so your answers were submitted.")
    with transaction.atomic():
        now = timezone.now()
        row = _lock_row(user, activity, now)
        if is_open(row):
            _note_reopen(row)
            return payload(row, activity, now)
        # An admin's unlock is one attempt: it opens the quiz outside its window and allows one
        # try past the limit (a retake), and is used up by starting.
        is_unlocked = unlocked(row, now)
        row, _taken, _limit = s.lock_attempts(user, activity, extra_try=is_unlocked, held=True)
        problem = start_problem(plan, now, is_unlocked)
        if problem:
            raise s.AttemptNotAllowed(problem)
        row.run_started_at = now
        row.run_deadline = deadline_for(plan, now, row.unlocked_until)
        row.unlocked_until = None
        row.run_exam_mode = quiz.exam_mode(activity.config)
        row.run_answers = quiz.partial_answers(activity.config, [])
        row.run_session = {}
        row.run_saved_at = now
        row.save(
            update_fields=[
                "run_started_at",
                "run_deadline",
                "run_exam_mode",
                "run_answers",
                "run_session",
                "run_saved_at",
                "unlocked_until",
            ]
        )
        return payload(row, activity, now)


def resume(user, activity: Activity) -> dict[str, Any]:
    """The open run (any device). Raises `Ended` if its time had run out, `NotFound` if none."""
    s = _services()
    ended = _finalize_if_expired(user, activity)
    if ended is not None:
        raise Ended(ended)
    with transaction.atomic():
        now = timezone.now()
        row = _lock_row(user, activity, now)
        if not is_open(row):
            raise s.NotFound("There’s no attempt in progress.")
        _note_reopen(row)
        return payload(row, activity, now)


def autosave(user, activity: Activity, answers: Any, session: Any) -> dict[str, Any]:
    """Keep the answers so far (partial is fine). Refused once the deadline and grace have
    passed: then the run is finalised from what was saved before."""
    s = _services()
    ended = _finalize_if_expired(user, activity)
    if ended is not None:
        raise Ended(ended)
    with transaction.atomic():
        now = timezone.now()
        row = _lock_row(user, activity, now)
        if not is_open(row):
            raise s.NotFound("There’s no attempt in progress.")
        row.run_answers = quiz.partial_answers(activity.config, answers)
        row.run_session = merge_session(row.run_session, session)
        row.run_saved_at = now
        row.save(update_fields=["run_answers", "run_session", "run_saved_at"])
        return {"saved_at": now.isoformat(), "deadline": _when(row.run_deadline)}


def submit(row: ActivityProgress, activity: Activity, raw_answers: Any, session: Any, now):
    """A scheduled quiz's submit (the row is already locked by `services.submit_attempt`). On
    time: these answers, partial allowed. Late: the payload is ignored and the run is finalised
    from its last autosave."""
    s = _services()
    if not is_open(row):
        raise s.AttemptNotAllowed("Start the quiz first.")
    if expired(row, now):
        return finalize(row, activity, BY_TIME, now)
    row.run_answers = quiz.partial_answers(activity.config, raw_answers)
    row.run_session = merge_session(row.run_session, session)
    return finalize(row, activity, BY_LEARNER, now)


# --------------------------------------------------------------------- finishing


def finalize(row: ActivityProgress, activity: Activity, ended_by: str, now) -> dict:
    """Turn the open run into an attempt, from `row.run_answers`: scored now (choice questions)
    or waiting for a mentor (written ones), exactly like an ordinary submit. The row is locked."""
    s = _services()
    taken = s.ActivityAttempt.objects.filter(user=row.user, activity=activity).count()
    limit = activity.max_attempts
    answers = quiz.partial_answers(activity.config, row.run_answers)
    extra = {
        **s.exam_integrity(row, activity, session_for_attempt(row.run_session)),
        "reopen_count": reopens(row.run_session),
        "started_at": row.run_started_at,
        "ended_by": ended_by,
    }
    clear(row)
    if quiz.has_written(activity.config):
        return s.submit_written(row.user, activity, row, taken, limit, answers, now, extra)
    return s.submit_choices(row.user, activity, row, taken, limit, answers, now, extra)


def clear(row: ActivityProgress) -> None:
    row.run_started_at = None
    row.run_deadline = None
    row.run_exam_mode = False
    row.run_answers = []
    row.run_session = {}
    row.run_saved_at = None
    row.save(
        update_fields=[
            "run_started_at",
            "run_deadline",
            "run_exam_mode",
            "run_answers",
            "run_session",
            "run_saved_at",
        ]
    )


def finalize_expired(*, user=None, now=None) -> int:
    """Finalise every run whose time is up (one learner's, or everyone's for the beat task).
    Each is re-checked under its lock, so two workers never finalise one run twice."""
    from apps.audit import services as audit

    now = now or timezone.now()
    due = ActivityProgress.objects.filter(
        run_started_at__isnull=False, run_deadline__lt=now - GRACE
    )
    if user is not None:
        due = due.filter(user=user)
    done = 0
    for pk in list(due.values_list("pk", flat=True)):
        with transaction.atomic():
            row = (
                ActivityProgress.objects.select_for_update(of=("self",))
                .select_related("user", "activity")
                .get(pk=pk)
            )
            if not is_open(row) or not expired(row, now):
                continue
            finalize(row, row.activity, BY_TIME, now)
            audit.record(
                None,
                "quiz.time_up",
                target_type="activity",
                target_id=row.activity_id,
                target_label=f"{row.user.email} · {row.activity.title}",
                changes={"learner": row.user.email},
            )
            done += 1
    return done


# --------------------------------------------------------------------- admin overrides


def unlock(learner, activity: Activity, until: Any, *, now=None) -> dict[str, Any]:
    """Let one learner start this scheduled quiz until `until` (ISO date-time with a zone),
    whatever its window. With no time limit and the closing time passed, `until` is also when
    their attempt will end. Returns what changed, for the audit entry."""
    s = _services()
    now = now or timezone.now()
    moment = quiz._moment(until) if isinstance(until, str) else None
    if moment is None:
        raise s.BadAnswers("Give the end of the unlock as a date and time.")
    if moment <= now:
        raise s.BadAnswers("The unlock has to end in the future.")
    if not quiz.is_scheduled(activity.config):
        raise s.NotCompletable("This quiz has no schedule to unlock.")
    with transaction.atomic():
        row = _lock_row(learner, activity, now)
        before = row.unlocked_until
        row.unlocked_until = moment
        row.save(update_fields=["unlocked_until"])
    plan = schedules.effective(activity)
    ends_at_unlock = plan.time_limit is None and bool(plan.closes_at and plan.closes_at <= now)
    return {
        "unlocked_until": [_when(before), moment.isoformat()],
        "attempt_ends_at_unlock": ends_at_unlock,
    }


def extend(learner, activity: Activity, minutes: Any, *, now=None) -> dict[str, Any]:
    """Give an attempt in progress more time. Refused for an untimed one, or when even the
    longer deadline would already be over."""
    s = _services()
    now = now or timezone.now()
    if isinstance(minutes, bool) or not isinstance(minutes, int):
        raise s.BadAnswers("Give the extra time as a whole number of minutes.")
    if not 1 <= minutes <= MAX_EXTENSION_MINUTES:
        raise s.BadAnswers(f"Extend by 1 to {MAX_EXTENSION_MINUTES} minutes.")
    with transaction.atomic():
        row = _lock_row(learner, activity, now)
        if not is_open(row):
            raise s.AttemptNotAllowed("They have no attempt in progress.")
        if row.run_deadline is None:
            raise s.AttemptNotAllowed("This attempt has no time limit to extend.")
        before = row.run_deadline
        after = before + timedelta(minutes=minutes)
        if after <= now:
            raise s.AttemptNotAllowed("That still ends in the past. Give more time.")
        row.run_deadline = after
        row.save(update_fields=["run_deadline"])
    return {"deadline": [before.isoformat(), after.isoformat()], "minutes": minutes}


# --------------------------------------------------------------------- helpers


def _finalize_if_expired(user, activity: Activity) -> dict | None:
    """Submit this learner's run if its time is up, in its own committed transaction. Returns
    the attempt it became (None: nothing was due)."""
    with transaction.atomic():
        now = timezone.now()
        row = (
            ActivityProgress.objects.select_for_update(of=("self",))
            .filter(user=user, activity=activity)
            .first()
        )
        if row is None or not is_open(row) or not expired(row, now):
            return None
        return finalize(row, activity, BY_TIME, now)


def _lock_row(user, activity: Activity, now) -> ActivityProgress:
    """The learner's progress row for this quiz, locked (created if need be). The unique
    (user, activity) constraint means two simultaneous requests share one row, and the lock makes
    the second wait for the first: one run, one deadline."""
    row, _ = ActivityProgress.objects.select_for_update(of=("self",)).get_or_create(
        user=user, activity=activity, defaults={"started_at": now}
    )
    return row
