"""
Quizzes hidden from learners until they open: a surprise test.

An admin ticks "Hide from learners until it opens" on a scheduled quiz's results page
(`QuizSchedule.hidden_until_open`, see `progress.schedules`). Until it is shown (its opening time,
or `show_hours_before` hours earlier; never, while it has no opening time) a learner gets no sign
of it: it is left out of their course, their progress and every count, and asking for it directly
answers "not found". A lesson holding nothing but hidden quizzes is hidden with them, so its title
doesn't give the test away either.

It still counts. A hidden required quiz is part of the course: it holds up the lessons after it
in a course that goes in order (they say only that they open after the work before them), and the
course isn't complete without it.

Only learners are affected: someone not enrolled on the version (an author, an admin, a mentor
looking at the course) sees everything. A learner who has started the quiz, or whom an admin let
in early, sees it from then on, even if the time is moved later.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.utils import timezone

from apps.activities import quiz
from apps.catalog.models import Activity, ContentNode, CourseVersion
from apps.enrollment.models import Enrollment

from . import schedules
from .models import ActivityAttempt, ActivityProgress

#: Neutral wording for something that opens after a hidden quiz: never its name.
LATER = "the work before it"


@dataclass(frozen=True)
class Hidden:
    activities: frozenset[int] = field(default_factory=frozenset)
    lessons: frozenset[int] = field(default_factory=frozenset)

    def __bool__(self) -> bool:
        return bool(self.activities)


NOTHING = Hidden()


def _lesson_id(kind: str, node_id: int, parent_id: int | None) -> int | None:
    if kind == ContentNode.Kind.TOPIC:
        return node_id
    if kind == ContentNode.Kind.SUBTOPIC:
        return parent_id
    return None


def for_learner(user, version: CourseVersion, now=None) -> Hidden:
    """What `user` can't see in `version` right now."""
    if getattr(user, "pk", None) is None:
        return NOTHING
    quizzes = {
        pk: config
        for pk, config in Activity.objects.filter(
            content_node__course_version=version, activity_type="mcq"
        ).values_list("pk", "config")
        if quiz.is_scheduled(config)
    }
    if not quizzes:
        return NOTHING
    now = now or timezone.now()
    found = schedules.overrides(quizzes)
    candidates = {a for a, s in found.items() if schedules.hidden_now(s, now)}
    if not candidates:
        return NOTHING
    if not Enrollment.objects.filter(
        user=user, version=version, state=Enrollment.State.ACTIVE
    ).exists():
        return NOTHING
    # Started it, been let in early, or already has a try on record: it is theirs to see.
    seen = set(
        ActivityProgress.objects.filter(user=user, activity_id__in=candidates).values_list(
            "activity_id", flat=True
        )
    ) | set(
        ActivityAttempt.objects.filter(user=user, activity_id__in=candidates).values_list(
            "activity_id", flat=True
        )
    )
    from apps.manual_sim.models import QuizReview

    seen |= set(
        QuizReview.objects.filter(user=user, activity_id__in=candidates).values_list(
            "activity_id", flat=True
        )
    )
    hidden = frozenset(candidates - seen)
    if not hidden:
        return NOTHING
    # A lesson goes too when everything in it is hidden.
    places = {
        pk: _lesson_id(kind, node_id, parent_id)
        for pk, kind, node_id, parent_id in Activity.objects.filter(pk__in=hidden).values_list(
            "pk", "content_node__kind", "content_node_id", "content_node__parent_id"
        )
    }
    lessons = {lesson for lesson in places.values() if lesson is not None}
    in_lessons: dict[int, set[int]] = {lesson: set() for lesson in lessons}
    for pk, kind, node_id, parent_id in Activity.objects.filter(
        content_node__course_version=version
    ).values_list("pk", "content_node__kind", "content_node_id", "content_node__parent_id"):
        lesson = _lesson_id(kind, node_id, parent_id)
        if lesson in in_lessons:
            in_lessons[lesson].add(pk)
    return Hidden(
        activities=hidden,
        lessons=frozenset(lesson for lesson, items in in_lessons.items() if items <= hidden),
    )
