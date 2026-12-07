"""A scheduled exam-mode quiz reopened while it runs (a page reload, another device, or Close then
Continue). Each opening of the page reports only its own trips away, so the server keeps the
earlier openings' trips instead of letting a reload wipe them, and counts the reopens for admins.
Neither reaches the learner."""

import csv
import io
import json

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.progress import runs
from apps.progress.models import ActivityAttempt
from tests.test_quiz_schedule import HOUR, build, client_for, config, row_of, run_get, start

pytestmark = pytest.mark.django_db


def report(page, *specs):
    return {"page": page, "trips": [{"kind": k, "ms": ms, "question": q} for k, ms, q in specs]}


def save(user, activity, session):
    return client_for(user).put(
        reverse("progress_api:activity-run", args=[activity.id]),
        data=json.dumps({"answers": [[0], []], "session": session}),
        content_type="application/json",
    )


def submit(user, activity, session):
    return client_for(user).post(
        reverse("progress_api:activity-attempts", args=[activity.id]),
        data=json.dumps({"answers": [[0], [0, 2]], "session": session}),
        content_type="application/json",
    )


@pytest.fixture
def exam(make_role_user):
    now = timezone.now()
    cfg = {**config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60), "exam_mode": True}
    return build(make_role_user, cfg)


class TestMergingReports:
    def test_a_new_page_keeps_the_earlier_pages_trips(self):
        stored = runs.merge_session({}, report("a", ("tab", 5000, 1), ("tab", 5000, 2)))
        stored = runs.merge_session(stored, report("a", ("tab", 5000, 1), ("tab", 5000, 2)))
        stored = runs.merge_session(stored, report("b", ("window", 3000, 3)))
        assert len(runs.session_for_attempt(stored)["trips"]) == 3
        stored = runs.merge_session(stored, report("c"))
        assert len(runs.session_for_attempt(stored)["trips"]) == 3

    def test_a_late_report_from_a_page_already_left_is_ignored(self):
        stored = runs.merge_session({}, report("a", ("tab", 5000, 1)))
        stored = runs.merge_session(stored, report("b", ("tab", 5000, 2)))
        late = runs.merge_session(stored, report("a", ("tab", 5000, 1), ("tab", 9000, 1)))
        assert late == stored
        assert len(runs.session_for_attempt(late)["trips"]) == 2

    def test_an_older_tab_without_a_page_id_replaces_as_before(self):
        stored = runs.merge_session({}, {"trips": [{"kind": "tab", "ms": 5000, "question": 1}]})
        stored = runs.merge_session(stored, {"trips": []})
        assert runs.session_for_attempt(stored) == {"trips": []}

    def test_nothing_reported_changes_nothing(self):
        stored = runs.merge_session({"reopens": 2}, None)
        assert stored == {"reopens": 2} and runs.session_for_attempt(stored) == {}


class TestReloadsDuringAnAttempt:
    def test_trips_before_each_reload_are_counted_and_reopens_recorded(self, exam):
        learner, quiz = exam["learner"], exam["quiz"]
        assert start(learner, quiz).status_code == 200
        save(learner, quiz, report("first", ("tab", 60_000, 1), ("tab", 4000, 2)))
        assert run_get(learner, quiz).status_code == 200  # reload
        save(learner, quiz, report("second", ("window", 3000, 2)))
        assert start(learner, quiz).status_code == 200  # Start again: the same run, reopened
        assert row_of(exam).run_started_at is not None
        assert submit(learner, quiz, report("third", ("tab", 2500, 1))).status_code in (200, 201)
        attempt = ActivityAttempt.objects.get(user=learner, activity=quiz)
        assert attempt.left_count == 4 and attempt.reopen_count == 2
        assert [t["kind"] for t in attempt.away_trips] == ["tab", "tab", "window", "tab"]

    def test_the_learner_is_never_sent_the_record(self, exam):
        learner, quiz = exam["learner"], exam["quiz"]
        start(learner, quiz)
        save(learner, quiz, report("first", ("tab", 60_000, 1)))
        body = json.dumps(run_get(learner, quiz).json())
        for word in ("trips", "reopen", "page", "earlier"):
            assert word not in body

    def test_a_reopen_count_reaches_the_admin_page_and_the_export(self, exam):
        learner, quiz, root = exam["learner"], exam["quiz"], exam["root"]
        start(learner, quiz)
        run_get(learner, quiz)
        run_get(learner, quiz)
        submit(learner, quiz, report("p", ("tab", 3000, 1)))
        detail = client_for(root).get(reverse("console_api:learner", args=[learner.pk])).json()
        items = [i for c in detail["courses"] for i in c["activities"] if i["id"] == quiz.id]
        assert items[0]["attempts"][0]["integrity"]["reopens"] == 2
        response = client_for(root).get(reverse("console_api:results-export"))
        rows = list(csv.reader(io.StringIO(b"".join(response.streaming_content).decode())))
        assert rows[0][-1] == "Reopened during the attempt (times)"
        assert rows[1][-1] == "2"

    def test_time_up_keeps_every_pages_trips_too(self, exam):
        learner, quiz = exam["learner"], exam["quiz"]
        start(learner, quiz)
        save(learner, quiz, report("first", ("tab", 10_000, 1)))
        run_get(learner, quiz)
        save(learner, quiz, report("second", ("tab", 10_000, 2)))
        row = row_of(exam)
        row.run_deadline = timezone.now() - runs.GRACE - HOUR
        row.save(update_fields=["run_deadline"])
        assert runs.finalize_expired() == 1
        attempt = ActivityAttempt.objects.get(user=learner, activity=quiz)
        assert attempt.left_count == 2 and attempt.reopen_count == 1
