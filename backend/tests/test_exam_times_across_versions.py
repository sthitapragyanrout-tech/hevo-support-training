"""Exam times that belong to the quiz, not the course version.

An exam-mode quiz published without times can be given them on its results page, and they reach
every version's copy at once: learners on an older version get the same window, timer and held
results. Moving a learner to a newer version whose copy differs only in its exam settings keeps
their attempts, answers waiting for marks and marks (it is the same quiz)."""

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.enrollment import migration
from apps.enrollment.errors import Conflict
from apps.enrollment.models import Enrollment
from apps.enrollment.services import enroll
from apps.manual_sim import quiz_reviews
from apps.manual_sim.models import QuizReview
from apps.progress.models import ActivityAttempt, ActivityProgress
from tests.test_quiz_exam_schedule import clear, put, times
from tests.test_quiz_schedule import HOUR, build, client_for, config, start, submit
from tests.written_quiz_helpers import ALL_WRONG

pytestmark = pytest.mark.django_db

CHOICES = [[0], [0, 2]]


def exam(*, written=False, **kw):
    return {**config(written=written, **kw), "exam_mode": True}


def page(user, activity):
    return client_for(user).get(reverse("console_api:quiz", args=[activity.pk])).json()


def report(user, activity):
    return (
        client_for(user).get(reverse("progress_api:activity-attempts", args=[activity.pk])).json()
    )


def course_entry(user, activity):
    version = activity.content_node.course_version
    body = client_for(user).get(reverse("progress_api:course", args=[version.pk])).json()
    return body["attempts"].get(str(activity.pk))


def new_version(world, cfg=None):
    """Publish the next version; its copy of the quiz gets `cfg` (else unchanged)."""
    version = catalog.clone_version(world["version"])
    copy = Activity.objects.get(content_node__course_version=version, activity_type="mcq")
    if cfg is not None:
        copy.config = cfg
        copy.save(update_fields=["config"])
    version.publish(world["admin"])
    return version, copy


def move(user, version, by):
    return migration.apply(Enrollment.objects.get(user=user), to_version_id=version.pk, by=by)


@pytest.fixture
def world(make_role_user):
    """An exam-mode quiz with no times in the course."""
    w = build(make_role_user, exam(), title="Exam")
    enroll(w["learner"], w["course"])
    return w


class TestSettingTimesOnAnExamModeQuiz:
    def test_the_page_offers_times_and_no_results_box_until_it_has_some(self, world):
        shown = page(world["root"], world["quiz"])
        assert shown["schedule"]["opens_at"] is None and shown["schedule"]["set_here"] is False
        assert "release" not in shown

    def test_setting_them_makes_it_a_timed_exam_with_held_results(self, world):
        now = timezone.now()
        saved = put(world["root"], world, times(opens=now - HOUR, closes=now + HOUR, limit=30))
        assert saved.status_code == 200, saved.content
        run = start(world["learner"], world["quiz"]).json()["run"]
        assert run["deadline"] is not None and run["questions"]
        reply = submit(world["learner"], world["quiz"], CHOICES).json()
        assert reply["held"] is True and "score" not in reply
        assert page(world["root"], world["quiz"])["release"]["ready"] == 1

    def test_they_can_be_changed_but_not_removed(self, world):
        now = timezone.now()
        put(world["root"], world, times(closes=now + HOUR))
        refused = clear(world["root"], world)
        assert refused.status_code == 400 and "not removed" in refused.json()["detail"]

    def test_a_quiz_neither_timed_nor_in_exam_mode_is_untouched(self, make_role_user):
        plain = build(make_role_user, config(), title="Plain")
        assert "schedule" not in page(plain["root"], plain["quiz"])
        refused = put(plain["root"], plain, times(limit=30))
        assert refused.status_code == 400

    def test_someone_already_mid_quiz_can_still_submit_their_answers(self, world):
        assert start(world["learner"], world["quiz"]).status_code == 200  # untimed, as before
        now = timezone.now()
        put(world["root"], world, times(opens=now - HOUR, closes=now + HOUR, limit=30))
        reply = submit(world["learner"], world["quiz"], CHOICES)
        assert reply.status_code == 201, reply.content
        assert reply.json()["held"] is True
        assert ActivityAttempt.objects.filter(user=world["learner"]).count() == 1


