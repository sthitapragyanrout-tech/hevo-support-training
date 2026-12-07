"""Exam mode on a quiz: copy and paste are turned off for the learner (they are told), and how
often they leave the quiz is recorded for admins (they are not told).

The rules that matter:
  * the setting is fixed when the learner presses Start and holds until they submit;
  * the browser's report is kept only in exam mode, clamped, and never blocks a submit;
  * nothing about it reaches a learner or the mentor marking the attempt;
  * staff see it only with `progress.view_integrity` (Admin by default), enforced by the API.
"""

import csv
import importlib
import io
import json

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.rbac import ROLE_PERMISSIONS
from apps.activities import quiz
from apps.activities.registry import learner_config, validate_config
from apps.manual_sim import quiz_console, quiz_reviews
from apps.manual_sim.models import QuizReview
from apps.progress import services as progress
from apps.progress.models import ActivityAttempt, ActivityProgress
from tests.written_quiz_helpers import ALL_RIGHT, CHOICE, CONFIG, cast, written_course

pytestmark = pytest.mark.django_db

CHOICE_EXAM = {"questions": [CHOICE], "pass_threshold": 0.5, "exam_mode": True}
WRITTEN_EXAM = {**CONFIG, "exam_mode": True}
INTEGRITY_KEYS = (
    "left_count",
    "away_seconds",
    "away_trips",
    "exam_mode",
    "integrity",
    "trips",
    "tab_switches",
)


def trips(*specs):
    """A browser report: one (kind, ms, question) per trip away."""
    return {"trips": [{"kind": k, "ms": ms, "question": q} for k, ms, q in specs]}


def build(make_role_user, config, title):
    world = written_course(make_role_user, config=config, title=title)
    world.update(cast(make_role_user))
    return world


@pytest.fixture
def exam(make_role_user):
    return build(make_role_user, CHOICE_EXAM, "Exam")


@pytest.fixture
def written(make_role_user):
    return build(make_role_user, WRITTEN_EXAM, "WExam")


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


def submit_http(user, activity, answers, session=None):
    body = {"answers": answers}
    if session is not None:
        body["session"] = session
    return client_for(user).post(
        reverse("progress_api:activity-attempts", args=[activity.id]),
        data=json.dumps(body),
        content_type="application/json",
    )


def mentions_integrity(payload) -> bool:
    text = json.dumps(payload)
    return any(f'"{key}"' in text for key in INTEGRITY_KEYS)


class TestTheSetting:
    def test_it_is_a_valid_quiz_setting(self):
        assert validate_config("mcq", CHOICE_EXAM, strict=True) == []
        assert quiz.exam_mode(CHOICE_EXAM) is True
        assert quiz.exam_mode({"questions": [CHOICE]}) is False
        assert quiz.exam_mode({"questions": [CHOICE], "exam_mode": "yes"}) is False

    def test_the_learner_is_told_only_about_copy_and_paste(self):
        view = learner_config("mcq", CHOICE_EXAM)
        assert view["no_copy_paste"] is True
        assert "exam_mode" not in view and not mentions_integrity(view)
        assert "no_copy_paste" not in learner_config("mcq", {"questions": [CHOICE]})


