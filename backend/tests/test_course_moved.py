"""A course page left open while its learner is moved to another version: the old version refuses
them, and `courses/<old>/moved/` says where the same lesson is now."""

import pytest
from django.urls import reverse

from apps.catalog.models import ContentNode
from apps.enrollment.models import Enrollment, ModuleExclusion
from apps.enrollment.services import enroll
from tests.test_exam_times_across_versions import move, new_version
from tests.test_quiz_schedule import build, client_for, config

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(make_role_user):
    w = build(make_role_user, config(), title="Moving")
    enroll(w["learner"], w["course"])
    w["lesson"] = w["quiz"].content_node
    return w


def ask(user, version, lesson=None):
    url = reverse("progress_api:course-moved", args=[version.pk])
    reply = client_for(user).get(url, {} if lesson is None else {"lesson": lesson})
    assert reply.status_code == 200
    return reply.json()["moved_to"]


def same_lesson(world, version):
    return ContentNode.objects.get(course_version=version, origin=world["lesson"])


def test_after_a_move_the_old_page_is_refused_and_told_where_to_go(world):
    v2, _copy = new_version(world)
    move(world["learner"], v2, world["admin"])
    start = reverse("progress_api:activity-start", args=[world["quiz"].pk])
    assert client_for(world["learner"]).post(start).status_code == 404
    assert ask(world["learner"], world["version"], world["lesson"].pk) == {
        "version_id": v2.pk,
        "lesson_id": same_lesson(world, v2).pk,
    }


def test_it_finds_the_lesson_across_several_versions(world):
    v2, _ = new_version(world)
    v3, _ = new_version({**world, "version": v2})
    move(world["learner"], v3, world["admin"])
    found = ask(world["learner"], world["version"], world["lesson"].pk)
    assert found["version_id"] == v3.pk
    assert ContentNode.objects.get(pk=found["lesson_id"]).title == world["lesson"].title


def test_nothing_is_said_to_someone_who_was_not_moved(world):
    new_version(world)
    assert ask(world["learner"], world["version"], world["lesson"].pk) is None  # still on it
    assert ask(world["other"], world["version"], world["lesson"].pk) is None  # never enrolled
    Enrollment.objects.filter(user=world["learner"]).update(state=Enrollment.State.WITHDRAWN)
    assert ask(world["learner"], world["version"], world["lesson"].pk) is None


@pytest.mark.parametrize("lesson", [None, "", "abc", "-1", "9" * 40, "²"])
def test_without_a_real_lesson_it_points_at_the_course(world, lesson):
    v2, _ = new_version(world)
    move(world["learner"], v2, world["admin"])
    assert ask(world["learner"], world["version"], lesson) == {
        "version_id": v2.pk,
        "lesson_id": None,
    }


def test_a_lesson_that_is_gone_or_switched_off_is_not_offered(world):
    v2, _ = new_version(world)
    move(world["learner"], v2, world["admin"])
    there = same_lesson(world, v2)
    exclusion = ModuleExclusion.objects.create(
        enrollment=Enrollment.objects.get(user=world["learner"]), node=there.parent
    )
    assert ask(world["learner"], world["version"], world["lesson"].pk)["lesson_id"] is None
    exclusion.delete()
    assert ask(world["learner"], world["version"], world["lesson"].pk)["lesson_id"] == there.pk
    there.delete()
    assert ask(world["learner"], world["version"], world["lesson"].pk)["lesson_id"] is None


def test_it_needs_a_sign_in(world, client):
    url = reverse("progress_api:course-moved", args=[world["version"].pk])
    assert client.get(url).status_code == 403
