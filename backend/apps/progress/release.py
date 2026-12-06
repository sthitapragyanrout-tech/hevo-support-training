"""
Held results for scheduled quizzes. A learner's result goes through three stages:

  1. **submitted**: they are told it was submitted, nothing else: no score, no marks, no
     correctness, no answer key;
  2. **review**: once the quiz has closed and no attempt is still running, they may see the
     questions and their own answers (still no marks or correct answers);
  3. **published**: an admin published the results (`publish`), stamping
     `ActivityAttempt.results_published_at`: the full result, as for any other quiz.

Every learner-facing reader asks this module before showing a score (`progress.services`,
`progress.summary`, notifications). Staff pages are not gated. Only scheduled quizzes are held;
others behave as before.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.activities import quiz
from apps.catalog.models import Activity

from .models import ActivityAttempt, ActivityProgress

SUBMITTED = "submitted"
REVIEW = "review"
PUBLISHED = "published"

# The learner-facing state of a finished, unpublished held quiz: finished, but neither "passed"
# nor "not passed".
MASKED_STATE = "submitted"


def is_held(activity_type: str, config: Any) -> bool:
    return activity_type == "mcq" and quiz.is_scheduled(config)


def held(activity: Activity) -> bool:
    return is_held(activity.activity_type, activity.config)


def open_runs(activity_id: int):
    return ActivityProgress.objects.filter(activity_id=activity_id, run_started_at__isnull=False)


def settled(activity_id: int, config: Any, now=None) -> bool:
    """Has the quiz closed with no attempt still running? (Never, without a closing time.)"""
    closes = quiz.schedule(config).closes_at
    now = now or timezone.now()
    return bool(closes and now >= closes and not open_runs(activity_id).exists())


def stage(published: bool, is_settled: bool) -> str:
    if published:
        return PUBLISHED
    return REVIEW if is_settled else SUBMITTED


def learner_stage(user, activity: Activity) -> str:
    """Where this learner's latest result stands."""
    latest = (
        ActivityAttempt.objects.filter(user=user, activity=activity).order_by("-number").first()
    )
    from apps.manual_sim.models import QuizReview

    waiting = QuizReview.objects.filter(
        user=user, activity=activity, state=QuizReview.State.SUBMITTED
    ).exists()
    published = bool(latest and latest.results_published_at and not waiting)
    return stage(published, settled(activity.pk, activity.config))


def mask_state(state: str | None) -> str | None:
    if state in (ActivityProgress.State.COMPLETED, ActivityProgress.State.EXHAUSTED):
        return MASKED_STATE
    return state


# --------------------------------------------------------------------- admin


def readiness(activity: Activity) -> dict[str, Any]:
    """What an admin needs before publishing: how many attempts are fully marked and waiting to be
    published, how many still need a mentor, who is still taking it (and until when), and whether
    publishing is allowed now."""
    from apps.manual_sim.models import QuizReview

    from .reporting import display_name

    attempts = ActivityAttempt.objects.filter(activity=activity)
    ready = attempts.filter(results_published_at__isnull=True).count()
    published = attempts.filter(results_published_at__isnull=False).count()
    awaiting = QuizReview.objects.filter(activity=activity, state=QuizReview.State.SUBMITTED)
    running = [
        {
            "learner_id": row.user_id,
            "learner": display_name(row.user),
            "deadline": row.run_deadline.isoformat() if row.run_deadline else None,
        }
        for row in open_runs(activity.pk).select_related("user").order_by("run_deadline")
    ]
    awaiting_count = awaiting.count()
    blocking = None
    if running:
        blocking = (
            f"{len(running)} {'attempt is' if len(running) == 1 else 'attempts are'} still in "
            "progress."
        )
    elif awaiting_count:
        blocking = (
            f"{awaiting_count} {'attempt is' if awaiting_count == 1 else 'attempts are'} still "
            "waiting for a mentor's marks."
        )
    elif not ready:
        blocking = "There’s nothing new to publish."
    closes = quiz.schedule(activity.config).closes_at
    return {
        "held": True,
        "ready": ready,
        "published": published,
        "awaiting_marks": awaiting_count,
        "in_progress": running,
        "closes_at": closes.isoformat() if closes else None,
        "review_open": settled(activity.pk, activity.config),
        "can_publish": blocking is None,
        "blocking": blocking,
    }


class CannotPublish(Exception):
    def __init__(self, message: str, detail: dict[str, Any]):
        super().__init__(message)
        self.message = message
        self.detail = detail


def publish(activity: Activity) -> dict[str, Any]:
    """Publish every fully marked, unpublished attempt at this quiz, in one transaction. Refused
    while an attempt is in progress or waiting for marks. An attempt with written answers exists
    only once a mentor has marked it, so nothing half-marked can ever be published."""
    from apps.manual_sim.models import QuizReview

    with transaction.atomic():
        rows = list(
            ActivityAttempt.objects.select_for_update()
            .filter(activity=activity, results_published_at__isnull=True)
            .values_list("pk", "user_id")
        )
        state = readiness(activity)
        if not state["can_publish"]:
            raise CannotPublish(state["blocking"], state)
        if QuizReview.objects.filter(
            activity=activity, state=QuizReview.State.SUBMITTED
        ).exists():  # pragma: no cover - readiness says so first
            raise CannotPublish("Some attempts are still waiting for marks.", state)
        now = timezone.now()
        count = ActivityAttempt.objects.filter(pk__in=[pk for pk, _ in rows]).update(
            results_published_at=now
        )
        learners = sorted({user_id for _, user_id in rows})
    # A published result may now count toward a certificate (a bulk update fires no signal).
    from apps.certification import services as certification

    course_id = activity.content_node.course_version.course_id
    for user_id in learners:
        certification.evaluate_for(user_id, course_id)
    return {"published": count, "learners": len(learners), "at": now.isoformat()}
