"""Who sees a quiz (`progress.visibility`): shown, hidden until it opens, or hidden by an admin
until they show it again ("manual").

Hidden by an admin:
* a learner who never attempted it gets no sign of it;
* a learner who attempted it sees it as before, with no label, and can read their results, but
  can't start, carry on with, save, submit or reset an attempt;
* an attempt in progress is paused when it is hidden (a neutral "paused" for the learner) and
  carries on, with the time it had left, when it is shown again.
"""

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.enrollment.services import enroll
from apps.progress import concealed, runs, summary, visibility
from apps.progress.models import ActivityProgress, QuizSchedule, QuizVisibility
from tests.test_quiz_schedule import (
    HOUR,
    autosave,
    build,
    client_for,
    config,
    row_of,
    run_get,
    start,
    submit,
)

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]

ANSWERS = [[0], [0, 2]]
WRONG = [[1], [1]]


@pytest.fixture
def world(make_role_user):
    """A scheduled quiz, open now (an hour ago to in two hours, 60 minutes, two tries); two
    learners enrolled."""
    now = timezone.now()
    found = build(
        make_role_user,
        config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60),
        attempts=2,
    )
    enroll(found["learner"], found["course"])
    enroll(found["other"], found["course"])
    return found


def set_mode(world, mode, hours=0, user=None):
    return client_for(user or world["root"]).put(
        reverse("console_api:quiz-visibility", args=[world["quiz"].pk]),
        data=json.dumps({"mode": mode, "show_hours_before": hours}),
        content_type="application/json",
    )


def tree(user, world) -> dict:
    response = client_for(user).get(reverse("catalog_api:course-tree", args=[world["version"].pk]))
    assert response.status_code == 200
    return response.json()


def quiz_in(tree_payload, quiz_id):
    def walk(node):
        for item in node["activities"]:
            if item["id"] == quiz_id:
                return item
        for child in node["children"]:
            found = walk(child)
            if found:
                return found
        return None

    return walk(tree_payload["root"])


def state(world, user=None):
    return client_for(user or world["learner"]).get(
        reverse("progress_api:activity-run-state", args=[world["quiz"].pk])
    )


def attempts(world, user=None):
    return client_for(user or world["learner"]).get(
        reverse("progress_api:activity-attempts", args=[world["quiz"].pk])
    )


def reset(world, user=None):
    return client_for(user or world["learner"]).delete(
        reverse("progress_api:activity-attempts", args=[world["quiz"].pk])
    )


def act(world, action):
    url = reverse(f"console_api:quiz-{action}", args=[world["learner"].pk, world["quiz"].pk])
    return client_for(world["root"]).post(url, data="{}", content_type="application/json")


def opened(world):
    ActivityProgress.objects.create(
        user=world["learner"], activity=world["quiz"], started_at=timezone.now()
    )


def tried_once(world):
    assert start(world["learner"], world["quiz"]).status_code == 200
    assert submit(world["learner"], world["quiz"], ANSWERS).status_code in (200, 201)


class TestTheAdminSetting:
    def test_it_is_audited_and_described(self, world):
        response = set_mode(world, "manual")
        assert response.status_code == 200, response.content
        assert response.json()["visibility"]["mode"] == "manual"
        entry = AuditLog.objects.filter(action="quiz.visibility").latest("pk")
        assert entry.changes["before"]["mode"] == "shown"
        assert entry.changes["after"]["mode"] == "manual"
        detail = client_for(world["root"]).get(reverse("console_api:quiz", args=[world["quiz"].pk]))
        assert detail.json()["visibility"]["mode"] == "manual"
        listed = client_for(world["root"]).get(reverse("console_api:quizzes"))
        assert [r["visibility"] for r in listed.json()["results"]] == ["manual"]

    def test_bad_modes_are_refused(self, world):
        assert set_mode(world, "sometimes").status_code == 400
        assert set_mode(world, "").status_code == 400

    def test_only_admins_with_the_exam_permission(self, world):
        assert set_mode(world, "manual", user=world["mentor"]).status_code == 403
        assert set_mode(world, "manual", user=world["learner"]).status_code == 403

    def test_showing_again_removes_nothing_and_keeps_one_row(self, world):
        set_mode(world, "manual")
        set_mode(world, "shown")
        set_mode(world, "manual")
        assert QuizVisibility.objects.count() == 1

    def test_the_old_schedule_column_follows_without_ever_blanking_times(self, world):
        set_mode(world, "until_open")
        found = QuizSchedule.objects.get(quiz=world["quiz"])
        assert found.hidden_until_open is True
        assert found.opens_at is not None and found.closes_at is not None
        set_mode(world, "manual")
        found.refresh_from_db()
        assert found.hidden_until_open is False and found.opens_at is not None

    def test_shown_and_manual_create_no_schedule(self, world):
        set_mode(world, "manual")
        set_mode(world, "shown")
        assert not QuizSchedule.objects.exists()


