"""A quiz whose learners are spread over several versions of its course. Publishing a course copies
each quiz into the new version, and learners stay on the version they enrolled on, so one quiz can
have learners on several copies. The results screens show, run and publish those copies as one
quiz; each learner's row names the copy (and version) they are on."""

import json

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.enrollment.services import enroll
from apps.progress.models import ActivityAttempt
from tests.test_quiz_schedule import HOUR, build, client_for, config, start, submit

pytestmark = pytest.mark.django_db

ANSWERS = [[0], [0, 2]]


@pytest.fixture
def spread(make_role_user):
    """A scheduled quiz: "lea" on version 1, "oth" on version 2."""
    now = timezone.now()
    world = build(make_role_user, config(opens=now - HOUR, closes=now + 2 * HOUR, limit=60))
    enroll(world["learner"], world["course"])
    v2 = catalog.clone_version(world["version"])
    v2.publish(world["admin"])
    enroll(world["other"], world["course"])
    world["copy"] = Activity.objects.get(content_node__course_version=v2, activity_type="mcq")
    return world


def take(user, quiz):
    """Start a scheduled attempt and submit it."""
    assert start(user, quiz).status_code == 200
    return submit(user, quiz, ANSWERS)


def quiz_list(user):
    return client_for(user).get(reverse("console_api:quizzes")).json()["results"]


def detail(user, quiz):
    return client_for(user).get(reverse("console_api:quiz", args=[quiz.pk])).json()


def publish(user, quiz):
    return client_for(user).post(
        reverse("console_api:quiz-publish", args=[quiz.pk]),
        data=json.dumps({}),
        content_type="application/json",
    )


def test_the_list_shows_one_row_named_after_the_newest_copy(spread):
    assert take(spread["learner"], spread["quiz"]).status_code == 201
    assert take(spread["other"], spread["copy"]).status_code == 201
    rows = [r for r in quiz_list(spread["root"]) if r["title"] == spread["quiz"].title]
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == spread["copy"].pk and row["version"] == 2 and row["versions"] == 2
    assert row["learners"] == 2


def test_the_quiz_page_lists_every_copys_learners_from_either_id(spread):
    start(spread["learner"], spread["quiz"])
    for asked in (spread["quiz"], spread["copy"]):
        page = detail(spread["root"], asked)
        assert page["id"] == spread["copy"].pk and page["versions"] == [2, 1]
        on = {r["email"]: (r["activity_id"], r["version"]) for r in page["learners"]}
        assert on[spread["learner"].email] == (spread["quiz"].pk, 1)
        assert on[spread["other"].email] == (spread["copy"].pk, 2)
        assert page["release"]["in_progress"][0]["learner_id"] == spread["learner"].pk


def test_publishing_covers_every_copy_and_waits_for_all_of_them(spread):
    assert start(spread["learner"], spread["quiz"]).status_code == 200
    assert take(spread["other"], spread["copy"]).status_code == 201
    refused = publish(spread["root"], spread["copy"])
    assert refused.status_code == 409, refused.content  # lea is still taking the old copy
    assert submit(spread["learner"], spread["quiz"], ANSWERS).status_code == 201
    done = publish(spread["root"], spread["copy"])
    assert done.status_code == 200, done.content
    assert done.json()["published"] == 2
    assert not ActivityAttempt.objects.filter(results_published_at__isnull=True).exists()


def test_an_admin_action_acts_on_the_learners_own_copy(spread):
    start(spread["learner"], spread["quiz"])
    row = next(
        r
        for r in detail(spread["root"], spread["copy"])["learners"]
        if r["email"] == spread["learner"].email
    )
    paused = client_for(spread["root"]).post(
        reverse("console_api:quiz-pause", args=[spread["learner"].pk, row["activity_id"]]),
        data=json.dumps({}),
        content_type="application/json",
    )
    assert paused.status_code == 200, paused.content
