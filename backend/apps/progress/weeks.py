"""
A course's weekly schedule, worked out for one learner.

An admin puts each module of a course in a week (`ModuleWeek`, on the course's admin page). Like
an exam schedule it lives outside the course version: it applies to every version at once, with
no publishing, keyed to the module's first copy (`ContentNode.origin`). A course with no weeks set
has no schedule, and nothing here changes anything for it.

Each learner's weeks count from their own start date (`Enrollment.starts_on`):

- A week is five working days (Monday to Friday). Week N opens at midnight, in the schedule's
  time zone (`settings.COURSE_SCHEDULE_TIME_ZONE`), 5 × (N − 1) working days after the start
  date; Week 1 on the start date. A start date on a weekend counts from the Monday after.
- The learner's weeks are the course's weeks that still hold something they can see: a module
  they have, or a live session for them. A week with neither (all its modules switched off for
  them and no session of theirs; or a planned gap with no session of theirs) is skipped, and the
  weeks after it move up. A week kept only for its sessions shows just those ("Live sessions").
- A live session sits in its module's week when they have that module; otherwise in the course
  week its day falls in, counting from their start date (course week N runs from the day Week N
  would open to the day before Week N + 1 would). A day before their start or after the last
  course week puts it in a separate list. Sessions never open or close anything themselves.
- A module that has opened never closes again. `Enrollment.opened_modules` keeps the modules
  (their first copies) whose week has opened for them, so moving their start date, the schedule
  or their modules later only changes what hasn't opened yet. A module they have already worked
  in is open too.

The schedule only says when a module may open. The course's "in order" setting still decides
the order (`progress.sequencing`). Only learners are affected: someone not enrolled on the
version (an author, an admin) sees everything open.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import ContentNode, CourseVersion
from apps.enrollment.models import Enrollment

from .models import ActivityProgress, LessonCompletion, ModuleWeek

DAYS_PER_WEEK = 5
#: A sanity limit for the admin's week numbers.
MAX_WEEK = 52
# Course versions are few; this only stops a malformed origin loop.
MAX_DEPTH = 100


def zone() -> ZoneInfo:
    return ZoneInfo(settings.COURSE_SCHEDULE_TIME_ZONE)


def local_date(moment: datetime | None = None) -> date:
    """The calendar day `moment` (default: now) falls on in the schedule's time zone."""
    return (moment or timezone.now()).astimezone(zone()).date()


def first_working_day(day: date) -> date:
    while day.weekday() >= 5:  # Saturday, Sunday
        day += timedelta(days=1)
    return day


def add_working_days(day: date, count: int) -> date:
    day = first_working_day(day)
    while count > 0:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count -= 1
    return day


def week_opens_on(starts_on: date, number: int) -> date:
    """The day the learner's week `number` (1 = their first) opens. Week 1 opens on the start
    date itself, even a weekend one, so someone enrolled on a Saturday isn't locked out."""
    if number <= 1:
        return starts_on
    return add_working_days(starts_on, DAYS_PER_WEEK * (number - 1))


def week_ends_on(starts_on: date, number: int) -> date:
    """The last working day of the learner's week `number`."""
    return add_working_days(week_opens_on(starts_on, number), DAYS_PER_WEEK - 1)


def midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone())


# --------------------------------------------------------------------- the course's weeks


def node_roots(node_ids) -> dict[int, int]:
    """Each node's first copy: following `origin` back until it ends. One query per level."""
    from . import batch

    ids = frozenset(node_ids)
    return dict(batch.shared("node_roots", ids, lambda: _node_roots(ids)))


def _node_roots(node_ids) -> dict[int, int]:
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


def modules_in_order(version: CourseVersion) -> list[tuple[int, str]]:
    """(id, title) of the version's modules, in course order."""
    from . import batch

    return list(
        batch.shared(
            "modules_in_order",
            version.pk,
            lambda: list(
                ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.SEGMENT)
                .order_by("order", "id")
                .values_list("pk", "title")
            ),
        )
    )


def has_schedule(version: CourseVersion) -> bool:
    """Whether the course has a weekly schedule at all (one query). Weeks are kept on the first
    copy of each module, which belongs to the same course."""
    from . import batch

    return batch.shared(
        "has_schedule",
        version.course_id,
        lambda: ModuleWeek.objects.filter(
            module__course_version__course_id=version.course_id
        ).exists(),
    )


def course_weeks(version: CourseVersion, *, scheduled: bool = False) -> dict[int, int] | None:
    """`{module id: week}` for every module of the version, or None when the course has no
    schedule. A module the admin hasn't placed (one added by a later version, say) goes with
    the module before it (the first one: Week 1). `scheduled`: the caller has just checked
    `has_schedule`, so it isn't asked again."""
    if not scheduled and not has_schedule(version):
        return None
    from . import batch

    found = batch.shared("course_weeks", version.pk, lambda: _course_weeks(version))
    return dict(found) if found is not None else None