class TestNeverAttempted:
    def test_no_sign_of_it(self, world):
        set_mode(world, "manual")
        assert quiz_in(tree(world["learner"], world), world["quiz"].pk) is None
        assert start(world["learner"], world["quiz"]).status_code == 404
        assert state(world).status_code == 404
        mine = summary.learner_summary(world["learner"])
        assert "Mixed quiz" not in json.dumps(mine)

    def test_having_only_opened_it_is_not_enough(self, world):
        opened(world)
        set_mode(world, "manual")
        hidden = concealed.for_learner(world["learner"], world["version"])
        assert world["quiz"].pk in hidden.activities

    def test_staff_still_see_it(self, world):
        set_mode(world, "manual")
        assert quiz_in(tree(world["author"], world), world["quiz"].pk) is not None

    def test_showing_it_brings_it_back(self, world):
        set_mode(world, "manual")
        set_mode(world, "shown")
        assert quiz_in(tree(world["learner"], world), world["quiz"].pk) is not None


class TestAttempted:
    def test_it_shows_as_before_with_no_label_and_no_questions(self, world):
        tried_once(world)
        set_mode(world, "manual")
        item = quiz_in(tree(world["learner"], world), world["quiz"].pk)
        assert item is not None and item["title"] == "Mixed quiz"
        assert item["config"]["questions"] == [] and item["config"]["locked_by_admin"] is True
        assert "hidden" not in json.dumps(item).lower()
        # The other learner, who never tried it, doesn't see it at all.
        assert quiz_in(tree(world["other"], world), world["quiz"].pk) is None

    def test_results_can_be_read(self, world):
        tried_once(world)
        set_mode(world, "manual")
        response = attempts(world)
        assert response.status_code == 200 and len(response.json()) >= 1

    def test_no_new_attempt_or_reset(self, world, settings):
        settings.ALLOW_ATTEMPT_RESET = True
        tried_once(world)
        set_mode(world, "manual")
        refused = start(world["learner"], world["quiz"])
        assert refused.status_code == 409
        assert refused.json()["quiz_paused"] is True
        assert "hidden" not in refused.json()["detail"].lower()
        assert reset(world).status_code == 409
        set_mode(world, "shown")
        again = start(world["learner"], world["quiz"])  # a scheduled quiz: one try only
        assert "quiz_paused" not in again.json() and "already submitted" in again.json()["detail"]

    def test_it_still_counts_as_done(self, world):
        tried_once(world)
        before = summary.learner_summary(world["learner"])["courses"][0]
        set_mode(world, "manual")
        after = summary.learner_summary(world["learner"])["courses"][0]
        for key in ("lessons_done", "lessons_total", "required_lessons_left"):
            assert after[key] == before[key], key


