"""An exam schedule set by an admin on the quiz's results page. It replaces the opening time,
closing time and time limit from the course for every learner in every version, at once, with no
publishing. Attempts already under way keep their deadline. Only quizzes that already have a
schedule in the course can be given one, and published results are never taken back."""

import json
from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.catalog.serializers import ActivitySummarySerializer, AuthoringActivitySerializer
from apps.progress import release, schedules
from apps.progress.models import ActivityProgress, QuizSchedule
from tests.test_quiz_schedule import HOUR, build, client_for, config, iso, start, submit
from tests.written_quiz_helpers import written_course

pytestmark = pytest.mark.django_db

ANSWERS = [[0], [0, 2]]


def url(world, quiz=None):
    return reverse("console_api:quiz-schedule", args=[(quiz or world["quiz"]).pk])


def put(user, world, body, quiz=None):
    return client_for(user).put(
        url(world, quiz), data=json.dumps(body), content_type="application/json"
    )


def clear(user, world):
    return client_for(user).delete(url(world))


def times(*, opens=None, closes=None, limit=None):
    return {
        "opens_at": iso(opens) if opens else None,
        "closes_at": iso(closes) if closes else None,
        "time_limit_minutes": limit,
    }


@pytest.fixture
def world(make_role_user):
    """Opened an hour ago, closes in two, 60 minutes each (from the course)."""
    now = timezone.now()
    return build(make_role_user, config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60))


class TestSettingIt:
    def test_an_admin_sets_it_and_it_is_audited_and_shown(self, world):
        now = timezone.now()
        response = put(world["root"], world, times(opens=now + HOUR, closes=now + 3 * HOUR))
        assert response.status_code == 200, response.content
        shown = response.json()["schedule"]
        assert shown["set_here"] is True and shown["time_limit_minutes"] is None
        assert shown["course"]["time_limit_minutes"] == 60
        entry = AuditLog.objects.get(action="quiz.schedule")
        assert entry.changes["before"]["time_limit_minutes"] == 60
        assert entry.changes["after"]["time_limit_minutes"] is None
        detail = client_for(world["root"]).get(reverse("console_api:quiz", args=[world["quiz"].pk]))
        assert detail.json()["schedule"]["set_here"] is True

    def test_it_replaces_the_course_window_for_starting(self, world):
        now = timezone.now()
        put(world["root"], world, times(opens=now + HOUR, limit=30))
        refused = start(world["learner"], world["quiz"])
        assert refused.status_code == 409 and "isn’t open yet" in refused.json()["detail"]
        put(world["root"], world, times(opens=now - 2 * HOUR, closes=now - HOUR))
        refused = start(world["learner"], world["quiz"])
        assert refused.status_code == 409 and "closed" in refused.json()["detail"]
        put(world["root"], world, times(opens=now - HOUR, limit=30))
        run = start(world["learner"], world["quiz"]).json()["run"]
        length = datetime.fromisoformat(run["deadline"]) - datetime.fromisoformat(run["started_at"])
        assert length == timedelta(minutes=30)  # the admin's limit, not the course's 60

    def test_clearing_it_goes_back_to_the_course_times(self, world):
        now = timezone.now()
        put(world["root"], world, times(opens=now + HOUR))
        assert start(world["learner"], world["quiz"]).status_code == 409
        response = clear(world["root"], world)
        assert response.status_code == 200 and response.json()["schedule"]["set_here"] is False
        assert not QuizSchedule.objects.exists()
        assert start(world["learner"], world["quiz"]).status_code == 200
        assert AuditLog.objects.filter(action="quiz.schedule").count() == 2

    def test_an_attempt_under_way_keeps_its_deadline(self, world):
        run = start(world["learner"], world["quiz"]).json()["run"]
        now = timezone.now()
        put(world["root"], world, times(opens=now - HOUR, closes=now + 5 * HOUR, limit=10))
        row = ActivityProgress.objects.get(user=world["learner"], activity=world["quiz"])
        assert row.run_deadline.isoformat() == run["deadline"]
        assert submit(world["learner"], world["quiz"], ANSWERS).status_code == 201

    def test_the_learner_course_shows_the_new_times_and_still_no_questions(self, world):
        now = timezone.now()
        opens = (now + 3 * HOUR).replace(microsecond=0)
        put(world["root"], world, times(opens=opens, limit=45))
        view = ActivitySummarySerializer(world["quiz"]).data["config"]
        assert view["questions"] == [] and view["scheduled"] is True
        assert datetime.fromisoformat(view["schedule"]["opens_at"]) == opens
        assert view["schedule"]["time_limit_minutes"] == 45
        assert view["schedule"]["closes_at"] is None

    def test_studio_is_told_its_times_are_not_used(self, world):
        assert AuthoringActivitySerializer(world["quiz"]).data["schedule_set_by_admin"] is False
        put(world["root"], world, times(limit=20))
        assert AuthoringActivitySerializer(world["quiz"]).data["schedule_set_by_admin"] is True


