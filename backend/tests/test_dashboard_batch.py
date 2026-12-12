"""P2: the Dashboard works its rows out together (`progress.batch`): exactly the answers of
one enrollment at a time, with a number of queries that doesn't grow with the learners."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import Role
from apps.catalog.models import Activity, ContentNode
from apps.certification.models import CertificatePolicy
from apps.enrollment import services as enrollment
from apps.enrollment.models import Enrollment, ModuleExclusion
from apps.live.models import LiveSession, SessionExclusion, SessionGroup
from apps.progress import batch, dashboard, summary
from apps.progress import services as progress
from apps.progress.models import QuizVisibility
from tests.test_certificates import answers
from tests.test_dashboard import world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db, pytest.mark.real_enrollment]


def _one_by_one(found):
    return [summary.course_summary(e.user, e) for e in found]


def _more_learners(world, make_role_user, n):  # noqa: F811
    q1 = Activity.objects.get(title="Quiz one")
    for i in range(n):
        user = make_role_user(Role.Name.LEARNER, username=f"x{i}", email=f"x{i}@e.com")
        enrollment.enroll(user, world["course"], program=world["l1"] if i % 2 else None)
        if i % 3 == 0:
            progress.submit_attempt(user, q1.pk, answers(5, i % 6))


def _queries(found) -> int:
    with CaptureQueriesContext(connection) as ctx:
        dashboard.summaries(found)
    return len(ctx.captured_queries)


def test_the_number_of_queries_does_not_grow_with_the_learners(world, make_role_user):  # noqa: F811
    few = _queries(list(dashboard.enrollments()))
    _more_learners(world, make_role_user, 12)
    many = list(dashboard.enrollments())
    assert len(many) == 15
    assert _queries(many) == few


def test_rows_equal_one_at_a_time_across_mixed_states(world, make_role_user):  # noqa: F811
    _more_learners(world, make_role_user, 6)
    course = world["course"]
    version = Enrollment.objects.filter(course=course).first().version
    module = ContentNode.objects.get(course_version=version, kind="segment")
    # A certificate policy, a module switched off for one learner, sessions for a group and for
    # everyone with one switched off, and a quiz an admin hid.
    CertificatePolicy.objects.create(course=course, enabled=True, threshold=50)
    bob = Enrollment.objects.get(user=world["bob"], course=course)
    ModuleExclusion.objects.create(enrollment=bob, node=module)
    now = timezone.now()
    for_l1 = LiveSession.objects.create(
        course=course, title="L1 only", starts_at=now, ends_at=now + timedelta(hours=1)
    )
    SessionGroup.objects.create(session=for_l1, program=world["l1"])
    everyone = LiveSession.objects.create(
        course=course, title="All", starts_at=now, ends_at=now + timedelta(hours=1), module=module
    )
    SessionExclusion.objects.create(session=everyone, enrollment=bob)
    QuizVisibility.objects.create(
        quiz=Activity.objects.get(title="Quiz one"), mode=QuizVisibility.Mode.MANUAL
    )

    found = list(dashboard.enrollments())
    report: dict = {}
    assert dashboard.summaries(found, report=report) == _one_by_one(found)
    assert report["unexpected"] == 0
    # The hidden quiz's rule is worked out per learner, and counted.
    assert report["fallbacks"].get("quiz_visibility") == len(found)


def test_a_course_with_nothing_special_needs_no_fallback(world):  # noqa: F811
    found = list(dashboard.enrollments())
    report: dict = {}
    assert dashboard.summaries(found, report=report) == _one_by_one(found)
    assert report["fallbacks"] == {} and report["unexpected"] == 0
    assert report["rows"] == 3


def test_a_per_learner_query_while_working_rows_out_is_refused(world, monkeypatch):  # noqa: F811
    """The guard: a query that isn't a shared load or a counted fallback fails the tests."""
    from apps.progress import services as svc

    monkeypatch.setattr(
        svc, "_watch_summaries", lambda user, version: list(Activity.objects.filter(pk=0))
    )
    with pytest.raises(batch.UnexpectedQuery):
        dashboard.summaries(list(dashboard.enrollments()))
    monkeypatch.undo()


def test_without_a_batch_nothing_changes(world):  # noqa: F811
    assert batch.current() is None
    assert batch.preloaded("attempts", (1, 1)) is batch.MISSING
    assert batch.shared("x", 1, lambda: 42) == 42


def test_the_dashboard_view_still_lists_everyone(client, world):  # noqa: F811
    client.force_login(world["admin"])
    from django.urls import reverse

    body = client.get(reverse("console_api:dashboard")).json()
    assert [r["name"] for r in body["results"]] == ["Ann", "Bob", "Cy"]


