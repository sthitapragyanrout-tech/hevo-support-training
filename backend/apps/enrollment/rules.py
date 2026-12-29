"""Which modules and lessons an intern gets: the one rule.

For an active enrollment and a module or lesson of its version, in order:

1. the intern's own setting (`ModuleOverride`), if any: always on, or always off;
2. else their group's setting on that course (`GroupModuleSetting`), if any;
3. else on (also with no group).

Settings are keyed by the module's (or lesson's) first copy, so they hold across versions.

A lesson is settled on its own, whatever its module says; what the learner gets is then a lesson
that is on, in a module that is on. So switching a module off and on again brings its lessons
back exactly as they were set. A new lesson is on, like a new module.

One exception, only for step 2: a module or lesson the group turns off while the intern has a
practice ticket open in it stays theirs until that ticket ends (**held**). While held it is
read-only except for that ticket: no new ticket, attempt or completion (see `is_node_held`).
An intern's own "always off" with a ticket open is refused instead (`modules.set_overrides`).

The result is stored as `ModuleExclusion` rows (the modules and lessons that are off), which
every reader uses; `refresh` rewrites them for the given enrollments and must be called, under the
enrollment's lock, after any change to a rule, a group, a version or a ticket's state.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Literal

from django.db.models import Q

from apps.catalog.models import ContentNode

from .models import Enrollment, GroupModuleSetting, ModuleExclusion, ModuleOverride

State = Literal["on", "off", "held"]
MAX_DEPTH = 50


def roots(node_ids: Iterable[int]) -> dict[int, int]:
    """Each node's first copy: following `origin` back until it ends (one query per level)."""
    current = {n: n for n in node_ids}
    pending = set(current)
    for _ in range(MAX_DEPTH):
        if not pending:
            break
        links = dict(
            ContentNode.objects.filter(pk__in={current[n] for n in pending}).values_list(
                "pk", "origin_id"
            )
        )
        following = set()
        for n in pending:
            origin = links.get(current[n])
            if origin is not None and origin != current[n]:
                current[n] = origin
                following.add(n)
        pending = following
    return current


SWITCHABLE = (ContentNode.Kind.SEGMENT, ContentNode.Kind.TOPIC)


def nodes_by_version(version_ids: Iterable[int]) -> dict[int, list[int]]:
    """{version: its modules and lessons}, everything that can be switched on or off."""
    found: dict[int, list[int]] = defaultdict(list)
    for pk, version_id in (
        ContentNode.objects.filter(course_version_id__in=set(version_ids), kind__in=SWITCHABLE)
        .order_by("order", "id")
        .values_list("pk", "course_version_id")
    ):
        found[version_id].append(pk)
    return found


def modules_of_lessons(node_ids: Iterable[int]) -> dict[int, int]:
    """{lesson: its module} for the lessons among these nodes (one query)."""
    return {
        pk: parent_id
        for pk, parent_id in ContentNode.objects.filter(
            pk__in=set(node_ids), kind=ContentNode.Kind.TOPIC
        ).values_list("pk", "parent_id")
        if parent_id is not None
    }


def effective(mine: dict[int, State], module_of: dict[int, int]) -> dict[int, State]:
    """One enrollment's `states`, with each lesson as the learner has it: off when its module is
    off, held when its module is held."""
    out = dict(mine)
    for lesson, module in module_of.items():
        if lesson not in mine or mine[lesson] == "off":
            continue
        state = mine.get(module, "on")
        if state != "on":
            out[lesson] = state
    return out


def live_ticket_nodes(user_ids: Iterable[int]) -> dict[int, set[int]]:
    """The modules and lessons (version nodes) each user has a practice ticket open in."""
    from apps.bot_sim.models import SimSession

    found: dict[int, set[int]] = defaultdict(set)
    for user_id, kind, node, parent, grandparent in SimSession.objects.filter(
        user_id__in=set(user_ids),
        preview=False,
        state__in=[SimSession.State.OPEN, SimSession.State.FINISHING],
    ).values_list(
        "user_id",
        "activity__content_node__kind",
        "activity__content_node_id",
        "activity__content_node__parent_id",
        "activity__content_node__parent__parent_id",
    ):
        places = (node, parent) if kind == ContentNode.Kind.TOPIC else (parent, grandparent)
        found[user_id].update(p for p in places if p is not None)
    return found


def states(
    enrollments: Iterable[Enrollment],
    *,
    program_of: dict[int, int | None] | None = None,
    overrides_of: dict[int, dict[int, bool]] | None = None,
    settings_of: dict[tuple[int, int], bool] | None = None,
    tickets_of: dict[int, set[int]] | None = None,
) -> dict[int, dict[int, State]]:
    """{enrollment id: {module or lesson id of its version: on | off | held}}, for active ones.

    The keyword arguments replace what is stored, to work out what a change *would* do
    (`program_of`: enrollment → group; `overrides_of`: enrollment → {first copy: on?};
    `settings_of`: (group, first copy) → on?; `tickets_of`: user → what has a ticket open in it)."""
    rows = [e for e in enrollments if e.state == Enrollment.State.ACTIVE]
    if not rows:
        return {}
    nodes = nodes_by_version({e.version_id for e in rows})
    root_of = roots({n for ns in nodes.values() for n in ns})
    ids = [e.pk for e in rows]
    stored_overrides: dict[int, dict[int, bool]] = defaultdict(dict)
    for enrollment_id, module_id, available in ModuleOverride.objects.filter(
        enrollment_id__in=ids
    ).values_list("enrollment_id", "module_id", "available"):
        stored_overrides[enrollment_id][module_id] = available
    groups = {e.pk: e.program_id for e in rows}
    if program_of:
        groups.update(program_of)
    stored_settings = {
        (program_id, module_id): available
        for program_id, module_id, available in GroupModuleSetting.objects.filter(
            program_id__in={g for g in groups.values() if g is not None},
            module_id__in=set(root_of.values()),
        ).values_list("program_id", "module_id", "available")
    }
    if settings_of:
        stored_settings.update(settings_of)
    tickets = (
        tickets_of
        if tickets_of is not None
        else (live_ticket_nodes({e.user_id for e in rows}) if stored_settings else {})
    )
    out: dict[int, dict[int, State]] = {}
    for e in rows:
        own = (
            overrides_of[e.pk]
            if overrides_of is not None and e.pk in overrides_of
            else stored_overrides.get(e.pk, {})
        )
        group = groups.get(e.pk)
        mine: dict[int, State] = {}
        for m in nodes.get(e.version_id, []):
            root = root_of[m]
            if root in own:
                mine[m] = "on" if own[root] else "off"
            elif group is not None and stored_settings.get((group, root)) is False:
                mine[m] = "held" if m in tickets.get(e.user_id, set()) else "off"
            else:
                mine[m] = "on"
        out[e.pk] = mine
    return out


