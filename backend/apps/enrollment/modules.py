"""Which modules and lessons of a course a learner gets, per enrollment.

A module is a `segment` of the pinned version, a lesson a `topic` in one. What an intern gets
follows `rules`: their own setting, else their group's, else on. This file writes an intern's own
settings; the result is stored as `ModuleExclusion` (by `rules.refresh`). Switching one off hides
it from the learner and the server refuses it (see `access.disabled_node_ids` and its callers);
nothing the learner already did in it is deleted, it just stops counting, and switching it back
on brings it back.

This file only decides and writes the selection; callers audit (they know the request).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q

from apps import lockorder
from apps.bot_sim.models import SimSession
from apps.catalog.models import ContentNode, CourseVersion
from apps.notifications import events

from .errors import Conflict, EnrollmentError
from .models import Enrollment, GroupModuleSetting, ModuleExclusion, ModuleOverride


def modules_of(version: CourseVersion) -> list[ContentNode]:
    """The modules of a version, in course order."""
    return list(
        ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.SEGMENT).order_by(
            "order", "id"
        )
    )


def lessons_in(version: CourseVersion) -> dict[int, list[ContentNode]]:
    """{module id: its lessons in order} for a version."""
    out: dict[int, list[ContentNode]] = defaultdict(list)
    for lesson in ContentNode.objects.filter(
        course_version=version, kind=ContentNode.Kind.TOPIC
    ).order_by("order", "id"):
        if lesson.parent_id is not None:
            out[lesson.parent_id].append(lesson)
    return out


def titles(node_ids: Iterable[int]) -> list[str]:
    """Modules and lessons by name, in course order; a lesson with its module's name in front,
    since "Set A" alone says little."""
    rows = []
    for kind, order, title, parent_order, parent_title, pk in ContentNode.objects.filter(
        pk__in=list(node_ids)
    ).values_list("kind", "order", "title", "parent__order", "parent__title", "pk"):
        if kind == ContentNode.Kind.TOPIC:
            rows.append(((parent_order or 0, 1, order, pk), f"{parent_title} › {title}"))
        else:
            rows.append(((order, 0, 0, pk), title))
    return [title for _, title in sorted(rows)]


def check_lessons(version: CourseVersion, lesson_ids: Iterable[int]) -> list[int]:
    """These ids, if each is a lesson of this version; a refusal otherwise."""
    wanted = set(lesson_ids)
    known = set(
        ContentNode.objects.filter(
            course_version=version, kind=ContentNode.Kind.TOPIC, pk__in=wanted
        ).values_list("pk", flat=True)
    )
    if wanted - known:
        raise EnrollmentError("One of the chosen lessons isn’t part of this course.")
    return sorted(wanted)


def excluded_ids(version: CourseVersion, enabled: Iterable[int] | None) -> list[int]:
    """The module ids to switch **off** when `enabled` is what the trainer ticked (None = all on).

    Refuses an id that is not a module of this version (someone else's, or a lesson) and an empty
    choice: a learner with no module has no course."""
    if enabled is None:
        return []
    wanted = set(enabled)
    modules = modules_of(version)
    known = {m.pk for m in modules}
    if wanted - known:
        raise EnrollmentError("One of the chosen modules isn’t part of this course.")
    if not wanted:
        raise EnrollmentError("A learner needs at least one module. Tick at least one.")
    return [m.pk for m in modules if m.pk not in wanted]


def excluded_of(enrollment: Enrollment) -> set[int]:
    return set(
        ModuleExclusion.objects.filter(enrollment=enrollment).values_list("node_id", flat=True)
    )


def write_choice(
    enrollment: Enrollment, off: Iterable[int], by=None, *, lessons: bool = False
) -> None:
    """Make the modules off for this enrollment exactly `off` (modules of its version), and with
    `lessons` the lessons off too (`off` then names both; without, lessons stay as set): as the
    intern's own settings, only where that differs from their group's (so the rest keeps
    following the group), then store the result. The caller holds the enrollment's lock."""
    from . import rules

    wanted_off = set(off)
    kinds = rules.SWITCHABLE if lessons else (ContentNode.Kind.SEGMENT,)
    nodes = list(
        ContentNode.objects.filter(
            course_version_id=enrollment.version_id, kind__in=kinds
        ).values_list("pk", flat=True)
    )
    root_of = rules.roots(nodes)
    group_off = set()
    if enrollment.program_id is not None:
        group_off = set(
            GroupModuleSetting.objects.filter(
                program_id=enrollment.program_id,
                module_id__in=set(root_of.values()),
                available=False,
            ).values_list("module_id", flat=True)
        )
    own = {}
    for pk in nodes:
        root = root_of[pk]
        on = pk not in wanted_off
        if on == (root in group_off):  # differs from the group
            own[root] = on
    write_overrides(enrollment, own, set(root_of.values()), by)
    rules.refresh([enrollment])


def write_overrides(enrollment: Enrollment, own: dict[int, bool], scope: set[int], by=None) -> None:
    """Make the intern's own settings on the modules in `scope` (first copies) exactly `own`.
    Every writer holds the enrollment's lock, which is what keeps these rows consistent: they
    take no lock of their own (so a version move may write them after moving progress)."""
    ModuleOverride.objects.filter(enrollment=enrollment, module_id__in=scope - set(own)).delete()
    have = {
        o.module_id: o
        for o in ModuleOverride.objects.filter(enrollment=enrollment, module_id__in=set(own))
    }
    for root, available in sorted(own.items()):
        found = have.get(root)
        if found is None:
            ModuleOverride.objects.create(
                enrollment=enrollment, module_id=root, available=available, set_by=by
            )
        elif found.available != available:
            found.available, found.set_by = available, by
            found.save(update_fields=["available", "set_by", "set_at"])


@dataclass
class Change:
    enrollment: Enrollment
    before_off: list[int]
    after_off: list[int]


def open_ticket_blockers(enrollment: Enrollment, newly_off: set[int]) -> list[str]:
    """Why these modules cannot be switched off right now (empty = they can)."""
    if not newly_off:
        return []
    live = SimSession.objects.filter(
        user=enrollment.user,
        preview=False,
        state__in=[SimSession.State.OPEN, SimSession.State.FINISHING],
    ).filter(
        Q(activity__content_node__parent_id__in=newly_off)
        | Q(activity__content_node__parent__parent_id__in=newly_off)
    )
    if live.exists():
        return [
            "They have a practice ticket in progress in something you are switching off. "
            "Let them finish it or close it first."
        ]
    return []


@transaction.atomic
def set_modules(enrollment: Enrollment, enabled: Iterable[int], by=None) -> Change:
    """Set exactly which modules the learner gets (the ticked ones), as their own settings where
    that differs from their group's. Which lessons they get in them stays as it is."""
    from . import locks

    locks.course(enrollment.course_id)
    lockorder.take(lockorder.ENROLLMENT)
    # Locked on its own, then read with its version (see `locks.enrollments`).
    list(Enrollment.objects.select_for_update().filter(pk=enrollment.pk).values("pk"))
    row = Enrollment.objects.select_related("version").get(pk=enrollment.pk)
    if row.state != Enrollment.State.ACTIVE:
        raise Conflict("They are withdrawn from this course; re-enroll them first.")
    after = excluded_ids(row.version, list(enabled))
    before = excluded_of(row) & {m.pk for m in modules_of(row.version)}
    problems = open_ticket_blockers(row, set(after) - before)
    if problems:
        raise Conflict(problems[0])
    from apps.progress import weeks

    weeks.freeze([row])  # weeks already open for them stay open (see `progress.weeks`)
    write_choice(row, after, by)
    if set(after) != before:
        total = len(modules_of(row.version))
        events.modules_changed(row, total - len(after), total)
    return Change(row, sorted(before), sorted(after))
