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
- The learner's weeks are the course's weeks that still hold a module they have: a week whose
  modules are all switched off for them is skipped, and the weeks after it move up.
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
    return list(
        ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.SEGMENT)
        .order_by("order", "id")
        .values_list("pk", "title")
    )


def has_schedule(version: CourseVersion) -> bool:
    """Whether the course has a weekly schedule at all (one query). Weeks are kept on the first
    copy of each module, which belongs to the same course."""
    return ModuleWeek.objects.filter(module__course_version__course_id=version.course_id).exists()


def course_weeks(version: CourseVersion) -> dict[int, int] | None:
    """`{module id: week}` for every module of the version, or None when the course has no
    schedule. A module the admin hasn't placed (one added by a later version, say) goes with
    the module before it (the first one: Week 1)."""
    if not has_schedule(version):
        return None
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


@dataclass(frozen=True)
class Plan:
    starts_on: date
    weeks: tuple[Week, ...]
    #: Modules whose week hasn't opened for them (and that they haven't worked in yet).
    waiting: frozenset[int] = field(default_factory=frozenset)
    #: (module id, its first copy) for every module of the version.
    roots: tuple[tuple[int, int], ...] = ()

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
                }
                for w in self.weeks
            ],
        }


def _enrollment(user, version: CourseVersion) -> Enrollment | None:
    if getattr(user, "pk", None) is None:
        return None
    return Enrollment.objects.filter(
        user=user, version=version, state=Enrollment.State.ACTIVE
    ).first()


def _worked_in(user, modules: set[int]) -> set[int]:
    """Of these modules, those the learner has done anything in (a lesson completed, an
    activity started): they stay open whatever the schedule says now."""
    if not modules:
        return set()
    lessons = dict(
        ContentNode.objects.filter(parent_id__in=modules, kind=ContentNode.Kind.TOPIC).values_list(
            "pk", "parent_id"
        )
    )
    out = {
        lessons[n]
        for n in LessonCompletion.objects.filter(user=user, node_id__in=lessons).values_list(
            "node_id", flat=True
        )
    }
    touched = ActivityProgress.objects.filter(user=user).filter(
        Q(activity__content_node__parent_id__in=modules)
        | Q(activity__content_node__parent__parent_id__in=modules)
    )
    for kind, parent, grand in touched.values_list(
        "activity__content_node__kind",
        "activity__content_node__parent_id",
        "activity__content_node__parent__parent_id",
    ):
        module = parent if kind == ContentNode.Kind.TOPIC else grand
        if module is not None:
            out.add(module)
    return out


def plan_for(
    enrollment: Enrollment, version: CourseVersion | None = None, *, disabled=None, now=None
) -> Plan | None:
    """The learner's weeks on their pinned version (None: the course has no schedule)."""
    version = version or enrollment.version
    weeks = course_weeks(version)
    if weeks is None:
        return None
    if disabled is None:
        from apps.enrollment import access

        disabled = access.disabled_module_ids(enrollment.user, version)
    now = now or timezone.now()
    starts_on = enrollment.starts_on or local_date(enrollment.enrolled_at)
    today = local_date(now)
    by_course_week: dict[int, list[int]] = {}
    for module, week in weeks.items():
        if module not in disabled:
            by_course_week.setdefault(week, []).append(module)
    root_of = node_roots(list(weeks))
    kept = set(enrollment.opened_modules or [])
    out = []
    closed: set[int] = set()
    for index, course_week in enumerate(sorted(by_course_week), start=1):
        opens_on = week_opens_on(starts_on, index)
        modules = tuple(by_course_week[course_week])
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
            )
        )
    waiting = frozenset(closed - _worked_in(enrollment.user, closed))
    return Plan(
        starts_on=starts_on,
        weeks=tuple(out),
        waiting=waiting,
        roots=tuple((m, root_of[m]) for m in weeks),
    )


def for_learner(user, version: CourseVersion, *, disabled=None, now=None) -> Plan | None:
    """`user`'s weeks on `version`; None for anyone not enrolled on it, or with no schedule.
    Notes how far their weeks have opened as it goes (see `remember`)."""
    if not has_schedule(version):
        return None
    enrollment = _enrollment(user, version)
    if enrollment is None:
        return None
    plan = plan_for(enrollment, version, disabled=disabled, now=now)
    if plan is not None:
        remember(enrollment, plan)
    return plan


def remember(enrollment: Enrollment, plan: Plan) -> None:
    """Record the modules open for them, so they stay open whatever changes later."""
    root_of = dict(plan.roots)
    open_now = {root_of[m] for w in plan.weeks for m in w.modules if m not in plan.waiting}
    kept = set(enrollment.opened_modules or [])
    if not open_now <= kept:
        enrollment.opened_modules = sorted(kept | open_now)
        Enrollment.objects.filter(pk=enrollment.pk).update(opened_modules=enrollment.opened_modules)


def freeze(enrollments, *, now=None) -> None:
    """Before a change that could move weeks (the schedule, a start date, the modules a learner
    has): note what is open for each of these learners now, so nothing open closes."""
    for enrollment in enrollments:
        if enrollment.state != Enrollment.State.ACTIVE:
            continue
        plan = plan_for(enrollment, now=now)
        if plan is not None:
            remember(enrollment, plan)


def waiting_lessons(version: CourseVersion, plan: Plan | None) -> dict[int, date]:
    """`{lesson id: the day it opens}` for the lessons in modules still waiting for their week."""
    if plan is None or not plan.waiting:
        return {}
    opens = {m: w.opens_on for w in plan.weeks for m in w.modules}
    return {
        lesson: opens[module]
        for lesson, module in ContentNode.objects.filter(
            course_version=version, kind=ContentNode.Kind.TOPIC, parent_id__in=plan.waiting
        ).values_list("pk", "parent_id")
    }


# --------------------------------------------------------------------- admin


class ScheduleProblem(ValueError):
    pass


def check(weeks_by_module: dict[int, int], order: list[int]) -> None:
    """Every module has a week from 1 to MAX_WEEK, later modules are never in earlier weeks,
    and no week is left empty in between."""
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
        if after > before + 1:
            raise ScheduleProblem(f"Week {before + 1} has no modules. Leave no week empty.")


def _course_enrollments(course) -> list[Enrollment]:
    return list(
        Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE).select_related(
            "user", "version"
        )
    )


def save(version: CourseVersion, weeks_by_module: dict[int, int], by) -> None:
    """Set the schedule from this version's modules (it applies to every version)."""
    order = [pk for pk, _title in modules_in_order(version)]
    weeks_by_module = {m: w for m, w in weeks_by_module.items() if m in order}
    check(weeks_by_module, order)
    root_of = node_roots(order)
    with transaction.atomic():
        freeze(_course_enrollments(version.course))
        for module in order:
            ModuleWeek.objects.update_or_create(
                module_id=root_of[module],
                defaults={"week": weeks_by_module[module], "updated_by": by},
            )


def clear(version: CourseVersion) -> int:
    """Remove the course's schedule: everything opens as it did before."""
    order = [pk for pk, _title in modules_in_order(version)]
    with transaction.atomic():
        freeze(_course_enrollments(version.course))
        removed, _ = ModuleWeek.objects.filter(
            module_id__in=set(node_roots(order).values())
        ).delete()
    return removed


def set_start(enrollments, starts_on: date) -> None:
    """Move these learners' start date. Weeks already open for them stay open."""
    rows = list(enrollments)
    with transaction.atomic():
        freeze(rows)
        Enrollment.objects.filter(pk__in=[r.pk for r in rows]).update(starts_on=starts_on)