class TestRecording:
    def test_start_then_submit_records_the_count_and_clears_the_snapshot(self, exam):
        learner, activity = exam["learner"], exam["quiz"]
        assert start(learner, activity).status_code == 200
        row = ActivityProgress.objects.get(user=learner, activity=activity)
        assert row.run_started_at is not None and row.run_exam_mode is True

        response = submit_http(
            learner,
            activity,
            [[0]],
            trips(("tab", 30_000, 1), ("window", 35_400, 1), ("tab", 2_000, 1)),
        )
        assert response.status_code == 201
        assert not mentions_integrity(response.json())
        attempt = ActivityAttempt.objects.get(user=learner, activity=activity)
        assert (attempt.exam_mode, attempt.left_count, attempt.away_seconds) == (True, 3, 67)
        assert attempt.away_trips == [
            {"kind": "tab", "seconds": 30, "question": 1},
            {"kind": "window", "seconds": 35, "question": 1},
            {"kind": "tab", "seconds": 2, "question": 1},
        ]
        row.refresh_from_db()
        assert row.run_started_at is None and row.run_exam_mode is False

    def test_the_setting_at_start_holds_even_if_the_quiz_changes(self, exam):
        learner, activity = exam["learner"], exam["quiz"]
        start(learner, activity)
        activity.config = {**CHOICE_EXAM, "exam_mode": False}
        activity.save(update_fields=["config"])
        submit_http(learner, activity, [[0]], trips(("tab", 5000, 1)))
        attempt = ActivityAttempt.objects.get(user=learner, activity=activity)
        assert (attempt.exam_mode, attempt.left_count) == (True, 1)

    def test_without_a_start_the_quizs_own_setting_applies(self, exam):
        submit_http(
            exam["learner"], exam["quiz"], [[0]], trips(("tab", 3000, 1), ("window", 4000, 1))
        )
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert (attempt.exam_mode, attempt.left_count, attempt.away_seconds) == (True, 2, 7)

    def test_an_ordinary_quiz_ignores_any_report(self, make_role_user):
        world = build(make_role_user, {"questions": [CHOICE], "pass_threshold": 0.5}, "Plain")
        start(world["learner"], world["quiz"])
        submit_http(world["learner"], world["quiz"], [[0]], trips(("tab", 9000, 1)))
        attempt = ActivityAttempt.objects.get(user=world["learner"])
        assert (attempt.exam_mode, attempt.left_count, attempt.away_seconds) == (False, None, None)
        assert attempt.away_trips == []

    def test_no_report_in_exam_mode_is_kept_as_not_reported(self, exam):
        submit_http(exam["learner"], exam["quiz"], [[0]])
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert (attempt.exam_mode, attempt.left_count, attempt.away_seconds) == (True, None, None)

    @pytest.mark.parametrize("session", [{"trips": "lots"}, {"left": 3}, "lots", [], {}])
    def test_a_report_without_a_trip_list_is_not_reported(self, exam, session):
        response = submit_http(exam["learner"], exam["quiz"], [[0]], session)
        assert response.status_code == 201
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert attempt.exam_mode is True and attempt.left_count is None

    def test_malformed_trips_are_dropped_and_the_rest_kept(self, exam):
        report = {
            "trips": [
                {"kind": "tab", "ms": 5000, "question": 1},
                {"kind": "elsewhere", "ms": 5000, "question": 1},
                {"kind": "tab", "ms": -1, "question": 1},
                {"kind": "tab", "ms": True, "question": 1},
                {"kind": "window", "ms": "5000", "question": 1},
                "trip",
                {"kind": "window", "ms": 6000, "question": 99},
                {"kind": "window", "ms": 7000, "question": True},
            ]
        }
        response = submit_http(exam["learner"], exam["quiz"], [[0]], report)
        assert response.status_code == 201
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert attempt.away_trips == [
            {"kind": "tab", "seconds": 5, "question": 1},
            {"kind": "window", "seconds": 6, "question": None},
            {"kind": "window", "seconds": 7, "question": None},
        ]

    def test_trips_under_two_seconds_are_not_counted(self, exam):
        report = trips(("window", 400, 1), ("tab", 1999, 1), ("tab", 2000, 1))
        submit_http(exam["learner"], exam["quiz"], [[0]], report)
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert (attempt.left_count, attempt.away_seconds) == (1, 2)

    def test_an_empty_trip_list_means_they_never_left(self, exam):
        submit_http(exam["learner"], exam["quiz"], [[0]], {"trips": []})
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert (attempt.left_count, attempt.away_seconds, attempt.away_trips) == (0, 0, [])

    def test_huge_values_are_capped(self, exam):
        report = trips(*[("tab", 10**13, 1)] * (progress.MAX_TRIPS + 50))
        submit_http(exam["learner"], exam["quiz"], [[0]], report)
        attempt = ActivityAttempt.objects.get(user=exam["learner"])
        assert attempt.left_count == progress.MAX_TRIPS
        assert attempt.away_seconds == progress.MAX_AWAY_SECONDS

    def test_a_learners_attempt_history_never_mentions_it(self, exam):
        submit_http(exam["learner"], exam["quiz"], [[0]], trips(("tab", 4000, 1)))
        report = client_for(exam["learner"]).get(
            reverse("progress_api:activity-attempts", args=[exam["quiz"].id])
        )
        assert report.status_code == 200 and not mentions_integrity(report.json())


class TestWrittenAnswers:
    def test_the_count_waits_with_the_review_and_lands_on_the_attempt(self, written):
        learner, activity = written["learner"], written["quiz"]
        start(learner, activity)
        report = trips(("tab", 100_000, 3), ("window", 20_000, 1))
        response = submit_http(learner, activity, ALL_RIGHT, report)
        assert response.status_code == 201 and not mentions_integrity(response.json())
        review = QuizReview.objects.get(user=learner, activity=activity)
        assert (review.exam_mode, review.left_count, review.away_seconds) == (True, 2, 120)

        quiz_reviews.rate(written["mentor"], review.pk, {2: 4})
        attempt = ActivityAttempt.objects.get(user=learner, activity=activity)
        assert (attempt.exam_mode, attempt.left_count, attempt.away_seconds) == (True, 2, 120)
        assert attempt.away_trips == review.away_trips and len(attempt.away_trips) == 2

    def test_the_mentor_marking_it_never_sees_it(self, written):
        submit_http(written["learner"], written["quiz"], ALL_RIGHT, trips(("tab", 5000, 3)))
        review = QuizReview.objects.get(user=written["learner"])
        payload = quiz_console.thread_payload(written["mentor"], review, timezone.now())
        assert not mentions_integrity(payload)
        # Not even an admin's view of the marking page carries it.
        payload = quiz_console.thread_payload(written["root"], review, timezone.now())
        assert not mentions_integrity(payload)


