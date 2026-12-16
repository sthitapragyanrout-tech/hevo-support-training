"""Live sessions in a learner's weeks: a week stays if they can see a module or a session in it;
a week with neither is skipped and later weeks move up. A session sits in its module's week when
they have the module, otherwise in the course week its day falls in."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from django.test import RequestFactory

from apps.accounts.models import Role
from apps.enrollment import modules as modules_
from apps.enrollment.models import Program, ProgramCourse
from apps.enrollment.services import enroll
from apps.live import services as live
from apps.live.models import LiveSession, SessionExclusion, SessionGroup
from apps.progress import weeks
from apps.progress.models import ModuleWeek
from tests import test_weekly_schedule as _base
from tests.test_weekly_schedule import monday_this_week, state

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

course = _base.course


def at(day, hour=10):
    return datetime.combine(day, time(hour), tzinfo=weeks.zone())


def session(world, *, day, groups=(), module=None, title="Live"):
    s = LiveSession.objects.create(
        course=world["course"],
        title=title,
        starts_at=at(day),
        ends_at=at(day, 11),
        module=module,
    )
    SessionGroup.objects.bulk_create(SessionGroup(session=s, program=g) for g in groups)
    return s


def gap_schedule(world):
    """Basics week 1, Databases week 2, (week 3 empty), Logs week 4."""
    m = world["modules"]
    ModuleWeek.objects.filter(module=m[2]).update(week=4)


def start(world):
    return monday_this_week() - timedelta(days=7)


@pytest.fixture
def l1(course):
    program = Program.objects.create(name="L1")
    ProgramCourse.objects.create(program=program, course=course["course"], order=0)
    return program


class TestKeepOrSkip:
    def test_the_l1_workshop_week(self, course, l1, make_role_user):
        """An L1-only session in the empty week 3: L1 keeps the week, everyone else skips it."""
        gap_schedule(course)
        session(course, day=weeks.week_opens_on(start(course), 3), groups=[l1], title="Workshop")
        member = make_role_user(Role.Name.LEARNER, username="mem", email="mem@e.com")
        row, _ = enroll(member, course["course"], starts_on=start(course))
        type(row).objects.filter(pk=row.pk).update(program=l1)

        lea = state(course)["schedule"]["weeks"]
        assert [w["course_week"] for w in lea] == [1, 2, 4]
        assert lea[2]["modules"] == [course["modules"][2].pk]  # Logs is her week 3

        theirs = state(course, member)
        weeks_ = theirs["schedule"]["weeks"]
        assert [w["course_week"] for w in weeks_] == [1, 2, 3, 4]
        assert weeks_[2]["sessions_only"] and weeks_[2]["modules"] == []
        workshop = theirs["live_sessions"][0]
        assert workshop["title"] == "Workshop"
        assert workshop["week"] == 3 and workshop["module_id"] is None
        assert weeks_[2]["sessions"] == [workshop["id"]]

    def test_a_planned_gap_with_no_session_for_them_is_skipped(self, course):
        gap_schedule(course)
        assert [w["course_week"] for w in state(course)["schedule"]["weeks"]] == [1, 2, 4]

    def test_a_week_of_switched_off_modules_is_kept_for_a_session(self, course, make_role_user):
        late = make_role_user(Role.Name.LEARNER, username="late", email="late@e.com")
        row, _ = enroll(late, course["course"], starts_on=start(course))
        modules_.set_modules(row, [course["modules"][0].pk, course["modules"][2].pk])
        session(course, day=weeks.week_opens_on(start(course), 2) + timedelta(days=1))
        plan = state(course, late)["schedule"]["weeks"]
        assert [w["course_week"] for w in plan] == [1, 2, 3]
        assert plan[1]["sessions_only"] is True

    def test_a_session_switched_off_for_them_keeps_nothing(self, course):
        gap_schedule(course)
        s = session(course, day=weeks.week_opens_on(start(course), 3))
        assert [w["course_week"] for w in state(course)["schedule"]["weeks"]] == [1, 2, 3, 4]
        SessionExclusion.objects.create(enrollment=course["enrollment"], session=s)
        payload = state(course)
        assert [w["course_week"] for w in payload["schedule"]["weeks"]] == [1, 2, 4]
        assert "live_sessions" not in payload

    def test_a_kept_session_week_can_be_the_current_one(self, course):
        gap_schedule(course)
        # Lea started last Monday: her week 2 is this week. Move Databases to week 1 so course
        # week 2 is empty; a session this week keeps it, and it is her current week.
        m = course["modules"]
        ModuleWeek.objects.filter(module=m[1]).update(week=1)
        session(course, day=monday_this_week() + timedelta(days=1))
        plan = state(course)["schedule"]
        assert [w["course_week"] for w in plan["weeks"]] == [1, 2, 4]
        assert plan["weeks"][1]["sessions_only"] and plan["current"] == 2


class TestPlacing:
    def test_with_its_module_when_they_have_it(self, course):
        s = session(
            course, day=monday_this_week() + timedelta(days=30), module=course["modules"][1]
        )
        placed = state(course)["live_sessions"][0]
        assert placed["id"] == s.pk
        assert placed["module_id"] == course["modules"][1].pk and placed["week"] == 2

    def test_by_its_day_when_they_dont(self, course, make_role_user):
        late = make_role_user(Role.Name.LEARNER, username="late", email="late@e.com")
        row, _ = enroll(late, course["course"], starts_on=start(course))
        modules_.set_modules(row, [course["modules"][0].pk, course["modules"][2].pk])
        session(
            course,
            day=weeks.week_opens_on(start(course), 1) + timedelta(days=1),
            module=course["modules"][1],
        )
        placed = state(course, late)["live_sessions"][0]
        assert placed["module_id"] is None and placed["week"] == 1

    @pytest.mark.parametrize("days", [-3, 200])
    def test_outside_the_schedule_goes_to_the_separate_list(self, course, days):
        day = start(course) + timedelta(days=days)
        session(course, day=day)
        placed = state(course)["live_sessions"][0]
        assert placed["module_id"] is None and placed["week"] is None
        assert [w["course_week"] for w in state(course)["schedule"]["weeks"]] == [1, 2, 3]

    def test_without_a_schedule(self, course):
        weeks.clear(course["version"])
        with_module = session(course, day=start(course), module=course["modules"][2])
        session(course, day=start(course), title="Loose")
        payload = state(course)
        assert "schedule" not in payload
        by_id = {x["id"]: x for x in payload["live_sessions"]}
        assert by_id[with_module.pk]["module_id"] == course["modules"][2].pk
        loose = next(x for x in payload["live_sessions"] if x["title"] == "Loose")
        assert loose["module_id"] is None and loose["week"] is None

    def test_sessions_never_open_a_module(self, course):
        # A session in Logs' week, before its date: Logs stays locked until its week opens.
        session(course, day=start(course), module=course["modules"][2])
        assert state(course)["locked"][course["lessons"][2].pk]["opens_on"]


class TestFreezeFirst:
    """Sessions decide which weeks a learner has, so every change to them notes what is open
    first: a module already open stays open whatever the change."""

    @pytest.fixture
    def request_(self, course):
        r = RequestFactory().post("/")
        r.user = course["admin"]
        return r

    @pytest.fixture
    def frozen(self, monkeypatch):
        seen: list[set[int]] = []
        real = weeks.freeze

        def spy(rows, **kw):
            rows = list(rows)
            seen.append({r.pk for r in rows})
            return real(rows, **kw)

        monkeypatch.setattr(weeks, "freeze", spy)
        return seen

    def test_every_session_change_freezes_who_it_touches(self, course, l1, request_, frozen):
        lea = course["enrollment"].pk
        made = live.create_session(
            request_,
            {
                "course_id": course["course"].pk,
                "title": "S",
                "starts_at": at(start(course)).isoformat(),
                "ends_at": at(start(course), 11).isoformat(),
            },
        )
        assert frozen[-1] == {lea}
        live.update_session(request_, made.pk, {"title": "T"})
        assert frozen[-1] == {lea}
        token = live.change_groups(request_, made.pk, [l1.pk], None)["preview"]["impact_token"]
        live.change_groups(request_, made.pk, [l1.pk], token)
        assert frozen[-1] == {lea}  # she loses it
        live.set_switched_off(request_, lea, [made.pk])
        assert frozen[-1] == {lea}
        count = len(frozen)
        live.delete_session(request_, made.pk)
        assert len(frozen) == count  # nobody sees it now: nothing to freeze

    def test_an_open_module_stays_open_when_a_session_week_appears_before_it(
        self, course, request_
    ):
        # Lea's week 3 (Logs) opens today: move her start so week 3 is due now.
        today = weeks.local_date()
        starts = today
        for _ in range(10):  # 10 working days back: week 3 opens today
            starts -= timedelta(days=1)
            while starts.weekday() >= 5:
                starts -= timedelta(days=1)
        weeks.set_start([course["enrollment"]], starts)
        if not state(course)["schedule"]["weeks"][2]["open"]:
            pytest.skip("today is a weekend: week 3 isn't due")
        gap_schedule(course)
        state(course)  # read: Logs open (remembered after commit in real requests)
        weeks.remember_now(course["enrollment"].pk)
        live.create_session(
            request_,
            {
                "course_id": course["course"].pk,
                "title": "Gap",
                "starts_at": at(weeks.week_opens_on(starts, 3)).isoformat(),
                "ends_at": at(weeks.week_opens_on(starts, 3), 11).isoformat(),
            },
        )
        plan = state(course)["schedule"]["weeks"]
        assert [w["course_week"] for w in plan] == [1, 2, 3, 4]
        assert plan[3]["open"] is True  # Logs moved a slot later but stays open
