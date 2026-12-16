"""A surprise test: a scheduled quiz an admin hides from learners until it opens (or a few hours
before). Until then a learner gets no sign of it anywhere: not in the course, not in their
progress, not by asking for it directly; lessons after it say only that they open after the
work before them. It still counts: it holds up what follows in a course that goes in order, and
the course isn't complete without it. Staff see it all along."""

import json
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.enrollment.services import enroll
from apps.progress import concealed, summary
from apps.progress import services as progress
from tests.test_quiz_schedule import config

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

HOUR = timedelta(hours=1)
SECRET = "DBMS surprise test"


def client_for(user):
    c = Client()
    c.force_login(user)
    return c


@pytest.fixture
def course(make_role_user):
    """In order: One (a reading), Test (only the scheduled quiz, required), Three (a reading).
    The quiz opens in three hours and closes in five; a learner is enrolled."""
    author = make_role_user(Role.Name.TRAINER, username="auth", email="auth@e.com")
    admin = make_role_user(Role.Name.ADMIN, username="root", email="root@e.com")
    learner = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    made = catalog.create_course(title="Interns", user=author)
    version = catalog.open_version(made)
    module = catalog.add_node(version.root_node, title="Week 2")
    one = catalog.add_node(module, title="One")
    Activity.objects.create(
        content_node=one,
        activity_type="reading",
        title="Read",
        config={"source_url": "https://x.io"},
    )
    test = catalog.add_node(module, title="Assessment lesson")
    now = timezone.now()
    quiz = Activity.objects.create(
        content_node=test,
        activity_type="mcq",
        title=SECRET,
        config=config(opens=now + 3 * HOUR, closes=now + 5 * HOUR, limit=30),
        max_attempts=1,
        is_required=True,
    )
    three = catalog.add_node(module, title="Three")
    Activity.objects.create(
        content_node=three,
        activity_type="reading",
        title="After",
        config={"source_url": "https://y.io"},
    )
    catalog.set_learning_order(version, "sequential")
    version.publish(admin)
    enroll(learner, made)
    return {
        "version": version,
        "one": one,
        "test": test,
        "three": three,
        "quiz": quiz,
        "admin": admin,
        "author": author,
        "learner": learner,
        "now": now,
    }


def show_as(world, mode, hours=0):
    return client_for(world["admin"]).put(
        reverse("console_api:quiz-visibility", args=[world["quiz"].pk]),
        data=json.dumps({"mode": mode, "show_hours_before": hours}),
        content_type="application/json",
    )


def hide(world, *, opens=..., closes=..., hours=0, hidden=True):
    """Hide the quiz until it opens (or show it, with `hidden=False`), then set its times. The
    visibility answer is returned when it refuses; otherwise the schedule's."""
    now = world["now"]
    mode = "until_open" if hidden else "shown"
    seen = show_as(world, mode, hours)
    if seen.status_code != 200 and "no opening time" not in seen.json()["detail"]:
        return seen
    body = {
        "opens_at": (now + 3 * HOUR if opens is ... else opens),
        "closes_at": (now + 5 * HOUR if closes is ... else closes),
        "time_limit_minutes": 30,
    }
    body = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in body.items()}
    timed = client_for(world["admin"]).put(
        reverse("console_api:quiz-schedule", args=[world["quiz"].pk]),
        data=json.dumps(body),
        content_type="application/json",
    )
    if seen.status_code != 200:  # it had no opening time until now
        seen = show_as(world, mode, hours)
        if seen.status_code != 200:
            return seen
    return timed


def tree_text(user, world) -> str:
    response = client_for(user).get(reverse("catalog_api:course-tree", args=[world["version"].pk]))
    assert response.status_code == 200
    return json.dumps(response.json())


def read_one(world):
    reading = Activity.objects.get(content_node=world["one"])
    progress.complete_activity(world["learner"], reading.pk)
    progress.complete_lesson(world["learner"], world["one"].pk)


class TestBeforeItShows:
    def test_the_learner_sees_no_sign_of_it_anywhere(self, course):
        assert hide(course).status_code == 200
        read_one(course)
        text = tree_text(course["learner"], course)
        assert SECRET not in text and "Assessment lesson" not in text
        assert "Three" in text  # the rest of the course map is still there
        payload = progress.course_progress(course["learner"], course["version"].pk)
        assert payload["next_lesson_id"] is None and payload["caught_up"] is True
        assert payload["locked"][course["three"].pk] == {
            "blocked_by": None,
            "blocked_by_title": None,
        }
        assert course["test"].pk not in payload["locked"]
        mine = summary.learner_summary(course["learner"])["courses"][0]
        assert SECRET not in json.dumps(mine) and "Assessment lesson" not in json.dumps(mine)
        assert mine["lessons_total"] == 2 and mine["caught_up"] is True

    def test_asking_for_it_directly_says_it_doesnt_exist(self, course):
        hide(course)
        c = client_for(course["learner"])
        start = c.post(
            reverse("progress_api:activity-start", args=[course["quiz"].pk]),
            data=json.dumps({"attempt": True}),
            content_type="application/json",
        )
        assert start.status_code == 404
        state = c.get(reverse("progress_api:activity-run-state", args=[course["quiz"].pk]))
        assert state.status_code == 404
        lesson = c.post(reverse("progress_api:lesson-complete", args=[course["test"].pk]))
        assert lesson.status_code == 404

    def test_what_follows_is_locked_without_naming_it(self, course):
        hide(course)
        read_one(course)
        reading = Activity.objects.get(content_node=course["three"])
        with pytest.raises(progress.LessonLocked) as refused:
            progress.complete_activity(course["learner"], reading.pk)
        assert SECRET not in str(refused.value) and "Assessment" not in str(refused.value)
        assert "opens after the work before it" in str(refused.value)

    def test_staff_see_it_all_along(self, course):
        hide(course)
        assert SECRET in tree_text(course["author"], course)
        page = client_for(course["admin"]).get(
            reverse("console_api:quiz", args=[course["quiz"].pk])
        )
        assert page.json()["schedule"]["hidden_until_open"] is True

    def test_it_still_counts_toward_the_course(self, course):
        hide(course)
        read_one(course)
        from apps.enrollment.models import Enrollment

        enrollment = Enrollment.objects.get(user=course["learner"])
        internal = summary.course_summary(course["learner"], enrollment)
        assert internal["lessons_total"] == 3
        assert internal["required_lessons_left"] == 2