def test_session_links_to_quizzes_are_loaded_once_for_everyone(world, make_role_user):  # noqa: F811
    # An After link to the course's own quiz is worked out per learner from data shared by the
    # version: no fallback, and the same number of queries for 3 learners as for 15.
    from apps.live.models import SessionMaterial

    q1 = Activity.objects.get(title="Quiz one")
    now = timezone.now()
    session = LiveSession.objects.create(
        course=world["course"], title="Call", starts_at=now, ends_at=now + timedelta(hours=1)
    )
    SessionMaterial.objects.create(
        session=session, when="after", kind="activity", title="Quiz one", activity=q1
    )
    found = list(dashboard.enrollments())
    report: dict = {}
    assert dashboard.summaries(found, report=report) == _one_by_one(found)
    assert report["fallbacks"] == {} and report["unexpected"] == 0
    few = _queries(found)
    _more_learners(world, make_role_user, 12)
    many = list(dashboard.enrollments())
    assert dashboard.summaries(many, report=report) == _one_by_one(many)
    assert report["fallbacks"] == {}
    assert _queries(many) == few


def test_rows_equal_one_at_a_time_across_versions_and_more_states(world, make_role_user):  # noqa: F811
    """The wider mix the plan names: two versions (one learner moved, new learners on the new
    one), a withdrawn learner, a retake, an earned certificate, a mentor-rated hand-in and a
    scheduled quiz hidden until it opens."""
    from apps.catalog import services as catalog
    from apps.certification import services as certification
    from apps.enrollment import migration
    from apps.manual_sim import services as manual_sim
    from tests.manual_sim_helpers import good_config
    from tests.test_quiz_schedule import config as timed

    course, admin = world["course"], world["admin"]
    q1 = Activity.objects.get(title="Quiz one")
    CertificatePolicy.objects.create(course=course, enabled=True, threshold=50)
    ann = Enrollment.objects.get(user=world["ann"], course=course)
    assert certification.evaluate(ann) is not None  # Ann's certificate

    # v2: a new lesson with a quiz that opens tomorrow and a mentor-rated task.
    draft = catalog.get_or_create_draft(course)
    module = ContentNode.objects.get(course_version=draft, kind="segment")
    three = catalog.add_node(module, title="Three")
    later = timezone.now() + timedelta(days=1)
    timed_quiz = Activity.objects.create(
        content_node=three,
        activity_type="mcq",
        title="Timed",
        config=timed(opens=later, closes=later + timedelta(hours=2), limit=30),
    )
    task = Activity.objects.create(
        content_node=three, activity_type="manual_sim", title="Task", config=good_config()
    )
    draft.publish(admin)
    QuizVisibility.objects.create(quiz=timed_quiz, mode=QuizVisibility.Mode.UNTIL_OPEN)

    cy = Enrollment.objects.get(user=world["cy"], course=course)
    migration.apply(cy, to_version_id=draft.pk)
    newcomers = []
    for name in ("dee", "eve", "fay"):
        user = make_role_user(Role.Name.LEARNER, username=name, email=f"{name}@e.com")
        row, _ = enrollment.enroll(user, course)
        newcomers.append(row)
    dee, eve, fay = newcomers
    assert dee.version_id == draft.pk
    manual_sim.submit(dee.user, task.pk, "My reply.")
    enrollment.withdraw(eve, "Left the team")
    # Bob is given a fresh try at Quiz one (a retake).
    progress.reset_attempts_for(world["bob"], q1.pk)
    progress.submit_attempt(
        fay.user,
        Activity.objects.get(content_node__course_version=draft, title="Quiz one").pk,
        answers(5, 4),
    )

    found = list(dashboard.enrollments())
    assert {e.user.username for e in found} == {"ann", "bob", "cy", "dee", "fay"}  # not Eve
    assert {e.version_id for e in found} == {ann.version_id, draft.pk}
    report: dict = {}
    assert dashboard.summaries(found, report=report) == _one_by_one(found)
    assert report["unexpected"] == 0


def test_quiz_configs_are_loaded_once_not_per_attempt(world, make_role_user):  # noqa: F811
    _more_learners(world, make_role_user, 6)
    found = list(dashboard.enrollments())
    many = batch.load(found)
    rows = [r for table in [many.rows["attempts"]] for v in table.values() for r in v]
    configs = {id(r[4]) for r in rows if r[4] is not None}
    assert len(rows) > 2 and len(configs) == 1  # one quiz: every row shares one config object
