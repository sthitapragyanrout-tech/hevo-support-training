"""Held results for scheduled quizzes: submitted → review (after closing, nothing running) →
published (an explicit admin action). No learner-facing endpoint may show a score, mark,
correctness or answer key before publication; mentor marking is unchanged; publishing only ever
stamps fully marked attempts, in one transaction, and is audited; reset clears it."""

import json
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.manual_sim import quiz_console, quiz_reviews
from apps.manual_sim.models import QuizReview
from apps.notifications.models import Notification
from apps.progress import release
from apps.progress.models import ActivityAttempt
from tests.written_quiz_helpers import CHOICE, CONFIG, MULTI, cast, written_course

pytestmark = pytest.mark.django_db

HOUR = timedelta(hours=1)
RIGHT_WRITTEN = [[0], [0, 2], "Re-authorise the source and resync it."]
# Keys that would reveal a result. A learner endpoint may carry them only as null.
REVEALING = {
    "score",
    "best_score",
    "last_score",
    "correct",
    "total",
    "needed",
    "passed",
    "review",
    "marks",
    "correct_answers",
    "explanation",
    "reference_answer",
    "key_points",
    "best",
    "latest_score",
}


def revealing(payload, path="$"):
    """Every place a revealing key holds a value."""
    found = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in REVEALING and value not in (None, [], {}):
                found.append(f"{path}.{key}")
            found += revealing(value, f"{path}.{key}")
    elif isinstance(payload, list):
        for i, value in enumerate(payload):
            found += revealing(value, f"{path}[{i}]")
    return found


def scheduled(*, written=True, closes_in=HOUR):
    now = timezone.now()
    base = dict(CONFIG) if written else {"questions": [CHOICE, MULTI], "pass_threshold": 0.5}
    return {
        **base,
        "opens_at": (now - HOUR).isoformat(),
        "closes_at": (now + closes_in).isoformat(),
        "time_limit_minutes": 30,
    }


@pytest.fixture
def world(make_role_user):
    w = written_course(make_role_user, config=scheduled(), title="Held", max_attempts=1)
    w.update(cast(make_role_user))
    return w


def client_for(user):
    c = Client()
    c.force_login(user)
    return c


def take(world, who="learner", answers=RIGHT_WRITTEN):
    c = client_for(world[who])
    c.post(
        reverse("progress_api:activity-start", args=[world["quiz"].id]),
        data=json.dumps({"attempt": True}),
        content_type="application/json",
    )
    return c.post(
        reverse("progress_api:activity-attempts", args=[world["quiz"].id]),
        data=json.dumps({"answers": answers}),
        content_type="application/json",
    )


def learner_views(world, who="learner"):
    """Every learner-facing read that could carry a result."""
    c = client_for(world[who])
    return {
        "report": c.get(reverse("progress_api:activity-attempts", args=[world["quiz"].id])).json(),
        "course": c.get(reverse("progress_api:course", args=[world["version"].id])).json(),
        "summary": c.get(reverse("progress_api:summary")).json(),
    }


def mark(world, who="learner", marks=None):
    review = QuizReview.objects.get(user=world[who], state="submitted")
    return quiz_reviews.rate(world["mentor"], review.pk, marks or {2: 4})


def close(world):
    config = {**world["quiz"].config, "closes_at": (timezone.now() - HOUR).isoformat()}
    world["quiz"].config = config
    world["quiz"].save(update_fields=["config"])


def publish(world, who="root"):
    return client_for(world[who]).post(reverse("console_api:quiz-publish", args=[world["quiz"].id]))


def quiz_page(world, who="root"):
    return client_for(world[who]).get(reverse("console_api:quiz", args=[world["quiz"].id])).json()