class TestAnAttemptInProgress:
    def test_hiding_pauses_it_and_showing_resumes_it_with_its_time(self, world):
        assert start(world["learner"], world["quiz"]).status_code == 200
        deadline = row_of(world).run_deadline
        response = set_mode(world, "manual")
        assert response.status_code == 200
        assert AuditLog.objects.filter(action="quiz.visibility").latest("pk").changes["paused"] == 1
        now = state(world).json()
        assert now["state"] == "paused" and now["paused_reason"] == "hidden"
        # Nothing can be saved, read or submitted while it's hidden.
        assert autosave(world["learner"], world["quiz"], ANSWERS).status_code == 409
        assert run_get(world["learner"], world["quiz"]).status_code == 409
        assert submit(world["learner"], world["quiz"], ANSWERS).status_code == 409
        # Ten minutes hidden.
        ActivityProgress.objects.filter(pk=row_of(world).pk).update(
            run_paused_at=timezone.now() - timedelta(minutes=10)
        )
        set_mode(world, "shown")
        row = row_of(world)
        assert row.run_paused_at is None and row.run_pause_reason == ""
        assert abs((row.run_deadline - deadline - timedelta(minutes=10)).total_seconds()) < 5
        assert autosave(world["learner"], world["quiz"], ANSWERS).status_code == 200

    def test_an_admin_cant_resume_it_while_hidden(self, world):
        start(world["learner"], world["quiz"])
        set_mode(world, "manual")
        refused = act(world, "resume")
        assert refused.status_code in (400, 409)
        assert "Show the quiz first" in refused.json()["detail"]

    def test_paused_by_an_admin_it_stays_paused_when_shown(self, world):
        start(world["learner"], world["quiz"])
        assert act(world, "pause").status_code == 200
        set_mode(world, "manual")
        set_mode(world, "shown")
        row = row_of(world)
        assert row.run_paused_at is not None and row.run_pause_reason == "admin"

    def test_an_admin_pause_while_hidden_keeps_it_paused_after(self, world):
        start(world["learner"], world["quiz"])
        set_mode(world, "manual")
        assert act(world, "pause").status_code == 200
        set_mode(world, "shown")
        assert row_of(world).run_paused_at is not None

    def test_a_hidden_attempt_never_times_out(self, world):
        start(world["learner"], world["quiz"])
        set_mode(world, "manual")
        ActivityProgress.objects.filter(pk=row_of(world).pk).update(
            run_deadline=timezone.now() - timedelta(hours=1)
        )
        runs.finalize_expired()
        assert row_of(world).run_started_at is not None

    def test_the_finalizer_pauses_an_unpaused_run_of_a_hidden_quiz(self, world):
        start(world["learner"], world["quiz"])
        set_mode(world, "manual")
        ActivityProgress.objects.filter(pk=row_of(world).pk).update(
            run_paused_at=None,
            run_pause_reason="",
            run_deadline=timezone.now() - timedelta(hours=1),
        )
        runs.finalize_expired()
        row = row_of(world)
        assert row.run_started_at is not None and row.run_pause_reason == "hidden"


class TestUntilOpen:
    def test_it_needs_an_opening_time(self, make_role_user):
        found = build(make_role_user, config(limit=30), title="Untimed")
        response = set_mode(found, "until_open")
        assert response.status_code == 400

    def test_an_opened_quiz_stays_for_those_who_opened_it(self, world):
        opened(world)
        set_mode(world, "until_open")
        # It opened an hour ago, so it shows anyway; move its opening later.
        QuizSchedule.objects.filter(quiz=world["quiz"]).update(
            opens_at=timezone.now() + HOUR, closes_at=timezone.now() + 3 * HOUR
        )
        hidden = concealed.for_learner(world["learner"], world["version"])
        assert world["quiz"].pk not in hidden.activities
        hidden = concealed.for_learner(world["other"], world["version"])
        assert world["quiz"].pk in hidden.activities


class TestEngagement:
    def test_levels(self, world):
        q = world["quiz"].pk
        assert visibility.engagement(world["learner"], [q])[q] == visibility.NONE
        opened(world)
        assert visibility.engagement(world["learner"], [q])[q] == visibility.OPENED
        ActivityProgress.objects.filter(user=world["learner"]).update(
            unlocked_until=timezone.now() + HOUR
        )
        assert visibility.engagement(world["learner"], [q])[q] == visibility.UNLOCKED
        ActivityProgress.objects.filter(user=world["learner"]).update(run_started_at=timezone.now())
        assert visibility.engagement(world["learner"], [q])[q] == visibility.ATTEMPTED


class TestAnUnscheduledQuiz:
    def test_attempted_learners_cant_submit_again_while_hidden(self, make_role_user):
        found = build(make_role_user, config(), title="Plain", attempts=3)
        enroll(found["learner"], found["course"])
        assert submit(found["learner"], found["quiz"], WRONG).status_code in (200, 201)
        set_mode(found, "manual")
        refused = submit(found["learner"], found["quiz"], WRONG)
        assert refused.status_code == 409, refused.content
        assert refused.json()["quiz_paused"] is True
        item = quiz_in(tree(found["learner"], found), found["quiz"].pk)
        assert item["config"]["questions"] == [] and item["config"]["question_count"] == 2
        set_mode(found, "shown")
        assert submit(found["learner"], found["quiz"], WRONG).status_code in (200, 201)


