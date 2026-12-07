"""Scheduled quizzes: an opening time, a closing time and/or a time limit, all enforced on the
server. Questions are handed out only when an attempt starts; one attempt has one server-held
deadline that refreshing can't reset; when time runs out the attempt is submitted from its last
autosave; admins may unlock one learner or extend their time, and both are audited. Quizzes
without a schedule behave exactly as before."""

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection, connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.activities import quiz
from apps.activities.registry import learner_config, validate_config
from apps.audit.models import AuditLog
from apps.manual_sim import quiz_reviews
from apps.manual_sim.models import QuizReview
from apps.progress import runs, services, tasks
from apps.progress.models import ActivityAttempt, ActivityProgress
from tests.written_quiz_helpers import CHOICE, CONFIG, MULTI, cast, written_course

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 12, 12, 4, 30, tzinfo=UTC)  # 10:00 IST
HOUR = timedelta(hours=1)


def iso(moment):
    return moment.isoformat()


def config(*, opens=None, closes=None, limit=None, written=False):
    base = dict(CONFIG) if written else {"questions": [CHOICE, MULTI], "pass_threshold": 0.5}
    if opens is not None:
        base["opens_at"] = iso(opens)
    if closes is not None:
        base["closes_at"] = iso(closes)
    if limit is not None:
        base["time_limit_minutes"] = limit
    return base


def build(make_role_user, cfg, title="Sched", attempts=1):
    world = written_course(make_role_user, config=cfg, title=title, max_attempts=attempts)
    world.update(cast(make_role_user))
    return world


def client_for(user):
    c = Client()
    c.force_login(user)
    return c


def start(user, activity):
    return client_for(user).post(
        reverse("progress_api:activity-start", args=[activity.id]),
        data=json.dumps({"attempt": True}),
        content_type="application/json",
    )


def run_get(user, activity):
    return client_for(user).get(reverse("progress_api:activity-run", args=[activity.id]))


def autosave(user, activity, answers, session=None):
    return client_for(user).put(
        reverse("progress_api:activity-run", args=[activity.id]),
        data=json.dumps({"answers": answers, "session": session or {}}),
        content_type="application/json",
    )


def submit(user, activity, answers):
    return client_for(user).post(
        reverse("progress_api:activity-attempts", args=[activity.id]),
        data=json.dumps({"answers": answers}),
        content_type="application/json",
    )


def row_of(world):
    return ActivityProgress.objects.get(user=world["learner"], activity=world["quiz"])


def expire(world, by=timedelta(minutes=5)):
    """Move the open run's deadline into the past, beyond the grace."""
    ActivityProgress.objects.filter(user=world["learner"], activity=world["quiz"]).update(
        run_deadline=timezone.now() - runs.GRACE - by
    )


@pytest.fixture
def open_quiz(make_role_user):
    """Opened an hour ago, closes in two, 60 minutes each."""
    now = timezone.now()
    return build(make_role_user, config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60))


class TestSettings:
    def test_the_schedule_is_part_of_the_quiz_and_checked(self):
        good = config(opens=T0, closes=T0 + HOUR, limit=60)
        assert validate_config("mcq", good, strict=False) == []
        assert quiz.is_scheduled(good) and not quiz.is_scheduled(config())
        bad = config(opens=T0, closes=T0 - HOUR)
        assert "The closing time must be after the opening time." in quiz.check_complete(bad)
        naive = {**config(), "opens_at": "2026-12-12T10:00"}
        assert any("time zone" in p for p in quiz.check_complete(naive))
        too_long = {**config(), "time_limit_minutes": 601}
        assert validate_config("mcq", too_long, strict=False)

    def test_a_scheduled_quiz_never_sends_its_questions_in_the_course(self):
        view = learner_config("mcq", config(opens=T0, limit=30))
        assert view["questions"] == [] and view["scheduled"] is True
        assert view["question_count"] == 2 and view["schedule"]["time_limit_minutes"] == 30
        assert "Pick" not in json.dumps(view)

    def test_an_unscheduled_quiz_is_sent_exactly_as_before(self):
        view = learner_config("mcq", config())
        assert set(view) == {"questions", "pass_threshold"}
        assert view["questions"][0]["text"] == "Pick"


