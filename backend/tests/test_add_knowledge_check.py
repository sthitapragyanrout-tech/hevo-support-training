"""`manage.py add_knowledge_check`: adds a weekly knowledge check to an existing lesson in a
course's draft, never publishes, and never adds it twice."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import Role
from apps.activities import quiz
from apps.activities.registry import validate_config
from apps.catalog import services as catalog
from apps.catalog.management.commands._knowledge_check_data import CHECKS, WEEK_1, WEEK_2
from apps.catalog.models import Activity, ContentNode

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("questions", [WEEK_1, WEEK_2], ids=["week-1", "week-2"])
def test_each_check_is_10_choice_questions_each_with_its_answer(questions):
    assert len(questions) == 10
    for q in questions:
        assert not quiz.is_written(q)
        assert len(q["choices"]) == 4 and 0 <= q["answer"] < 4 and q["explanation"].strip()
    assert validate_config("mcq", {"questions": questions}, strict=True) == []
    # The correct answers are spread over the four choices, not all in one place.
    assert {q["answer"] for q in questions} == {0, 1, 2, 3}


def test_the_checks_have_different_titles_and_questions():
    assert CHECKS["week-2"] == ("Week 2 Knowledge Check", WEEK_2)
    assert not {q["text"] for q in WEEK_1} & {q["text"] for q in WEEK_2}


@pytest.fixture
def course(make_role_user):
    author = make_role_user(Role.Name.TRAINER, username="auth", email="auth@e.com")
    admin = make_role_user(Role.Name.ADMIN, username="adm", email="adm@e.com")
    course = catalog.create_course(title="Intern Training 2026", user=author)
    version = catalog.open_version(course)
    for name in ["Module 01", "Module 02"]:
        module = catalog.add_node(version.root_node, title=name)
        lesson = catalog.add_node(module, title="Knowledge Check - 01")
        Activity.objects.create(
            content_node=lesson,
            activity_type="reading",
            title="Read",
            config={"source_url": "https://x.io"},
        )
    only = catalog.add_node(
        ContentNode.objects.get(course_version=version, title="Module 01"), title="Only here"
    )
    Activity.objects.create(
        content_node=only,
        activity_type="reading",
        title="Read",
        config={"source_url": "https://x.io"},
    )
    version.publish(admin)
    return course


def run(*args):
    out = StringIO()
    call_command("add_knowledge_check", *args, stdout=out)
    return out.getvalue()


def quizzes(version):
    return Activity.objects.filter(content_node__course_version=version, activity_type="mcq")


def test_it_adds_the_quiz_to_the_lesson_in_the_chosen_module(course):
    published = catalog.latest_published(course)
    output = run("--course", course.slug, "--module", "1", "--lesson", "knowledge check - 01")
    draft = catalog.open_version(course)
    q = quizzes(draft).get()
    assert q.content_node.title == "Knowledge Check - 01"
    assert q.content_node.parent.title == "Module 01"
    assert q.title == "Week 1 Knowledge Check" and q.config["questions"] == WEEK_1
    assert q.config["pass_threshold"] == 0.6 and not q.config.get("exam_mode")
    assert q.max_attempts == 0 and q.is_required
    assert quizzes(published).count() == 0  # the live version is untouched
    assert catalog.latest_published(course) == published
    assert "Nothing is published" in output
    blocking = [i for i in catalog.publish_checklist(draft) if i.level == "error"]
    assert blocking == []


def test_a_title_used_once_needs_no_module_and_the_settings_can_change(course):
    run("--course", course.slug, "--lesson", "Only here", "--pass-mark", "70", "--attempts", "2")
    q = quizzes(catalog.open_version(course)).get()
    assert q.content_node.title == "Only here"
    assert q.config["pass_threshold"] == 0.7 and q.max_attempts == 2


def test_check_picks_the_week_2_questions(course):
    run("--course", course.slug, "--lesson", "Only here", "--check", "week-2")
    q = quizzes(catalog.open_version(course)).get()
    assert q.title == "Week 2 Knowledge Check" and q.config["questions"] == WEEK_2


def test_it_is_not_added_twice_and_a_dry_run_changes_nothing(course):
    assert "Dry run" in run(
        "--course", course.slug, "--module", "1", "--lesson", "Only here", "--dry-run"
    )
    assert catalog.open_version(course) is None
    run("--course", course.slug, "--lesson", "Only here")
    with pytest.raises(CommandError, match="already has"):
        run("--course", course.slug, "--lesson", "Only here")
    assert quizzes(catalog.open_version(course)).count() == 1


@pytest.mark.parametrize(
    "args, message",
    [
        (["--lesson", "Knowledge Check - 01"], "Add --module"),
        (["--lesson", "Nope"], "No lesson called"),
        (["--module", "Module 02", "--lesson", "Only here"], "No lesson called"),
        (["--module", "7", "--lesson", "Only here"], "no module 7"),
        (["--lesson", "Only here", "--check", "week-9"], "--check"),
        (["--lesson", "Only here", "--attempts", "-1"], "--attempts"),
    ],
)
def test_bad_input_is_refused(course, args, message):
    with pytest.raises(CommandError, match=message):
        run("--course", course.slug, *args)
    assert (
        catalog.open_version(course) is None or quizzes(catalog.open_version(course)).count() == 0
    )