class TestTimesReachEveryVersion:
    def test_a_learner_on_the_older_version_gets_the_same_exam(self, world, make_role_user):
        _v2, copy = new_version(world)
        now = timezone.now()
        # Set from the newest copy's page; the learner is still on the first version.
        put(world["root"], world, times(opens=now + HOUR, limit=30), quiz=copy)
        refused = start(world["learner"], world["quiz"])
        assert refused.status_code == 409 and "isn’t open yet" in refused.json()["detail"]
        put(world["root"], world, times(opens=now - HOUR, closes=now + HOUR, limit=30), quiz=copy)
        assert start(world["learner"], world["quiz"]).json()["run"]["deadline"] is not None
        assert submit(world["learner"], world["quiz"], CHOICES).json()["held"] is True
        entry = course_entry(world["learner"], world["quiz"])
        assert entry["held"] is True and entry["best_score"] is None
        assert report(world["learner"], world["quiz"])["latest"].get("score") is None
        shown = page(world["root"], copy)
        assert shown["release"]["ready"] == 1 and shown["schedule"]["set_here"] is True


class TestMovingVersions:
    def setup_people(self, world, make_role_user):
        """The quiz has written answers: one learner marked, one waiting for marks."""
        from apps.accounts.models import Role

        world["quiz"].config = exam(written=True)
        world["quiz"].save(update_fields=["config"])
        other = make_role_user(Role.Name.LEARNER, username="o2", email="o2@e.com")
        enroll(other, world["course"])
        for who in (world["learner"], other):
            start(who, world["quiz"])
            assert submit(who, world["quiz"], ALL_WRONG).status_code == 201
        review = QuizReview.objects.get(user=world["learner"])
        quiz_reviews.rate(world["mentor"], review.pk, {2: 1})
        return other

    def test_a_copy_that_only_gained_times_keeps_their_work(self, world, make_role_user):
        other = self.setup_people(world, make_role_user)
        now = timezone.now()
        timed = {**exam(written=True, opens=now - HOUR, closes=now + HOUR, limit=60)}
        version, copy = new_version(world, timed)
        for who in (world["learner"], other):
            move(who, version, world["admin"])
        assert ActivityAttempt.objects.filter(activity=copy).count() == 1
        assert QuizReview.objects.filter(activity=copy, state="submitted").count() == 1
        assert ActivityProgress.objects.filter(activity=copy).count() == 2
        shown = page(world["root"], copy)
        assert shown["release"]["ready"] == 1 and shown["release"]["awaiting_marks"] == 1
        # They took it already: no second go on the new copy.
        assert start(world["learner"], copy).status_code == 409

    def test_changed_questions_still_leave_the_work_behind(self, world, make_role_user):
        self.setup_people(world, make_role_user)
        changed = exam(written=True)
        changed["questions"] = [
            *changed["questions"],
            {"text": "New", "choices": ["A", "B"], "answer": 0},
        ]
        version, copy = new_version(world, changed)
        move(world["learner"], version, world["admin"])
        assert not ActivityAttempt.objects.filter(activity=copy).exists()

    def test_the_preview_does_not_call_times_a_change(self, world):
        now = timezone.now()
        version, copy = new_version(world, exam(opens=now, limit=45))
        old = world["quiz"]
        assert migration.fingerprint(old) == migration.fingerprint(copy)
        assert migration.changed_fields(old, copy) == []
        copy.config = {**copy.config, "pass_threshold": 0.9}
        assert migration.changed_fields(old, copy) == ["pass_threshold"]


