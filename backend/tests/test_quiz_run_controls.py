"""Live control of a scheduled quiz attempt by an admin: pause and resume (the time paused is given
back), reset the time to the full limit, end it now (submitted from the saved answers), or
withdraw it (thrown away, no try used). Plus the learner's side: a light state check their screen
polls, paused attempts refusing saves and submits and never timing out, and an automatic submit
that can't beat more time given by an admin."""

import json
import threading
from datetime import datetime, timedelta

import pytest
from django.db import connection, connections
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.manual_sim.models import QuizReview
from apps.progress import runs, services
from apps.progress.models import ActivityAttempt, ActivityProgress
from tests.test_quiz_schedule import (
    HOUR,
    autosave,
    build,
    client_for,
    config,
    expire,
    row_of,
    run_get,
    start,
    submit,
)

pytestmark = pytest.mark.django_db

ANSWERS = [[0], [0, 2]]
ACTIONS = ("pause", "resume", "reset-time", "end", "withdraw")


def act(world, action, user=None):
    url = reverse(f"console_api:quiz-{action}", args=[world["learner"].pk, world["quiz"].pk])
    return client_for(user or world["root"]).post(url, data="{}", content_type="application/json")


def state(world):
    return client_for(world["learner"]).get(
        reverse("progress_api:activity-run-state", args=[world["quiz"].pk])
    )


def auto_submit(world, answers=ANSWERS):
    return client_for(world["learner"]).post(
        reverse("progress_api:activity-attempts", args=[world["quiz"].pk]),
        data=json.dumps({"answers": answers, "auto": True}),
        content_type="application/json",
    )


def deadline(world):
    return row_of(world).run_deadline


def paused_back(world, minutes):
    """Pretend the pause began `minutes` ago."""
    ActivityProgress.objects.filter(user=world["learner"], activity=world["quiz"]).update(
        run_paused_at=timezone.now() - timedelta(minutes=minutes)
    )


def close_to(a, b, seconds=5):
    return abs((a - b).total_seconds()) <= seconds


@pytest.fixture
def world(make_role_user):
    """Opened an hour ago, closes in two, 60 minutes each, one try."""
    now = timezone.now()
    return build(make_role_user, config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60))


@pytest.fixture
def running(world):
    assert start(world["learner"], world["quiz"]).status_code == 200
    return world


