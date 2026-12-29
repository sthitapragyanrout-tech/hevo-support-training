"""The one rule for "may this person use this course version?".

Every learner-facing path (the catalog, recording progress, streaming a lesson's video, a
simulation, results) asks `can_use` instead of looking at a version's state itself, so the
rule is written once:

    the course is not archived, and
      * the person has an **active enrollment pinned to this very version** (the version may
        since have been superseded and archived: they stay on it until moved), or
      * the version is **published** and the person is an author (`catalog.author_content`),
        so authors can still open what they publish without enrolling themselves.

Drafts and in-review versions are never learner-visible. An unenrolled learner gets nothing.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db.models import Q, QuerySet

from apps.accounts.rbac import can
from apps.catalog.models import ContentNode, CourseVersion

from .models import Enrollment, ModuleExclusion

AUTHOR = "catalog.author_content"

# A version that has been published, now or since superseded. A draft or in-review version is
# the authors' workspace: no enrollment makes it learner-visible.
RELEASED = (CourseVersion.State.PUBLISHED, CourseVersion.State.ARCHIVED)


def pinned_version_ids(user) -> set[int]:
    """The versions this person is actively enrolled on."""
    return set(
        Enrollment.objects.filter(user=user, state=Enrollment.State.ACTIVE).values_list(
            "version_id", flat=True
        )
    )


def usable_versions(user) -> QuerySet[CourseVersion]:
    """Every version `user` may use, as a queryset (the list view and report scoping)."""
    live = CourseVersion.objects.filter(
        course__archived_at__isnull=True, root_node__isnull=False, state__in=RELEASED
    )
    allowed = Q(
        pk__in=Enrollment.objects.filter(user=user, state=Enrollment.State.ACTIVE).values("version")
    )
    if can(user, AUTHOR):
        allowed |= Q(state=CourseVersion.State.PUBLISHED)
    return live.filter(allowed)


def module_id_of(node: ContentNode) -> int | None:
    """The module (the `segment`) a lesson, section or module belongs to, or None for the
    course root. Free when the caller loaded `parent__parent` (a section's lesson's module)."""
    if node.kind == ContentNode.Kind.SEGMENT:
        return node.pk
    if node.kind == ContentNode.Kind.TOPIC:
        return node.parent_id
    if node.kind == ContentNode.Kind.SUBTOPIC:
        return node.parent.parent_id if node.parent is not None else None
    return None


def lesson_id_of(node: ContentNode) -> int | None:
    """The lesson (the `topic`) a lesson or one of its sections belongs to, else None."""
    if node.kind == ContentNode.Kind.TOPIC:
        return node.pk
    if node.kind == ContentNode.Kind.SUBTOPIC:
        return node.parent_id
    return None


def is_in(node: ContentNode, off: frozenset[int] | set[int]) -> bool:
    """Is this node one of `off` (modules and lessons), or inside one of them?"""
    return bool(off) and (module_id_of(node) in off or lesson_id_of(node) in off)


def with_empty_modules(off: dict[Any, set[int]], lessons: set[int]) -> dict[Any, frozenset[int]]:
    """Each set of switched-off nodes, plus every module left with no lesson at all because each
    of its lessons is off: there is nothing in it for them, so it is off too. `lessons` are the
    lessons among those nodes (one query, and none without any)."""
    if not lessons:
        return {key: frozenset(ids) for key, ids in off.items()}
    lessons_of: dict[int, set[int]] = defaultdict(set)
    for pk, parent_id in ContentNode.objects.filter(
        kind=ContentNode.Kind.TOPIC,
        parent__in=ContentNode.objects.filter(pk__in=lessons).values("parent"),
    ).values_list("pk", "parent_id"):
        if parent_id is not None:
            lessons_of[parent_id].add(pk)
    return {
        key: frozenset(ids | {m for m, inside in lessons_of.items() if inside <= ids})
        for key, ids in off.items()
    }


def disabled_node_ids(user, version: CourseVersion) -> frozenset[int]:
    """The modules and lessons of `version` switched off for `user` (one query, or two when a
    lesson is off). A module whose every lesson is off counts as off.

    Empty for anyone without an active enrollment on this version, so an author opening a
    published course without enrolling sees all of it. Deliberately **not** part of `can_use`:
    that answers "may they use this version at all", this answers "which parts".
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return frozenset()
    from apps.progress import batch

    found = batch.preloaded("exclusions", (user.pk, version.pk))
    if found is not batch.MISSING:
        return found
    rows = list(
        ModuleExclusion.objects.filter(
            enrollment__user=user,
            enrollment__version=version,
            enrollment__state=Enrollment.State.ACTIVE,
        ).values_list("node_id", "node__kind")
    )
    lessons = {pk for pk, kind in rows if kind == ContentNode.Kind.TOPIC}
    return with_empty_modules({None: {pk for pk, _ in rows}}, lessons)[None]


def is_node_disabled(user, node: ContentNode) -> bool:
    """Is this lesson, section or module switched off for `user` (itself, or what it is in)?"""
    if module_id_of(node) is None:
        return False
    return is_in(node, disabled_node_ids(user, node.course_version))


def can_use(user, version: CourseVersion) -> bool:
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if version.course.archived_at is not None or version.state not in RELEASED:
        return False
    if Enrollment.objects.filter(
        user=user, version=version, state=Enrollment.State.ACTIVE
    ).exists():
        return True
    return version.state == CourseVersion.State.PUBLISHED and can(user, AUTHOR)