@pytest.mark.django_db(transaction=True)
class TestHidingWhileTheyAnswer:
    """An admin hiding the quiz at the same moment as the learner acts, each on its own
    connection (Postgres only): whichever comes second sees the other, never half of it."""

    @pytest.fixture(autouse=True)
    def _postgres(self):
        from django.db import connection

        if "postgresql" not in connection.settings_dict["ENGINE"]:
            pytest.skip("row locking only exists on Postgres (set DATABASE_URL)")

    def race(self, *calls):
        import threading

        from django.db import connections

        results = [None] * len(calls)
        gate = threading.Barrier(len(calls))

        def go(i):
            gate.wait()
            try:
                results[i] = calls[i]()
            except Exception as exc:  # reported to the test
                results[i] = exc
            finally:
                connections.close_all()

        threads = [threading.Thread(target=go, args=(i,)) for i in range(len(calls))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        return results

    def world(self, make_role_user, title):
        now = timezone.now()
        found = build(
            make_role_user, config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60), title=title
        )
        enroll(found["learner"], found["course"])
        return found

    def test_hide_and_submit(self, make_role_user):
        from apps.progress import services
        from apps.progress.models import ActivityAttempt

        w = self.world(make_role_user, "HS")
        runs.start(w["learner"], w["quiz"])
        results = self.race(
            lambda: visibility.set_mode(w["quiz"], {"mode": "manual"}, w["root"]),
            lambda: services.submit_attempt(w["learner"], w["quiz"].pk, ANSWERS),
        )
        hid, submitted = results
        assert isinstance(hid, dict), results
        row = ActivityProgress.objects.get(user=w["learner"], activity=w["quiz"])
        if isinstance(submitted, services.QuizLocked):  # hidden first: paused, nothing sent
            assert hid["paused"] == 1 and row.run_pause_reason == "hidden"
            assert not ActivityAttempt.objects.exists()
        else:  # submitted first: nothing left to pause
            assert isinstance(submitted, dict), results
            assert hid["paused"] == 0 and row.run_started_at is None
            assert ActivityAttempt.objects.count() == 1

    def test_hide_and_start(self, make_role_user):
        from apps.progress import services

        w = self.world(make_role_user, "HT")
        results = self.race(
            lambda: visibility.set_mode(w["quiz"], {"mode": "manual"}, w["root"]),
            lambda: runs.start(w["learner"], w["quiz"]),
        )
        hid, started = results
        assert isinstance(hid, dict), results
        if isinstance(started, services.NotFound):  # hidden first: never attempted, not there
            assert not ActivityProgress.objects.filter(run_started_at__isnull=False).exists()
        else:  # started first, then paused by the hide
            assert isinstance(started, dict), results
            row = ActivityProgress.objects.get(user=w["learner"], activity=w["quiz"])
            assert hid["paused"] == 1 and row.run_pause_reason == "hidden"


class TestTheMigration:
    def test_surprise_tests_and_paused_attempts_are_carried_over(self, world, capsys):
        import importlib

        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        QuizSchedule.objects.create(
            quiz=world["quiz"],
            opens_at=timezone.now() + HOUR,
            closes_at=timezone.now() + 2 * HOUR,
            hidden_until_open=True,
            show_hours_before=3,
        )
        ActivityProgress.objects.create(
            user=world["learner"],
            activity=world["quiz"],
            started_at=timezone.now(),
            run_started_at=timezone.now(),
            run_paused_at=timezone.now(),
        )
        module = importlib.import_module("apps.progress.migrations.0017_quiz_visibility")
        state = MigrationExecutor(connection).loader.project_state(
            ("progress", "0017_quiz_visibility")
        )
        module.forward(state.apps, None)
        found = QuizVisibility.objects.get(quiz=world["quiz"])
        assert found.mode == "until_open" and found.show_hours_before == 3
        assert row_of(world).run_pause_reason == "admin"
        module.forward(state.apps, None)  # running it twice changes nothing
        assert QuizVisibility.objects.count() == 1
        found.mode = "manual"
        found.save()
        module.backward(state.apps, None)
        assert str(world["quiz"].pk) in capsys.readouterr().out