class TestTheDeadline:
    """One case per row of the agreed table (start + limit, closing time, unlock)."""

    def plan(self, *, closes=None, limit=None):
        return quiz.schedule(config(closes=closes, limit=limit))

    def test_limit_and_closing_time_the_earlier_wins(self):
        p = self.plan(closes=T0 + HOUR, limit=60)
        assert runs.deadline_for(p, T0, None) == T0 + HOUR
        assert runs.deadline_for(p, T0 + 50 * timedelta(minutes=1), None) == T0 + HOUR  # capped

    def test_a_late_unlocked_start_gets_the_full_limit(self):
        p = self.plan(closes=T0, limit=60)
        assert runs.deadline_for(p, T0 + HOUR, T0 + 3 * HOUR) == T0 + 2 * HOUR

    def test_limit_only(self):
        assert runs.deadline_for(self.plan(limit=45), T0, None) == T0 + timedelta(minutes=45)

    def test_closing_time_only(self):
        p = self.plan(closes=T0 + HOUR)
        assert runs.deadline_for(p, T0, None) == T0 + HOUR

    def test_closing_time_only_and_a_late_unlock_ends_at_the_unlock(self):
        p = self.plan(closes=T0)
        assert runs.deadline_for(p, T0 + HOUR, T0 + 2 * HOUR) == T0 + 2 * HOUR

    def test_neither_means_an_untimed_attempt(self):
        assert runs.deadline_for(quiz.schedule(config(opens=T0)), T0 + HOUR, None) is None

    def test_starting_is_allowed_only_inside_the_window_or_when_unlocked(self):
        p = quiz.schedule(config(opens=T0, closes=T0 + HOUR))
        assert (
            runs.start_problem(p, T0 - timedelta(seconds=1), False) == "This quiz isn’t open yet."
        )
        assert runs.start_problem(p, T0, False) is None
        assert runs.start_problem(p, T0 + HOUR, False) == "This quiz has closed."
        assert runs.start_problem(p, T0 + HOUR, True) is None


