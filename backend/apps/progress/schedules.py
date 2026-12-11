"""
A scheduled quiz's opening time, closing time and time limit, as they apply now.

The quiz's own settings hold the times its author set in Studio. Those live in the course version,
which can't change once published, and learners stay on the version they enrolled on. So an admin
may set the times on the quiz's results page instead (`QuizSchedule`): they replace the Studio
times for every learner, in every version of the course, straight away.

Every reader of a quiz's schedule asks `effective_config` / `effective_configs` rather than reading
`activity.config` itself. Only quizzes that already have a schedule in Studio can be given one
here, so this never turns an ordinary quiz into an exam (or back), and an ordinary quiz costs no
lookup.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.db import transaction

from apps.activities import quiz
from apps.catalog.models import Activity

from .models import QuizSchedule

KEYS = ("opens_at", "closes_at", "time_limit_minutes")
# "Show it to learners N hours before it opens", for a quiz hidden until it opens: up to a week.
MAX_SHOW_HOURS = 168
# Course versions are few; this only stops a malformed origin loop.
MAX_DEPTH = 100


def roots(activity_ids) -> dict[int, int]:
    """Each activity's first copy: following `origin` back until it ends. One query per level."""
    current = {a: a for a in activity_ids}
    pending = set(current)
    for _ in range(MAX_DEPTH):
        if not pending:
            break
        links = dict(
            Activity.objects.filter(pk__in={current[a] for a in pending}).values_list(
                "pk", "origin_id"
            )
        )
        following = set()
        for a in pending:
            origin = links.get(current[a])
            if origin is not None and origin != current[a]:
                current[a] = origin
                following.add(a)
        pending = following
    return current


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def values(found: QuizSchedule) -> dict[str, Any]:
    return {
        "opens_at": _iso(found.opens_at),
        "closes_at": _iso(found.closes_at),
        "time_limit_minutes": found.time_limit_minutes,
    }


def overrides(activity_ids) -> dict[int, QuizSchedule]:
    """The admin schedule of each of these quizzes that has one."""
    ids = list(activity_ids)
    if not ids:
        return {}
    root_of = roots(ids)
    by_root = {s.quiz_id: s for s in QuizSchedule.objects.filter(quiz_id__in=set(root_of.values()))}
    return {a: by_root[r] for a, r in root_of.items() if r in by_root}


def overlay(config: Any, found: QuizSchedule) -> dict[str, Any]:
    return {**config, **values(found)}


def effective_configs(configs: dict[int, Any]) -> dict[int, Any]:
    """`{activity id: config}` with each scheduled quiz's admin schedule laid over its own."""
    found = overrides([a for a, c in configs.items() if quiz.is_scheduled(c)])
    return {a: overlay(c, found[a]) if a in found else c for a, c in configs.items()}


def effective_config(activity: Activity) -> Any:
    """The quiz's config with its schedule as it applies now."""
    if activity.activity_type != "mcq" or not quiz.is_scheduled(activity.config):
        return activity.config
    return effective_configs({activity.pk: activity.config})[activity.pk]


def effective(activity: Activity) -> quiz.Schedule:
    return quiz.schedule(effective_config(activity))


# --------------------------------------------------------------------- admin


def shown_from(found: QuizSchedule) -> datetime | None:
    """When a quiz hidden until it opens appears to learners (None: not yet known, since it has
    no opening time)."""
    if found.opens_at is None:
        return None
    return found.opens_at - timedelta(hours=found.show_hours_before)


def hidden_now(found: QuizSchedule, now: datetime) -> bool:
    """Is this quiz hidden from learners at `now`? (Before it is shown; always, with no opening
    time.) Learners who have started it or been let in are dealt with by the caller."""
    if not found.hidden_until_open:
        return False
    appears = shown_from(found)
    return appears is None or now < appears


def describe(activity: Activity) -> dict[str, Any]:
    """The schedule an admin sees: the times that apply, the course's own, whether the admin's
    replace them, and whether the quiz is hidden from learners until it opens."""
    own = quiz.schedule(activity.config)
    found = overrides([activity.pk]).get(activity.pk) if own.any else None
    hidden = bool(found and found.hidden_until_open)
    appears = shown_from(found) if found and hidden else None
    return {
        **(values(found) if found else own.payload()),
        "set_here": found is not None,
        "course": own.payload(),
        "updated_at": _iso(found.updated_at) if found else None,
        "hidden_until_open": hidden,
        "show_hours_before": found.show_hours_before if found and hidden else 0,
        "shown_from": _iso(appears),
    }


def _require_scheduled(activity: Activity) -> None:
    from .services import NotCompletable

    if activity.activity_type != "mcq" or not quiz.is_scheduled(activity.config):
        raise NotCompletable(
            "This quiz has no opening time, closing time or time limit in the course, so it "
            "can’t be given a schedule here."
        )


def _hiding(body: dict) -> tuple[bool, int]:
    """(hidden until it opens, hours before opening to show it) from the request."""
    from .services import BadAnswers

    hidden = body.get("hidden_until_open") is True
    hours = body.get("show_hours_before", 0)
    if hours in ("", None):
        hours = 0
    if isinstance(hours, bool) or not isinstance(hours, int) or not 0 <= hours <= MAX_SHOW_HOURS:
        raise BadAnswers(
            f"Show it between 0 and {MAX_SHOW_HOURS} hours before it opens, in whole hours."
        )
    return hidden, hours if hidden else 0


def save(activity: Activity, body: Any, by) -> dict[str, Any]:
    """Set this quiz's schedule (every version). Returns the change, for the audit entry.
    Attempts already under way keep their deadline; the new times apply from the next start.
    A quiz hidden until it opens may be left without any time while its date isn't known: it
    stays hidden until one is set."""
    from .services import BadAnswers

    _require_scheduled(activity)
    body = body if isinstance(body, dict) else {}
    candidate = {k: (None if body.get(k) in ("", None) else body.get(k)) for k in KEYS}
    problems = quiz.schedule_problems(candidate)
    if problems:
        raise BadAnswers(" ".join(problems))
    hidden, hours = _hiding(body)
    plan = quiz.schedule(candidate)
    if not plan.any and not hidden:
        raise BadAnswers(
            "Set an opening time, a closing time or a time limit. To go back to the course’s "
            "times, clear the schedule instead."
        )
    before = describe(activity)
    root = roots([activity.pk])[activity.pk]
    with transaction.atomic():
        found, _ = QuizSchedule.objects.select_for_update().get_or_create(quiz_id=root)
        found.opens_at = plan.opens_at
        found.closes_at = plan.closes_at
        found.time_limit_minutes = candidate["time_limit_minutes"]
        found.hidden_until_open = hidden
        found.show_hours_before = hours
        found.updated_by = by
        found.save()
    return {"before": _audited(before), "after": _audited(describe(activity))}


def clear(activity: Activity) -> dict[str, Any]:
    """Go back to the course's own times. Returns the change, for the audit entry."""
    _require_scheduled(activity)
    before = describe(activity)
    root = roots([activity.pk])[activity.pk]
    removed, _ = QuizSchedule.objects.filter(quiz_id=root).delete()
    return {
        "before": _audited(before),
        "after": quiz.schedule(activity.config).payload(),
        "cleared": bool(removed),
    }


def _audited(described: dict[str, Any]) -> dict[str, Any]:
    return {k: described[k] for k in (*KEYS, "hidden_until_open", "show_hours_before")}