class TestWhoSeesIt:
    def detail(self, viewer, learner):
        response = client_for(viewer).get(reverse("console_api:learner", args=[learner.pk]))
        assert response.status_code == 200
        return response.json()

    def quiz_entry(self, detail, activity):
        for course in detail["courses"]:
            for item in course["activities"]:
                if item["id"] == activity.id:
                    return item
        raise AssertionError("quiz not listed")

    def export(self, viewer):
        response = client_for(viewer).get(reverse("console_api:results-export"))
        return list(csv.reader(io.StringIO(b"".join(response.streaming_content).decode())))

    def test_an_admin_sees_it_on_the_learner_page_and_in_the_export(self, exam):
        report = trips(("tab", 60_000, 1), ("tab", 20_000, 1), ("window", 10_000, 1))
        submit_http(exam["learner"], exam["quiz"], [[0]], report)
        item = self.quiz_entry(self.detail(exam["root"], exam["learner"]), exam["quiz"])
        integrity = item["attempts"][0]["integrity"]
        assert (integrity["left_count"], integrity["away_seconds"]) == (3, 90)
        assert (integrity["tab_switches"], integrity["window_switches"]) == (2, 1)
        assert integrity["trips"][0] == {"kind": "tab", "seconds": 60, "question": 1}
        rows = self.export(exam["root"])
        assert rows[0][-5:] == [
            "Switched tab (times)",
            "Clicked into another window (times)",
            "Time away (min)",
            "Questions open when leaving",
            "Reopened during the attempt (times)",
        ]
        # Not a scheduled quiz, so nothing is counted for reopening.
        assert [r[-5:] for r in rows[1:]] == [["2", "1", "1.5", "Q1", ""]]

    def test_a_trainer_with_results_but_not_integrity_sees_nothing(self, exam):
        submit_http(exam["learner"], exam["quiz"], [[0]], trips(("tab", 3000, 1)))
        item = self.quiz_entry(self.detail(exam["trainer"], exam["learner"]), exam["quiz"])
        assert "integrity" not in item["attempts"][0]
        assert not mentions_integrity(item)
        rows = self.export(exam["trainer"])
        assert "Switched tab (times)" not in rows[0] and len(rows[0]) == len(rows[1])

    def test_granting_the_permission_to_trainers_shows_it(self, exam):
        submit_http(exam["learner"], exam["quiz"], [[0]], trips(("window", 3000, 1)))
        perm = Permission.objects.get(content_type__app_label="progress", codename="view_integrity")
        Role.objects.get(name=Role.Name.TRAINER).permissions.add(perm)
        item = self.quiz_entry(self.detail(exam["trainer"], exam["learner"]), exam["quiz"])
        assert item["attempts"][0]["integrity"]["left_count"] == 1

    def test_an_attempt_waiting_for_marks_shows_it_to_an_admin(self, written):
        submit_http(written["learner"], written["quiz"], ALL_RIGHT)  # no report sent
        item = self.quiz_entry(self.detail(written["root"], written["learner"]), written["quiz"])
        assert item["awaiting_integrity"]["number"] == 1
        assert item["awaiting_integrity"]["left_count"] is None
        rows = self.export(written["root"])
        assert rows[1][-5:] == ["Not reported", "", "", "", ""]
        trainer_item = self.quiz_entry(
            self.detail(written["trainer"], written["learner"]), written["quiz"]
        )
        assert "awaiting_integrity" not in trainer_item

    def test_an_ordinary_attempt_has_no_integrity_entry_even_for_an_admin(self, make_role_user):
        world = build(make_role_user, {"questions": [CHOICE], "pass_threshold": 0.5}, "Plain2")
        submit_http(world["learner"], world["quiz"], [[0]])
        item = self.quiz_entry(self.detail(world["root"], world["learner"]), world["quiz"])
        assert "integrity" not in item["attempts"][0]
        assert self.export(world["root"])[1][-4:] == ["", "", "", ""]


class TestThePermission:
    def test_only_admins_hold_it_by_default(self):
        holders = [r for r, perms in ROLE_PERMISSIONS.items() if "progress.view_integrity" in perms]
        assert holders == [Role.Name.ADMIN]

    def test_the_migration_grants_the_admin_role_only(self, make_role_user):
        make_role_user(Role.Name.ADMIN, username="a1", email="a1@e.com")
        make_role_user(Role.Name.TRAINER, username="t1", email="t1@e.com")
        perm = Permission.objects.get(content_type__app_label="progress", codename="view_integrity")
        admin = Role.objects.get(name=Role.Name.ADMIN)
        admin.permissions.remove(perm)
        module = importlib.import_module("apps.progress.migrations.0008_grant_view_integrity")
        state = MigrationExecutor(connection).loader.project_state(
            ("progress", "0008_grant_view_integrity")
        )
        module.grant(state.apps, None)
        assert admin.permissions.filter(pk=perm.pk).exists()
        assert not Role.objects.get(name=Role.Name.TRAINER).permissions.filter(pk=perm.pk).exists()