class TestMovingToADifferentAttemptLimit:
    """The DBMS assessment case: taken on a version that allowed two tries, moved to one that
    allows one. The work must move, or the learner is offered a quiz they already took."""

    WRONG = [[1], [1]]

    def limits(self, world, before, after, cfg=None):
        Activity.objects.filter(pk=world["quiz"].pk).update(max_attempts=before)
        world["quiz"].refresh_from_db()
        version, copy = new_version(world, cfg)
        Activity.objects.filter(pk=copy.pk).update(max_attempts=after)
        copy.refresh_from_db()
        return version, copy

    def state(self, world, quiz):
        return ActivityProgress.objects.get(user=world["learner"], activity=quiz).state

    @pytest.mark.parametrize(
        ("answers", "expected"), [(CHOICES, "completed"), (WRONG, "exhausted")]
    )
    def test_fewer_tries_keep_the_attempt_and_offer_no_other(self, world, answers, expected):
        version, copy = self.limits(world, 2, 1)
        start(world["learner"], world["quiz"])
        assert submit(world["learner"], world["quiz"], answers).status_code == 201
        move(world["learner"], version, world["admin"])
        assert ActivityAttempt.objects.get(user=world["learner"]).activity_id == copy.pk
        assert self.state(world, copy) == expected
        assert submit(world["learner"], copy, CHOICES).status_code == 409

    def test_more_tries_keep_the_attempt_and_allow_another(self, world):
        version, copy = self.limits(world, 1, 2)
        start(world["learner"], world["quiz"])
        submit(world["learner"], world["quiz"], self.WRONG)
        move(world["learner"], version, world["admin"])
        assert self.state(world, copy) == "started"
        start(world["learner"], copy)
        assert submit(world["learner"], copy, CHOICES).status_code == 201
        numbers = ActivityAttempt.objects.filter(activity=copy).values_list("number", flat=True)
        assert sorted(numbers) == [1, 2]

    def test_nobody_is_moved_in_the_middle_of_an_exam(self, world):
        now = timezone.now()
        timed = exam(opens=now - HOUR, closes=now + HOUR, limit=30)
        world["quiz"].config = timed
        world["quiz"].save(update_fields=["config"])
        version, copy = self.limits(world, 2, 1, timed)
        start(world["learner"], world["quiz"])
        submit(world["learner"], world["quiz"], self.WRONG)
        assert start(world["learner"], world["quiz"]).status_code == 200  # the second try
        enrollment = Enrollment.objects.get(user=world["learner"])
        shown = migration.preview(enrollment)
        assert shown["can_apply"] is False and "attempt in progress" in shown["blockers"][0]
        with pytest.raises(Conflict, match="attempt in progress"):
            move(world["learner"], version, world["admin"])
        # An attempt started after the first look is caught once the rows are locked, too.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(migration, "blockers", lambda *a: [])
            with pytest.raises(Conflict, match="attempt in progress"):
                move(world["learner"], version, world["admin"])
        # They finish it where they are, and then they can be moved.
        assert submit(world["learner"], world["quiz"], self.WRONG).status_code == 201
        move(world["learner"], version, world["admin"])
        assert self.state(world, copy) == "exhausted"
        assert ActivityAttempt.objects.filter(activity=copy).count() == 2

    def test_the_preview_does_not_call_the_limit_a_change(self, world):
        _version, copy = self.limits(world, 2, 1)
        assert migration.fingerprint(world["quiz"]) == migration.fingerprint(copy)
        assert migration.changed_fields(world["quiz"], copy) == []

    def test_a_practice_ticket_still_counts_its_limit(self, world):
        a = Activity(activity_type="bot_sim", config={}, max_attempts=2)
        b = Activity(activity_type="bot_sim", config={}, max_attempts=1)
        assert migration.fingerprint(a) != migration.fingerprint(b)
        assert migration.changed_fields(a, b) == ["attempts"]


def test_the_learner_course_tree_sends_no_questions_once_times_are_set(world):
    """The learner's copy of the quiz, as the course sends it, goes by the times as they apply."""
    from apps.catalog.serializers import ActivitySummarySerializer

    assert ActivitySummarySerializer(world["quiz"]).data["config"]["questions"]
    now = timezone.now()
    put(world["root"], world, times(opens=now - HOUR, closes=now + HOUR, limit=30))
    view = ActivitySummarySerializer(world["quiz"]).data["config"]
    assert view["questions"] == [] and view["scheduled"] is True
    assert view["schedule"]["time_limit_minutes"] == 30 and view["no_copy_paste"] is True
