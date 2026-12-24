"""Debug Lab, the separate simulation app, and this one: signing people in there, and recording
what it reports back.

* `launch_url`: where "Open Debug Lab" sends someone. With the shared secret set, a link that signs
  them straight in (as an intern, or as a trainer for staff who may see results); without it, a
  plain link to Debug Lab's own sign-in.
* `record`: a signed report from Debug Lab's server, a full snapshot of one person's work per
  source and part. It is stored (`DebugLabResult`), then `apply_completions` marks every matching
  Debug Lab activity complete once every incident is submitted.
* `item` / `progress_items`: what the course summary and the lesson page show. The trainer's
  score is the learner's to see only when Debug Lab's own "interns see their trainer scores"
  switch is on (`public_item` strips it otherwise).

A completed activity is never undone here, even if a trainer later switches more incidents on or
sends one back: like a completed lesson, it stays complete.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps import lockorder
from apps.accounts.rbac import can
from apps.activities import debug_lab as kind
from apps.catalog.models import Activity
from apps.enrollment import access
from apps.progress.models import ActivityProgress

from . import signing
from .models import DebugLabResult

log = logging.getLogger(__name__)

TYPE = "debug_lab"
VIEW_RESULTS = "progress.view_results"
MAX_RESULTS = 50
MAX_INCIDENTS = 200
_KEY = re.compile(r"^[a-z0-9_]{1,32}$")


def key_of(config: Any) -> tuple[str, str]:
    """(source, part) of a Debug Lab activity's config: how its result is found."""
    config = config if isinstance(config, dict) else {}
    return str(config.get("source") or ""), str(config.get("part") or "")


class DebugLabError(Exception):
    status_code = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(DebugLabError):
    status_code = 404


class Forbidden(DebugLabError):
    status_code = 403


# ------------------------------------------------------------------------- signing people in


def _base() -> str:
    base = settings.DEBUG_LAB_URL
    if not base:
        raise NotFound("Debug Lab isn’t set up here.")
    return base if base.endswith("/") else base + "/"


def usable_activity(user, activity_id: int) -> Activity:
    """A Debug Lab activity this person may open (same rules as any other activity)."""
    activity = (
        Activity.objects.select_related(
            "content_node__course_version__course", "content_node__parent__parent"
        )
        .filter(pk=activity_id, activity_type=TYPE)
        .first()
    )
    if activity is None:
        raise NotFound("That activity doesn’t exist.")
    if not access.can_use(user, activity.content_node.course_version) or access.is_node_disabled(
        user, activity.content_node
    ):
        raise NotFound("That activity isn’t available.")
    return activity


# Debug Lab pages a lesson may open directly (a reading whose link is `launch/?page=guide`).
PAGES = {"guide": "/guide", "destination": "/destination", "helper": "/helper", "logs": "/logs"}


def launch_url(
    user, *, activity_id: int | None = None, as_trainer: bool = False, page: str | None = None
) -> str:
    base = _base()
    if page is not None and page not in PAGES:
        raise NotFound("That Debug Lab page doesn’t exist.")
    if as_trainer:
        if not can(user, VIEW_RESULTS):
            raise Forbidden("Only trainers can open Debug Lab’s trainer view.")
        role, path = "trainer", "/admin"
    elif activity_id is not None:
        config = usable_activity(user, activity_id).config or {}
        role, path = "intern", f"/lab/{config.get('source', '')}/{config.get('part', '')}"
    elif page is not None:
        role, path = "intern", PAGES[page]
    else:
        role, path = "intern", "/"
    if not settings.DEBUG_LAB_SECRET:
        # Not connected: Debug Lab's own sign-in takes over from here.
        return base + path.lstrip("/")
    token = signing.launch_token(
        {
            "sub": str(user.pk),
            "email": user.email,
            "name": user.get_full_name() or user.username,
            "username": user.username,
            "role": role,
            "next": path,
        }
    )
    return base + "sso?" + urlencode({"t": token})


# ------------------------------------------------------------------------- results