class TestSubmitted:
    def test_submitting_says_only_that_it_was_submitted(self, world):
        response = take(world)
        assert response.status_code == 201
        assert set(response.json()) == {"state", "held", "stage", "attempts_left"}
        assert response.json()["stage"] == release.SUBMITTED

    def test_no_learner_endpoint_reveals_anything_even_once_marked(self, world):
        take(world)
        for name, payload in learner_views(world).items():
            assert revealing(payload) == [], name
        mark(world)  # fully marked, not published
        views = learner_views(world)
        for name, payload in views.items():
            assert revealing(payload) == [], name
        quiz_id = str(world["quiz"].id)
        assert views["course"]["activities"][quiz_id] == "submitted"  # not passed / not passed
        assert views["course"]["attempts"][quiz_id]["held"] is True
        assert views["report"]["latest"]["stage"] == release.SUBMITTED
        assert "picks" not in views["report"]["latest"]  # not even their answers yet

    def test_marking_sends_no_result_notification(self, world):
        take(world)
        mark(world)
        assert not Notification.objects.filter(user=world["learner"], kind="quiz_marked").exists()

    def test_the_mentor_still_sees_the_choice_part_while_marking(self, world):
        take(world)
        review = QuizReview.objects.get(user=world["learner"])
        payload = quiz_console.thread_payload(world["mentor"], review, timezone.now())
        assert "auto_earned" in json.dumps(payload) or "correct" in json.dumps(payload)


class TestReview:
    def test_after_closing_with_nothing_running_they_see_questions_and_their_answers(self, world):
        take(world)
        close(world)
        views = learner_views(world)
        latest = views["report"]["latest"]
        assert latest["stage"] == release.REVIEW
        assert latest["picks"] == RIGHT_WRITTEN
        assert [q["text"] for q in latest["questions"]] == ["Pick", "Pick some", "Explain the fix"]
        for name, payload in views.items():
            assert revealing(payload) == [], name

    def test_one_attempt_still_running_keeps_review_closed_and_admins_see_who(self, world):
        take(world)
        start = client_for(world["other"]).post(
            reverse("progress_api:activity-start", args=[world["quiz"].id]),
            data=json.dumps({"attempt": True}),
            content_type="application/json",
        )
        assert start.status_code == 200
        close(world)
        assert learner_views(world)["report"]["latest"]["stage"] == release.SUBMITTED
        state = quiz_page(world)["release"]
        assert state["review_open"] is False
        assert [r["learner_id"] for r in state["in_progress"]] == [world["other"].pk]


