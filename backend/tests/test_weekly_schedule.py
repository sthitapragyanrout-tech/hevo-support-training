"""A course's weekly schedule: modules open week by week, counted from each learner's own start
date (five working days a week, from midnight in the schedule's zone). The schedule only says
when a module may open; the course's "in order" setting still decides the order. A week that has
opened never closes again. Staff, and anyone not enrolled, see everything."""

import json
from datetime import date, timedelta

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.catalog import services as catalog
from apps.catalog.models import Activity, CourseVersion
from apps.enrollment import modules as modules_
from apps.enrollment.models import Enrollment
from apps.enrollment.services import enroll
from apps.progress import services as progress
from apps.progress import summary, weeks
from apps.progress.models import ModuleWeek

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


def client_for(user):
    c = Client()
    c.force_login(user)
    return c


def monday_this_week() -> date:
    today = weeks.local_date()
    return today - timedelta(days=today.weekday())


class TestCountingWorkingDays:
    def test_a_monday_start_opens_each_week_on_a_monday(self):
        start = date(2026, 12, 7)  # a Monday
        assert weeks.week_opens_on(start, 1) == start
        assert weeks.week_opens_on(start, 2) == date(2026, 12, 14)
        assert weeks.week_opens_on(start, 3) == date(2026, 12, 21)
        assert weeks.week_ends_on(start, 1) == date(2026, 12, 11)

    def test_a_wednesday_start_runs_wednesday_to_tuesday(self):
        start = date(2026, 12, 9)
        assert weeks.week_opens_on(start, 2) == date(2026, 12, 16)
        assert weeks.week_ends_on(start, 1) == date(2026, 12, 15)

    def test_a_weekend_start_opens_week_one_at_once_and_counts_from_monday(self):
        start = date(2026, 12, 12)  # a Saturday
        assert weeks.week_opens_on(start, 1) == start
        assert weeks.week_opens_on(start, 2) == date(2026, 12, 21)


@pytest.fixture
def course(make_role_user):
    """In order: three modules (one reading lesson each) in weeks 1, 2 and 3; Lea starts on the
    Monday of last week, so weeks 1 and 2 are open and week 3 opens next Monday."""
    author = make_role_user(Role.Name.TRAINER, username="auth", email="auth@e.com")
    admin = make_role_user(Role.Name.ADMIN, username="root", email="root@e.com")
    lea = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    made = catalog.create_course(title="Interns", user=author)
    version = catalog.open_version(made)
    modules, lessons, readings = [], [], []
    for title in ("Basics", "Databases", "Logs"):
        module = catalog.add_node(version.root_node, title=title)
        lesson = catalog.add_node(module, title=f"{title} lesson")
        readings.append(
            Activity.objects.create(
                content_node=lesson,
                activity_type="reading",
                title=f"Read {title}",
                config={"source_url": "https://x.io"},
                is_required=True,
            )
        )
        modules.append(module)
        lessons.append(lesson)
    catalog.set_learning_order(version, "sequential")
    version.publish(admin)
    weeks.save(version, {modules[0].pk: 1, modules[1].pk: 2, modules[2].pk: 3}, admin)
    row, _ = enroll(lea, made, starts_on=monday_this_week() - timedelta(days=7))
    return {
        "course": made,
        "version": version,
        "modules": modules,
        "lessons": lessons,
        "readings": readings,
        "admin": admin,
        "author": author,
        "lea": lea,
        "enrollment": row,
    }


def finish(world, i, user=None):
    user = user or world["lea"]
    progress.complete_activity(user, world["readings"][i].pk)
    progress.complete_lesson(user, world["lessons"][i].pk)


def state(world, user=None):
    return progress.course_progress(user or world["lea"], world["version"].pk)