class TestWhenItShows:
    def test_it_appears_when_it_opens(self, course):
        hide(course, opens=course["now"] - HOUR)
        read_one(course)
        assert SECRET in tree_text(course["learner"], course)
        payload = progress.course_progress(course["learner"], course["version"].pk)
        assert payload["next_lesson_id"] == course["test"].pk
        assert "caught_up" not in payload
        assert payload["locked"][course["three"].pk]["blocked_by_title"] == "Assessment lesson"

    def test_shown_some_hours_early_it_is_visible_but_not_open_yet(self, course):
        hide(course, hours=4)  # opens in 3 hours, shown from 4 hours before: now
        assert SECRET in tree_text(course["learner"], course)
        hide(course, hours=2)  # shown from an hour from now
        assert SECRET not in tree_text(course["learner"], course)

    def test_with_no_opening_time_it_stays_hidden_until_one_is_set(self, course):
        assert hide(course, opens=None).status_code == 200
        assert SECRET not in tree_text(course["learner"], course)
        hide(course, opens=course["now"] - HOUR)
        assert SECRET in tree_text(course["learner"], course)

    def test_moved_later_it_hides_again_unless_they_started(self, course):
        hide(course, opens=course["now"] - HOUR)
        assert SECRET in tree_text(course["learner"], course)
        hide(course)  # back to three hours from now
        assert SECRET not in tree_text(course["learner"], course)
        hide(course, opens=course["now"] - HOUR)
        read_one(course)
        started = client_for(course["learner"]).post(
            reverse("progress_api:activity-start", args=[course["quiz"].pk]),
            data=json.dumps({"attempt": True}),
            content_type="application/json",
        )
        assert started.status_code == 200, started.content
        hide(course)  # moved later again: theirs now, it stays
        assert SECRET in tree_text(course["learner"], course)

    def test_an_admin_letting_them_in_early_shows_it(self, course):
        hide(course)
        from apps.progress import runs

        runs.unlock(course["learner"], course["quiz"], (course["now"] + 2 * HOUR).isoformat())
        assert SECRET in tree_text(course["learner"], course)

    def test_unticking_it_shows_it(self, course):
        hide(course)
        hide(course, hidden=False)
        assert SECRET in tree_text(course["learner"], course)


class TestALessonWithMoreInIt:
    def test_only_the_quiz_is_hidden_and_the_lesson_cant_be_completed_yet(self, course):
        Activity.objects.create(
            content_node=course["test"],
            activity_type="reading",
            title="Warm-up",
            config={"source_url": "https://z.io"},
        )
        hide(course)
        read_one(course)
        text = tree_text(course["learner"], course)
        assert "Assessment lesson" in text and SECRET not in text
        warm = Activity.objects.get(content_node=course["test"], activity_type="reading")
        progress.complete_activity(course["learner"], warm.pk)
        with pytest.raises(progress.LessonBlocked) as refused:
            progress.complete_lesson(course["learner"], course["test"].pk)
        assert "more to come" in str(refused.value) and SECRET not in str(refused.value)
        hidden = concealed.for_learner(course["learner"], course["version"])
        assert course["test"].pk not in hidden.lessons and course["quiz"].pk in hidden.activities


class TestTheAdminSide:
    def test_it_is_audited_and_described(self, course):
        response = hide(course, hours=2)
        assert response.status_code == 200, response.content
        shown = response.json()["schedule"]
        assert shown["hidden_until_open"] is True and shown["show_hours_before"] == 2
        assert shown["shown_from"] is not None
        entry = AuditLog.objects.filter(action="quiz.visibility").latest("pk")
        assert entry.changes["after"] == {"mode": "until_open", "show_hours_before": 2}

    @pytest.mark.parametrize("hours", [-1, 169, "2", 1.5, True])
    def test_bad_hours_are_refused(self, course, hours):
        assert hide(course, hours=hours).status_code == 400

    def test_hiding_until_it_opens_needs_an_opening_time(self, course):
        # Its times cleared after it was hidden: it stays hidden until one is set (as before).
        assert hide(course, opens=None).status_code == 200
        assert SECRET not in tree_text(course["learner"], course)
        # But it can't be hidden until it opens while it has no opening time at all.
        show_as(course, "shown")
        refused = show_as(course, "until_open")
        assert refused.status_code == 400 and "no opening time" in refused.json()["detail"]

    def test_a_schedule_needs_some_time(self, course):
        body = {"opens_at": None, "closes_at": None, "time_limit_minutes": None}
        refused = client_for(course["admin"]).put(
            reverse("console_api:quiz-schedule", args=[course["quiz"].pk]),
            data=json.dumps(body),
            content_type="application/json",
        )
        assert refused.status_code == 400