class TestPauseAndResume:
    def test_pause_stops_saves_and_submits_and_the_screen_is_told(self, running):
        assert act(running, "pause").status_code == 200
        assert row_of(running).run_paused_at is not None
        saved = autosave(running["learner"], running["quiz"], ANSWERS)
        assert saved.status_code == 423 and saved.json()["paused"] is True
        sent = submit(running["learner"], running["quiz"], ANSWERS)
        assert sent.status_code == 423
        assert auto_submit(running).status_code == 423
        body = state(running).json()
        assert body["state"] == "paused" and body["paused_at"] and body["deadline"]
        assert not ActivityAttempt.objects.exists()

    def test_a_reload_while_paused_opens_onto_the_pause(self, running):
        act(running, "pause")
        reopened = run_get(running["learner"], running["quiz"]).json()
        assert reopened["paused_at"] is not None
        assert autosave(running["learner"], running["quiz"], ANSWERS).status_code == 423

    def test_resume_gives_back_the_time_paused(self, running):
        before = deadline(running)
        act(running, "pause")
        paused_back(running, 10)
        response = act(running, "resume")
        assert response.status_code == 200 and response.json()["paused_seconds"] >= 599
        assert close_to(deadline(running), before + timedelta(minutes=10))
        assert row_of(running).run_paused_at is None
        assert autosave(running["learner"], running["quiz"], ANSWERS).status_code == 200
        assert state(running).json()["state"] == "running"

    def test_several_pauses_add_up_with_extend_and_reset_between(self, running):
        before = deadline(running)
        act(running, "pause")
        paused_back(running, 5)
        act(running, "resume")
        act(running, "pause")
        paused_back(running, 3)
        act(running, "resume")
        assert close_to(deadline(running), before + timedelta(minutes=8))
        url = reverse("console_api:quiz-extend", args=[running["learner"].pk, running["quiz"].pk])
        client_for(running["root"]).post(
            url, data=json.dumps({"minutes": 2}), content_type="application/json"
        )
        assert close_to(deadline(running), before + timedelta(minutes=10))
        act(running, "pause")
        paused_back(running, 1)
        act(running, "reset-time")  # full limit from the pause
        paused_at = row_of(running).run_paused_at
        assert deadline(running) == paused_at + timedelta(minutes=60)
        act(running, "resume")
        assert close_to(deadline(running), timezone.now() + timedelta(minutes=60))

    def test_a_paused_attempt_never_runs_out_of_time(self, running):
        act(running, "pause")
        expire(running)
        assert runs.finalize_expired() == 0
        assert run_get(running["learner"], running["quiz"]).status_code == 200
        assert state(running).json()["state"] == "paused"
        assert row_of(running).run_started_at is not None

    def test_pause_refused_once_time_is_up_even_in_the_grace(self, running):
        ActivityProgress.objects.filter(user=running["learner"]).update(
            run_deadline=timezone.now() - timedelta(seconds=5)
        )
        response = act(running, "pause")
        assert response.status_code == 409 and "already up" in response.json()["detail"]

    def test_each_action_is_refused_when_it_makes_no_sense(self, world):
        for action in ACTIONS:
            response = act(world, action)
            assert response.status_code == 409, action
            assert "no attempt in progress" in response.json()["detail"]
        start(world["learner"], world["quiz"])
        assert "isn’t paused" in act(world, "resume").json()["detail"]
        act(world, "pause")
        assert "already paused" in act(world, "pause").json()["detail"]
        assert not AuditLog.objects.filter(action="quiz.resume").exists()


class TestResetTime:
    def test_the_full_limit_again_from_now_answers_kept(self, running):
        autosave(running["learner"], running["quiz"], [[0], []])
        ActivityProgress.objects.filter(user=running["learner"]).update(
            run_deadline=timezone.now() + timedelta(minutes=2)
        )
        assert act(running, "reset-time").status_code == 200
        assert close_to(deadline(running), timezone.now() + timedelta(minutes=60))
        assert row_of(running).run_answers == [[0], []]

    def test_beyond_the_closing_time_is_allowed(self, make_role_user):
        now = timezone.now()
        world = build(
            make_role_user, config(opens=now - HOUR, closes=now + timedelta(minutes=5), limit=60)
        )
        start(world["learner"], world["quiz"])
        act(world, "reset-time")
        assert deadline(world) > now + timedelta(minutes=55)

    def test_refused_without_a_time_limit(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, closes=now + HOUR))
        start(world["learner"], world["quiz"])
        response = act(world, "reset-time")
        assert response.status_code == 409 and "no time limit" in response.json()["detail"]


class TestEnd:
    def test_submitted_from_the_saved_answers_and_marked_as_ended(self, running):
        autosave(running["learner"], running["quiz"], ANSWERS)
        response = act(running, "end")
        assert response.status_code == 200 and response.json() == {"answered": 2}
        attempt = ActivityAttempt.objects.get()
        assert attempt.ended_by == runs.BY_ADMIN and attempt.score == 1.0
        body = state(running).json()
        assert body["state"] == "none" and body["last_end"]["how"] == "ended"
        # A late submit from their screen: refused, and no second attempt is made.
        assert submit(running["learner"], running["quiz"], ANSWERS).status_code == 409
        assert ActivityAttempt.objects.count() == 1

    def test_works_while_paused(self, running):
        act(running, "pause")
        assert act(running, "end").status_code == 200
        assert ActivityAttempt.objects.get().ended_by == runs.BY_ADMIN
        assert row_of(running).run_paused_at is None

    def test_written_answers_go_to_the_mentor(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, limit=60, written=True))
        start(world["learner"], world["quiz"])
        assert act(world, "end").status_code == 200
        review = QuizReview.objects.get()
        assert review.ended_by == runs.BY_ADMIN and review.state == QuizReview.State.SUBMITTED

    def test_an_attempt_whose_time_ran_out_counts_as_time_up(self, running):
        expire(running)
        response = act(running, "end")
        assert response.status_code == 409 and "already run out" in response.json()["detail"]
        assert ActivityAttempt.objects.get().ended_by == runs.BY_TIME