def _course_weeks(version: CourseVersion) -> dict[int, int] | None:
    modules = [pk for pk, _title in modules_in_order(version)]
    if not modules:
        return None
    root_of = node_roots(modules)
    set_weeks = dict(
        ModuleWeek.objects.filter(module_id__in=set(root_of.values())).values_list(
            "module_id", "week"
        )
    )
    if not set_weeks:
        return None
    out: dict[int, int] = {}
    previous = 1
    for module in modules:
        week = set_weeks.get(root_of[module], previous)
        out[module] = week
        previous = week
    return out


# --------------------------------------------------------------------- one learner


@dataclass(frozen=True)
class Week:
    number: int  # the learner's own week number (1, 2, ...)
    course_week: int  # the course's week it is
    opens_on: date
    ends_on: date
    open: bool
    modules: tuple[int, ...]
    #: Live sessions placed in this week (by their module, or by their day).
    sessions: tuple[int, ...] = ()

    @property
    def sessions_only(self) -> bool:
        return not self.modules


@dataclass(frozen=True)
class Plan:
    starts_on: date
    weeks: tuple[Week, ...]
    #: Modules whose week hasn't opened for them (and that they haven't worked in yet).
    waiting: frozenset[int] = field(default_factory=frozenset)
    #: (module id, its first copy) for every module of the version.
    roots: tuple[tuple[int, int], ...] = ()
    #: (session id, the module it sits after or None, its week number or None) for each of their
    #: live sessions; neither: the separate list.
    placed: tuple[tuple[int, int | None, int | None], ...] = ()

    def week_of(self, module_id: int) -> Week | None:
        return next((w for w in self.weeks if module_id in w.modules), None)

    @property
    def current(self) -> Week | None:
        """The latest week that has opened."""
        opened = [w for w in self.weeks if w.open]
        return opened[-1] if opened else None

    @property
    def next(self) -> Week | None:
        """The first week still to open."""
        return next((w for w in self.weeks if not w.open), None)

    def payload(self) -> dict:
        return {
            "starts_on": self.starts_on.isoformat(),
            "current": self.current.number if self.current else None,
            "weeks": [
                {
                    "number": w.number,
                    "opens_on": w.opens_on.isoformat(),
                    "ends_on": w.ends_on.isoformat(),
                    "open": w.open,
                    "modules": list(w.modules),
                    "course_week": w.course_week,
                    "sessions_only": w.sessions_only,
                    "sessions": list(w.sessions),
                }
                for w in self.weeks
            ],
        }


def _enrollment(user, version: CourseVersion) -> Enrollment | None:
    if getattr(user, "pk", None) is None:
        return None
    from . import batch

    many = batch.current()
    if many is not None and (found := many.enrollment(user.pk, version.pk)) is not None:
        return found
    return Enrollment.objects.filter(
        user=user, version=version, state=Enrollment.State.ACTIVE
    ).first()


def _worked_in(user, modules: set[int], version: CourseVersion | None = None) -> set[int]:
    """Of these modules, those the learner has done anything in (a lesson completed, an
    activity started): they stay open whatever the schedule says now."""
    if not modules:
        return set()
    from . import batch

    many = batch.current()
    pair = (user.pk, version.pk) if version is not None else None
    parents = many.get("completed_parents", pair) if many is not None else batch.MISSING
    if parents is not batch.MISSING:  # the batch: their rows on this version, all loaded
        out = {p for p in parents if p in modules}
        touched: Any = [  # the same rows the query below finds: under one of these modules
            (kind, parent, grand)
            for kind, parent, grand in many.get("touched", pair)  # type: ignore[union-attr]
            if parent in modules or grand in modules
        ]
    else:
        out = set(
            LessonCompletion.objects.filter(
                user=user, node__parent_id__in=modules, node__kind=ContentNode.Kind.TOPIC
            ).values_list("node__parent_id", flat=True)
        )
        touched = (
            ActivityProgress.objects.filter(user=user)
            .filter(
                Q(activity__content_node__parent_id__in=modules)
                | Q(activity__content_node__parent__parent_id__in=modules)
            )
            .values_list(
                "activity__content_node__kind",
                "activity__content_node__parent_id",
                "activity__content_node__parent__parent_id",
            )
        )
    for kind, parent, grand in touched:
        module = parent if kind == ContentNode.Kind.TOPIC else grand
        if module is not None:
            out.add(module)
    return out


Spot = tuple[int, int | None, datetime]  # (session id, its module's first copy, its start)