class TestPublishing:
    def test_with_nothing_marked_yet_there_is_nothing_to_publish(self, world):
        take(world)
        close(world)
        response = publish(world)
        assert response.status_code == 409
        assert response.json()["release"]["awaiting_marks"] == 1
        assert not ActivityAttempt.objects.filter(results_published_at__isnull=False).exists()

    def test_marked_results_publish_while_others_still_wait_for_marks(self, world):
        take(world)
        take(world, who="other")
        mark(world)
        close(world)
        response = publish(world)
        assert response.status_code == 200 and response.json()["published"] == 1
        assert learner_views(world)["report"]["latest"]["stage"] == release.PUBLISHED
        # The one still waiting gets nothing: no attempt exists until a mentor marks it.
        waiting = learner_views(world, who="other")
        assert waiting["report"]["latest"]["stage"] != release.PUBLISHED
        for name, payload in waiting.items():
            assert revealing(payload) == [], name
        mark(world, who="other")
        assert publish(world).json()["published"] == 1  # published later, once marked
        assert learner_views(world, who="other")["report"]["latest"]["stage"] == release.PUBLISHED

    def test_publish_is_refused_while_an_attempt_is_in_progress(self, world):
        take(world)
        mark(world)
        client_for(world["other"]).post(
            reverse("progress_api:activity-start", args=[world["quiz"].id]),
            data=json.dumps({"attempt": True}),
            content_type="application/json",
        )
        response = publish(world)
        assert response.status_code == 409
        assert response.json()["release"]["in_progress"][0]["learner_id"] == world["other"].pk

    def test_the_counts_tell_the_admin_what_is_ready(self, world):
        take(world)
        take(world, who="other")
        mark(world)
        state = quiz_page(world)["release"]
        assert (state["ready"], state["awaiting_marks"], state["published"]) == (1, 1, 0)
        assert state["can_publish"] is True  # the marked one need not wait for the other
        statuses = {r["user_id"]: r["release_status"] for r in quiz_page(world)["learners"]}
        assert statuses == {world["learner"].pk: "ready", world["other"].pk: "awaiting_marks"}

    def test_publishing_shows_the_full_result_and_is_audited(self, world, monkeypatch):
        checked = []
        monkeypatch.setattr(
            "apps.certification.services.evaluate_for",
            lambda user_id, course_id: checked.append(user_id),
        )
        take(world)
        mark(world)
        close(world)
        response = publish(world)
        assert response.status_code == 200 and response.json()["published"] == 1
        assert checked == [world["learner"].pk]  # the certificate check runs on publish
        entry = AuditLog.objects.get(action="quiz.publish_results")
        assert entry.actor == world["root"] and entry.changes["published"] == 1
        views = learner_views(world)
        latest = views["report"]["latest"]
        assert latest["stage"] == release.PUBLISHED and latest["score"] == 1.0
        written = latest["review"][2]
        assert written["marks"] == 4 and written["reference_answer"]  # marks, key and feedback
        assert views["course"]["attempts"][str(world["quiz"].id)]["best_score"] == 1.0
        assert publish(world).status_code == 409  # nothing new to publish

    def test_only_manage_exams_may_publish(self, world):
        take(world)
        mark(world)
        for who in ("trainer", "mentor", "learner"):
            assert publish(world, who=who).status_code == 403, who

    def test_a_choice_only_quiz_can_be_published_as_soon_as_it_closes(self, make_role_user):
        w = written_course(
            make_role_user, config=scheduled(written=False), title="Choice", max_attempts=1
        )
        w.update(cast(make_role_user))
        take(w, answers=[[0], [0, 2]])
        assert revealing(learner_views(w)["course"]) == []
        close(w)
        assert publish(w).status_code == 200
        assert learner_views(w)["report"]["latest"]["score"] == 1.0

    def test_reset_clears_publication(self, world):
        take(world)
        mark(world)
        close(world)
        publish(world)
        client_for(world["trainer"]).delete(
            reverse("console_api:reset-attempts", args=[world["learner"].pk, world["quiz"].pk])
        )
        assert not ActivityAttempt.objects.filter(user=world["learner"]).exists()
        assert learner_views(world)["report"] == {"history": [], "latest": None}


class TestUnscheduledQuizzesAreNotHeld:
    def test_an_ordinary_quiz_shows_its_result_straight_away(self, make_role_user):
        w = written_course(
            make_role_user,
            config={"questions": [CHOICE, MULTI], "pass_threshold": 0.5},
            title="Plain",
        )
        w.update(cast(make_role_user))
        response = client_for(w["learner"]).post(
            reverse("progress_api:activity-attempts", args=[w["quiz"].id]),
            data=json.dumps({"answers": [[0], [0, 2]]}),
            content_type="application/json",
        )
        assert response.json()["score"] == 1.0 and "held" not in response.json()
        with pytest.raises(AssertionError):
            assert revealing(learner_views(w)["course"]) == []


@pytest.mark.real_enrollment
def test_the_quiz_page_lists_everyone_who_can_take_it(make_role_user):
    """The one page an admin runs the exam from: enrolled learners appear before they start;
    someone with the quiz's module switched off does not."""
    from apps.enrollment import services as enrollment

    w = written_course(make_role_user, config=scheduled(), title="List", max_attempts=1)
    w.update(cast(make_role_user))
    module = w["one"].parent
    from apps.enrollment.models import ModuleExclusion

    enrollment.enroll(w["learner"], w["course"], by=w["root"])
    other, _ = enrollment.enroll(w["other"], w["course"], by=w["root"])
    ModuleExclusion.objects.create(enrollment=other, node=module)  # the quiz's module off for them
    rows = {r["user_id"]: r for r in quiz_page(w)["learners"]}
    assert set(rows) == {w["learner"].pk}
    assert rows[w["learner"].pk]["release_status"] == "not_started"
    assert rows[w["learner"].pk]["run"] is None
    assert module is not None