class TestWithdraw:
    def test_thrown_away_no_try_used_and_the_learner_is_told(self, running):
        autosave(running["learner"], running["quiz"], ANSWERS)
        response = act(running, "withdraw")
        assert response.status_code == 200 and response.json()["answers_discarded"] == 2
        assert not ActivityAttempt.objects.exists()
        row = row_of(running)  # kept, so the learner can be told
        assert row.run_started_at is None and row.run_last_end["how"] == "withdrawn"
        body = state(running).json()
        assert body["state"] == "none" and body["last_end"]["how"] == "withdrawn"
        course = client_for(running["learner"]).get(
            reverse("progress_api:course", args=[running["version"].id])
        )
        assert course.json()["quiz_runs"][str(running["quiz"].pk)]["withdrawn"] is True
        # One try allowed and still unused: they can start again, and the note goes.
        late = submit(running["learner"], running["quiz"], ANSWERS)
        assert late.status_code == 409
        assert late.json()["detail"] == "Your attempt was withdrawn by an administrator."
        assert start(running["learner"], running["quiz"]).status_code == 200
        assert row_of(running).run_last_end is None
        assert submit(running["learner"], running["quiz"], ANSWERS).status_code == 201

    def test_with_an_earlier_attempt_only_the_open_one_goes(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, limit=60), attempts=3)
        start(world["learner"], world["quiz"])
        submit(world["learner"], world["quiz"], ANSWERS)
        start(world["learner"], world["quiz"])
        act(world, "withdraw")
        assert ActivityAttempt.objects.count() == 1
        assert row_of(world).run_started_at is None

    def test_a_timed_out_attempt_is_submitted_instead(self, running):
        expire(running)
        assert act(running, "withdraw").status_code == 409
        assert ActivityAttempt.objects.get().ended_by == runs.BY_TIME


class TestAutomaticSubmit:
    def test_refused_while_the_deadline_here_hasnt_passed(self, running):
        old = deadline(running)
        url = reverse("console_api:quiz-extend", args=[running["learner"].pk, running["quiz"].pk])
        client_for(running["root"]).post(
            url, data=json.dumps({"minutes": 10}), content_type="application/json"
        )
        response = auto_submit(running)  # the screen's countdown, still on the old deadline
        assert response.status_code == 409
        body = response.json()
        assert body["not_due"] is True
        assert datetime.fromisoformat(body["deadline"]) == old + timedelta(minutes=10)
        assert row_of(running).run_started_at is not None and not ActivityAttempt.objects.exists()

    def test_accepted_once_the_deadline_has_passed(self, running):
        ActivityProgress.objects.filter(user=running["learner"]).update(
            run_deadline=timezone.now() - timedelta(seconds=3)
        )
        assert auto_submit(running).status_code == 201
        assert ActivityAttempt.objects.get().ended_by == runs.BY_TIME

    def test_the_learners_own_submit_is_unchanged(self, running):
        assert submit(running["learner"], running["quiz"], ANSWERS).status_code == 201
        assert ActivityAttempt.objects.get().ended_by == runs.BY_LEARNER


class TestTheStateCheck:
    def test_it_doesnt_count_as_reopening(self, running):
        for _ in range(3):
            body = state(running).json()
            assert body["state"] == "running" and body["deadline"] and body["server_now"]
        assert runs.reopens(row_of(running).run_session) == 0

    def test_it_submits_a_run_whose_time_ran_out_and_says_so(self, running):
        expire(running)
        body = state(running).json()
        assert body["state"] == "none" and body["last_end"]["how"] == "time_up"
        assert ActivityAttempt.objects.get().ended_by == runs.BY_TIME

    def test_nothing_about_answers_or_questions(self, running):
        autosave(running["learner"], running["quiz"], ANSWERS)
        text = json.dumps(state(running).json())
        assert "answers" not in text and "questions" not in text and "Pick" not in text


