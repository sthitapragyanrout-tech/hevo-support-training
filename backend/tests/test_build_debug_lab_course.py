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
    assert [m.title for m in modules][:3] == ["Start here", "MySQL", "PostgreSQL"]
    assert len(modules) == 10
    readings = Activity.objects.filter(
        content_node__course_version=version, activity_type="reading"
    )
    urls = sorted(a.config["source_url"] for a in readings)
    assert urls == [
        "/api/v1/debug-lab/launch/?page=destination",
        "/api/v1/debug-lab/launch/?page=guide",
        "/api/v1/debug-lab/launch/?page=helper",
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
    assert titles == ["Start here", "MySQL", "MongoDB"]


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