def refresh(enrollments: Iterable[Enrollment]) -> dict[int, tuple[set[int], set[int]]]:
    """Rewrite the stored result (`ModuleExclusion`) for these enrollments. The caller holds
    their locks (`locks.enrollments`) and has frozen their weeks first (`weeks.freeze`).
    Returns {enrollment id: (switched off now, switched on now)} for those that changed."""
    rows = [e for e in enrollments if e.state == Enrollment.State.ACTIVE]
    if not rows:
        return {}
    computed = states(rows)
    have: dict[int, set[int]] = defaultdict(set)
    for enrollment_id, node_id in ModuleExclusion.objects.filter(
        enrollment_id__in=[e.pk for e in rows]
    ).values_list("enrollment_id", "node_id"):
        have[enrollment_id].add(node_id)
    changed: dict[int, tuple[set[int], set[int]]] = {}
    drop = Q(pk__in=[])
    add: list[ModuleExclusion] = []
    for e in rows:
        want = {m for m, s in computed.get(e.pk, {}).items() if s == "off"}
        now_off, now_on = want - have[e.pk], have[e.pk] - want
        if now_on:
            drop |= Q(enrollment_id=e.pk, node_id__in=now_on)
        add.extend(ModuleExclusion(enrollment_id=e.pk, node_id=n) for n in sorted(now_off))
        if now_off or now_on:
            changed[e.pk] = (now_off, now_on)
    if changed:
        ModuleExclusion.objects.filter(drop).delete()
        ModuleExclusion.objects.bulk_create(add)
    return changed


def held_node_ids(user, version) -> frozenset[int]:
    """The modules and lessons of `version` held for `user` (see the module docstring). Cheap when
    nobody's group switches anything off on this course (one query)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return frozenset()
    if not GroupModuleSetting.objects.filter(
        available=False, module__course_version__course_id=version.course_id
    ).exists():
        return frozenset()
    rows = list(
        Enrollment.objects.filter(user=user, version=version, state=Enrollment.State.ACTIVE)
    )
    found = states(rows)
    return frozenset(m for e in rows for m, s in found.get(e.pk, {}).items() if s == "held")


def is_node_held(user, node: ContentNode) -> bool:
    from .access import is_in, module_id_of

    if module_id_of(node) is None:
        return False
    return is_in(node, held_node_ids(user, node.course_version))


def drifted(enrollments: Iterable[Enrollment]) -> list[int]:
    """Enrollments whose stored result differs from the rules (a refresh was missed)."""
    rows = [e for e in enrollments if e.state == Enrollment.State.ACTIVE]
    computed = states(rows)
    have: dict[int, set[int]] = defaultdict(set)
    for enrollment_id, node_id in ModuleExclusion.objects.filter(
        enrollment_id__in=[e.pk for e in rows]
    ).values_list("enrollment_id", "node_id"):
        have[enrollment_id].add(node_id)
    return [
        e.pk
        for e in rows
        if {m for m, s in computed.get(e.pk, {}).items() if s == "off"} != have[e.pk]
    ]


def settle(enrollment_ids: Iterable[int]) -> int:
    """Bring the stored result up to date for these enrollments, in a transaction of its own
    (weeks frozen first). Used once a practice ticket ends, since that can end a hold. Returns
    how many changed."""
    from django.db import transaction

    from apps.progress import weeks

    from . import locks

    ids = sorted(set(enrollment_ids))
    if not ids:
        return 0
    with transaction.atomic():
        rows = locks.enrollments(ids)
        stale = set(drifted(rows))
        changed = [e for e in rows if e.pk in stale]
        if changed:
            weeks.freeze(changed)
            refresh(changed)
    return len(changed)


def after_ticket(user_id: int) -> None:
    """A practice ticket of this user just ended (called once its transaction commits)."""
    ids = list(
        Enrollment.objects.filter(
            user_id=user_id,
            state=Enrollment.State.ACTIVE,
            program__module_settings__available=False,
        )
        .distinct()
        .values_list("pk", flat=True)
    )
    settle(ids)


def settle_drifted() -> int:
    """Safety net, run by the periodic practice-ticket sweep: any intern whose stored result
    differs from the rules (a ticket ended and the follow-up didn't run) is brought up to date."""
    candidates = list(
        Enrollment.objects.filter(
            state=Enrollment.State.ACTIVE, program__module_settings__available=False
        ).distinct()
    )
    return settle(drifted(candidates))