class TestAdminSide:
    def test_only_admins_and_every_action_is_audited(self, running):
        for who in ("trainer", "mentor", "learner"):
            for action in ACTIONS:
                assert act(running, action, user=running[who]).status_code == 403
        act(running, "pause")
        act(running, "resume")
        act(running, "reset-time")
        act(running, "end")
        logged = set(AuditLog.objects.values_list("action", flat=True))
        assert {"quiz.pause", "quiz.resume", "quiz.reset_time", "quiz.end"} <= logged
        start_again = ActivityProgress.objects.get(user=running["learner"])
        assert start_again.run_last_end["how"] == "ended"

    def test_withdraw_is_audited_with_what_was_discarded(self, running):
        autosave(running["learner"], running["quiz"], [[0], []])
        act(running, "withdraw")
        entry = AuditLog.objects.get(action="quiz.withdraw")
        assert entry.changes["answers_discarded"] == 1

    def test_the_results_page_shows_the_pause_and_the_end(self, running):
        act(running, "pause")
        detail = client_for(running["root"]).get(
            reverse("console_api:quiz", args=[running["quiz"].pk])
        )
        row = next(r for r in detail.json()["learners"] if r["user_id"] == running["learner"].pk)
        assert row["release_status"] == "in_progress" and row["run"]["paused_at"]
        assert detail.json()["release"]["can_publish"] is False  # paused still counts as running
        act(running, "withdraw")
        detail = client_for(running["root"]).get(
            reverse("console_api:quiz", args=[running["quiz"].pk])
        )
        row = next(r for r in detail.json()["learners"] if r["user_id"] == running["learner"].pk)
        assert row["run"]["last_end"]["how"] == "withdrawn" and row["run"]["paused_at"] is None


@pytest.mark.django_db(transaction=True)
class TestAdminsAtOnce:
    """Two requests at the same moment, each on its own connection (Postgres only)."""

    @pytest.fixture(autouse=True)
    def _postgres(self):
        if "postgresql" not in connection.settings_dict["ENGINE"]:
            pytest.skip("row locking only exists on Postgres (set DATABASE_URL)")

    def race(self, *calls):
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

    def setup_world(self, make_role_user, title):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, limit=60), title=title)
        runs.start(world["learner"], world["quiz"])
        return world

    def test_two_pauses_one_applies(self, make_role_user):
        w = self.setup_world(make_role_user, "P2")
        results = self.race(
            lambda: runs.pause_run(w["learner"], w["quiz"]),
            lambda: runs.pause_run(w["learner"], w["quiz"]),
        )
        refused = [r for r in results if isinstance(r, services.AttemptNotAllowed)]
        assert len(refused) == 1 and "already paused" in refused[0].message

    def test_end_and_extend_one_after_the_other(self, make_role_user):
        w = self.setup_world(make_role_user, "EE")
        results = self.race(
            lambda: runs.end_run(w["learner"], w["quiz"]),
            lambda: runs.extend(w["learner"], w["quiz"], 5),
        )
        assert not [r for r in results if not isinstance(r, dict | services.ProgressError)]
        assert ActivityAttempt.objects.count() == 1
        assert ActivityProgress.objects.get(user=w["learner"]).run_started_at is None

    def test_withdraw_and_the_learners_submit_exactly_one_wins(self, make_role_user):
        w = self.setup_world(make_role_user, "WS")
        results = self.race(
            lambda: runs.withdraw_run(w["learner"], w["quiz"]),
            lambda: services.submit_attempt(w["learner"], w["quiz"].pk, ANSWERS),
        )
        wins = [r for r in results if isinstance(r, dict)]
        assert len(wins) == 1, results
        row = ActivityProgress.objects.get(user=w["learner"])
        assert row.run_started_at is None
        submitted = ActivityAttempt.objects.count()
        assert (submitted == 1) == (row.run_last_end["how"] == "submitted")
