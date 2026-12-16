"""A module whose every lesson is hidden from a learner (a quiz an admin hid, alone in its
lesson) is left out of their course too: a heading with nothing under it would still give the
test away. A module with anything else in it stays."""

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Role
from apps.catalog import services as catalog
from apps.catalog.models import Activity
from apps.enrollment.services import enroll
from apps.progress import services as progress
from apps.progress.models import QuizVisibility
from tests.test_certificates import answers, quiz_config

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


@pytest.fixture
def world(make_role_user):
    author = make_role_user(Role.Name.TRAINER, username="tom", email="tom@e.com")
    admin = make_role_user(Role.Name.ADMIN, username="ada", email="ada@e.com")
    course = catalog.create_course(title="Course", user=author)
    version = catalog.open_version(course)
    assert version is not None and version.root_node is not None
    root = version.root_node
    only = catalog.add_node(root, title="Quiz module")
    only_lesson = catalog.add_node(only, title="The test")
    quiz = Activity.objects.create(
        content_node=only_lesson, activity_type="mcq", title="Test", config=quiz_config(3)
    )
    mixed = catalog.add_node(root, title="Mixed module")
    mixed_a = catalog.add_node(mixed, title="Mixed quiz lesson")
    mixed_quiz = Activity.objects.create(
        content_node=mixed_a, activity_type="mcq", title="Other test", config=quiz_config(3)
    )
    mixed_b = catalog.add_node(mixed, title="Mixed reading lesson")
    Activity.objects.create(
        content_node=mixed_b,
        activity_type="reading",
        title="Read",
        config={"source_url": "https://x.io"},
    )
    catalog.add_node(root, title="Empty module")  # nothing in it to begin with
    version.publish(admin)
    learner = make_role_user(Role.Name.LEARNER, username="lea", email="lea@e.com")
    enroll(learner, course)
    return {
        "version": version,
        "quiz": quiz,
        "mixed_quiz": mixed_quiz,
        "learner": learner,
        "admin": admin,
        "author": author,
    }


def titles(user, world) -> list[str]:
    c = Client()
    c.force_login(user)
    response = c.get(reverse("catalog_api:course-tree", args=[world["version"].pk]))
    assert response.status_code == 200
    return [m["title"] for m in response.json()["root"]["children"]]


def hide(quiz):
    return QuizVisibility.objects.create(quiz=quiz, mode=QuizVisibility.Mode.MANUAL)


def test_a_module_with_nothing_but_a_hidden_quiz_is_left_out(world):
    assert titles(world["learner"], world) == ["Quiz module", "Mixed module", "Empty module"]
    hide(world["quiz"])
    assert titles(world["learner"], world) == ["Mixed module", "Empty module"]


def test_a_module_with_other_lessons_stays_and_so_does_an_empty_one(world):
    hide(world["mixed_quiz"])
    assert "Mixed module" in titles(world["learner"], world)
    assert "Empty module" in titles(world["learner"], world)


def test_showing_the_quiz_again_brings_the_module_back(world):
    row = hide(world["quiz"])
    assert "Quiz module" not in titles(world["learner"], world)
    row.mode = QuizVisibility.Mode.SHOWN
    row.save()
    assert "Quiz module" in titles(world["learner"], world)


def test_staff_and_those_who_attempted_it_still_see_the_module(world):
    progress.submit_attempt(world["learner"], world["quiz"].pk, answers(3, 2))
    hide(world["quiz"])
    assert "Quiz module" in titles(world["learner"], world)  # attempted: seen, but locked
    assert "Quiz module" in titles(world["admin"], world)
    assert "Quiz module" in titles(world["author"], world)
