"""`manage.py build_dbms_assessment`: adds the Set A / B / C quizzes to a course's draft, never
publishes, and never adds them twice. The content itself must add up to 30 marks per set."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import Role
from apps.activities import quiz
from apps.activities.registry import validate_config
from apps.catalog import services as catalog
from apps.catalog.management.commands._dbms_assessment_data import SETS
from apps.catalog.management.commands.build_dbms_assessment import quiz_config
from apps.catalog.models import Activity, ContentNode, CourseVersion

pytestmark = pytest.mark.django_db


class TestTheContent:
    def test_sql_questions_put_each_table_on_its_own_line(self):
        sql = [
            q["text"] for q in SETS["A"] + SETS["B"] + SETS["C"] if q["text"].startswith("Tables:")
        ]
        assert len(sql) == 6
        assert all(t.splitlines()[1].endswith(")") and t.splitlines()[3] == "" for t in sql)

    @pytest.mark.parametrize("key", ["A", "B", "C"])
    def test_each_set_is_15_questions_worth_30_marks(self, key, make_role_user):
        make_role_user(Role.Name.MENTOR)  # the strict check wants someone who can mark
        questions = SETS[key]
        assert len(questions) == 15
        assert [quiz.is_written(q) for q in questions] == [False] * 8 + [True] * 7
        assert [quiz.max_marks(q) for q in questions if quiz.is_written(q)] == [2, 2, 2, 4, 4, 4, 4]
        assert quiz.total_points(quiz_config(questions, 60)) == 30
        assert validate_config("mcq", quiz_config(questions, 60), strict=True) == []

    @pytest.mark.parametrize("key", ["A", "B", "C"])
    def test_every_question_has_its_answer_and_marking_guide(self, key):
        for q in SETS[key]:
            assert q["text"].strip()
            if quiz.is_written(q):
                points = q["key_points"].splitlines()
                assert q["reference_answer"].strip()
                assert len(points) == q["max_marks"]  # one mark per key point
            else:
                assert 0 <= q["answer"] < len(q["choices"]) and q["explanation"].strip()


@pytest.fixture
def course(make_role_user):
    author = make_role_user(Role.Name.TRAINER, username="auth", email="auth@e.com")
    admin = make_role_user(Role.Name.ADMIN, username="adm", email="adm@e.com")
    make_role_user(Role.Name.MENTOR, username="men", email="men@e.com")  # someone to mark
    course = catalog.create_course(title="Intern Training 2026", user=author)
    version = catalog.open_version(course)
    module = catalog.add_node(version.root_node, title="Welcome")
    lesson = catalog.add_node(module, title="Start here")
    Activity.objects.create(
        content_node=lesson,
        activity_type="reading",
        title="Read",
        config={"source_url": "https://x.io"},
    )
    version.publish(admin)
    return course


def run(*args):
    out = StringIO()
    call_command("build_dbms_assessment", *args, stdout=out)
    return out.getvalue()


def modules_of(version):
    return list(
        ContentNode.objects.filter(course_version=version, kind=ContentNode.Kind.SEGMENT)
        .order_by("order")
        .values_list("title", flat=True)
    )


class TestBuilding:
    def test_it_adds_both_sets_to_a_new_draft_and_publishes_nothing(self, course):
        published = catalog.latest_published(course)
        output = run("--course", "Intern Training 2026")
        draft = catalog.open_version(course)
        assert draft is not None and draft.state == CourseVersion.State.DRAFT
        assert modules_of(draft) == [
            "Welcome",
            "DBMS Assessment: Set A",
            "DBMS Assessment: Set B",
        ]
        quizzes = Activity.objects.filter(
            content_node__course_version=draft, activity_type="mcq"
        ).order_by("content_node__parent__order")
        assert [q.title for q in quizzes] == ["DBMS Assessment, Set A", "DBMS Assessment, Set B"]
        for q, key in zip(quizzes, ["A", "B"], strict=True):
            assert q.config["exam_mode"] is True and q.config["pass_threshold"] == 0.6
            assert q.max_attempts == 1 and q.is_required
            assert q.config["questions"] == SETS[key]
        assert modules_of(published) == ["Welcome"]  # the live version is untouched
        assert catalog.latest_published(course) == published
        assert "Nothing is published" in output

    def test_the_draft_passes_the_publish_checklist(self, course):
        run("--course", "intern training 2026")
        draft = catalog.open_version(course)
        blocking = [i for i in catalog.publish_checklist(draft) if i.level == "error"]
        assert blocking == []

    def test_it_uses_an_existing_draft_and_takes_a_slug_and_pass_mark(self, course):
        draft = catalog.get_or_create_draft(course)
        run("--course", course.slug, "--pass-mark", "70")
        assert catalog.open_version(course) == draft
        q = Activity.objects.get(content_node__course_version=draft, title__endswith="Set B")
        assert q.config["pass_threshold"] == 0.7

    def test_running_it_twice_is_refused_and_adds_nothing(self, course):
        run("--course", course.slug)
        draft = catalog.open_version(course)
        with pytest.raises(CommandError, match="already has"):
            run("--course", course.slug)
        assert modules_of(draft).count("DBMS Assessment: Set A") == 1

    def test_a_dry_run_changes_nothing(self, course):
        output = run("--course", course.slug, "--dry-run")
        assert "Dry run" in output and "Set A" in output
        assert catalog.open_version(course) is None

    def test_the_schedule_arguments_set_the_quizzes_schedule(self, course):
        run(
            "--course",
            course.slug,
            "--opens-at",
            "2026-12-12T10:00+05:30",
            "--closes-at",
            "2026-12-12T11:30+05:30",
            "--time-limit",
            "60",
        )
        draft = catalog.open_version(course)
        for q in Activity.objects.filter(content_node__course_version=draft, activity_type="mcq"):
            assert q.config["opens_at"] == "2026-12-12T10:00+05:30"
            assert q.config["closes_at"] == "2026-12-12T11:30+05:30"
            assert q.config["time_limit_minutes"] == 60
            assert quiz.is_scheduled(q.config)

    def test_without_schedule_arguments_the_quizzes_are_unscheduled(self, course):
        run("--course", course.slug)
        draft = catalog.open_version(course)
        q = Activity.objects.filter(content_node__course_version=draft, activity_type="mcq").first()
        assert not quiz.is_scheduled(q.config)

    def test_set_c_goes_after_the_chosen_module_by_number_or_title(self, course):
        draft = catalog.get_or_create_draft(course)
        for title in ["Two", "Three", "Four", "Five"]:
            catalog.add_node(draft.root_node, title=title)
        run("--course", course.slug, "--sets", "C", "--after-module", "4")
        assert modules_of(draft) == [
            "Welcome",
            "Two",
            "Three",
            "Four",
            "DBMS Assessment: Set C",
            "Five",
        ]
        module = ContentNode.objects.get(course_version=draft, title="DBMS Assessment: Set C")
        lesson = module.children.get()
        assert lesson.title == "DBMS Assessment (Set C)"
        q = Activity.objects.get(content_node=lesson)
        assert q.title == "DBMS Assessment, Set C" and q.config["questions"] == SETS["C"]
        assert q.config["exam_mode"] is True and q.max_attempts == 1

    def test_after_module_takes_a_title_and_sets_c_alone_leaves_a_and_b_out(self, course):
        draft = catalog.get_or_create_draft(course)
        catalog.add_node(draft.root_node, title="Last")
        run("--course", course.slug, "--sets", "c", "--after-module", "welcome")
        assert modules_of(draft) == ["Welcome", "DBMS Assessment: Set C", "Last"]

    def test_set_c_can_follow_a_and_b(self, course):
        run("--course", course.slug)
        run("--course", course.slug, "--sets", "C")
        draft = catalog.open_version(course)
        assert modules_of(draft)[-3:] == [
            "DBMS Assessment: Set A",
            "DBMS Assessment: Set B",
            "DBMS Assessment: Set C",
        ]

    @pytest.mark.parametrize(
        "args, message",
        [
            (["--course", "Nope"], "No course"),
            (["--course", "Intern Training 2026", "--pass-mark", "120"], "percentage"),
            (["--course", "Intern Training 2026", "--opens-at", "tomorrow"], "time zone"),
            (
                [
                    "--course",
                    "Intern Training 2026",
                    "--opens-at",
                    "2026-12-12T10:00+05:30",
                    "--closes-at",
                    "2026-12-12T09:00+05:30",
                ],
                "after the opening",
            ),
            (["--course", "Intern Training 2026", "--time-limit", "0"], "(?i)time limit"),
            (["--course", "Intern Training 2026", "--sets", "D"], "--sets"),
            (["--course", "Intern Training 2026", "--sets", "C,C"], "--sets"),
            (
                ["--course", "Intern Training 2026", "--sets", "C", "--after-module", "9"],
                "no module",
            ),
            (
                ["--course", "Intern Training 2026", "--sets", "C", "--after-module", "Nope"],
                "No module called",
            ),
        ],
    )
    def test_bad_input_is_refused(self, course, args, message):
        with pytest.raises(CommandError, match=message):
            run(*args)