def course_week_of(starts_on: date, day: date, last: int) -> int | None:
    """The course week (1..last) `day` falls in, counting from `starts_on`; None outside."""
    if day < starts_on:
        return None
    for number in range(1, last + 1):
        if day < week_opens_on(starts_on, number + 1):
            return number
    return None


def plan_for(
    enrollment: Enrollment,
    version: CourseVersion | None = None,
    *,
    disabled=None,
    now=None,
    sessions: list[Spot] | None = None,
    scheduled: bool = False,
) -> Plan | None:
    """The learner's weeks on their pinned version (None: the course has no schedule)."""
    version = version or enrollment.version
    weeks = course_weeks(version, scheduled=scheduled)
    if weeks is None:
        return None
    if disabled is None:
        from apps.enrollment import access

        disabled = access.disabled_module_ids(enrollment.user, version)
    if sessions is None:
        from apps.live import access as live

        sessions = live.spots(enrollment)
    now = now or timezone.now()
    starts_on = enrollment.starts_on or local_date(enrollment.enrolled_at)
    today = local_date(now)
    by_course_week: dict[int, list[int]] = {}
    for module, week in weeks.items():
        if module not in disabled:
            by_course_week.setdefault(week, []).append(module)
    root_of = node_roots(list(weeks))
    # Sessions: in their module's week when they have the module, else by their day.
    visible_by_root = {root_of[m]: m for m in weeks if m not in disabled}
    last = max(weeks.values())
    anchors: list[tuple[int, int | None, int | None]] = []  # (session, module, course week)
    for session_id, module_root, starts_at in sorted(sessions, key=lambda x: (x[2], x[0])):
        home = visible_by_root.get(module_root) if module_root is not None else None
        if home is not None:
            anchors.append((session_id, home, weeks[home]))
        else:
            anchors.append(
                (session_id, None, course_week_of(starts_on, local_date(starts_at), last))
            )
    shown = sorted(set(by_course_week) | {w for _s, _m, w in anchors if w is not None})
    number_of = {course_week: index for index, course_week in enumerate(shown, start=1)}
    kept = set(enrollment.opened_modules or [])
    out = []
    closed: set[int] = set()
    for course_week in shown:
        index = number_of[course_week]
        opens_on = week_opens_on(starts_on, index)
        modules = tuple(by_course_week.get(course_week, ()))
        due = today >= opens_on
        if not due:
            closed |= {m for m in modules if root_of[m] not in kept}
        out.append(
            Week(
                number=index,
                course_week=course_week,
                opens_on=opens_on,
                ends_on=week_ends_on(starts_on, index),
                open=due or any(root_of[m] in kept for m in modules),
                modules=modules,
                sessions=tuple(s for s, _m, w in anchors if w == course_week),
            )
        )
    waiting = frozenset(closed - _worked_in(enrollment.user, closed, version))
    return Plan(
        starts_on=starts_on,
        weeks=tuple(out),
        waiting=waiting,
        roots=tuple((m, root_of[m]) for m in weeks),
        placed=tuple((s, m, number_of.get(w) if w is not None else None) for s, m, w in anchors),
    )


def for_learner(
    user, version: CourseVersion, *, disabled=None, now=None, sessions: list[Spot] | None = None
) -> Plan | None:
    """`user`'s weeks on `version`; None for anyone not enrolled on it, or with no schedule.
    Notes how far their weeks have opened (see `remember`), once this request's transaction has
    committed."""
    if not has_schedule(version):
        return None
    enrollment = _enrollment(user, version)
    if enrollment is None:
        return None
    plan = plan_for(
        enrollment, version, disabled=disabled, now=now, sessions=sessions, scheduled=True
    )
    if plan is not None:
        remember(enrollment, plan)
    return plan


def _open_roots(plan: Plan) -> set[int]:
    root_of = dict(plan.roots)
    return {root_of[m] for w in plan.weeks for m in w.modules if m not in plan.waiting}


def remember(enrollment: Enrollment, plan: Plan) -> None:
    """Record the modules open for them, so they stay open whatever changes later.

    Cheap check first, without a lock: usually nothing new has opened. If something has, it is
    recorded after this transaction commits, in a transaction of its own that locks the
    enrollment and works the plan out again from what is stored then (`remember_now`), so a
    plan worked out from rows read earlier can never be what is saved.

    If that write never happens (the process stops right after the commit), nothing goes wrong:
    the next read works out the same open weeks from the same stored facts, and every change to
    those facts (schedule, start date, module access, group, live sessions, version) notes what
    is open first, under the lock (`freeze`).
    """
    if _open_roots(plan) <= set(enrollment.opened_modules or []):
        return
    pk = enrollment.pk
    transaction.on_commit(lambda: remember_now(pk), robust=True)