def _whole(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


PACES = ("faster", "average", "slower")
# What learners don't get back about their incidents unless Debug Lab shows them their scores.
STAFF_ONLY = ("score", "max", "avg_minutes", "pace", "wait_minutes")


def _minutes(value: Any) -> int | None:
    """Minutes an incident took (start to submit), or None when Debug Lab has no time for it."""
    return None if value is None else _whole(value)


def _number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number >= 0 else 0.0


def _text(value: Any, limit: int = 200) -> str:
    return str(value)[:limit] if value is not None else ""


def _incidents(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out = []
    for row in raw[:MAX_INCIDENTS]:
        if not isinstance(row, dict):
            continue
        score = row.get("score")
        out.append(
            {
                "id": _text(row.get("id"), 40),
                "title": _text(row.get("title")),
                "status": _text(row.get("status"), 20),
                "score": _number(score) if score is not None else None,
                "max": _number(row.get("max")),
                "minutes": _minutes(row.get("minutes")),
                "wait_minutes": _minutes(row.get("wait_minutes")),
                "avg_minutes": _minutes(row.get("avg_minutes")),
                "pace": row.get("pace") if row.get("pace") in PACES else None,
                "submitted_at": _text(row.get("submitted_at"), 40) or None,
                "graded_at": _text(row.get("graded_at"), 40) or None,
            }
        )
    return out


def _person(payload: dict[str, Any]):
    """The user a report is about: by id, and only if the email matches too."""
    User = get_user_model()
    try:
        pk = int(str(payload.get("sub")))
    except (TypeError, ValueError) as exc:
        raise DebugLabError("The report doesn’t say who it is about.") from exc
    email = payload.get("email") or ""
    user = User.objects.filter(pk=pk, email__iexact=email, is_active=True).first()
    if user is None:
        raise NotFound("No such person here.")
    return user


def record(payload: Any) -> dict[str, int]:
    """Store one signed report from Debug Lab. Returns how many results changed and how many
    activities it completed."""
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise DebugLabError("The report isn’t in the expected format.")
    user = _person(payload)
    taken = parse_datetime(_text(payload.get("snapshot_at"), 40))
    if taken is None or timezone.is_naive(taken):
        raise DebugLabError("The report needs a snapshot time with a time zone.")
    see_scores = payload.get("interns_see_scores") is True
    stored = 0
    with transaction.atomic():
        for raw in payload["results"][:MAX_RESULTS]:
            if not isinstance(raw, dict):
                continue
            source, part = raw.get("source"), raw.get("part")
            if not isinstance(source, str) or not _KEY.match(source) or part not in kind.PARTS:
                continue
            lockorder.take(lockorder.DEBUG_LAB)
            existing = (
                DebugLabResult.objects.select_for_update()
                .filter(user=user, source=source, part=part)
                .first()
            )
            if existing is not None and existing.snapshot_at > taken:
                continue  # an older snapshot arriving late never takes anything back
            row = existing or DebugLabResult(user=user, source=source, part=part)
            total = _whole(raw.get("total"))
            row.total = total
            row.done = min(_whole(raw.get("done")), total) if total else _whole(raw.get("done"))
            row.graded = _whole(raw.get("graded"))
            row.trainer_sum = _number(raw.get("trainer_sum"))
            row.trainer_max = _number(raw.get("trainer_max"))
            # Older Debug Lab reports have no score_sum/score_max: use the trainer's grading.
            row.score_sum = _number(raw.get("score_sum", raw.get("trainer_sum")))
            row.score_max = _number(raw.get("score_max", raw.get("trainer_max")))
            row.interns_see_scores = see_scores
            row.incidents = _incidents(raw.get("incidents"))
            row.snapshot_at = taken
            row.save()
            stored += 1
        completed = apply_completions(user)
    if stored:
        user_id = user.pk
        transaction.on_commit(lambda: _check_certificates(user_id))
    return {"stored": stored, "completed": completed}


def apply_completions(user) -> int:
    """Mark every Debug Lab activity on the person's courses whose source and part is fully
    submitted as complete; one with any work reported shows as started. Returns how many it
    completed now. Never undoes a completion."""
    if not kind.is_connected():
        return 0
    results = {(r.source, r.part): r for r in DebugLabResult.objects.filter(user=user)}
    if not results:
        return 0
    activities = Activity.objects.filter(
        activity_type=TYPE, content_node__course_version_id__in=access.pinned_version_ids(user)
    ).select_related("content_node__course_version__course", "content_node__parent__parent")
    now = timezone.now()
    completed = 0
    for activity in activities:
        config = activity.config or {}
        result = results.get(key_of(config))
        if result is None or not (result.done or result.complete):
            continue
        version = activity.content_node.course_version
        if not access.can_use(user, version) or access.is_node_disabled(
            user, activity.content_node
        ):
            continue
        row, _ = ActivityProgress.objects.get_or_create(
            user=user, activity=activity, defaults={"started_at": now}
        )
        if result.complete and row.state != ActivityProgress.State.COMPLETED:
            row.state = ActivityProgress.State.COMPLETED
            row.completed_at = now
            row.save(update_fields=["state", "completed_at"])
            completed += 1
    return completed


def _check_certificates(user_id: int) -> None:
    from apps.certification import services as certification
    from apps.enrollment.models import Enrollment

    for course_id in Enrollment.objects.filter(
        user_id=user_id, state=Enrollment.State.ACTIVE
    ).values_list("course_id", flat=True):
        certification.evaluate_for(user_id, course_id)


# ------------------------------------------------------------------------- what pages show


def results_list(user) -> list[DebugLabResult]:
    """This person's results. While the dashboard works out many learners at once (a batch),
    everyone's are read in one query and shared, instead of one query per learner."""
    from apps.progress import batch

    if batch.current() is None:
        return list(DebugLabResult.objects.filter(user=user))

    def everyone() -> dict[int, list[DebugLabResult]]:
        by_user: dict[int, list[DebugLabResult]] = {}
        for r in DebugLabResult.objects.all():
            by_user.setdefault(r.user_id, []).append(r)
        return by_user

    return batch.shared("debug_lab_results", "all", everyone).get(user.pk, [])


def results_for(user) -> dict[tuple[str, str], DebugLabResult]:
    return {(r.source, r.part): r for r in results_list(user)}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def item(
    result: DebugLabResult | None, config: dict[str, Any], state: str | None
) -> dict[str, Any]:
    """One Debug Lab activity's standing for one person (internal: scores included)."""
    source, part = key_of(config)
    if state == ActivityProgress.State.COMPLETED:
        status = "complete"
    elif result is not None and result.total == 0:
        status = "not_open"  # nothing switched on for it in Debug Lab yet
    elif result is not None and result.done:
        status = "in_progress"
    else:
        status = "not_started"
    return {
        "source": source,
        "part": part,
        "source_label": kind.SOURCES.get(source, source),
        "part_label": kind.PARTS.get(part, ""),
        "status": status,
        "done": result.done if result else 0,
        "total": result.total if result else None,
        "graded": result.graded if result else 0,
        "score": result.score if result else None,
        "scores_visible": bool(result and result.interns_see_scores),
        "incidents": result.incidents if result else [],
        "updated_at": _iso(result.snapshot_at) if result else None,
    }


def public_item(entry: dict[str, Any]) -> dict[str, Any]:
    """The learner's copy: the trainer's scores only when Debug Lab lets interns see them."""
    if entry.get("scores_visible"):
        return entry
    return {
        **entry,
        "score": None,
        "incidents": [
            {k: v for k, v in i.items() if k not in STAFF_ONLY}
            for i in entry["incidents"]
        ],
    }


def progress_items(user, activities: list[Activity], states: dict[int, str]) -> dict[int, dict]:
    """The lesson page's view of each Debug Lab activity (learner copy)."""
    if not activities:
        return {}
    results = results_for(user)
    out = {}
    for activity in activities:
        config = activity.config or {}
        entry = item(results.get(key_of(config)), config, states.get(activity.pk))
        out[activity.pk] = public_item(entry)
    return out


# ------------------------------------------------------------------------- scorecards for Debug Lab


def scorecards() -> list[dict[str, Any]]:
    """Every current learner's course points, one row per course they're on (for Debug Lab's trainer
    pages). `sub` is this app's user id, the same one the sign-in link carries."""
    from apps.progress import dashboard

    found = list(dashboard.enrollments().select_related("user", "course"))[: dashboard.MAX_ROWS]
    out = []
    for enrollment, course in zip(found, dashboard.summaries(found), strict=True):
        card = course["scorecard"]
        out.append(
            {
                "sub": str(enrollment.user_id),
                "email": enrollment.user.email,
                "course_id": enrollment.course_id,
                "course_title": course["title"],
                "course_earned": card["course"]["earned"],
                "course_possible": card["course"]["possible"],
                "course_items": card["course"]["items"],
            }
        )
    return out