class TestWhatALearnerCanOpen:
    def test_open_weeks_follow_the_order_and_a_later_week_waits_for_its_day(self, course):
        payload = state(course)
        three = course["lessons"][2].pk
        next_monday = monday_this_week() + timedelta(days=7)
        assert payload["locked"][three]["opens_on"] == next_monday.isoformat()
        # Week 2 is open by date, but the order still says finish Week 1 first.
        two = payload["locked"][course["lessons"][1].pk]
        assert two["blocked_by"] == course["lessons"][0].pk and "opens_on" not in two
        finish(course, 0)
        finish(course, 1)
        payload = state(course)
        assert course["lessons"][1].pk not in payload["locked"]
        assert payload["next_lesson_id"] is None and payload["caught_up"] is True

    def test_a_lesson_whose_week_has_not_opened_is_refused_with_its_date(self, course):
        finish(course, 0)
        finish(course, 1)
        with pytest.raises(progress.LessonWaiting) as refused:
            progress.complete_activity(course["lea"], course["readings"][2].pk)
        assert "opens on" in str(refused.value)

    def test_it_applies_in_a_course_that_does_not_go_in_order(self, course):
        CourseVersion.objects.filter(pk=course["version"].pk).update(learning_order="free")
        with pytest.raises(progress.LessonWaiting):
            progress.complete_activity(course["lea"], course["readings"][2].pk)
        progress.complete_activity(course["lea"], course["readings"][1].pk)  # week 2: open

    def test_the_payload_lists_their_weeks(self, course):
        plan = state(course)["schedule"]
        assert [w["number"] for w in plan["weeks"]] == [1, 2, 3]
        assert [w["open"] for w in plan["weeks"]] == [True, True, False]
        assert plan["current"] == 2

    def test_staff_see_everything(self, course):
        assert weeks.for_learner(course["author"], course["version"]) is None
        assert progress.lock_of(course["author"], course["lessons"][2]) is None

    def test_a_course_without_a_schedule_is_unchanged(self, course):
        ModuleWeek.objects.all().delete()
        assert "schedule" not in state(course)
        finish(course, 0)
        finish(course, 1)
        finish(course, 2)


class TestEachLearnersOwnDates:
    def test_someone_who_started_this_week_waits_for_week_two(self, course, make_role_user):
        late = make_role_user(Role.Name.LEARNER, username="late", email="late@e.com")
        enroll(late, course["course"], starts_on=monday_this_week())
        finish(course, 0, late)
        with pytest.raises(progress.LessonWaiting):
            progress.complete_activity(late, course["readings"][1].pk)

    def test_new_enrollments_start_on_the_day_they_are_enrolled(self, course, make_role_user):
        new = make_role_user(Role.Name.LEARNER, username="new", email="new@e.com")
        row, _ = enroll(new, course["course"])
        assert row.starts_on == weeks.local_date()


class TestSwitchedOffModules:
    def test_a_week_with_everything_switched_off_is_skipped(self, course, make_role_user):
        """Option B: their later weeks move up."""
        late = make_role_user(Role.Name.LEARNER, username="late", email="late@e.com")
        row, _ = enroll(late, course["course"], starts_on=monday_this_week() - timedelta(days=7))
        modules_.set_modules(row, [course["modules"][0].pk, course["modules"][2].pk])
        plan = state(course, late)["schedule"]
        assert [w["modules"] for w in plan["weeks"]] == [
            [course["modules"][0].pk],
            [course["modules"][2].pk],
        ]
        assert plan["weeks"][1]["open"] is True  # Logs is their week 2: open now


class TestAnOpenWeekNeverCloses:
    def test_moving_the_start_date_later_keeps_open_weeks_open(self, course):
        # Weeks 1 and 2 opened by date; nothing has read their progress since.
        weeks.set_start([course["enrollment"]], monday_this_week() + timedelta(days=14))
        plan = state(course)["schedule"]
        assert [w["open"] for w in plan["weeks"]] == [True, True, False]

    def test_moving_a_module_later_keeps_it_open_for_those_who_had_it(self, course):
        modules = course["modules"]
        weeks.save(course["version"], {modules[0].pk: 1, modules[1].pk: 1, modules[2].pk: 2}, None)
        state(course)  # weeks 1 and 2 (= everything) open
        weeks.save(course["version"], {modules[0].pk: 1, modules[1].pk: 2, modules[2].pk: 3}, None)
        assert course["lessons"][2].pk not in {
            k for k, v in state(course)["locked"].items() if v.get("opens_on")
        }

    def test_a_module_they_already_worked_in_stays_open(self, course, make_role_user):
        """Work done before the course had a schedule (or before a module moved later) keeps
        that module open."""
        late = make_role_user(Role.Name.LEARNER, username="late", email="late@e.com")
        enroll(late, course["course"], starts_on=monday_this_week())
        CourseVersion.objects.filter(pk=course["version"].pk).update(learning_order="free")
        modules = course["modules"]
        ModuleWeek.objects.all().delete()  # no schedule yet
        progress.start_activity(late, course["readings"][2].pk)
        weeks.save(course["version"], {modules[0].pk: 1, modules[1].pk: 2, modules[2].pk: 3}, None)
        with pytest.raises(progress.LessonWaiting):  # untouched: waits for its week
            progress.complete_activity(late, course["readings"][1].pk)
        progress.complete_activity(late, course["readings"][2].pk)  # worked in: still open