class TestStarting:
    def test_start_hands_out_the_questions_and_a_server_deadline(self, open_quiz):
        response = start(open_quiz["learner"], open_quiz["quiz"])
        assert response.status_code == 200
        run = response.json()["run"]
        assert [q["text"] for q in run["questions"]] == ["Pick", "Pick some"]
        assert "answer" not in json.dumps(run["questions"])  # never the key
        assert run["answers"] == [[], []]
        deadline = datetime.fromisoformat(run["deadline"])
        started = datetime.fromisoformat(run["started_at"])
        assert deadline - started == timedelta(minutes=60)

    def test_before_opening_nothing_is_handed_out(self, make_role_user):
        world = build(make_role_user, config(opens=timezone.now() + HOUR, limit=30))
        response = start(world["learner"], world["quiz"])
        assert response.status_code == 409
        assert response.json()["detail"] == "This quiz isn’t open yet."
        assert run_get(world["learner"], world["quiz"]).status_code == 404
        assert not ActivityProgress.objects.filter(run_started_at__isnull=False).exists()

    def test_after_closing_no_new_attempt(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - 2 * HOUR, closes=now - HOUR))
        assert start(world["learner"], world["quiz"]).status_code == 409

    def test_a_refresh_or_another_device_gets_the_same_run(self, open_quiz):
        first = start(open_quiz["learner"], open_quiz["quiz"]).json()["run"]
        again = start(open_quiz["learner"], open_quiz["quiz"]).json()["run"]
        resumed = run_get(open_quiz["learner"], open_quiz["quiz"]).json()
        assert first["deadline"] == again["deadline"] == resumed["deadline"]
        assert first["started_at"] == resumed["started_at"]

    def test_no_start_once_the_attempts_are_used(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        submit(open_quiz["learner"], open_quiz["quiz"], [[0], [0, 2]])
        assert start(open_quiz["learner"], open_quiz["quiz"]).status_code == 409


class TestAutosaveAndSubmit:
    def test_answers_are_kept_on_the_server_and_come_back_on_resume(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        saved = autosave(open_quiz["learner"], open_quiz["quiz"], [[0], "junk"])
        assert saved.status_code == 200
        assert run_get(open_quiz["learner"], open_quiz["quiz"]).json()["answers"] == [[0], []]

    def test_a_partial_submit_is_accepted_and_unanswered_counts_as_wrong(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        response = submit(open_quiz["learner"], open_quiz["quiz"], [[0]])
        assert response.status_code == 201
        attempt = ActivityAttempt.objects.get(user=open_quiz["learner"])
        assert attempt.details == [True, False]
        assert attempt.ended_by == "learner" and attempt.started_at is not None
        assert row_of(open_quiz).run_started_at is None

    def test_submitting_without_starting_is_refused(self, open_quiz):
        response = submit(open_quiz["learner"], open_quiz["quiz"], [[0], [0, 2]])
        assert response.status_code == 409
        assert not ActivityAttempt.objects.exists()

    def test_a_late_submit_uses_the_last_autosave_not_the_late_answers(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        autosave(open_quiz["learner"], open_quiz["quiz"], [[1], []])
        expire(open_quiz)
        response = submit(open_quiz["learner"], open_quiz["quiz"], [[0], [0, 2]])
        assert response.status_code == 201
        attempt = ActivityAttempt.objects.get(user=open_quiz["learner"])
        assert attempt.answers == [[1], []] and attempt.ended_by == "time_up"

    def test_autosave_after_the_deadline_is_refused_and_submits(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        autosave(open_quiz["learner"], open_quiz["quiz"], [[0], []])
        expire(open_quiz)
        response = autosave(open_quiz["learner"], open_quiz["quiz"], [[0], [0, 2]])
        assert response.status_code == 409 and response.json()["ended"] is True
        assert ActivityAttempt.objects.get(user=open_quiz["learner"]).answers == [[0], []]

    @pytest.mark.parametrize("how", ["start", "resume"])
    def test_coming_back_after_time_is_up_submits_and_says_so(self, open_quiz, how):
        start(open_quiz["learner"], open_quiz["quiz"])
        autosave(open_quiz["learner"], open_quiz["quiz"], [[0], []])
        expire(open_quiz)
        call = start if how == "start" else run_get
        response = call(open_quiz["learner"], open_quiz["quiz"])
        assert response.status_code == 409
        attempt = ActivityAttempt.objects.get(user=open_quiz["learner"])  # committed, not undone
        assert attempt.answers == [[0], []] and attempt.ended_by == "time_up"

    def test_within_the_grace_a_submit_still_counts(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        ActivityProgress.objects.filter(user=open_quiz["learner"]).update(
            run_deadline=timezone.now() - timedelta(seconds=5)
        )
        submit(open_quiz["learner"], open_quiz["quiz"], [[0], [0, 2]])
        attempt = ActivityAttempt.objects.get(user=open_quiz["learner"])
        assert attempt.ended_by == "learner" and attempt.passed


class TestTimeUpWithNobodyThere:
    def test_the_background_job_submits_it_and_audits_it(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        autosave(open_quiz["learner"], open_quiz["quiz"], [[0], []])
        expire(open_quiz)
        assert tasks.finalize_expired() == 1
        attempt = ActivityAttempt.objects.get(user=open_quiz["learner"])
        assert attempt.ended_by == "time_up" and attempt.answers == [[0], []]
        entry = AuditLog.objects.get(action="quiz.time_up")
        assert entry.actor is None and open_quiz["learner"].email in entry.target_label
        assert tasks.finalize_expired() == 0  # never twice

    def test_written_answers_go_to_the_mentor_as_usual(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, limit=30, written=True))
        start(world["learner"], world["quiz"])
        autosave(world["learner"], world["quiz"], [[0], [], ""])
        expire(world)
        runs.finalize_expired()
        review = QuizReview.objects.get(user=world["learner"])
        assert review.answers == [[0], [], ""] and review.ended_by == "time_up"
        quiz_reviews.rate(world["mentor"], review.pk, {2: 0})  # mentor marking unchanged
        attempt = ActivityAttempt.objects.get(user=world["learner"])
        assert attempt.ended_by == "time_up" and attempt.started_at == review.started_at

    def test_looking_at_the_course_submits_it_too(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        expire(open_quiz)
        course = client_for(open_quiz["learner"]).get(
            reverse("progress_api:course", args=[open_quiz["version"].id])
        )
        assert course.status_code == 200
        assert ActivityAttempt.objects.filter(user=open_quiz["learner"]).count() == 1
        assert "quiz_runs" not in course.json()  # nothing in progress any more

    def test_the_course_says_when_an_attempt_is_in_progress(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        course = (
            client_for(open_quiz["learner"])
            .get(reverse("progress_api:course", args=[open_quiz["version"].id]))
            .json()
        )
        entry = course["quiz_runs"][str(open_quiz["quiz"].id)]
        assert entry["in_progress"] is True and entry["deadline"]


class TestAdminOverrides:
    def url(self, name, world):
        return reverse(f"console_api:{name}", args=[world["learner"].pk, world["quiz"].pk])

    def post(self, user, name, world, body):
        return client_for(user).post(
            self.url(name, world), data=json.dumps(body), content_type="application/json"
        )

    def test_unlock_lets_one_learner_start_after_closing_with_the_full_limit(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - 3 * HOUR, closes=now - HOUR, limit=60))
        assert start(world["learner"], world["quiz"]).status_code == 409
        response = self.post(world["root"], "quiz-unlock", world, {"until": iso(now + HOUR)})
        assert response.status_code == 200
        run = start(world["learner"], world["quiz"]).json()["run"]
        length = datetime.fromisoformat(run["deadline"]) - datetime.fromisoformat(run["started_at"])
        assert length == timedelta(minutes=60)
        assert start(world["other"], world["quiz"]).status_code == 409  # only that learner
        entry = AuditLog.objects.get(action="quiz.unlock")
        assert entry.actor == world["root"] and world["learner"].email in entry.target_label

    def test_no_limit_and_a_late_unlock_ends_at_the_unlock(self, make_role_user):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - 3 * HOUR, closes=now - HOUR))
        until = now + 2 * HOUR
        body = self.post(world["root"], "quiz-unlock", world, {"until": iso(until)}).json()
        assert body["attempt_ends_at_unlock"] is True
        run = start(world["learner"], world["quiz"]).json()["run"]
        assert datetime.fromisoformat(run["deadline"]) == until

    def test_an_unlock_gives_one_retake_past_the_limit_then_is_used_up(self, open_quiz):
        learner, activity = open_quiz["learner"], open_quiz["quiz"]
        assert start(learner, activity).status_code == 200
        assert submit(learner, activity, [[1], [1]]).status_code == 201  # failed, the one try
        refused = start(learner, activity)
        assert refused.status_code == 409
        assert refused.json()["detail"] == services.HELD_NO_MORE_TRIES
        until = iso(timezone.now() + HOUR)
        assert (
            self.post(open_quiz["root"], "quiz-unlock", open_quiz, {"until": until}).status_code
            == 200
        )
        assert start(learner, activity).status_code == 200
        assert row_of(open_quiz).unlocked_until is None  # used up by starting
        assert submit(learner, activity, [[0], [0, 2]]).status_code == 201
        assert ActivityAttempt.objects.filter(user=learner, activity=activity).count() == 2
        assert start(learner, activity).status_code == 409  # one retake, not unlimited

    def test_a_passed_held_quiz_is_refused_in_the_same_words_as_one_out_of_tries(
        self, make_role_user
    ):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, closes=now + HOUR), attempts=3)
        learner, activity = world["learner"], world["quiz"]
        start(learner, activity)
        assert submit(learner, activity, [[0], [0, 2]]).status_code == 201  # passed
        refused = start(learner, activity)
        assert refused.status_code == 409
        assert refused.json()["detail"] == services.HELD_NO_MORE_TRIES
        assert "pass" not in refused.json()["detail"].lower()

    def test_an_unlock_must_end_in_the_future(self, open_quiz):
        past = iso(timezone.now() - HOUR)
        response = self.post(open_quiz["root"], "quiz-unlock", open_quiz, {"until": past})
        assert response.status_code == 400
        assert not AuditLog.objects.filter(action="quiz.unlock").exists()

    def test_extend_adds_time_to_the_attempt_in_progress(self, open_quiz):
        run = start(open_quiz["learner"], open_quiz["quiz"]).json()["run"]
        response = self.post(open_quiz["root"], "quiz-extend", open_quiz, {"minutes": 15})
        assert response.status_code == 200
        before = datetime.fromisoformat(run["deadline"])
        assert row_of(open_quiz).run_deadline == before + timedelta(minutes=15)
        assert AuditLog.objects.get(action="quiz.extend").changes["minutes"] == 15

    def test_extend_is_refused_without_a_running_timed_attempt(self, make_role_user):
        world = build(make_role_user, config(opens=timezone.now() - HOUR))  # untimed
        assert self.post(world["root"], "quiz-extend", world, {"minutes": 5}).status_code == 409
        start(world["learner"], world["quiz"])
        assert self.post(world["root"], "quiz-extend", world, {"minutes": 5}).status_code == 409

    def test_only_manage_exams_may_override(self, open_quiz):
        for who in ("trainer", "mentor", "learner"):
            response = self.post(open_quiz[who], "quiz-extend", open_quiz, {"minutes": 5})
            assert response.status_code == 403, who
            response = self.post(
                open_quiz[who], "quiz-unlock", open_quiz, {"until": iso(timezone.now() + HOUR)}
            )
            assert response.status_code == 403, who

    def test_the_learner_page_shows_the_attempt_in_progress(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        detail = (
            client_for(open_quiz["trainer"])
            .get(reverse("console_api:learner", args=[open_quiz["learner"].pk]))
            .json()
        )
        item = next(
            a for c in detail["courses"] for a in c["activities"] if a["id"] == open_quiz["quiz"].id
        )
        assert item["run"]["in_progress"] is True and item["schedule"]["time_limit_minutes"] == 60
        assert "answers" not in json.dumps(item["run"])

    def test_reset_clears_the_run(self, open_quiz):
        start(open_quiz["learner"], open_quiz["quiz"])
        client_for(open_quiz["trainer"]).delete(
            reverse(
                "console_api:reset-attempts", args=[open_quiz["learner"].pk, open_quiz["quiz"].pk]
            )
        )
        assert not ActivityProgress.objects.filter(user=open_quiz["learner"]).exists()


class TestUnscheduledQuizzesAreUnchanged:
    def test_start_still_just_notes_it_and_submit_still_wants_every_answer(self, make_role_user):
        world = build(make_role_user, config(), attempts=3)
        response = start(world["learner"], world["quiz"])
        assert response.json() == {"state": "started"}
        assert submit(world["learner"], world["quiz"], [[0]]).status_code == 400
        assert submit(world["learner"], world["quiz"], [[0], [0, 2]]).status_code == 201
        assert run_get(world["learner"], world["quiz"]).status_code == 400


@pytest.mark.django_db(transaction=True)
class TestSimultaneousStarts:
    @pytest.fixture(autouse=True)
    def _postgres(self):
        if "postgresql" not in connection.settings_dict["ENGINE"]:
            pytest.skip("row locking only exists on Postgres (set DATABASE_URL)")

    # With no progress row yet, Postgres's unique index already makes the others wait; a row that
    # exists (an unlock, an earlier visit) is where the row lock is what keeps it to one run.
    @pytest.mark.parametrize("row_exists", [False, True])
    def test_five_simultaneous_starts_make_one_run_and_one_deadline(
        self, make_role_user, row_exists
    ):
        now = timezone.now()
        world = build(make_role_user, config(opens=now - HOUR, limit=60), title="Race")
        learner, activity = world["learner"], world["quiz"]
        if row_exists:
            ActivityProgress.objects.create(user=learner, activity=activity, started_at=now)
        results = [None] * 5
        gate = threading.Barrier(5)

        def go(i):
            gate.wait()
            try:
                results[i] = runs.start(learner, activity)
            except Exception as exc:  # reported below
                results[i] = exc
            finally:
                connections.close_all()

        threads = [threading.Thread(target=go, args=(i,)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not [r for r in results if isinstance(r, Exception)], results
        assert len({r["deadline"] for r in results}) == 1
        assert ActivityProgress.objects.filter(user=learner, activity=activity).count() == 1
        assert not ActivityAttempt.objects.exists()


def test_the_admin_role_alone_gets_manage_exams():
    from apps.accounts.rbac import ROLE_PERMISSIONS

    holders = [r for r, perms in ROLE_PERMISSIONS.items() if "progress.manage_exams" in perms]
    assert holders == [Role.Name.ADMIN]
