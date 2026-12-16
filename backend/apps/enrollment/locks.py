"""Row locks for courses and enrollments, in the one lock order (`apps.lockorder`).

Every change to who may open what on a course (enrolling, withdrawing, groups, module access,
start dates, schedules, live sessions) first locks the **course**, so those changes queue up
one at a time per course and a change worked out from what is stored can't be overtaken by
another. Enrollment rows come next, in primary-key order.

The locks are `FOR NO KEY UPDATE`: they queue these changes against each other, but don't
block ordinary inserts that merely point at the row (a certificate for the course, an
override for the enrollment), which a plain `FOR UPDATE` would, and which could then wait on us
while we wait on them.
"""

from __future__ import annotations

from collections.abc import Iterable

from apps import lockorder
from apps.catalog.models import Course

from .models import Enrollment


def course(course_id: int) -> None:
    lockorder.take(lockorder.COURSE, keys=[("course", course_id)])
    list(
        Course.objects.select_for_update(no_key=True)
        .filter(pk=course_id)
        .values_list("pk", flat=True)
    )


def courses(course_ids: Iterable[int]) -> None:
    ids = sorted(set(course_ids))
    if not ids:
        return
    lockorder.take(lockorder.COURSE, keys=[("course", i) for i in ids])
    list(
        Course.objects.select_for_update(no_key=True)
        .filter(pk__in=ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def courses_ahead(course_ids: Iterable[int]) -> None:
    """About to work on several courses in one transaction (enrolling on a group's courses):
    lock them all now, in order, rather than one after another as each is reached. Outside a
    transaction each course is its own transaction, so there is nothing to do."""
    from django.db import connection

    if connection.in_atomic_block:
        courses(course_ids)


def enrollments(enrollment_ids: Iterable[int]) -> list[Enrollment]:
    """Lock these enrollments (primary-key order) and return them fresh."""
    ids = sorted(set(enrollment_ids))
    if not ids:
        return []
    lockorder.take(lockorder.ENROLLMENT, keys=[("enrollment", i) for i in ids])
    # Locked on their own first, then read with their joins: locked in one query, Postgres hands
    # a caller that waited the newest rows but can keep the joined rows from before the wait (a
    # moved enrollment's `version` loaded as the old one).
    list(
        Enrollment.objects.select_for_update(no_key=True)
        .filter(pk__in=ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    return list(
        Enrollment.objects.select_related("version", "user", "course")
        .filter(pk__in=ids)
        .order_by("pk")
    )


def enrollment(enrollment_id: int) -> Enrollment:
    rows = enrollments([enrollment_id])
    if not rows:
        raise Enrollment.DoesNotExist
    return rows[0]
