"""Row locks on a quiz, in the one lock order (`apps.lockorder`).

A quiz is locked through its **first copy** (`schedules.roots`): every copy of a quiz across
course versions shares one schedule and one visibility, so they share one lock.

* `quiz_exclusive`: an admin changing the quiz's schedule or visibility.
* `quiz_shared`: a learner starting, carrying on with, saving, submitting or resetting an
  attempt, and the system settling one. Learners don't block each other; an admin's change
  waits for the learners' transactions in flight, and theirs wait for it. (Postgres; SQLite
  has no row locks and runs one writer at a time anyway.)

The exclusive lock is `FOR NO KEY UPDATE`: it conflicts with the learners' `FOR SHARE`, but
not with the key-share lock an insert of a row pointing at the quiz takes.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from django.db import connection

from apps import lockorder
from apps.catalog.models import Activity


def quiz_exclusive(root_id: int) -> None:
    lockorder.take(lockorder.QUIZ, keys=[("quiz", root_id)])
    list(
        Activity.objects.select_for_update(no_key=True)
        .filter(pk=root_id)
        .values_list("pk", flat=True)
    )


def quiz_shared(root_id: int) -> None:
    lockorder.take(lockorder.QUIZ, keys=[("quiz", root_id)])
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id FROM {Activity._meta.db_table} WHERE id = %s FOR SHARE", [root_id]
        )


def quizzes_shared(root_ids) -> None:
    """Several quizzes at once (a learner's page that lists them), in primary-key order."""
    ids = sorted(set(root_ids))
    if not ids:
        return
    lockorder.take(lockorder.QUIZ, keys=[("quiz", i) for i in ids])
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id FROM {Activity._meta.db_table} WHERE id = ANY(%s) ORDER BY id FOR SHARE",
            [ids],
        )


@contextmanager
def visibility_snapshots(versions):
    """`visibility_snapshot` for several versions at once (the Dashboard): one transaction, every
    quiz of every version held shared, taken together in primary-key order."""
    from django.db import transaction

    from .schedules import roots

    versions = list(versions)
    with transaction.atomic():
        found = list(
            Activity.objects.filter(
                content_node__course_version__in=versions, activity_type="mcq"
            ).values_list("pk", "origin_id")
        )
        firsts = {pk for pk, origin in found if origin is None}
        copies = [origin for _, origin in found if origin is not None]
        if copies:
            firsts |= set(roots(copies).values())
        quizzes_shared(firsts)
        token = _held.set(_held.get() | {v.pk for v in versions})
        try:
            yield
        finally:
            _held.reset(token)


def root_of(activity: Activity) -> int:
    from .schedules import roots

    return roots([activity.pk])[activity.pk]


def learner_quiz(activity: Activity) -> None:
    """A learner's (or the system's) write to their own attempt at this quiz: the shared lock.
    Nothing for activities that aren't quizzes."""
    if activity.activity_type == "mcq":
        quiz_shared(root_of(activity))


# Versions whose quizzes this thread already holds in a snapshot (see `visibility_snapshot`).
_held: ContextVar[frozenset[int]] = ContextVar("visibility_snapshot_held", default=frozenset())


@contextmanager
def visibility_snapshot(version):
    """A learner's page that lists a course's quizzes (its tree, its progress, a summary): read
    inside one transaction holding every quiz of the version shared, so an admin changing who
    sees one waits for the page, or the page for the change, and never a mix of the two.

    Inside a snapshot of the same version already held (My progress reads each course's
    progress inside the course's snapshot), nothing more is taken: the outer one holds the
    locks until its transaction ends."""
    from django.db import transaction

    from apps.catalog.models import Activity as _Activity

    from .schedules import roots

    held = _held.get()
    if version.pk in held and transaction.get_connection().in_atomic_block:
        yield
        return
    with transaction.atomic():
        found = list(
            _Activity.objects.filter(
                content_node__course_version=version, activity_type="mcq"
            ).values_list("pk", "origin_id")
        )
        # A quiz with no origin is its own first copy; only copies need following back.
        firsts = {pk for pk, origin in found if origin is None}
        copies = [origin for _, origin in found if origin is not None]
        if copies:
            firsts |= set(roots(copies).values())
        quizzes_shared(firsts)
        token = _held.set(held | {version.pk})
        try:
            yield
        finally:
            _held.reset(token)
