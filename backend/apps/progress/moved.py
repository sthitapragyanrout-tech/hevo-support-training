"""Where a learner's course went, for a page left open (or bookmarked) from before they were moved
to another version (`enrollment.migration`). The old version refuses them like any course they
aren't on; the screen then asks here, so it can offer the same lesson in the version they are on
instead of a dead end. Says nothing about anyone who wasn't moved."""

from __future__ import annotations

from apps.catalog.models import ContentNode, CourseVersion
from apps.enrollment import access, rules
from apps.enrollment.models import Enrollment


def where(user, version_id: int, lesson_id: int | None = None) -> dict[str, int | None] | None:
    """`{"version_id", "lesson_id"}` of the version `user` is on now, or None if they may still use
    `version_id`, or have no active enrollment on its course. `lesson_id` is the new version's copy
    of that lesson, and None if it has none they can see (removed, switched off or hidden)."""
    old = CourseVersion.objects.select_related("course").filter(pk=version_id).first()
    if old is None or access.can_use(user, old):
        return None
    enrollment = (
        Enrollment.objects.filter(
            user=user, version__course_id=old.course_id, state=Enrollment.State.ACTIVE
        )
        .select_related("version__course")
        .first()
    )
    if enrollment is None or not access.can_use(user, enrollment.version):
        return None
    return {
        "version_id": enrollment.version_id,
        "lesson_id": _same_lesson(user, old, enrollment.version, lesson_id),
    }


def _same_lesson(user, old: CourseVersion, new: CourseVersion, lesson_id: int | None) -> int | None:
    from . import concealed

    if (
        lesson_id is None
        or not ContentNode.objects.filter(
            pk=lesson_id, course_version=old, kind=ContentNode.Kind.TOPIC
        ).exists()
    ):
        return None
    lessons = {
        n.pk: n for n in ContentNode.objects.filter(course_version=new, kind=ContentNode.Kind.TOPIC)
    }
    root_of = rules.roots([lesson_id, *lessons])
    same = next((n for pk, n in lessons.items() if root_of[pk] == root_of[lesson_id]), None)
    if (
        same is None
        or access.is_node_disabled(user, same)
        or same.pk in concealed.for_learner(user, new).lessons
    ):
        return None
    return same.pk
