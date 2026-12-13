"""
Quizzes learners can't see, or can see but not touch (`QuizVisibility`, see `progress.visibility`).

* **Hidden**: a surprise test before it is shown (`until_open`), or a quiz an admin hid
  (`manual`) from a learner who never attempted it. The learner gets no sign of it: it is left
  out of their course, their progress and every count, and asking for it directly answers "not
  found". A lesson holding nothing but hidden quizzes is hidden with them, so its title doesn't
  give the test away either.
* **Locked**: a quiz an admin hid (`manual`) from a learner who has attempted it. It looks as it
  did, with their results, but no attempt can be started, carried on with, saved, submitted or
  reset until it is shown again.

It still counts. A hidden required quiz is part of the course: it holds up the lessons after it
in a course that goes in order, and the course isn't complete without it (unless they had
already completed it before it was hidden: completion is never taken away).

Only learners actively enrolled on the version are affected: anyone else (an author, an admin, a
mentor looking at the course) sees everything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

from apps.activities import quiz
from apps.catalog.models import Activity, ContentNode, CourseVersion
from apps.enrollment.models import Enrollment

from . import schedules, visibility
from .models import QuizVisibility

#: Neutral wording for something that opens after a hidden quiz: never its name.
LATER = "the work before it"


@dataclass(frozen=True)
class Hidden:
    activities: frozenset[int] = field(default_factory=frozenset)
    lessons: frozenset[int] = field(default_factory=frozenset)
    # Modules whose every lesson is hidden (and that hold nothing of their own): left out of the
    # course tree too, so a heading with nothing under it doesn't give the test away.
    modules: frozenset[int] = field(default_factory=frozenset)
    # Seen but not to be touched: a quiz hidden by an admin that this learner has attempted.
    locked: frozenset[int] = field(default_factory=frozenset)

    def __bool__(self) -> bool:
        return bool(self.activities or self.locked)


NOTHING = Hidden()


def _lesson_id(kind: str, node_id: int, parent_id: int | None) -> int | None:
    if kind == ContentNode.Kind.TOPIC:
        return node_id
    if kind == ContentNode.Kind.SUBTOPIC:
        return parent_id
    return None


def for_learner(user, version: CourseVersion, now=None) -> Hidden:
    """What `user` can't see, or can't touch, in `version` right now."""
    if getattr(user, "pk", None) is None:
        return NOTHING
    from . import batch

    configs, ruled = batch.shared("concealed_rules", version.pk, lambda: _rules(version))
    if not ruled:
        return NOTHING
    many = batch.current()
    if many is not None and many.enrollment(user.pk, version.pk) is not None:
        pass  # in a batch, everyone is actively enrolled on the version they are read on
    elif not Enrollment.objects.filter(
        user=user, version=version, state=Enrollment.State.ACTIVE
    ).exists():
        return NOTHING
    now = now or timezone.now()
    with batch.fallback("quiz_visibility"):
        level = visibility.engagement(user, ruled)
    effective = batch.shared(
        "effective_configs",
        frozenset(ruled),
        lambda: schedules.effective_configs({a: configs[a] for a in ruled}),
    )
    hidden: set[int] = set()
    locked: set[int] = set()
    for a, found in ruled.items():
        if found.mode == visibility.Mode.MANUAL:
            (locked if level[a] >= visibility.ATTEMPTED else hidden).add(a)
            continue
        # Until it opens: by the opening time as it stands now; with none, until one is set.
        if level[a] >= visibility.OPENED:
            continue
        opening = quiz.schedule(effective[a]).opens_at
        if opening is None or now < opening - timedelta(hours=found.show_hours_before):
            hidden.add(a)
    if not hidden and not locked:
        return NOTHING
    whole = frozenset(hidden)
    lessons = batch.shared(
        "whole_lessons", (version.pk, whole), lambda: _whole_lessons(version, whole)
    )
    return Hidden(
        activities=whole,
        lessons=lessons,
        modules=batch.shared(
            "whole_modules", (version.pk, lessons), lambda: _whole_modules(version, lessons)
        ),
        locked=frozenset(locked),
    )


def _rules(version: CourseVersion) -> tuple[dict, dict]:
    """(the version's quiz configs, {quiz: its visibility rule} for the quizzes with one other
    than shown): the same for every learner on the version."""
    # One query settles most pages: no quiz of this course is hidden in any way. (A quiz's
    # first copy is in the same course, in its first version.)
    rows_here = {
        v.quiz_id: v
        for v in QuizVisibility.objects.filter(
            quiz__content_node__course_version__course_id=version.course_id
        ).exclude(mode=QuizVisibility.Mode.SHOWN)
    }
    if not rows_here:
        return {}, {}
    configs = dict(
        Activity.objects.filter(
            content_node__course_version=version, activity_type="mcq"
        ).values_list("pk", "config")
    )
    if not configs:
        return {}, {}
    root_of = schedules.roots(configs)
    return configs, {a: rows_here[root] for a, root in root_of.items() if root in rows_here}


def _whole_lessons(version: CourseVersion, hidden: frozenset[int]) -> frozenset[int]:
    """Lessons everything in which is hidden."""
    if not hidden:
        return frozenset()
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
    return frozenset(lesson for lesson, items in in_lessons.items() if items <= hidden)


def _whole_modules(version: CourseVersion, hidden_lessons: frozenset[int]) -> frozenset[int]:
    """Modules with at least one lesson, every one of which is hidden, and no activity of their
    own: a module that was empty to begin with, or has anything else in it, stays."""
    if not hidden_lessons:
        return frozenset()
    lessons_of: dict[int, set[int]] = {}
    for node_id, parent_id in ContentNode.objects.filter(
        course_version=version, kind=ContentNode.Kind.TOPIC, parent__kind=ContentNode.Kind.SEGMENT
    ).values_list("id", "parent_id"):
        lessons_of.setdefault(parent_id, set()).add(node_id)
    whole = {m for m, lessons in lessons_of.items() if lessons <= hidden_lessons}
    if not whole:
        return frozenset()
    own = set(
        Activity.objects.filter(content_node__in=whole).values_list("content_node_id", flat=True)
    )
    return frozenset(whole - own)