class TestMyProgress:
    def test_counts_lessons_so_far_and_lists_weeks(self, course):
        mine = summary.learner_summary(course["lea"])["courses"][0]
        assert mine["lessons_total"] == 3 and mine["lessons_so_far"] == 2
        assert len(mine["schedule"]["weeks"]) == 3


class TestTheAdminSide:
    def url(self, world):
        return reverse("console_api:course-schedule", args=[world["course"].pk])

    def test_shows_modules_with_weeks_and_a_preview(self, course):
        got = client_for(course["admin"]).get(self.url(course), {"start": "2026-12-09"}).json()
        assert [m["week"] for m in got["modules"]] == [1, 2, 3]
        assert got["preview"]["weeks"][1] == {
            "number": 2,
            "opens_on": "2026-12-16",
            "ends_on": "2026-12-22",
        }

    def test_saves_and_audits(self, course):
        m = course["modules"]
        body = {"weeks": {str(m[0].pk): 1, str(m[1].pk): 1, str(m[2].pk): 2}}
        response = client_for(course["admin"]).put(
            self.url(course), data=json.dumps(body), content_type="application/json"
        )
        assert response.status_code == 200, response.content
        assert [x["week"] for x in response.json()["modules"]] == [1, 1, 2]
        assert AuditLog.objects.filter(action="courses.schedule").exists()

    @pytest.mark.parametrize(
        "chosen,problem",
        [
            ((2, 2, 3), "Week 1"),
            ((1, 2, 1), "earlier week"),
            ((1, 2, 99), "from 1 to"),
        ],
    )
    def test_refuses_a_schedule_that_does_not_fit_the_order(self, course, chosen, problem):
        m = course["modules"]
        body = {"weeks": {str(mod.pk): w for mod, w in zip(m, chosen, strict=True)}}
        response = client_for(course["admin"]).put(
            self.url(course), data=json.dumps(body), content_type="application/json"
        )
        assert response.status_code == 400 and problem in response.json()["detail"]

    def test_a_week_may_be_left_without_modules(self, course):
        # For a live session, say: a learner with nothing in it skips it (see TestLiveSessions).
        m = course["modules"]
        body = {"weeks": {str(mod.pk): w for mod, w in zip(m, (1, 3, 3), strict=True)}}
        response = client_for(course["admin"]).put(
            self.url(course), data=json.dumps(body), content_type="application/json"
        )
        assert response.status_code == 200, response.content

    def test_a_module_missing_a_week_is_refused(self, course):
        body = {"weeks": {str(course["modules"][0].pk): 1}}
        response = client_for(course["admin"]).put(
            self.url(course), data=json.dumps(body), content_type="application/json"
        )
        assert response.status_code == 400

    def test_clearing_it_opens_everything_but_keeps_order(self, course):
        response = client_for(course["admin"]).delete(self.url(course))
        assert response.json()["has_schedule"] is False
        assert "schedule" not in state(course)

    def test_learners_may_not_change_it(self, course):
        assert client_for(course["lea"]).get(self.url(course)).status_code == 403

    def test_start_dates_one_and_many(self, course):
        c = client_for(course["admin"])
        one = c.post(
            reverse("console_api:enrollment-start-date", args=[course["enrollment"].pk]),
            data=json.dumps({"starts_on": "2026-12-09"}),
            content_type="application/json",
        )
        assert one.status_code == 200
        assert one.json()["enrollments"][0]["starts_on"] == "2026-12-09"
        many = c.post(
            reverse("console_api:enrollment-start-dates"),
            data=json.dumps({"enrollment_ids": [course["enrollment"].pk], "starts_on": "x"}),
            content_type="application/json",
        )
        assert many.status_code == 400
        assert AuditLog.objects.filter(action="enrollments.start_date").count() == 1
        assert Enrollment.objects.get(pk=course["enrollment"].pk).starts_on == date(2026, 12, 9)