def remember_now(enrollment_id: int, *, now=None) -> None:
    """Lock the enrollment, work out its plan again, and add what is open now."""
    from apps.enrollment import locks

    with transaction.atomic():
        rows = locks.enrollments([enrollment_id])
        if rows and rows[0].state == Enrollment.State.ACTIVE:
            _record(rows[0], now=now)


def _record(row: Enrollment, *, now=None) -> None:
    plan = plan_for(row, now=now)
    if plan is None:
        return
    opened = _open_roots(plan)
    kept = set(row.opened_modules or [])
    if not opened <= kept:
        row.opened_modules = sorted(kept | opened)
        Enrollment.objects.filter(pk=row.pk).update(opened_modules=row.opened_modules)


def freeze(enrollments, *, now=None) -> None:
    """Before a change that could move weeks (the schedule, a start date, which modules or live
    sessions a learner has, their group, their version): note what is open for each of these
    learners now, so nothing open closes. Call it with these enrollments locked."""
    for enrollment in enrollments:
        if enrollment.state == Enrollment.State.ACTIVE:
            _record(enrollment, now=now)


def waiting_lessons(version: CourseVersion, plan: Plan | None) -> dict[int, date]:
    """`{lesson id: the day it opens}` for the lessons in modules still waiting for their week."""
    if plan is None or not plan.waiting:
        return {}
    from . import batch

    opens = {m: w.opens_on for w in plan.weeks for m in w.modules}
    rows = batch.shared(
        "lessons_of_modules",
        (version.pk, plan.waiting),
        lambda: list(
            ContentNode.objects.filter(
                course_version=version, kind=ContentNode.Kind.TOPIC, parent_id__in=plan.waiting
            ).values_list("pk", "parent_id")
        ),
    )
    return {lesson: opens[module] for lesson, module in rows}


# --------------------------------------------------------------------- admin


class ScheduleProblem(ValueError):
    pass


def check(weeks_by_module: dict[int, int], order: list[int]) -> None:
    """Every module has a week from 1 to MAX_WEEK and later modules are never in earlier weeks.
    A week may be left without modules (for a live session, say): for a learner with nothing in
    it, it is skipped like any other empty week."""
    missing = [m for m in order if m not in weeks_by_module]
    if missing:
        raise ScheduleProblem("Give every module a week.")
    values = [weeks_by_module[m] for m in order]
    if any(isinstance(v, bool) or not isinstance(v, int) for v in values):
        raise ScheduleProblem("Weeks are whole numbers.")
    if any(not 1 <= v <= MAX_WEEK for v in values):
        raise ScheduleProblem(f"Weeks go from 1 to {MAX_WEEK}.")
    if values and values[0] != 1:
        raise ScheduleProblem("The first module is in Week 1.")
    for before, after in zip(values, values[1:], strict=False):
        if after < before:
            raise ScheduleProblem(
                "A later module can't be in an earlier week: the course goes in this order."
            )


def _locked_course_enrollments(course) -> list[Enrollment]:
    """Lock the course, then its active enrollments (the lock order), and return them."""
    from apps.enrollment import locks

    locks.course(course.pk)
    return locks.enrollments(
        Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE).values_list(
            "pk", flat=True
        )
    )


def save(version: CourseVersion, weeks_by_module: dict[int, int], by) -> None:
    """Set the schedule from this version's modules (it applies to every version)."""
    order = [pk for pk, _title in modules_in_order(version)]
    weeks_by_module = {m: w for m, w in weeks_by_module.items() if m in order}
    check(weeks_by_module, order)
    root_of = node_roots(order)
    with transaction.atomic():
        freeze(_locked_course_enrollments(version.course))
        for module in order:
            ModuleWeek.objects.update_or_create(
                module_id=root_of[module],
                defaults={"week": weeks_by_module[module], "updated_by": by},
            )


def clear(version: CourseVersion) -> int:
    """Remove the course's schedule: everything opens as it did before."""
    order = [pk for pk, _title in modules_in_order(version)]
    with transaction.atomic():
        freeze(_locked_course_enrollments(version.course))
        removed, _ = ModuleWeek.objects.filter(
            module_id__in=set(node_roots(order).values())
        ).delete()
    return removed


def set_start(enrollments, starts_on: date) -> None:
    """Move these learners' start date. Weeks already open for them stay open."""
    from apps.enrollment import locks

    wanted = list(enrollments)
    with transaction.atomic():
        locks.courses(r.course_id for r in wanted)
        rows = locks.enrollments(r.pk for r in wanted)
        freeze(rows)
        Enrollment.objects.filter(pk__in=[r.pk for r in rows]).update(starts_on=starts_on)