class TestEveryVersion:
    def test_one_schedule_covers_the_quiz_in_every_version(self, world):
        v2 = catalog.clone_version(world["version"])
        v2.publish(world["admin"])
        copy = Activity.objects.get(content_node__course_version=v2, activity_type="mcq")
        v3 = catalog.clone_version(v2)
        third = Activity.objects.get(content_node__course_version=v3, activity_type="mcq")
        assert copy.origin_id == world["quiz"].pk and third.origin_id == copy.pk
        now = timezone.now()
        # Set from the newest version's page: it applies to the first one too, and back.
        assert put(world["root"], world, times(limit=15), quiz=third).status_code == 200
        for each in (world["quiz"], copy, third):
            assert schedules.effective(each).time_limit == timedelta(minutes=15)
        assert QuizSchedule.objects.get().quiz_id == world["quiz"].pk
        put(world["root"], world, times(opens=now + HOUR), quiz=world["quiz"])
        assert schedules.effective(third).opens_at is not None
        assert QuizSchedule.objects.count() == 1

    def test_an_unrelated_quiz_is_not_affected(self, world, make_role_user):
        now = timezone.now()
        other = written_course(make_role_user, config=config(opens=now - HOUR, limit=60), title="O")
        put(world["root"], world, times(limit=5))
        assert schedules.effective(other["quiz"]).time_limit == timedelta(minutes=60)


class TestRefusals:
    def test_a_quiz_without_a_schedule_in_the_course_cant_get_one(self, make_role_user):
        plain = build(make_role_user, config(), title="Plain")
        response = put(plain["root"], plain, times(limit=30))
        assert (
            response.status_code == 400 and "can’t be given a schedule" in response.json()["detail"]
        )
        assert clear(plain["root"], plain).status_code == 400
        assert not QuizSchedule.objects.exists()

    @pytest.mark.parametrize(
        "body, says",
        [
            ({"opens_at": None, "closes_at": None, "time_limit_minutes": None}, "clear"),
            ({"opens_at": "", "closes_at": "", "time_limit_minutes": ""}, "clear"),
            ({"opens_at": "2026-12-12T10:00"}, "time zone"),
            ({"time_limit_minutes": 601}, "minutes"),
            ({"time_limit_minutes": "30"}, "minutes"),
            (
                {"opens_at": "2026-12-12T10:00:00+05:30", "closes_at": "2026-12-12T09:00:00+05:30"},
                "after the opening time",
            ),
        ],
    )
    def test_bad_times_are_refused_and_nothing_changes(self, world, body, says):
        response = put(world["root"], world, body)
        assert response.status_code == 400 and says in response.json()["detail"]
        assert not QuizSchedule.objects.exists()
        assert not AuditLog.objects.filter(action="quiz.schedule").exists()

    def test_only_admins_may_set_it(self, world):
        for who in ("trainer", "mentor", "learner"):
            assert put(world[who], world, times(limit=5)).status_code == 403
            assert clear(world[who], world).status_code == 403
        assert not QuizSchedule.objects.exists()


class TestResults:
    def finished(self, world):
        assert start(world["learner"], world["quiz"]).status_code == 200
        assert submit(world["learner"], world["quiz"], ANSWERS).status_code == 201

    def test_review_follows_the_new_closing_time(self, world):
        self.finished(world)
        learner, quiz = world["learner"], world["quiz"]
        assert release.learner_stage(learner, quiz) == release.SUBMITTED  # closes in 2 h
        now = timezone.now()
        put(world["root"], world, times(opens=now - 2 * HOUR, closes=now - HOUR))
        assert release.learner_stage(learner, quiz) == release.REVIEW
        assert release.readiness(quiz)["review_open"] is True
        put(world["root"], world, times(opens=now - 2 * HOUR, closes=now + HOUR))
        assert release.learner_stage(learner, quiz) == release.SUBMITTED  # hidden again
        course = client_for(learner).get(reverse("progress_api:course", args=[world["version"].id]))
        assert course.status_code == 200

    def test_published_results_survive_a_later_closing_time(self, world):
        self.finished(world)
        learner, quiz = world["learner"], world["quiz"]
        assert release.publish(quiz)["published"] == 1
        now = timezone.now()
        for closes in (now - HOUR, now + 5 * HOUR):
            put(world["root"], world, times(opens=now - 2 * HOUR, closes=closes))
            assert release.learner_stage(learner, quiz) == release.PUBLISHED
        report = client_for(learner).get(reverse("progress_api:activity-attempts", args=[quiz.pk]))
        assert report.json()["latest"]["stage"] == release.PUBLISHED
        assert report.json()["history"][0]["score"] is not None
