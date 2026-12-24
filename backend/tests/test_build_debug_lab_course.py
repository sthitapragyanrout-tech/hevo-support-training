"""`manage.py build_debug_lab_course`: creates the Debug Lab course as its own draft course, with
the start-here readings and one Debug Lab activity per source and part; never twice."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import Role
from apps.catalog import services as catalog
from apps.catalog.models import Activity, ContentNode, Course, CourseVersion

pytestmark = pytest.mark.django_db


def run(*args):
    out = StringIO()
    call_command("build_debug_lab_course", *args, stdout=out)
    return out.getvalue()


def the_course():
    return next(c for c in Course.objects.all() if c.title == "Debug Lab")


def test_builds_the_course_as_a_draft():
    out = run()
    course = the_course()
    version = catalog.open_version(course)
    assert version.state == CourseVersion.State.DRAFT
    modules = list(
        ContentNode.objects.filter(course_version=version, kind="segment").order_by("order")
    )
    assert [m.title for m in modules] == [
        "Start here",
        "Level 1: Debug with logs and docs",
        "Level 2: Debug with internal tools",
    ]
    part_a = ContentNode.objects.filter(parent=modules[1]).order_by("order")
    part_b = ContentNode.objects.filter(parent=modules[2]).order_by("order")
    assert [n.title for n in part_a][:2] == ["MySQL", "PostgreSQL"] and part_a.count() == 9
    assert "Google Sheets" not in [n.title for n in part_b] and part_b.count() == 6
    readings = Activity.objects.filter(
        content_node__course_version=version, activity_type="reading"
    )
    urls = sorted(a.config["source_url"] for a in readings)
    assert urls == [
        "/api/v1/debug-lab/launch/?page=destination",
        "/api/v1/debug-lab/launch/?page=guide",
        "/api/v1/debug-lab/launch/?page=helper",
        "/api/v1/debug-lab/launch/?page=logs",
    ]
    labs = Activity.objects.filter(content_node__course_version=version, activity_type="debug_lab")
    pairs = {(a.config["source"], a.config["part"]) for a in labs}
    assert ("mysql", "B") in pairs and ("gsheets", "A") in pairs
    assert ("gsheets", "B") not in pairs  # Part A only
    assert labs.count() == 15
    assert "Nothing is published" in out


def test_picked_sources_and_in_order():
    run("--sources", "mysql,mongodb", "--in-order")
    version = catalog.open_version(the_course())
    assert version.learning_order == CourseVersion.LearningOrder.SEQUENTIAL
    titles = list(
        ContentNode.objects.filter(course_version=version, kind="segment")
        .order_by("order")
        .values_list("title", flat=True)
    )
    assert titles == [
        "Start here",
        "Level 1: Debug with logs and docs",
        "Level 2: Debug with internal tools",
    ]
    lessons = ContentNode.objects.filter(
        course_version=version, kind="topic", parent__title__startswith="Level 1"
    )
    assert sorted(lessons.values_list("title", flat=True)) == ["MongoDB", "MySQL"]


def test_owner(make_role_user):
    user = make_role_user(Role.Name.TRAINER, username="t", email="t@e.com")
    run("--owner", "T@e.com", "--sources", "mysql")
    assert the_course().created_by == user


def test_dry_run_changes_nothing():
    out = run("--dry-run")
    assert "Dry run" in out
    assert not Course.objects.exists()


def test_refuses_twice_and_bad_input():
    run("--sources", "mysql")
    with pytest.raises(CommandError, match="already exists"):
        run()
    with pytest.raises(CommandError, match="--sources"):
        call_command("build_debug_lab_course", "--sources", "oracle")
    with pytest.raises(CommandError, match="No user"):
        call_command("build_debug_lab_course", "--owner", "x@y.z")


def test_ready_to_publish(make_role_user):
    make_role_user(Role.Name.MENTOR, username="men", email="men@e.com")
    run()
    version = catalog.open_version(the_course())
    assert [i.message for i in catalog.publish_checklist(version) if i.level == "error"] == []


def test_replace_archives_an_unused_draft():
    run("--sources", "mysql")
    first = the_course()
    out = run("--replace", "--sources", "gsheets")
    assert "Archived" in out
    first.refresh_from_db()
    assert first.archived_at is not None
    fresh = next(
        c for c in Course.objects.filter(archived_at__isnull=True) if c.title == "Debug Lab"
    )
    version = catalog.open_version(fresh)
    titles = list(
        ContentNode.objects.filter(course_version=version, kind="segment").values_list(
            "title", flat=True
        )
    )
    assert titles == ["Start here", "Level 1: Debug with logs and docs"]  # Sheets has no Part B


def test_replace_refuses_once_people_are_enrolled(make_role_user):
    from django.utils import timezone

    from apps.enrollment.models import Enrollment

    learner = make_role_user(Role.Name.LEARNER, username="l", email="l@e.com")
    run("--sources", "mysql")
    course = the_course()
    Enrollment.objects.create(
        user=learner,
        course=course,
        version=catalog.open_version(course),
        enrolled_at=timezone.now(),
    )
    with pytest.raises(CommandError, match="enrolled"):
        run("--replace")


def test_lesson_times_follow_the_incident_count():
    run("--sources", "mysql,gsheets")
    version = catalog.open_version(the_course())
    mysql_a = ContentNode.objects.get(
        course_version=version, title="MySQL", parent__title__startswith="Level 1"
    )
    assert mysql_a.estimated_minutes == 12 * 90 and "12 incidents" in mysql_a.description
    run("--replace", "--sources", "gsheets", "--minutes-per-incident", "60")
    version = catalog.open_version(
        next(c for c in Course.objects.filter(archived_at__isnull=True) if c.title == "Debug Lab")
    )
    sheets = ContentNode.objects.get(course_version=version, title="Google Sheets")
    assert sheets.estimated_minutes == 3 * 60
